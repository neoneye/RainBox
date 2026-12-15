# Commander — design

`/commander` is a file browser with two panels, driven by the keyboard. It is
**read-only**: no endpoint writes to the disk. A repository on `/git` links to
it ("Open in Commander") with the repository in both panels; it can go anywhere
on the disk from there.

| Piece | File |
|-------|------|
| List a directory, read part of a file | `webapp/commander_api.py` |
| Page shell + CSS | `webapp/commander_views.py` |
| Page logic | `static/commander.js`, `static/commander-treemap.js` |
| Measuring a directory | `native/dirsize` (Rust), run by `services/dirsize.py` |
| Tests | `webapp/test_commander.py` |

## Keys

| Key | In a file panel | In the inspector |
|---|---|---|
| Tab | switch to the other panel | the same |
| ↑ ↓ PageUp PageDown Home End | move the cursor | scroll |
| Shift + those | select from where Shift went down to the cursor | scroll |
| Enter | open the directory | — |
| Backspace | parent directory, cursor on the one just left | zoom out of the treemap |
| Space | inspect the item in the opposite panel | hide the inspector |
| 1 2 3 4 5 | raw, hex, markdown, html, run (while inspecting) | the same |
| 1 2 | info, treemap (while inspecting a directory) | the same |
| 6 | image, audio or video, for a file that is one | the same |
| P | play or pause a sound or a video that is inspected | the same |
| Esc | clear the selection | hide the inspector |

Keys with Cmd, Ctrl or Alt are left to the browser. With the mouse: click moves
the cursor, Shift-click selects a range, Cmd/Ctrl-click selects one item, and a
double click opens a directory or inspects a file.

**Selection.** Moving without Shift keeps what is selected, so several separate
ranges can be selected. While Shift is held the range shrinks again when the
cursor goes back. A range that starts on a selected item deselects instead.
Opening another directory clears the selection. `..` cannot be selected.

## Inspector

It covers the opposite panel and follows the cursor. An image is shown, and
a sound or a video gets a player, by the file's extension. A sound or a video
starts when it is inspected, unless **auto-play** under the player is turned off
(remembered in the browser), and ends when the cursor moves on or the inspector
is hidden. Any other file
opens as hex when
its first 8 KiB hold a zero byte, as markdown or html by its extension, and as raw
text (UTF-8) otherwise. Raw, hex and markdown show the same bytes, read 256 KiB
at a time as the reader scrolls to the end. A directory shows what it contains.

Markdown can come from anyone's repository, so showing it reaches nothing
outside: images on this disk are shown, remote ones are named and not fetched,
and only web links can be followed.

Html shows the file as a web page in a frame, with the styles, images and fonts
beside it, which `/commander/files/<path>` serves. The same rule holds: that
route's Content-Security-Policy turns scripts off and allows no source but the
route itself. The frame is `allow-same-origin`, which gives a page without
scripts no power, so that the Commander's keys work while the page has focus.
A page that draws itself with scripts shows only what is in its markup.

Run, for `.html` and `.htm` files, shows the page with its scripts on. It is
never chosen by itself, and the next file opens in its usual mode again. The
scripts may be anyone's, so the page runs at
`http://run-<token>.localhost:<port>/`, which is this same server and another
site to the browser: the app and the Commander are out of its reach. A
`before_request` hook answers everything under `*.localhost` before the app's
routes, with the files of the page's folder and the folders under it, and
nothing hidden, so a `.env` beside the page stays private. A page directly in
the home directory is refused, as its folder is everything. What is left to the
page: the web, and those files. A folder keeps its token until the server
restarts, and with it the page's storage and permissions.

Keys do not leave a running page that has been clicked; a click on the files
takes them back. The frame is not given the camera or the microphone, because
the browser would go by what Rainbox itself was allowed. "Open in a tab" is for
a page that needs them: there it asks for itself.

## Treemap

A directory opens as `info`, a few facts. `treemap` measures everything under
it and shows what takes up the space on the disk; a click zooms into a
directory. It is never started by itself, since a large tree takes a minute.

The measuring is a process of its own, `native/dirsize`, so that it can be
killed, and it runs at a low priority with four threads. Its life is tied to
the request: `GET /commander/api/treemap` streams the program's output, which
says several times a second how far it is. When the page closes the request
(the Stop button, another item, another mode, a closed tab) the next line has
nowhere to go, the generator is closed, and the process is killed. A newer scan
ends the one before it. If the server itself dies, the program ends when it
finds nobody reading.

It is Rust because a tree of 2.7 million items took one Python thread 103
seconds and four Rust threads 30, at normal priority. `services/dirsize.py`
builds it with cargo on first use and after a change of its source; it has no
dependencies.

Sizes are what is used on the disk, as `du` counts: a file with several names
counts once. Other disks, network volumes and directories that are still in the
cloud are left out. What is under 1/4000 of the whole is gathered as "smaller
items".

## State

Both directories are in the URL (`?left=…&right=…`), replaced as the reader
moves, so Back leaves the page in one step. Without them the page opens the
directories last shown in this browser, or home.

## Who may read

The endpoints can read whatever the server's user can, so they answer only a
request from loopback that also names a loopback host. The second check stops a
web page whose domain has been pointed at 127.0.0.1 (DNS rebinding). A request
that the browser marks as made by another site (`Sec-Fetch-Site`) is refused
too, so no page elsewhere can probe for files by embedding them.
