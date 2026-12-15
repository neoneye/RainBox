"""Tests for the /commander page: webapp/commander_api.py, the page shell, and
the parts of static/commander.js that need no page (run through node)."""
import base64
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from webapp import commander_api
from webapp.core import app

SCRIPT = Path(__file__).resolve().parent.parent / "static" / "commander.js"


def _get(name, **kwargs):
    resp = app.test_client().get(f"/commander/api/{name}", **kwargs)
    return resp.status_code, resp.get_json()


def _list(path):
    return _get("list", query_string={"path": str(path)})


def _file(path, offset=0):
    return _get("file", query_string={"path": str(path), "offset": offset})


def test_list_has_directories_first_then_files_in_name_order(tmp_path):
    for d in ("zeta", ".hidden"):
        (tmp_path / d).mkdir()
    (tmp_path / "Beta.txt").write_bytes(b"12345")
    (tmp_path / "alpha.txt").write_bytes(b"")
    status, d = _list(tmp_path)
    assert status == 200
    assert d["path"] == str(tmp_path) and d["parent"] == str(tmp_path.parent)
    assert [(e["name"], e["kind"], e["size"]) for e in d["entries"]] == [
        (".hidden", "dir", None), ("zeta", "dir", None),
        ("alpha.txt", "file", 0), ("Beta.txt", "file", 5)]


def test_root_has_no_parent_and_an_empty_path_is_home():
    assert _list("/")[1]["parent"] is None
    assert _list("")[1]["path"] == os.path.abspath(os.path.expanduser("~"))


def test_links_report_their_target_and_keep_their_own_path(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to("real")
    (tmp_path / "gone").symlink_to("nowhere")
    by_name = {e["name"]: e for e in _list(tmp_path)[1]["entries"]}
    assert by_name["link"]["kind"] == "dir" and by_name["link"]["link"] == "real"
    assert by_name["gone"]["broken"] and by_name["gone"]["kind"] == "other"
    d = _list(tmp_path / "link")[1]
    assert d["path"] == str(tmp_path / "link") and d["parent"] == str(tmp_path)


def test_a_path_that_cannot_be_listed_is_an_error(tmp_path):
    (tmp_path / "f").write_text("x")
    for path in (tmp_path / "missing", tmp_path / "f", "/a\0b"):
        status, d = _list(path)
        assert status == 400 and not d["ok"] and d["error"]


def test_file_is_read_in_parts(tmp_path, monkeypatch):
    monkeypatch.setattr(commander_api, "MAX_CHUNK", 16)
    content = bytes(range(40))
    (tmp_path / "f").write_bytes(content)
    parts = []
    for offset in (0, 16, 32):
        status, d = _file(tmp_path / "f", offset)
        assert status == 200 and d["size"] == 40 and d["offset"] == offset
        parts.append(base64.b64decode(d["data"]))
    assert b"".join(parts) == content
    assert _file(tmp_path / "f", 40)[1]["length"] == 0


def test_only_regular_files_are_read(tmp_path):
    os.mkfifo(tmp_path / "pipe")   # opening it must not wait for a writer
    for path in (tmp_path / "pipe", tmp_path, tmp_path / "missing", ""):
        status, d = _file(path)
        assert status == 400 and d["error"]
    assert _file(tmp_path / "missing", -1)[0] == 400


@pytest.mark.parametrize("name", ["list", "file"])
def test_files_are_only_for_a_browser_on_this_machine(tmp_path, name):
    (tmp_path / "f").write_text("secret")
    query = {"path": str(tmp_path / "f" if name == "file" else tmp_path)}
    assert _get(name, query_string=query)[0] == 200
    for host in ("127.0.0.1:5000", "localhost:5000", "[::1]:5000"):
        assert _get(name, query_string=query, headers={"Host": host})[0] == 200
    remote = {"REMOTE_ADDR": "192.168.1.20"}
    assert _get(name, query_string=query, environ_base=remote)[0] == 403
    # A domain pointed at 127.0.0.1 arrives from loopback, under its own name.
    assert _get(name, query_string=query, headers={"Host": "evil.example:5000"})[0] == 403
    # Another site that embeds the URL, as an image or a script.
    assert _get(name, query_string=query, headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert _get(name, query_string=query, headers={"Sec-Fetch-Site": "same-origin"})[0] == 200


def test_html_mode_gets_a_page_without_scripts_or_remote_content(tmp_path):
    (tmp_path / "a b.txt").write_text("<h1>hi</h1><script>x</script>")
    (tmp_path / "s.css").write_text("h1{}")
    client = app.test_client()
    url = f"/commander/files{tmp_path}/"
    page = client.get(url + "a%20b.txt?page=1")
    assert page.status_code == 200 and page.mimetype == "text/html"
    policy = page.headers["Content-Security-Policy"]
    assert "sandbox allow-same-origin;" in policy and "default-src 'none'" in policy
    assert "allow-scripts" not in policy and "script-src" not in policy
    assert policy.count("http") == policy.count("http://localhost/commander/files/")
    assert page.headers["X-Content-Type-Options"] == "nosniff"
    css = client.get(url + "s.css")
    assert css.mimetype == "text/css" and "sandbox" in css.headers["Content-Security-Policy"]
    assert client.get(url + "missing.css").status_code == 400
    assert client.get(url).status_code in (400, 404)
    for kwargs in ({"headers": {"Host": "evil.example"}},
                   {"headers": {"Sec-Fetch-Site": "cross-site"}},
                   {"environ_base": {"REMOTE_ADDR": "192.168.1.20"}}):
        assert client.get(url + "s.css", **kwargs).status_code == 403


def test_sounds_have_a_type_browsers_play_and_can_be_read_from_anywhere(tmp_path):
    for name, kind in (("a.m4a", "audio/mp4"), ("a.WAV", "audio/wav"),
                       ("a.mp3", "audio/mpeg"), ("a.mov", "video/mp4"),
                       ("a.webm", "video/webm"), ("a.png", "image/png"),
                       ("a.svg", "image/svg+xml")):
        (tmp_path / name).write_bytes(b"0123456789")
        resp = app.test_client().get(f"/commander/files{tmp_path}/{name}",
                                     headers={"Range": "bytes=4-6"})
        assert (resp.status_code, resp.mimetype, resp.data) == (206, kind, b"456")


def _run(path, **kwargs):
    resp = app.test_client().post("/commander/api/run", json={"path": str(path)}, **kwargs)
    return resp.status_code, resp.get_json()


@pytest.fixture
def running(tmp_path):
    """A folder with a page that runs; gives (folder, get(url path))."""
    folder = tmp_path / "site"
    (folder / "sub").mkdir(parents=True)
    (folder / "my page.html").write_text("<script>1</script>")
    (folder / "app.mjs").write_text("export {}")
    (folder / "sub" / "index.html").write_text("sub")
    (folder / ".env").write_text("secret")
    (folder / ".git").mkdir()
    (folder / ".git" / "config").write_text("secret")
    (tmp_path / "outside.txt").write_text("secret")
    (folder / "leak.txt").symlink_to(tmp_path / "outside.txt")
    (folder / "leakdir").symlink_to(tmp_path)
    status, d = _run(folder / "my page.html", headers={"Host": "127.0.0.1:5055"})
    assert status == 200
    host, _, name = d["url"].removeprefix("http://").partition("/")
    assert host.startswith("run-") and host.endswith(".localhost:5055")
    assert name == "my%20page.html"

    def get(path, method="GET", **kwargs):
        return app.test_client().open(path, method=method, headers={"Host": host}, **kwargs)
    return folder, get


def test_a_running_page_gets_the_files_of_its_folder(running):
    folder, get = running
    page = get("/my%20page.html")
    assert page.status_code == 200 and page.mimetype == "text/html"
    assert page.headers["Referrer-Policy"] == "no-referrer"
    assert "javascript" in get("/app.mjs").mimetype
    assert get("/sub/").data == b"sub"
    # The same folder keeps its address.
    again = _run(folder / "my page.html")[1]["url"]
    assert again.split(".")[0] == _run(folder / "my page.html")[1]["url"].split(".")[0]


def test_a_running_page_gets_nothing_else(running):
    _folder, get = running
    for path in ("/.env", "/.git/config", "/leak.txt", "/leakdir/outside.txt",
                 "/../outside.txt", "/%2e%2e/outside.txt", "/missing", "/", "/a%00b"):
        resp = get(path)
        assert resp.status_code == 404 and b"secret" not in resp.data, path
    # No route of the app answers under that name, whatever the path or method.
    for path in ("/git", "/commander", "/git/api/tree", "/static/git.js",
                 "/commander/api/list?path=/"):
        assert get(path).status_code == 404, path
    for method in ("POST", "PUT", "DELETE"):
        assert get("/git/api/folders", method=method).status_code == 405
    assert get("/my%20page.html", environ_base={"REMOTE_ADDR": "192.168.1.20"}).status_code == 404
    for host in ("run-unknown.localhost", "x.localhost:5000", "RUN-1.LOCALHOST", "a.localhost."):
        assert app.test_client().get("/git", headers={"Host": host}).status_code == 404


def test_a_page_in_the_home_directory_does_not_run(tmp_path, monkeypatch):
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for folder in (tmp_path, tmp_path / "home"):
        (folder / "p.html").write_text("x")
        status, d = _run(folder / "p.html")
        assert status == 400 and "every file under it" in d["error"]


def test_only_an_html_page_runs_and_only_for_the_commander(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    (tmp_path / "p.html").write_text("x")
    for path in (tmp_path / "a.txt", tmp_path / "missing.html", tmp_path, ""):
        assert _run(path)[0] == 400
    assert app.test_client().post("/commander/api/run", data="x").status_code == 400
    for headers in ({"Host": "evil.example"}, {"Sec-Fetch-Site": "cross-site"},
                    {"Sec-Fetch-Site": "same-site"}):
        assert _run(tmp_path / "p.html", headers=headers)[0] == 403


def test_the_api_takes_no_writes():
    for rule in app.url_map.iter_rules():
        # `run` hands out an address; it changes nothing on the disk.
        if rule.rule.startswith("/commander") and rule.rule != "/commander/api/run":
            assert rule.methods <= {"GET", "HEAD", "OPTIONS"}


def test_page_is_in_the_navigation_and_has_no_left_panel():
    body = app.test_client().get("/commander").get_data(as_text=True)
    assert ">Commander<" in body and "pp-active" in body
    assert 'id="cmd-left"' in body and 'id="cmd-right"' in body
    assert "/static/commander.js?v=" in body
    assert "git-tree" not in body


def test_a_repository_links_to_commander():
    js = app.test_client().get("/static/git.js").get_data(as_text=True)
    assert "gitCommanderHref(r.path)" in js and "Open in Commander" in js


def _node(expression: str):
    node = shutil.which("node") or ""
    if not node:
        pytest.skip("node is not installed")
    program = (f"const m = require({json.dumps(str(SCRIPT))});"
               f"console.log(JSON.stringify({expression}));")
    out = subprocess.run([node, "-e", program], capture_output=True, text=True,
                         check=True, timeout=30)
    return json.loads(out.stdout)


def test_shift_selection_grows_shrinks_and_deselects():
    names = "[null,'a','b','c','d']"
    select = lambda base, anchor, cursor, on: _node(  # noqa: E731
        f"[...m.selectRange(new Set({json.dumps(base)}),{names},{anchor},{cursor},{on})].sort()")
    assert select([], 1, 3, "true") == ["a", "b", "c"]
    assert select([], 1, 2, "true") == ["a", "b"]          # back by one
    assert select(["d"], 2, 1, "true") == ["a", "b", "d"]  # upwards, keeps d
    assert select(["a", "b", "c"], 1, 2, "false") == ["c"]
    assert select([], 1, 0, "true") == ["a"]               # never '..'


def test_hex_rows():
    out = _node("m.hexRows(Uint8Array.from([...Array(15).fill(65),10,255]),16)")
    assert out == (
        "00000010  41 41 41 41 41 41 41 41  41 41 41 41 41 41 41 0a  AAAAAAAAAAAAAAA.\n"
        "00000020  ff " + "   " * 7 + " " + "   " * 8 + " .\n")


def test_mode_and_size():
    mode = lambda name, data: _node(  # noqa: E731
        f"m.defaultMode({json.dumps(name)},Uint8Array.from({data}))")
    assert mode("README.md", [35, 32]) == "markdown"
    assert mode("a.py", [35, 32]) == "raw"
    assert mode("a.md", [35, 0]) == "hex"
    assert mode("index.html", [60]) == mode("A.HTM", [60]) == "html"
    assert mode("a.PNG", [137, 0]) == "image" and mode("a.svg", [60]) == "image"
    assert mode("a.mp3", [73]) == "audio" and mode("png", [60]) == "raw"
    assert mode("a.mp4", [0]) == mode("a.MOV", [0]) == "video" and mode("a.ts", [60]) == "raw"
    assert _node("[0,999,1000,999999,null].map(m.formatSize)") == [
        "0 B", "999 B", "1.0 kB", "1.0 MB", ""]
