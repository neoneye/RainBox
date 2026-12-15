"""API behind the /commander page: list a directory, measure what it is made of,
read part of a file, and
serve a file to the inspector's html, run, image, audio and video modes.

Read-only: nothing here writes to the disk. Any path the server's user can
read is readable, which is what a file browser is for, so the endpoints
answer only a browser on this machine (see `_refuse_remote`).
"""
import base64
import mimetypes
import os
import secrets
import stat
import threading
from typing import Any
from urllib.parse import quote

from flask import Response, jsonify, request, send_file

from services import dirsize

from .core import app
from .git_views import request_is_local

# The most one read returns. The page asks for the next part as the reader
# scrolls. A multiple of 16, so every part begins at the start of a hex row.
MAX_CHUNK = 256 * 1024

# Names that the system's own table lacks, or has under a type that browsers do
# not play.
_CONTENT_TYPES = {".aac": "audio/aac", ".apng": "image/apng", ".flac": "audio/flac",
                  ".m4a": "audio/mp4", ".m4v": "video/mp4", ".mov": "video/mp4",
                  ".wav": "audio/wav"}

_LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]")


def _refuse_remote() -> tuple[Response, int] | None:
    """A 403 for anyone but a browser on this machine that addressed this
    machine. The Host check is what stops a web page whose own domain name
    has been pointed at 127.0.0.1 (DNS rebinding) from reading files. The
    Sec-Fetch-Site check is for a page of another site that embeds these URLs,
    as an image or a script, to learn which files exist."""
    host = request.host
    name = host if host.endswith("]") else host.rsplit(":", 1)[0]
    site = request.headers.get("Sec-Fetch-Site", "none")
    if (request_is_local() and name in _LOCAL_HOSTS
            and site in ("same-origin", "none")):
        return None
    return jsonify({"ok": False, "error":
                    "files are only shown to a browser on the machine "
                    "Rainbox runs on"}), 403


def _absolute(raw: str) -> str:
    """The absolute path; empty means home. Symlinks are kept as they are, so
    going up from a linked directory leads back to where the link is."""
    return os.path.abspath(os.path.expanduser(raw or "~"))


def _content_type(path: str) -> str:
    return (_CONTENT_TYPES.get(os.path.splitext(path)[1].lower())
            or mimetypes.guess_type(path)[0] or "application/octet-stream")


def _reason(exc: OSError) -> str:
    return exc.strerror or str(exc)


def _entry(e: os.DirEntry) -> dict[str, Any]:
    """One row. A link reports what it points at; a link that points at
    nothing reports itself, as `broken`."""
    out: dict[str, Any] = {"name": e.name, "kind": "other", "size": None,
                           "mtime": None, "link": None, "broken": False}
    st = None
    try:
        if e.is_symlink():
            out["link"] = os.readlink(e.path)
        st = e.stat()
    except (OSError, ValueError):
        out["broken"] = out["link"] is not None
        try:
            st = e.stat(follow_symlinks=False)
        except OSError:
            return out   # it disappeared while the directory was read
    out["mtime"] = st.st_mtime
    if stat.S_ISDIR(st.st_mode):
        out["kind"] = "dir"
    elif stat.S_ISREG(st.st_mode):
        out["kind"] = "file"
        out["size"] = st.st_size
    return out


def list_dir(raw: str) -> dict[str, Any]:
    """Everything in a directory, hidden files included: directories first,
    then the rest, each in name order without regard to case."""
    path = _absolute(raw)
    try:
        with os.scandir(path) as it:
            entries = [_entry(e) for e in it]
    except (OSError, ValueError) as exc:
        reason = _reason(exc) if isinstance(exc, OSError) else str(exc)
        return {"ok": False, "error": f"cannot open {path}: {reason}"}
    entries.sort(key=lambda d: (d["kind"] != "dir", d["name"].lower(), d["name"]))
    parent = os.path.dirname(path)
    return {"ok": True, "path": path,
            "parent": parent if parent != path else None, "entries": entries}


def read_chunk(raw: str, offset: int) -> dict[str, Any]:
    """Up to MAX_CHUNK bytes of a regular file from `offset`, as base64: the
    page shows the same bytes as text, hex or markdown."""
    path = _absolute(raw)
    try:
        # O_NONBLOCK: opening a named pipe would otherwise wait for a writer.
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode):
                return {"ok": False, "error": f"not a regular file: {path}"}
            f.seek(offset)
            data = f.read(MAX_CHUNK)
    except (OSError, ValueError) as exc:
        reason = _reason(exc) if isinstance(exc, OSError) else str(exc)
        return {"ok": False, "error": f"cannot read {path}: {reason}"}
    return {"ok": True, "path": path, "size": st.st_size, "offset": offset,
            "length": len(data), "data": base64.b64encode(data).decode("ascii")}


def _answer(result: dict[str, Any]) -> tuple[Response, int]:
    resp = jsonify(result)
    resp.headers["Cache-Control"] = "no-store"
    return resp, 200 if result["ok"] else 400


@app.route("/commander/api/list")
def commander_list_route() -> tuple[Response, int]:
    return _refuse_remote() or _answer(list_dir(request.args.get("path", "")))


@app.route("/commander/api/treemap")
def commander_treemap_route() -> tuple[Response, int] | Response:
    """What the directory takes up on the disk, as the JSON lines of
    native/dirsize while it works. There is no call to stop it: when the page
    closes this request, the next line has nowhere to go, the generator is
    closed, and the process is killed."""
    refused = _refuse_remote()
    if refused:
        return refused
    raw = request.args.get("path", "")
    if not raw or "\0" in raw:
        return _answer({"ok": False, "error": "a path is required"})
    resp = Response(dirsize.scan(_absolute(raw)), mimetype="application/x-ndjson")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/commander/api/file")
def commander_file_route() -> tuple[Response, int]:
    refused = _refuse_remote()
    if refused:
        return refused
    path = request.args.get("path", "")
    offset = request.args.get("offset", 0, type=int)
    if not path or offset < 0:
        return _answer({"ok": False, "error": "a path and an offset of 0 or more are required"})
    return _answer(read_chunk(path, offset))


@app.route("/commander/files/<path:name>")
def commander_page_file_route(name: str) -> tuple[Response, int] | Response:
    """A file under its own path: an image, a sound or a video for the inspector to
    show, or for its html mode the page in
    question (`?page=1`: shown as HTML whatever it is called), and the styles
    and images beside it that it refers to.

    The page may come from anyone's repository. Its scripts do not run, and
    the browser is told to load nothing but files served here, so showing it
    reaches nothing outside. `allow-same-origin` gives the page no power
    without scripts; it is what lets /commander handle its keys and clicks."""
    refused = _refuse_remote()
    if refused:
        return refused
    path = "/" + name
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return _answer({"ok": False, "error": f"not a regular file: {path}"})
        kind = "text/html" if "page" in request.args else _content_type(path)
        resp = send_file(path, mimetype=kind)
    except (OSError, ValueError) as exc:
        reason = _reason(exc) if isinstance(exc, OSError) else str(exc)
        return _answer({"ok": False, "error": f"cannot read {path}: {reason}"})
    files = f"{request.host_url}commander/files/"
    resp.headers["Content-Security-Policy"] = (
        "sandbox allow-same-origin; default-src 'none'; base-uri 'none'; "
        f"style-src 'unsafe-inline' {files}; img-src data: {files}; "
        f"font-src data: {files}; media-src data: {files}")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "no-store"
    return resp


# --- run: a page with its scripts on ----------------------------------------
#
# The scripts may be anyone's, so the page gets an origin of its own:
# http://run-<token>.localhost:<port>/ is this same server, and the browser
# treats it as another site than Rainbox. Nothing but the files of one folder
# is served there (`_serve_run_host` answers before any of the app's routes).

_RUN_PREFIX = "run-"
_run_lock = threading.Lock()
_run_folders: dict[str, str] = {}   # token -> folder; until the process ends


def _run_token(folder: str) -> str:
    """The folder's token, the same one each time, so that what a page stores
    and the permissions it was given last from one run to the next."""
    with _run_lock:
        for token, known in _run_folders.items():
            if known == folder:
                return token
        token = secrets.token_hex(16)
        _run_folders[token] = folder
        return token


def _run_file(folder: str, url_path: str) -> str | None:
    """The file a running page asks for, or None. Only inside the folder, also
    after following links, and nothing hidden: a `.env` or `.git` beside the
    page is not the page's to read."""
    parts = [p for p in url_path.split("/") if p]
    if any(p.startswith(".") or "\0" in p for p in parts):
        return None
    path = os.path.realpath(os.path.join(folder, *parts))
    if os.path.isdir(path):
        path = os.path.join(path, "index.html")
    if os.path.commonpath([folder, os.path.realpath(path)]) != folder:
        return None
    return path if os.path.isfile(path) else None


@app.before_request
def _serve_run_host() -> tuple[str, int] | Response | None:
    """Answer every request to a *.localhost name here, whatever its path: a
    page that runs there must not reach a route of the app as its own."""
    host = request.host.rsplit(":", 1)[0].lower().rstrip(".")
    if not host.endswith(".localhost"):
        return None
    token = host.removesuffix(".localhost").removeprefix(_RUN_PREFIX)
    folder = _run_folders.get(token)
    if not request_is_local() or folder is None:
        return "This page is no longer running. Run it again from the Commander.", 404
    if request.method not in ("GET", "HEAD"):
        return "Only files are served here.", 405
    path = _run_file(folder, request.path)
    if path is None:
        return "Not found.", 404
    resp = send_file(path, mimetype=_content_type(path))
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"   # the token is in the address
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/commander/api/run", methods=["POST"])
def commander_run_route() -> tuple[Response, int]:
    """The address where the HTML file at `path` runs with its scripts."""
    refused = _refuse_remote()
    if refused:
        return refused
    data = request.get_json(silent=True)
    raw = data.get("path") if isinstance(data, dict) else None
    if not isinstance(raw, str) or not raw or "\0" in raw:
        return _answer({"ok": False, "error": "a path is required"})
    folder = os.path.realpath(os.path.dirname(_absolute(raw)))
    name = os.path.basename(_absolute(raw))
    if not name.lower().endswith((".html", ".htm")) or _run_file(folder, name) is None:
        return _answer({"ok": False, "error": f"not a page that can be run: {raw}"})
    home = os.path.realpath(os.path.expanduser("~"))
    if os.path.commonpath([folder, home]) == folder:
        # The folder holds the whole home directory, documents and all.
        return _answer({"ok": False, "error":
                        f"a page in {folder} would be given every file under it; "
                        "move it to a folder of its own to run it"})
    _, _, port = request.host.rpartition(":")
    port = f":{port}" if port.isdigit() else ""
    return _answer({"ok": True, "url": f"http://{_RUN_PREFIX}{_run_token(folder)}"
                                       f".localhost{port}/{quote(name)}"})
