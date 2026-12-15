//! dirsize DIRECTORY: what a directory is made of, by size on disk.
//!
//! Writes JSON lines to stdout. While it reads, several times a second:
//!   {"type":"progress","items":N,"bytes":N}
//! and at the end one of
//!   {"type":"tree","items":N,"bytes":N,"unreadable":N,"root":NODE}
//!   {"type":"error","error":"..."}
//! NODE is a file {"n":name,"s":bytes}, a directory {"n","s","c":items under
//! it,"k":[NODE]}, or {"rest":how many,"s":bytes}: what is too small to show.
//!
//! It only reads. It is made to be stopped: it holds nothing that needs to be
//! cleaned up, so it can be killed at any time, and it ends by itself when
//! nobody reads its output any more. It does not go into other disks, network
//! volumes, or directories whose content is still in the cloud.

use std::collections::HashSet;
use std::ffi::OsStr;
use std::fmt::Write as _;
use std::fs;
use std::io::Write as _;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering::Relaxed};
use std::sync::{Condvar, Mutex};
use std::thread;
use std::time::Duration;

/// More threads than this read no faster and leave less for everyone else.
const THREADS: usize = 4;
/// Of each directory only its largest files are remembered by name, so that
/// millions of files do not fill the memory.
const FILES_PER_DIR: usize = 200;
/// What is smaller than this part of the whole is not listed by name.
const SMALLEST_PART: u64 = 4000;

#[derive(Default)]
struct Dir {
    name: Vec<u8>,
    parent: usize,
    files: Vec<(Vec<u8>, u64)>, // the largest, largest first
    other_files: u64,           // how many are not in `files`
    other_bytes: u64,
    dirs: Vec<usize>,
    bytes: u64, // everything under it, once the reading is done
    items: u64,
}

#[derive(Default)]
struct Work {
    waiting: Vec<(usize, PathBuf)>,
    busy: usize,
    dirs: Vec<Dir>,
}

struct Scan {
    work: Mutex<Work>,
    changed: Condvar,
    linked: Mutex<HashSet<(u64, u64)>>, // files with several names, counted once
    devices: Vec<u64>,
    skip: Option<PathBuf>,
    items: AtomicU64,
    bytes: AtomicU64,
    unreadable: AtomicU64,
}

#[cfg(target_os = "macos")]
fn in_the_cloud(meta: &fs::Metadata) -> bool {
    const SF_DATALESS: u32 = 0x4000_0000; // reading it would download it
    std::os::macos::fs::MetadataExt::st_flags(meta) & SF_DATALESS != 0
}
#[cfg(not(target_os = "macos"))]
fn in_the_cloud(_: &fs::Metadata) -> bool {
    false
}

impl Scan {
    fn run(&self) {
        loop {
            let (index, path) = {
                let mut work = self.work.lock().unwrap();
                loop {
                    if let Some(next) = work.waiting.pop() {
                        work.busy += 1;
                        break next;
                    }
                    if work.busy == 0 {
                        self.changed.notify_all();
                        return;
                    }
                    work = self.changed.wait(work).unwrap();
                }
            };
            self.read(index, &path);
            self.work.lock().unwrap().busy -= 1;
            self.changed.notify_all();
        }
    }

    fn read(&self, index: usize, path: &Path) {
        let mut files: Vec<(Vec<u8>, u64)> = Vec::new();
        let mut subs: Vec<(Vec<u8>, PathBuf)> = Vec::new();
        let Ok(entries) = fs::read_dir(path) else {
            self.unreadable.fetch_add(1, Relaxed);
            return;
        };
        for entry in entries.flatten() {
            let Ok(meta) = entry.metadata() else { continue }; // not followed if a link
            let name = entry.file_name().as_bytes().to_vec();
            self.items.fetch_add(1, Relaxed);
            if meta.is_dir() {
                let sub = entry.path();
                if self.devices.contains(&meta.dev())
                    && self.skip.as_deref() != Some(&sub)
                    && !in_the_cloud(&meta)
                {
                    subs.push((name, sub));
                }
                continue;
            }
            if meta.nlink() > 1 && !self.linked.lock().unwrap().insert((meta.dev(), meta.ino())) {
                continue;
            }
            let bytes = meta.blocks() * 512;
            self.bytes.fetch_add(bytes, Relaxed);
            files.push((name, bytes));
        }
        files.sort_by(|a, b| b.1.cmp(&a.1));
        let others = files.split_off(files.len().min(FILES_PER_DIR));
        files.shrink_to_fit();

        let mut work = self.work.lock().unwrap();
        for (name, sub) in subs {
            let child = work.dirs.len(); // always after its parent
            work.dirs.push(Dir { name, parent: index, ..Dir::default() });
            work.dirs[index].dirs.push(child);
            work.waiting.push((child, sub));
        }
        let dir = &mut work.dirs[index];
        dir.other_files = others.len() as u64;
        dir.other_bytes = others.iter().map(|f| f.1).sum();
        dir.files = files;
    }
}

fn json_string(out: &mut String, bytes: &[u8]) {
    out.push('"');
    for c in OsStr::from_bytes(bytes).to_string_lossy().chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            c if (c as u32) < 0x20 => write!(out, "\\u{:04x}", c as u32).unwrap(),
            c => out.push(c),
        }
    }
    out.push('"');
}

fn json_dir(out: &mut String, dirs: &[Dir], index: usize, smallest: u64) {
    let dir = &dirs[index];
    out.push_str("{\"n\":");
    json_string(out, &dir.name);
    write!(out, ",\"s\":{},\"c\":{},\"k\":[", dir.bytes, dir.items).unwrap();
    let (mut rest, mut rest_bytes) = (dir.other_files, dir.other_bytes);
    let mut first = true;
    for &sub in &dir.dirs {
        if dirs[sub].bytes < smallest {
            rest += 1;
            rest_bytes += dirs[sub].bytes;
            continue;
        }
        if !std::mem::take(&mut first) {
            out.push(',');
        }
        json_dir(out, dirs, sub, smallest);
    }
    for (name, bytes) in &dir.files {
        if *bytes < smallest {
            rest += 1;
            rest_bytes += bytes;
            continue;
        }
        if !std::mem::take(&mut first) {
            out.push(',');
        }
        out.push_str("{\"n\":");
        json_string(out, name);
        write!(out, ",\"s\":{bytes}}}").unwrap();
    }
    if rest_bytes > 0 {
        if !first {
            out.push(',');
        }
        write!(out, "{{\"rest\":{rest},\"s\":{rest_bytes}}}").unwrap();
    }
    out.push_str("]}");
}

/// One line to whoever reads; nobody there means there is nothing left to do.
fn say(line: &str) {
    let mut out = std::io::stdout().lock();
    if writeln!(out, "{line}").and_then(|_| out.flush()).is_err() {
        std::process::exit(1);
    }
}

fn fail(error: &str) -> ! {
    let mut line = String::from("{\"type\":\"error\",\"error\":");
    json_string(&mut line, error.as_bytes());
    say(&(line + "}"));
    std::process::exit(1)
}

fn main() {
    let Some(root) = std::env::args_os().nth(1).map(PathBuf::from) else {
        fail("usage: dirsize DIRECTORY")
    };
    let meta = fs::metadata(&root).and_then(|m| fs::read_dir(&root).map(|_| m));
    let meta = match meta {
        Ok(meta) => meta,
        Err(e) => fail(&format!("cannot read {}: {e}", root.display())),
    };
    // The Mac's startup disk is two volumes that look like one. From the top
    // both are read, but not a second time under /System/Volumes.
    let mut devices = vec![meta.dev()];
    let mut skip = None;
    if root == Path::new("/") {
        if let Ok(data) = fs::metadata("/System/Volumes/Data") {
            devices.push(data.dev());
            skip = Some(PathBuf::from("/System/Volumes"));
        }
    }
    let name = root.file_name().unwrap_or(root.as_os_str()).as_bytes().to_vec();
    let scan = Scan {
        work: Mutex::new(Work {
            waiting: vec![(0, root)],
            busy: 0,
            dirs: vec![Dir { name, ..Dir::default() }],
        }),
        changed: Condvar::new(),
        linked: Mutex::default(),
        devices,
        skip,
        items: AtomicU64::new(0),
        bytes: AtomicU64::new(0),
        unreadable: AtomicU64::new(0),
    };

    let done = (Mutex::new(false), Condvar::new());
    thread::scope(|threads| {
        let readers: Vec<_> = (0..THREADS).map(|_| threads.spawn(|| scan.run())).collect();
        threads.spawn(|| {
            let mut finished = done.0.lock().unwrap();
            while !*finished {
                say(&format!(
                    "{{\"type\":\"progress\",\"items\":{},\"bytes\":{}}}",
                    scan.items.load(Relaxed),
                    scan.bytes.load(Relaxed)
                ));
                finished = done.1.wait_timeout(finished, Duration::from_millis(200)).unwrap().0;
            }
        });
        for reader in readers {
            reader.join().unwrap();
        }
        *done.0.lock().unwrap() = true;
        done.1.notify_all();
    });

    let mut dirs = scan.work.into_inner().unwrap().dirs;
    // From the last to the first, so a directory is complete before it is
    // added to the one it is in.
    for i in (0..dirs.len()).rev() {
        let files: u64 = dirs[i].files.iter().map(|f| f.1).sum();
        dirs[i].bytes += files + dirs[i].other_bytes;
        dirs[i].items += dirs[i].files.len() as u64 + dirs[i].other_files + dirs[i].dirs.len() as u64;
        if i > 0 {
            let (parent, bytes, items) = (dirs[i].parent, dirs[i].bytes, dirs[i].items);
            dirs[parent].bytes += bytes;
            dirs[parent].items += items;
        }
    }
    let mut line = format!(
        "{{\"type\":\"tree\",\"items\":{},\"bytes\":{},\"unreadable\":{},\"root\":",
        scan.items.load(Relaxed), dirs[0].bytes, scan.unreadable.load(Relaxed)
    );
    json_dir(&mut line, &dirs, 0, (dirs[0].bytes / SMALLEST_PART).max(1));
    say(&(line + "}"));
}
