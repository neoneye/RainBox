"""The /commander page: a read-only file browser with two panels.

HTML shell + CSS; the logic lives in static/commander.js and the data comes
from webapp/commander_api.py. See notes/commander-design.md.
"""
from pathlib import Path

from flask import render_template_string

from .core import app

_COMMANDER_JS = Path(__file__).resolve().parent.parent / "static" / "commander.js"


def _commander_js_version() -> int:
    """mtime of commander.js as a cache-buster for the <script src> ?v=."""
    try:
        return int(_COMMANDER_JS.stat().st_mtime)
    except OSError:
        return 0


COMMANDER_TEMPLATE = """
<!doctype html>
<title>Commander &mdash; rainbox</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@highlightjs/cdn-assets@11.9.0/styles/github.min.css">
<style>
  body{font-family:system-ui,sans-serif;margin:0;padding:0;height:100vh;display:flex;flex-direction:column;overflow:hidden}
  .cmd-split{flex:1;display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);min-height:0}
  .cmd-side{display:flex;flex-direction:column;min-width:0;min-height:0;font-size:0.85rem}
  .cmd-side+.cmd-side{border-left:1px solid #d1d5db}
  .cmd-view{flex:1;display:flex;flex-direction:column;min-height:0}
  .cmd-view[hidden]{display:none}
  /* The panel with the keyboard has a blue head. */
  .cmd-head{display:flex;align-items:center;gap:8px;height:34px;box-sizing:border-box;padding:0 10px;
    border-bottom:1px solid #e5e7eb;background:#f3f4f6;color:#6b7280}
  .cmd-side.active .cmd-head{background:#2563eb;color:#fff}
  /* A long path is cut at its start: the end says where you are. */
  .cmd-path{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
    direction:rtl;text-align:left;font-family:ui-monospace,monospace}
  .cmd-modes{display:flex;gap:4px}
  .cmd-modes[hidden],.cmd-modes button[hidden]{display:none}
  .cmd-modes button{font:inherit;font-size:0.78rem;padding:1px 8px;border:1px solid #cbd5e1;border-radius:5px;
    background:#fff;color:#374151;cursor:pointer}
  .cmd-modes button.on{background:#1e293b;border-color:#1e293b;color:#fff}
  .cmd-list{flex:1;overflow:auto;min-height:0;position:relative;-webkit-user-select:none;user-select:none;cursor:default}
  .cmd-row{display:grid;grid-template-columns:18px minmax(0,1fr) 80px 130px;gap:6px;align-items:center;
    height:24px;padding:0 10px;box-sizing:border-box;white-space:nowrap}
  .cmd-row .name{overflow:hidden;text-overflow:ellipsis}
  .cmd-row .size{text-align:right}
  .cmd-row .size,.cmd-row .time{color:#6b7280;font-variant-numeric:tabular-nums}
  .cmd-row .ico{display:inline-flex;color:#6b7280}
  .cmd-row .ico svg{width:15px;height:15px}
  .cmd-row.dir .name{font-weight:600}
  .cmd-row .link{color:#6b7280;font-weight:400}
  .cmd-row.broken .name{color:#b91c1c}
  .cmd-row.marked{background:#fef3c7}
  .cmd-row.marked .name{color:#92400e}
  .cmd-row.cursor{box-shadow:inset 0 0 0 1px #cbd5e1}
  .cmd-side.active .cmd-row.cursor{background:#dbeafe;box-shadow:inset 0 0 0 1px #2563eb}
  .cmd-side.active .cmd-row.cursor.marked{background:#fde68a}
  .cmd-foot{height:26px;line-height:26px;padding:0 10px;border-top:1px solid #e5e7eb;background:#fafafa;
    color:#6b7280;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .cmd-foot.err{color:#b91c1c}
  .cmd-body{flex:1;overflow:auto;min-height:0;padding:10px}
  /* The html mode: the page has the whole of the inspector. */
  .cmd-body.framed{padding:0;overflow:hidden}
  .cmd-body iframe{display:block;width:100%;height:100%;border:0;background:#fff}
  .cmd-media{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:12px;height:100%}
  .cmd-media video{max-width:100%;min-height:0;background:#000;border-radius:4px}
  .cmd-media label{display:inline-flex;align-items:center;gap:6px;flex:0 0 auto;color:#4b5563;cursor:pointer;
    -webkit-user-select:none;user-select:none}
  .cmd-media label input{margin:0}
  .cmd-media audio{width:min(100%,560px)}
  /* The squares show through where an image is transparent. */
  .cmd-media img{max-width:100%;max-height:100%;
    background:repeating-conic-gradient(#e5e7eb 0% 25%,#fff 0% 50%) 0 0/16px 16px}
  .cmd-body pre.cmd-text{margin:0;font-family:ui-monospace,monospace;font-size:0.8rem;line-height:1.45}
  .cmd-body pre.raw{white-space:pre-wrap;overflow-wrap:anywhere}
  .cmd-body pre.hex{white-space:pre}
  .cmd-note{color:#6b7280}
  .cmd-info{display:grid;grid-template-columns:max-content 1fr;gap:4px 14px;margin:0}
  .cmd-info dt{color:#6b7280}
  .cmd-info dd{margin:0;overflow-wrap:anywhere}
  /* Markdown: one column, centred, at a width that reads well. */
  .cmd-md{max-width:46rem;margin:0 auto;padding:22px 26px 56px;font-size:15px;line-height:1.65;color:#1f2937;
    overflow-wrap:anywhere}
  .cmd-md>:first-child{margin-top:0}
  .cmd-md p,.cmd-md ul,.cmd-md ol,.cmd-md dl,.cmd-md pre,.cmd-md table,.cmd-md blockquote,.cmd-md details{margin:0 0 1em}
  .cmd-md h1,.cmd-md h2,.cmd-md h3,.cmd-md h4,.cmd-md h5,.cmd-md h6{margin:1.7em 0 0.6em;line-height:1.25;
    font-weight:650;color:#0f172a;letter-spacing:-0.01em;text-wrap:balance}
  .cmd-md h1{font-size:1.9em;padding-bottom:0.3em;border-bottom:1px solid #e5e7eb}
  .cmd-md h2{font-size:1.4em;padding-bottom:0.3em;border-bottom:1px solid #e5e7eb}
  .cmd-md h3{font-size:1.17em}
  .cmd-md h4{font-size:1em}
  .cmd-md h5,.cmd-md h6{font-size:0.9em;color:#4b5563}
  .cmd-md :is(h1,h2,h3,h4,h5,h6)+:is(h2,h3,h4,h5,h6){margin-top:0.8em}
  .cmd-md ul,.cmd-md ol{padding-left:1.6em}
  .cmd-md li{margin:0.35em 0}
  .cmd-md li>:is(ul,ol){margin:0.35em 0}
  .cmd-md li>p{margin:0 0 0.6em}
  .cmd-md li::marker{color:#94a3b8}
  /* A task list: the box stands where the bullet would. */
  .cmd-md li:has(>input[type=checkbox]),.cmd-md li:has(>p>input[type=checkbox]){list-style:none}
  .cmd-md li input[type=checkbox]{margin:0 0.5em 0 -1.4em;vertical-align:-0.1em}
  .cmd-md a[href]{color:#2563eb;text-decoration:none}
  .cmd-md a[href]:hover{text-decoration:underline}
  .cmd-md strong{font-weight:650;color:#0f172a}
  .cmd-md code,.cmd-md kbd{font-family:ui-monospace,monospace;font-size:0.86em}
  .cmd-md code{background:#eef1f5;padding:0.15em 0.4em;border-radius:5px}
  .cmd-md kbd{padding:0.1em 0.45em;border:1px solid #d1d5db;border-bottom-width:2px;border-radius:5px;background:#f9fafb}
  /* Long lines of code wrap: nothing is cut off at the panel's edge. */
  .cmd-md pre{padding:0.85em 1.1em;background:#f6f8fa;border:1px solid #e5e7eb;border-radius:8px;line-height:1.5;
    white-space:pre-wrap}
  .cmd-md pre code{background:none;padding:0;border-radius:0}
  .cmd-md blockquote{padding:0.1em 0 0.1em 1.1em;border-left:3px solid #cbd5e1;color:#4b5563}
  .cmd-md blockquote>:last-child{margin-bottom:0}
  .cmd-md table{display:block;width:max-content;max-width:100%;overflow:auto;border-collapse:collapse;font-size:0.93em}
  .cmd-md th,.cmd-md td{border:1px solid #e2e8f0;padding:0.45em 0.8em;vertical-align:top}
  .cmd-md th{background:#f6f8fa;font-weight:650}
  .cmd-md th:not([align]){text-align:left}
  .cmd-md tbody tr:nth-child(even){background:#fafbfc}
  .cmd-md hr{border:0;border-top:1px solid #e5e7eb;margin:2em 0}
  .cmd-md img{max-width:100%;height:auto;border-radius:6px;vertical-align:middle}
  .cmd-md summary{cursor:pointer;font-weight:600}
  .cmd-keys{display:flex;flex-wrap:wrap;gap:2px 16px;padding:5px 10px;border-top:1px solid #d1d5db;background:#f3f4f6;
    color:#6b7280;font-size:0.78rem}
  .cmd-keys kbd{font-family:inherit;font-weight:600;color:#374151}
</style>
{% include "_nav.html" %}
<style>.pp-nav{margin-bottom:0}</style>
<div class="cmd-split">
  {% for side in ('left', 'right') %}
  <section class="cmd-side" id="cmd-{{ side }}" aria-label="{{ side }} panel">
    <div class="cmd-view" data-view="files">
      <div class="cmd-head"><span class="cmd-path"><bdi data-el="path"></bdi></span></div>
      <div class="cmd-list" data-el="list"></div>
      <div class="cmd-foot" data-el="foot"></div>
    </div>
    <div class="cmd-view" data-view="inspector" hidden>
      <div class="cmd-head">
        <span class="cmd-path"><bdi data-el="itemPath"></bdi></span>
        <span class="cmd-modes" data-el="modes">
          <button type="button" data-mode="image" title="Show the image (6)" hidden>image</button>
          <button type="button" data-mode="audio" title="Play the sound (6)" hidden>audio</button>
          <button type="button" data-mode="video" title="Play the video (6)" hidden>video</button>
          <button type="button" data-mode="raw" title="Show as text (1)">raw</button>
          <button type="button" data-mode="hex" title="Show the bytes (2)">hex</button>
          <button type="button" data-mode="markdown" title="Show as formatted markdown (3)">markdown</button>
          <button type="button" data-mode="html" title="Show as a web page, with its scripts off (4)">html</button>
          <button type="button" data-mode="run" title="Show as a web page and run its scripts (5). They can use the web, and read the files in the page's folder.">run</button>
        </span>
      </div>
      <div class="cmd-body" data-el="body"></div>
      <div class="cmd-foot" data-el="itemFoot"></div>
    </div>
  </section>
  {% endfor %}
</div>
<div class="cmd-keys">
  <span><kbd>Tab</kbd> switch panel</span>
  <span><kbd>&uarr; &darr;</kbd> move</span>
  <span><kbd>Enter</kbd> open directory</span>
  <span><kbd>Backspace</kbd> parent directory</span>
  <span><kbd>Space</kbd> inspect, or stop inspecting</span>
  <span><kbd>1 2 3 4 5</kbd> raw, hex, markdown, html, run</span>
  <span><kbd>6</kbd> image, audio, video</span>
  <span><kbd>P</kbd> play, pause</span>
  <span><kbd>Shift &uarr; &darr;</kbd> select</span>
  <span><kbd>Esc</kbd> clear selection</span>
</div>
<script src="https://cdn.jsdelivr.net/npm/marked@12.0.2/marked.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/dompurify@3.1.6/dist/purify.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/@highlightjs/cdn-assets@11.9.0/highlight.min.js"></script>
<script src="/static/commander.js?v={{ commander_js_v }}"></script>
"""


@app.route("/commander")
def commander_page() -> str:
    return render_template_string(COMMANDER_TEMPLATE,
                                  commander_js_v=_commander_js_version())
