"""static/markdown-tags.js: tags that are not formatting HTML render as text."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from webapp.chat_template import CHAT_TEMPLATE

SCRIPT = Path(__file__).resolve().parent.parent / "static" / "markdown-tags.js"


def _escape(cases: list[str]) -> list[str]:
    node = shutil.which("node") or ""
    if not node:
        pytest.skip("node is not installed")
    program = (
        f"const m = require({json.dumps(str(SCRIPT))});"
        f"console.log(JSON.stringify({json.dumps(cases)}.map(m.escapeNonHtmlTags)));"
    )
    out = subprocess.run([node, "-e", program], capture_output=True, text=True,
                         check=True, timeout=30)
    return json.loads(out.stdout)


def test_unknown_tags_are_escaped_and_formatting_tags_kept():
    got = _escape([
        "<hello>",
        "</thinking>",
        '<Foo bar="1"/>',
        "<b>",
        '<a href="x">',
        "<BR/>",
        "<script>",
        "<!-- note -->",
    ])
    assert got == [
        "&lt;hello&gt;",
        "&lt;/thinking&gt;",
        '&lt;Foo bar="1"/&gt;',
        "<b>",
        '<a href="x">',
        "<BR/>",
        "&lt;script&gt;",
        "<!-- note -->",
    ]


def test_text_between_tags_is_untouched():
    assert _escape(["<x>a & b</x> <em>c</em>"]) == ["&lt;x&gt;a & b&lt;/x&gt; <em>c</em>"]


def test_chat_page_installs_the_escaping():
    assert '<script src="/static/markdown-tags.js"></script>' in CHAT_TEMPLATE
    assert ("window.markdownTags.installTagEscaping(marked, "
            "{ breaks: true, gfm: true });") in CHAT_TEMPLATE
