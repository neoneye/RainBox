// The /commander page: a read-only file browser with two panels.
// Shell + CSS: webapp/commander_views.py. Data: webapp/commander_api.py.
// Design: notes/commander-design.md.
(function () {
  'use strict';

  // ---- logic without a page (tested through node) -------------------------

  // The selection while Shift is held: everything between the row where Shift
  // went down (`anchor`) and the cursor is turned `on` or off, on top of what
  // was selected before (`base`). Going back towards the anchor undoes.
  // `names` holds null for a row that cannot be selected ('..').
  function selectRange(base, names, anchor, cursor, on) {
    const out = new Set(base);
    for (let i = Math.min(anchor, cursor); i <= Math.max(anchor, cursor); i++) {
      if (names[i] === null) continue;
      if (on) out.add(names[i]); else out.delete(names[i]);
    }
    return out;
  }

  // Rows of 16 bytes: offset, hex in two groups of eight, printable ASCII.
  function hexRows(bytes, offset) {
    const rows = [];
    for (let i = 0; i < bytes.length; i += 16) {
      let hex = '', text = '';
      for (let j = 0; j < 16; j++) {
        if (j === 8) hex += ' ';
        if (i + j < bytes.length) {
          const b = bytes[i + j];
          hex += b.toString(16).padStart(2, '0') + ' ';
          text += b >= 0x20 && b < 0x7f ? String.fromCharCode(b) : '.';
        } else {
          hex += '   ';
        }
      }
      rows.push((offset + i).toString(16).padStart(8, '0') + '  ' + hex + ' ' + text);
    }
    return rows.join('\n') + (rows.length ? '\n' : '');
  }

  function formatSize(n) {
    if (n === null || n === undefined) return '';
    if (n < 1000) return n + ' B';
    const units = ['kB', 'MB', 'GB', 'TB'];
    let u = -1;
    do { n /= 1000; u++; } while (n >= 999.95 && u < units.length - 1);
    return n.toFixed(1) + ' ' + units[u];
  }

  // 'image', 'audio' or 'video' by the file's name, or null.
  function mediaKind(name) {
    if (/\.(a?png|jpe?g|gif|webp|avif|svg|bmp|ico|tiff?|heic|jxl)$/i.test(name)) return 'image';
    if (/\.(mp3|wav|m4a|aac|og[ga]|opus|flac|aiff?|weba)$/i.test(name)) return 'audio';
    if (/\.(mp4|m4v|mov|webm|ogv|mkv)$/i.test(name)) return 'video';
    return null;
  }

  // The mode a file opens in: as what it is for an image or a sound, hex when the first bytes hold a zero (text does
  // not), markdown or html by its name, raw otherwise.
  function defaultMode(name, bytes) {
    if (mediaKind(name)) return mediaKind(name);
    if (bytes.subarray(0, 8192).includes(0)) return 'hex';
    if (/\.html?$/i.test(name)) return 'html';
    return /\.(md|markdown|mdown|mkd)$/i.test(name) ? 'markdown' : 'raw';
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { selectRange, hexRows, formatSize, mediaKind, defaultMode };
    return;
  }

  // ---- the page -----------------------------------------------------------

  const ICON = p => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + p + '</svg>';
  const ICON_DIR = ICON('<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>');
  const ICON_FILE = ICON('<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/>');
  const ICON_UP = ICON('<path d="M12 20V5"/><path d="M6 11l6-6 6 6"/>');
  const STORE_KEY = 'commander.paths';
  const AUTOPLAY_KEY = 'commander.autoplay';

  function makePanel(side) {
    const root = document.getElementById('cmd-' + side);
    const el = {};
    root.querySelectorAll('[data-el]').forEach(e => { el[e.dataset.el] = e; });
    return {
      side, root, el,
      filesView: root.querySelector('[data-view=files]'),
      inspectorView: root.querySelector('[data-view=inspector]'),
      path: null,
      rows: [],          // what is listed; the first is '..' except at the root
      cursor: 0,
      marks: new Set(),  // names of the selected items
      gesture: null,     // {anchor, base, on} while selecting with Shift
      request: 0,        // the newest listing asked for; older answers are dropped
    };
  }

  const panels = [makePanel('left'), makePanel('right')];
  let active = 0;           // the panel with the keyboard
  let inspectorSide = null; // the panel the inspector covers; null = hidden
  let item = null;          // what the inspector shows
  let itemTimer = null;

  const inspecting = () => inspectorSide !== null;
  const other = i => 1 - i;

  async function api(name, params) {
    try {
      const r = await fetch('/commander/api/' + name + '?' + new URLSearchParams(params));
      return await r.json();
    } catch (e) {
      return { ok: false, error: 'no answer from Rainbox' };
    }
  }

  function joinPath(dir, name) { return dir.replace(/\/$/, '') + '/' + name; }

  function formatTime(seconds) {
    if (seconds === null || seconds === undefined) return '';
    const d = new Date(seconds * 1000), p = n => String(n).padStart(2, '0');
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) +
      ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  function plural(n, one, many) { return n + ' ' + (n === 1 ? one : many); }

  // ---- panels -------------------------------------------------------------

  // Show a directory. On failure the panel stays where it was and says why.
  async function openDir(p, path, cursorName) {
    const request = ++p.request;
    const d = await api('list', { path });
    if (request !== p.request) return false;
    if (!d.ok) { showFoot(p, d.error); return false; }
    p.path = d.path;
    p.rows = (d.parent === null ? [] : [{ name: '..', kind: 'up', path: d.parent }])
      .concat(d.entries.map(e => Object.assign(e, { path: joinPath(d.path, e.name) })));
    p.marks = new Set();
    p.gesture = null;
    p.cursor = Math.max(0, p.rows.findIndex(r => r.name === cursorName));
    renderRows(p);
    rememberPaths();
    if (p === panels[active]) inspectCurrent();
    return true;
  }

  function span(cls, text) {
    const s = document.createElement('span');
    s.className = cls;
    s.textContent = text;
    return s;
  }

  function renderRows(p) {
    p.el.path.textContent = p.path;
    p.el.path.parentElement.title = p.path;
    const list = document.createDocumentFragment();
    p.rows.forEach((r, i) => {
      const row = document.createElement('div');
      row.className = 'cmd-row' + (r.kind === 'dir' || r.kind === 'up' ? ' dir' : '') + (r.broken ? ' broken' : '');
      row.dataset.index = i;
      const ico = span('ico', '');
      ico.innerHTML = r.kind === 'up' ? ICON_UP : r.kind === 'dir' ? ICON_DIR : ICON_FILE;
      const name = span('name', r.name);
      name.title = r.name;
      if (r.link) {
        name.append(span('link', ' → ' + r.link));
        name.title = r.name + (r.broken ? ' → (missing) ' : ' → ') + r.link;
      }
      row.append(ico, name, span('size', formatSize(r.size)), span('time', formatTime(r.mtime)));
      list.append(row);
    });
    p.el.list.replaceChildren(list);
    p.el.list.scrollTop = 0;
    renderState(p);
  }

  // The cursor, the selection and the line under the list.
  function renderState(p) {
    const els = p.el.list.children;
    for (let i = 0; i < els.length; i++) {
      els[i].classList.toggle('cursor', i === p.cursor);
      els[i].classList.toggle('marked', p.marks.has(p.rows[i].name));
    }
    if (els[p.cursor]) els[p.cursor].scrollIntoView({ block: 'nearest' });
    const items = p.rows.filter(r => r.kind !== 'up');
    const marked = items.filter(r => p.marks.has(r.name));
    const of = marked.length ? marked : items;
    const dirs = of.filter(r => r.kind === 'dir').length;
    const bytes = of.reduce((sum, r) => sum + (r.size || 0), 0);
    showFoot(p, null, (marked.length ? 'Selected: ' : '') +
      plural(dirs, 'directory', 'directories') + ', ' + plural(of.length - dirs, 'file', 'files') +
      (bytes ? ', ' + formatSize(bytes) + ' in the files' : ''));
  }

  function showFoot(p, error, text) {
    p.el.foot.classList.toggle('err', !!error);
    p.el.foot.textContent = error || text;
    p.el.foot.title = error || '';
  }

  function moveCursor(p, to, select) {
    if (!p.rows.length) return;
    to = Math.max(0, Math.min(p.rows.length - 1, to));
    const moved = to !== p.cursor;
    if (select) {
      if (!p.gesture) {
        p.gesture = { anchor: p.cursor, base: p.marks, on: !p.marks.has(p.rows[p.cursor].name) };
      }
      const g = p.gesture;
      const names = p.rows.map(r => r.kind === 'up' ? null : r.name);
      p.marks = selectRange(g.base, names, g.anchor, to, g.on);
    } else {
      p.gesture = null;
    }
    p.cursor = to;
    renderState(p);
    if (moved) inspectCurrent();
  }

  function enterDir(p) {
    const r = p.rows[p.cursor];
    if (!r) return;
    if (r.kind === 'up') goUp(p);
    else if (r.kind === 'dir') openDir(p, r.path);
  }

  // The parent directory, with the cursor on the directory just left.
  function goUp(p) {
    const up = p.rows[0];
    if (up && up.kind === 'up') openDir(p, up.path, p.path.split('/').pop());
  }

  function setActive(i) {
    active = i;
    panels.forEach((p, n) => p.root.classList.toggle('active', n === i));
  }

  // Both directories are in the URL, so a reload or a copied link returns to
  // them, and in this browser's storage for a visit without any in the URL.
  function rememberPaths() {
    if (panels.some(p => p.path === null)) return;
    const q = new URLSearchParams({ left: panels[0].path, right: panels[1].path });
    history.replaceState(null, '', '/commander?' + q.toString().replace(/%2F/g, '/'));
    try { localStorage.setItem(STORE_KEY, JSON.stringify(panels.map(p => p.path))); } catch (e) {}
  }

  // ---- inspector ----------------------------------------------------------

  function toggleInspector() {
    if (inspecting()) {
      stopScan(item);
      const files = other(inspectorSide);
      panels[inspectorSide].inspectorView.hidden = true;
      // Ends what it holds: a sound, or the scripts of a running page.
      panels[inspectorSide].el.body.replaceChildren();
      panels[inspectorSide].filesView.hidden = false;
      inspectorSide = null;
      item = null;
      clearTimeout(itemTimer);
      setActive(files);
      return;
    }
    inspectorSide = other(active);
    panels[inspectorSide].filesView.hidden = true;
    panels[inspectorSide].inspectorView.hidden = false;
    inspectCurrent(true);
  }

  // Show the item under the cursor. While the cursor moves the inspector
  // follows, once the cursor has rested for a moment.
  function inspectCurrent(now) {
    if (!inspecting()) return;
    clearTimeout(itemTimer);
    itemTimer = setTimeout(loadItem, now ? 0 : 80);
  }

  async function loadItem() {
    const p = panels[other(inspectorSide)];
    const row = p.rows[p.cursor];
    const el = panels[inspectorSide].el;
    if (!row) return;
    stopScan(item);
    const it = item = { row, el, mode: null, size: 0, parts: [], loaded: 0, loading: false, decoder: null };
    // The sound of the item before this one ends now, not when this one shows.
    el.body.querySelectorAll('audio, video').forEach(m => m.pause());
    el.itemPath.textContent = row.path;
    el.itemPath.parentElement.title = row.path;
    el.body.scrollTop = 0;
    el.modes.hidden = row.kind !== 'file';
    el.modes.querySelector('[data-mode=run]').hidden = !isPage(row);
    MEDIA.forEach(m => {
      el.modes.querySelector('[data-mode=' + m + ']').hidden = mediaKind(row.name) !== m;
    });
    el.dirModes.hidden = !isDir(row);
    if (row.kind !== 'file') return setDirMode('info');
    const d = await api('file', { path: row.path, offset: 0 });
    if (item !== it) return;
    if (!d.ok) {
      el.modes.hidden = true;
      el.body.classList.remove('framed');
      el.body.replaceChildren(note(d.error));
      el.itemFoot.textContent = '';
      return;
    }
    addPart(it, d);
    setMode(defaultMode(row.name, it.parts[0]));
  }

  const isDir = row => row.kind === 'dir' || row.kind === 'up';
  const isPage = row => row.kind === 'file' && /\.html?$/i.test(row.name);
  const inFrame = mode => mode === 'html' || mode === 'run';
  // The browser reads the file itself, whole, rather than this page in parts.
  const MEDIA = ['image', 'audio', 'video'];
  const readByBrowser = mode => inFrame(mode) || MEDIA.includes(mode);

  function addPart(it, d) {
    const bytes = Uint8Array.from(atob(d.data), c => c.charCodeAt(0));
    it.parts.push(bytes);
    it.loaded += bytes.length;
    // A part shorter than asked for at the end of the file also ends it, so a
    // file cut shorter while it is read does not leave the page asking on.
    it.size = bytes.length ? d.size : it.loaded;
  }

  function note(text) {
    const n = document.createElement('div');
    n.className = 'cmd-note';
    n.textContent = text;
    return n;
  }

  // A directory, or something else that has no content to show.
  async function showInfo(it) {
    const { row, el } = it;
    el.itemFoot.textContent = '';
    const facts = [['Kind', row.broken ? 'link to something that is missing'
      : row.kind === 'other' ? 'special file' : 'directory']];
    if (row.link) facts.push(['Links to', row.link]);
    if (row.mtime) facts.push(['Modified', formatTime(row.mtime)]);
    if (row.kind === 'dir' || row.kind === 'up') {
      const d = await api('list', { path: row.path });
      if (item !== it) return;
      const dirs = d.ok ? d.entries.filter(e => e.kind === 'dir').length : 0;
      facts.push(['Contains', d.ok
        ? plural(dirs, 'directory', 'directories') + ', ' + plural(d.entries.length - dirs, 'file', 'files')
        : d.error]);
    }
    const dl = document.createElement('dl');
    dl.className = 'cmd-info';
    facts.forEach(([k, v]) => {
      const dt = document.createElement('dt'), dd = document.createElement('dd');
      dt.textContent = k;
      dd.textContent = v;
      dl.append(dt, dd);
    });
    el.body.replaceChildren(dl);
  }

  function setDirMode(mode) {
    const it = item;
    stopScan(it);
    it.mode = mode;
    it.treemap = null;
    it.el.dirModes.querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.mode === mode));
    it.el.body.classList.toggle('framed', mode === 'treemap');
    it.el.body.scrollTop = 0;
    it.el.itemFoot.textContent = '';
    if (mode === 'treemap') showTreemap(it);
    else showInfo(it);
  }

  // Closing the request is what kills the process that reads the disk.
  function stopScan(it) {
    if (it && it.scan) { it.scan.abort(); it.scan = null; }
  }

  // Measuring a large directory takes a while, so it runs only when asked
  // for, says how far it is, and can be stopped: by the button, or by looking
  // at anything else.
  async function showTreemap(it) {
    const scan = it.scan = new AbortController();
    const started = performance.now();
    const box = document.createElement('div'), says = document.createElement('div'), button = document.createElement('button');
    box.className = 'cmd-scan';
    says.textContent = 'Starting…';
    button.type = 'button';
    button.textContent = 'Stop';
    button.addEventListener('mousedown', e => e.preventDefault());
    button.addEventListener('click', () => {
      if (it.scan === scan) { stopScan(it); ended('Stopped. ' + says.textContent); }
      else if (item === it) setDirMode('treemap');
    });
    box.append(says, button);
    it.el.body.replaceChildren(box);
    const ended = text => {
      if (item !== it || !box.isConnected) return;
      says.className = 'cmd-note';
      says.textContent = text;
      button.textContent = 'Start again';
    };
    try {
      const r = await fetch('/commander/api/treemap?' + new URLSearchParams({ path: it.row.path }), { signal: scan.signal });
      if (!r.ok) throw new Error((await r.json()).error);
      const reader = r.body.getReader(), decoder = new TextDecoder();
      let text = '', last = null;
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        text += decoder.decode(value, { stream: true });
        const lines = text.split('\n');
        text = lines.pop();
        if (!lines.length) continue;
        last = JSON.parse(lines[lines.length - 1]);
        if (last.type === 'progress') says.textContent = last.items.toLocaleString() + ' items, ' + formatSize(last.bytes);
        else if (last.type === 'building') says.textContent = 'Building the program that measures directories. This happens once.';
      }
      if (it.scan !== scan) return;
      it.scan = null;
      if (!last || last.type !== 'tree') throw new Error(last && last.error || 'the scan ended early');
      box.className = 'cmd-tree';
      it.treemap = commanderTreemap.show(box, last.root, it.row.path, formatSize);
      it.el.itemFoot.textContent = formatSize(last.bytes) + ' on the disk — ' + last.items.toLocaleString() +
        ' items — read in ' + ((performance.now() - started) / 1000).toFixed(1) + ' s' +
        (last.unreadable ? ' — ' + plural(last.unreadable, 'directory', 'directories') + ' could not be read' : '');
    } catch (e) {
      if (scan.signal.aborted) return;
      it.scan = null;
      ended(e.message);
    }
  }

  function setMode(mode) {
    const it = item;
    if (it && isDir(it.row)) {
      if (mode === 'info' || mode === 'treemap') setDirMode(mode);
      return;
    }
    if (!it || !it.parts.length || (mode === 'run' && !isPage(it.row))) return;
    if (MEDIA.includes(mode) && mediaKind(it.row.name) !== mode) return;
    it.mode = mode;
    it.el.modes.querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.mode === mode));
    it.el.body.scrollTop = 0;
    it.el.body.classList.toggle('framed', inFrame(mode) && it.size > 0);
    if (it.size === 0) {
      it.el.body.replaceChildren(note('The file is empty.'));
    } else if (mode === 'markdown') {
      renderMarkdown(it);
    } else if (mode === 'html') {
      renderPage(it);
    } else if (mode === 'run') {
      runPage(it);
    } else if (MEDIA.includes(mode)) {
      showMedia(it);
    } else {
      const pre = document.createElement('pre');
      pre.className = 'cmd-text ' + mode;
      it.el.body.replaceChildren(pre);
      it.decoder = new TextDecoder();
      let offset = 0;
      it.parts.forEach(bytes => { appendPart(it, bytes, offset); offset += bytes.length; });
    }
    afterRender(it);
  }

  // Raw and hex grow at the end. The decoder keeps a character that is split
  // between two parts until the second one comes.
  function appendPart(it, bytes, offset) {
    it.el.body.firstChild.append(it.mode === 'hex'
      ? hexRows(bytes, offset)
      : it.decoder.decode(bytes, { stream: offset + bytes.length < it.size }));
  }

  function afterRender(it) {
    const paged = !readByBrowser(it.mode);
    it.el.itemFoot.textContent = formatSize(it.size) +
      (it.mode === 'html' ? ' — scripts are off, and nothing is loaded from the web' : '') +
      (paged && it.loaded < it.size ? ' — the first ' + formatSize(it.loaded) + ' is shown; scroll to the end for more' : '') +
      (it.row.mtime ? ' — modified ' + formatTime(it.row.mtime) : '');
    loadMoreIfNeeded();
  }

  // Read the next part of the file when the end of what is shown is near.
  async function loadMoreIfNeeded() {
    const it = item;
    if (!it || !it.mode || isDir(it.row) || readByBrowser(it.mode) || it.loading || it.loaded >= it.size) return;
    const b = it.el.body;
    if (b.scrollTop + b.clientHeight < b.scrollHeight - 400) return;
    it.loading = true;
    const offset = it.loaded;
    const d = await api('file', { path: it.row.path, offset });
    it.loading = false;
    if (item !== it) return;
    if (!d.ok) { it.el.itemFoot.textContent = d.error; return; }
    addPart(it, d);
    if (readByBrowser(it.mode)) return;   // switched while the part was read
    if (it.mode === 'markdown') renderMarkdown(it);
    else appendPart(it, it.parts[it.parts.length - 1], offset);
    afterRender(it);
  }

  // The settings at the top of some files, between two lines of '---', are no
  // markdown: they are shown as the code they are.
  function frontMatterAsCode(text) {
    return text.replace(/^---\r?\n([\s\S]*?)\r?\n---[ \t]*(\r?\n|$)/, '~~~~yaml\n$1\n~~~~\n\n');
  }

  // The address of an image on this disk that a markdown file refers to, or
  // null for one that is elsewhere.
  function localImage(file, src) {
    if (/^data:image\//i.test(src)) return src;
    const base = 'http://disk' + file.split('/').map(encodeURIComponent).join('/');
    let url;
    try { url = new URL(src, base); } catch (e) { return null; }
    return src && url.origin === 'http://disk' ? '/commander/files' + url.pathname : null;
  }

  // A file may come from anyone's repository, so showing it must not reach
  // out: no remote image is fetched (its name is shown), and only web links
  // can be followed.
  function renderMarkdown(it) {
    const decoder = new TextDecoder();
    const text = it.parts.map(b => decoder.decode(b, { stream: true })).join('') + decoder.decode();
    if (!window.marked || !window.DOMPurify) {
      it.el.body.replaceChildren(note('The markdown viewer could not be loaded. Use raw.'));
      return;
    }
    const html = DOMPurify.sanitize(marked.parse(frontMatterAsCode(text), { gfm: true }), {
      FORBID_TAGS: ['style', 'form', 'button', 'svg', 'math', 'video', 'audio', 'picture', 'source', 'track'],
      FORBID_ATTR: ['style', 'id', 'name', 'background', 'srcset', 'poster'],
    });
    // Changed in a document that is never shown, which loads nothing: in this
    // one an <img> starts loading when it is made.
    const doc = new DOMParser().parseFromString(html, 'text/html');
    doc.querySelectorAll('img').forEach(img => {
      const src = localImage(it.row.path, img.getAttribute('src') || '');
      const name = '[image: ' + (img.getAttribute('alt') || img.getAttribute('src') || '') + ']';
      if (src) {
        img.setAttribute('src', src);
        img.addEventListener('error', () => img.replaceWith(span('cmd-note', name)));
      } else {
        img.replaceWith(span('cmd-note', name));
      }
    });
    doc.querySelectorAll('a').forEach(a => {
      const href = a.getAttribute('href') || '';
      if (/^https?:\/\//i.test(href)) { a.target = '_blank'; a.rel = 'noopener noreferrer'; }
      else { a.removeAttribute('href'); if (href) a.title = href; }
    });
    // Of the classes only a code block's language is used: the others would
    // pick up this page's own styles.
    doc.querySelectorAll('[class]').forEach(e => {
      const language = e.matches('pre > code') && (/(?:^|\s)language-(\S+)/.exec(e.className) || [])[1];
      if (!e.matches('.cmd-note')) e.removeAttribute('class');
      if (language && window.hljs && hljs.getLanguage(language)) {
        e.innerHTML = hljs.highlight(e.textContent, { language }).value;
      }
    });
    const div = document.createElement('div');
    div.className = 'cmd-md';
    div.append(...doc.body.childNodes);
    it.el.body.replaceChildren(div);
  }

  function fileUrl(path) {
    return '/commander/files' + path.split('/').map(encodeURIComponent).join('/');
  }

  function showMedia(it) {
    const { mode, el } = it;
    const media = document.createElement(mode === 'image' ? 'img' : mode);
    const current = () => item === it && it.mode === mode && media.isConnected;
    media.addEventListener(mode === 'image' ? 'load' : 'loadedmetadata', () => {
      if (!current()) return;
      const width = media.naturalWidth || media.videoWidth, height = media.naturalHeight || media.videoHeight;
      el.itemFoot.textContent += (width ? ' — ' + width + ' × ' + height + ' pixels' : '') +
        (Number.isFinite(media.duration) ? ' — ' + formatDuration(media.duration) : '');
    });
    media.addEventListener('error', () => {
      if (current()) el.body.replaceChildren(note('This browser cannot show the file as ' + mode + '. Raw and hex show its bytes.'));
    });
    if (mode === 'image') media.alt = it.row.name;
    else { media.controls = true; media.preload = 'metadata'; }
    media.src = fileUrl(it.row.path);
    const div = document.createElement('div');
    div.className = 'cmd-media';
    div.append(media);
    if (mode !== 'image') div.append(autoplaySwitch());
    el.body.replaceChildren(div);
    if (mode !== 'image' && autoplay()) media.play().catch(() => {});
  }

  function formatDuration(seconds) {
    const s = Math.round(seconds), p = n => String(n).padStart(2, '0');
    const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
    return (h ? h + ':' + p(m) : m) + ':' + p(s % 60);
  }

  // Whether a sound or a video starts when it is inspected. On until it is
  // turned off; remembered in this browser.
  function autoplay() {
    try { return localStorage.getItem(AUTOPLAY_KEY) !== '0'; } catch (e) { return true; }
  }

  function autoplaySwitch() {
    const label = document.createElement('label'), box = document.createElement('input');
    label.title = 'Start a sound or a video when it is inspected';
    box.type = 'checkbox';
    box.checked = autoplay();
    box.addEventListener('change', () => {
      try { localStorage.setItem(AUTOPLAY_KEY, box.checked ? '1' : '0'); } catch (e) {}
      box.blur();   // the keyboard stays with the panels
    });
    label.append(box, 'auto-play');
    return label;
  }

  function playPause() {
    const media = inspecting() && panels[inspectorSide].el.body.querySelector('audio, video');
    if (!media) return;
    if (media.paused) media.play().catch(() => {});   // 'error' says why
    else media.pause();
  }

  // The file as a web page. The server's answer turns its scripts off and
  // keeps it from loading anything remote (commander_page_file_route). Keys
  // and clicks inside a frame do not reach this page, so they are handled
  // from here.
  function renderPage(it) {
    const frame = document.createElement('iframe');
    frame.setAttribute('sandbox', 'allow-same-origin');
    frame.title = it.row.name;
    frame.src = fileUrl(it.row.path) + '?page=1';
    frame.addEventListener('load', () => {
      const doc = frame.contentDocument;
      if (!doc) return;
      doc.addEventListener('keydown', onKey);
      doc.addEventListener('mousedown', () => { if (inspecting()) setActive(inspectorSide); });
      doc.addEventListener('click', e => {
        const a = e.target.closest && e.target.closest('a, area');
        const href = a && (a.getAttribute('href') || a.getAttribute('xlink:href'));
        if (!href || href.startsWith('#')) return;
        e.preventDefault();
        if (/^https?:\/\//i.test(href)) window.open(href, '_blank', 'noopener,noreferrer');
      });
    });
    it.el.body.replaceChildren(frame);
  }

  // The file as a web page with its scripts on. The server gives it an address
  // that is another site to the browser, so it can reach neither this page nor
  // the app. Nor can this page reach into it: a click gives it the keyboard,
  // and a click on the files takes it back.
  async function runPage(it) {
    it.el.body.replaceChildren(note('Starting…'));
    let d;
    try {
      const r = await fetch('/commander/api/run', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: it.row.path }),
      });
      d = await r.json();
    } catch (e) { d = { ok: false, error: 'no answer from Rainbox' }; }
    if (item !== it || it.mode !== 'run') return;
    if (!d.ok) {
      it.el.body.classList.remove('framed');
      it.el.body.replaceChildren(note(d.error));
      return;
    }
    const frame = document.createElement('iframe');
    // No camera or microphone here: in a frame the browser would go by what
    // Rainbox itself was allowed. In a tab of its own the page has to ask.
    frame.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-forms');
    frame.title = it.row.name;
    frame.src = d.url;
    it.el.body.replaceChildren(frame);
    const tab = document.createElement('a');
    tab.href = d.url;
    tab.target = '_blank';
    tab.rel = 'noopener noreferrer';
    tab.textContent = 'open in a tab';
    tab.title = 'For a page that needs the camera, the microphone or the whole window';
    it.el.itemFoot.replaceChildren('Scripts are on — ', tab);
  }

  // What the keys scroll: the page in the frame, or the inspector itself.
  function scroller() {
    const body = panels[inspectorSide].el.body;
    const frame = body.querySelector('iframe');
    const doc = frame && frame.contentDocument;
    return doc ? doc.scrollingElement || doc.documentElement : body;
  }

  // ---- keyboard and mouse -------------------------------------------------

  const MODES = { 1: 'raw', 2: 'hex', 3: 'markdown', 4: 'html', 5: 'run' };
  const DIR_MODES = { 1: 'info', 2: 'treemap' };

  function inspectorKey(e) {
    const b = scroller();
    const page = b.clientHeight - 40;
    const by = { ArrowUp: -40, ArrowDown: 40, PageUp: -page, PageDown: page }[e.key];
    if (by) b.scrollTop += by;
    else if (e.key === 'ArrowLeft') b.scrollLeft -= 40;
    else if (e.key === 'ArrowRight') b.scrollLeft += 40;
    else if (e.key === 'Home') b.scrollTop = 0;
    else if (e.key === 'End') b.scrollTop = b.scrollHeight;
    else if (e.key === 'Escape') toggleInspector();
    else if (e.key === 'Backspace') { if (item && item.treemap) item.treemap.zoomOut(); }
    else return false;
    return true;
  }

  function filesKey(e) {
    const p = panels[active];
    const page = Math.max(1, Math.floor(p.el.list.clientHeight / 24) - 1);
    const by = { ArrowUp: -1, ArrowDown: 1, PageUp: -page, PageDown: page }[e.key];
    if (by) moveCursor(p, p.cursor + by, e.shiftKey);
    else if (e.key === 'Home') moveCursor(p, 0, e.shiftKey);
    else if (e.key === 'End') moveCursor(p, p.rows.length - 1, e.shiftKey);
    else if (e.key === 'Enter') enterDir(p);
    else if (e.key === 'Backspace') goUp(p);
    else if (e.key === 'Escape') { p.marks = new Set(); p.gesture = null; renderState(p); }
    else return false;
    return true;
  }

  function onKey(e) {
    // Keys with a modifier are the browser's, and keys in the sidebar are its.
    if (e.metaKey || e.ctrlKey || e.altKey || e.isComposing) return;
    if (e.target.closest && e.target.closest('.pp-nav')) return;
    let used = true;
    if (e.key === 'Tab') setActive(other(active));
    else if (e.key === ' ') { if (!e.repeat) toggleInspector(); }
    else if (MODES[e.key] && inspecting()) setMode((item && isDir(item.row) ? DIR_MODES : MODES)[e.key]);
    else if (e.key === '6' && inspecting()) { if (item && mediaKind(item.row.name)) setMode(mediaKind(item.row.name)); }
    else if (e.key.toLowerCase() === 'p') { if (!e.repeat) playPause(); }
    else used = inspectorSide === active ? inspectorKey(e) : filesKey(e);
    if (used) e.preventDefault();
  }
  document.addEventListener('keydown', onKey);
  // A click in a running page is seen here only as the keyboard going there.
  window.addEventListener('blur', () => {
    if (inspecting() && panels[inspectorSide].el.body.contains(document.activeElement)) setActive(inspectorSide);
  });

  panels.forEach((p, i) => {
    p.root.addEventListener('mousedown', () => setActive(i));
    const rowIndex = e => {
      const row = e.target.closest('.cmd-row');
      return row ? Number(row.dataset.index) : -1;
    };
    p.el.list.addEventListener('mousedown', e => {
      const n = rowIndex(e);
      if (n < 0 || e.button !== 0) return;
      if (e.metaKey || e.ctrlKey) {
        const r = p.rows[n];
        const marks = new Set(p.marks);
        if (r.kind !== 'up' && !marks.delete(r.name)) marks.add(r.name);
        p.marks = marks;
        moveCursor(p, n, false);
      } else {
        moveCursor(p, n, e.shiftKey);
      }
      inspectCurrent();
    });
    p.el.list.addEventListener('dblclick', e => {
      if (rowIndex(e) < 0 || e.metaKey || e.ctrlKey || e.shiftKey) return;
      const kind = p.rows[p.cursor].kind;
      if (kind === 'dir' || kind === 'up') enterDir(p);
      else if (!inspecting()) toggleInspector();
    });
    // A clicked button must not take the keyboard: Space would press it again.
    [p.el.modes, p.el.dirModes].forEach(modes => {
      modes.addEventListener('mousedown', e => e.preventDefault());
      modes.addEventListener('click', e => {
        const b = e.target.closest('button');
        if (b) setMode(b.dataset.mode);
      });
    });
    p.el.body.addEventListener('scroll', loadMoreIfNeeded);
  });

  // ---- start --------------------------------------------------------------

  function firstPaths() {
    const q = new URLSearchParams(location.search);
    const left = q.get('left'), right = q.get('right');
    if (left || right) return [left || right, right || left];
    try {
      const saved = JSON.parse(localStorage.getItem(STORE_KEY));
      if (Array.isArray(saved) && saved.length === 2) return saved.map(String);
    } catch (e) {}
    return ['', ''];   // home
  }

  setActive(0);
  const first = firstPaths();
  panels.forEach(async (p, i) => {
    if (await openDir(p, first[i]) || !first[i] || p.path !== null) return;
    // The directory is gone: start at home, and keep saying why.
    const error = p.el.foot.textContent;
    if (await openDir(p, '')) showFoot(p, error);
  });
})();
