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
  .cmd-media{display:flex;align-items:center;justify-content:center;height:100%}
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
  .cmd-md{font-size:0.92rem;line-height:1.55;max-width:80ch;overflow-wrap:anywhere}
  .cmd-md pre{background:#f4f4f4;padding:0.7em;overflow:auto;border-radius:6px}
  .cmd-md code{font-family:ui-monospace,monospace;font-size:0.88em;background:#f1f1f1;padding:1px 4px;border-radius:3px}
  .cmd-md pre code{background:none;padding:0}
  .cmd-md table{border-collapse:collapse}
  .cmd-md th,.cmd-md td{border:1px solid #ddd;padding:4px 8px;text-align:left;vertical-align:top}
  .cmd-md blockquote{margin:0;padding-left:1em;border-left:3px solid #ddd;color:#555}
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
  <span><kbd>6</kbd> image, audio</span>
  <span><kbd>P</kbd> play, pause</span>
  <span><kbd>Shift &uarr; &darr;</kbd> select</span>
  <span><kbd>Esc</kbd> clear selection</span>
</div>
<script src="https://cdn.jsdelivr.net/npm/marked@12.0.2/marked.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/dompurify@3.1.6/dist/purify.min.js"></script>
<script src="/static/commander.js?v={{ commander_js_v }}"></script>
"""


@app.route("/commander")
def commander_page() -> str:
    return render_template_string(COMMANDER_TEMPLATE,
                                  commander_js_v=_commander_js_version())
