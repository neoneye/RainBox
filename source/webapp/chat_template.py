"""Inline HTML/CSS/JS template for the /chat page.

Split out of webapp/chat_views.py to keep that module to just the route.
Rendered (Jinja) via render_template_string in chat_views.chat_page; kept as a
Python string constant to match the rest of webapp/ (no templates/ or static/
dir) and to preserve the no-store fast-iteration workflow.
"""

# The /chat page is a thin shell: rooms and messages are loaded from the JSON
# API in webapp/chat_api.py, and new messages are pushed live over SSE
# (/chat/stream). Nothing is rendered server-side here except the layout.
CHAT_TEMPLATE: str = """
<!doctype html>
<title>Chat &mdash; rainbox</title>
<link rel="stylesheet" href="/static/ui-modal.css">
<style>
  body{font-family:system-ui,sans-serif;margin:0;padding:0;height:100vh;display:flex;flex-direction:column;overflow:hidden}
  .chat-split{display:grid;grid-template-columns:260px 1fr;grid-template-rows:1fr;flex:1 1 auto;min-height:0}
  .chat-split.sidebar-open{grid-template-columns:260px 1fr 240px}

  .rooms{overflow:auto;min-height:0;border-right:1px solid #ddd;background:#fbfbfb;padding:0.5em;font-size:0.9rem}
  .rooms-head{display:flex;align-items:center;justify-content:space-between;padding:0.2em 0.4em 0.5em}
  .new-room-btn{border:1px solid #cbd5e1;background:#fff;color:#374151;border-radius:6px;
                padding:0.25em 0.6em;cursor:pointer;font:inherit;font-size:0.78rem;margin-left:0.4em}
  .new-room-btn:hover{border-color:#2563eb;color:#2563eb}
  .rooms .note{margin:0.2em 0.4em 0.6em;color:#888;font-size:0.78rem}


  .room{position:relative;display:block;width:100%;text-align:left;border:none;background:none;cursor:pointer;
        padding:0.5em 0.7em;border-radius:6px;font:inherit;color:#333;text-decoration:none;box-sizing:border-box}
  .room:hover{background:#eef0f6}
  .room.active{background:#e3ebfb;font-weight:600}  /* match the selected folder/kanban node */
  .room-name{display:block}
  .unread{position:absolute;right:0.5em;top:50%;transform:translateY(-50%);background:#ef4444;color:#fff;
          border-radius:999px;font-size:0.7rem;min-width:1.4em;height:1.4em;display:inline-flex;
          align-items:center;justify-content:center;padding:0 0.35em}
  /* Overflow (...) menu — only the selected room shows the kebab button. */
  .room-row{position:relative}
  /* No transform here: a transformed ancestor would become the containing block
     for the position:fixed menu, breaking its viewport anchoring. Center the
     kebab with flex instead. */
  .room-actions{position:absolute;right:0.35em;top:0;bottom:0;display:none;align-items:center}
  .room-row.active .room-actions{display:flex}
  .room-kebab{border:none;background:none;cursor:pointer;color:#6b7280;line-height:1;
              width:1.9rem;height:1.9rem;padding:0;border-radius:6px;
              display:inline-flex;align-items:center;justify-content:center}
  /* Draw the three dots in CSS rather than using the ⋯ glyph: a font glyph's ink
     sits low in the em box (system-ui rides the math axis), so flex-centering the
     line box still leaves it below mid-y. A pseudo-element dot is centered exactly. */
  .room-kebab::before{content:"";width:3px;height:3px;border-radius:50%;background:currentColor;
                      box-shadow:-5px 0 0 currentColor,5px 0 0 currentColor}
  .room-kebab:hover{background:#d2ddf6;color:#1a1a2e}
  /* position:fixed (coordinates set in JS from the kebab's rect) so the menu
     overlays the room-main column and other rows instead of being painted under
     them — a descendant of the rooms grid column can't win that stacking fight. */
  .room-menu{position:fixed;z-index:1000;min-width:150px;background:#fff;
             border:1px solid #d1d5db;border-radius:8px;box-shadow:0 6px 18px rgba(0,0,0,0.14);
             padding:0.25em;display:flex;flex-direction:column}
  .room-menu[hidden]{display:none}
  .room-menu .item{text-align:left;border:none;background:none;cursor:pointer;font:inherit;font-size:0.85rem;
                   color:#333;padding:0.45em 0.6em;border-radius:6px}
  .room-menu .item:hover{background:#eef0f6}
  .room-menu .item.danger{color:#b91c1c}
  /* Menu entries that navigate are anchors, so cmd/middle-click opens them in
     a new tab; they inherit .item's look. */
  .room-menu a.item{text-decoration:none;display:block}

  /* ---- folder tree (ported from /cron) ---- */
  #rooms ul{list-style:none;margin:0;padding:0}
  #rooms ul ul{margin-left:0.85em;border-left:1px solid #e5e7eb;padding-left:0.35em}
  /* Folder rows are anchors (CMD/Ctrl-click opens a new tab) — suppress link styling. */
  .chat-node{position:relative;display:flex;align-items:center;gap:0.4em;width:100%;box-sizing:border-box;
             padding:0.4em 0.6em;border-radius:6px;cursor:pointer;color:#333;font-size:0.9rem;text-decoration:none}
  .chat-node:hover{background:#eef0f6}
  .chat-node.sel{background:#dbeafe;font-weight:600}
  /* Folder kebab: hidden by default, shown only when the folder is selected
     (mirrors the rooms' active-only kebab and the /cron tree — no hover reveal).
     The kebab lives in a .room-actions wrap appended directly inside .chat-node
     by buildFolderMenu. */
  .chat-node > .room-actions{visibility:hidden}
  .chat-node.sel > .room-actions{visibility:visible}
  .chat-ficon{display:inline-flex;width:1.05em;height:1.05em;color:#6b7280;flex:0 0 auto}
  .chat-ficon svg{width:100%;height:100%}
  .chat-folder-label{flex:1 1 auto;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  /* drag feedback (ported from cron) */
  .chat-dragging{opacity:0.4}
  .chat-drop-target{outline:2px solid #2563eb;outline-offset:-2px}
  .chat-drop-before{box-shadow:inset 0 2px 0 #2563eb}
  .chat-drop-after{box-shadow:inset 0 -2px 0 #2563eb}
  .chat-root-drop{margin:0.4em 0.3em 0;padding:0.4em;border:1px dashed #cbd5e1;border-radius:6px;
                  color:#94a3b8;font-size:0.78rem;text-align:center;display:none}
  .rooms.dragging-on .chat-root-drop{display:block}
  .chat-root-drop.over{border-color:#2563eb;color:#2563eb;background:#eff6ff}
  .new-folder-btn{border:1px solid #cbd5e1;background:#fff;color:#374151;border-radius:6px;
                  padding:0.25em 0.6em;cursor:pointer;font:inherit;font-size:0.78rem;margin-left:0.4em}
  .new-folder-btn:hover{border-color:#2563eb;color:#2563eb}
  /* modal: shared base lives in /static/ui-modal.css; only chat-specific bits here */
  .ui-modal input[type=text]{width:100%;box-sizing:border-box;padding:0.5em;border:1px solid #ccc;
                               border-radius:6px;font:inherit}
  .ui-modal .agents{display:flex;flex-direction:column;gap:0.25em;margin:0.6em 0;max-height:30vh;overflow:auto}
  /* class-level display:flex beats the UA [hidden] rule; make hidden win (the
     agent picker is hidden while "Direct LLM chat" is the chosen room type) */
  .ui-modal .agents[hidden]{display:none}
  .ui-modal .agents .lbl{color:#888;font-size:0.75rem;margin-bottom:0.1em}
  .ui-modal .agents label{font-size:0.85rem;color:#333;display:flex;align-items:center;gap:0.4em}

  .room-main{display:flex;flex-direction:column;overflow:hidden;min-height:0}

  .room-sidebar{display:none;overflow:auto;min-height:0;border-left:1px solid #ddd;background:#fbfbfb;padding:0.8em 1em}
  .chat-split.sidebar-open .room-sidebar{display:block}
  /* The panel picker stands where a panel's title would: it names the panel
     shown, and choosing another one switches to it. */
  .room-sidebar .sidebar-mode{display:block;margin:0 0 0.7em;font:inherit;font-size:0.95rem;font-weight:600;color:#333;
                              border:1px solid #ccc;border-radius:6px;padding:0.25em 0.4em;background:#fff;cursor:pointer;max-width:100%}
  .room-sidebar .member-list{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:0.45em}
  .room-sidebar .member-list li{display:flex;align-items:center;gap:0.5em;font-size:0.9rem;color:#333}
  .room-sidebar .member-name{flex:1 1 auto;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .room-sidebar .member-list li label.member-toggle{display:flex;align-items:center;gap:0.5em;flex:1 1 auto;cursor:pointer;margin:0}
  .room-sidebar .stat{display:flex;justify-content:space-between;padding:0.35em 0;font-size:0.9rem;border-bottom:1px solid #eee}

  /* Direct-room Settings sidebar (model picker + system prompt). */
  .room-sidebar .ds-label{display:block;margin:0.8em 0 0.25em;font-size:0.78rem;color:#6b7280;text-transform:uppercase;letter-spacing:0.03em}
  .room-sidebar select.ds-model{width:100%;box-sizing:border-box;font:inherit;font-size:0.85rem;padding:0.3em;border:1px solid #ccc;border-radius:6px;background:#fff}
  .room-sidebar input.ds-timeout,.room-sidebar input.ds-window{width:100%;box-sizing:border-box;font:inherit;font-size:0.85rem;padding:0.3em;border:1px solid #ccc;border-radius:6px;background:#fff}
  .room-sidebar textarea.ds-prompt{width:100%;box-sizing:border-box;font:inherit;font-size:0.85rem;line-height:1.4;padding:0.4em;border:1px solid #ccc;border-radius:6px;resize:vertical;min-height:12em}
  /* Linked stored prompt: the textarea becomes a read-only preview. */
  .room-sidebar textarea.ds-prompt:disabled{background:#f8fafc;color:#6b7280}
  /* Prompt-source row: linked prompt name (or "Custom text") + small buttons. */
  .room-sidebar .ds-prompt-mode{display:flex;align-items:center;gap:0.5em;margin:0 0 0.4em;font-size:0.85rem;flex-wrap:wrap}
  .room-sidebar .ds-prompt-mode .src{color:#374151}
  .room-sidebar .ds-prompt-mode a{color:#2563eb;text-decoration:none;max-width:100%;overflow:hidden;text-overflow:ellipsis}
  .room-sidebar .ds-prompt-mode a:hover{text-decoration:underline}
  .room-sidebar .ds-prompt-mode a.gone{color:#b91c1c}
  .room-sidebar .ds-prompt-mode button{border:1px solid #cbd5e1;background:#fff;color:#374151;border-radius:6px;padding:0.15em 0.55em;font:inherit;font-size:0.78rem;cursor:pointer}
  .room-sidebar .ds-prompt-mode button:hover{border-color:#2563eb;color:#2563eb}
  /* Stored-prompt picker modal: a read-only render of the /prompt folder tree. */
  .ui-modal .prompt-pick-tree{max-height:45vh;overflow:auto;border:1px solid #e5e7eb;border-radius:6px;padding:6px;margin:0.6em 0;font-size:0.9rem;background:#fbfbfb}
  .prompt-pick-tree ul{list-style:none;margin:0;padding:0}
  .prompt-pick-tree ul ul{margin-left:0.85em;border-left:1px solid #e5e7eb;padding-left:0.35em}
  .prompt-pick-node{display:flex;align-items:center;gap:4px;padding:6px 4px;border-radius:4px;cursor:pointer;white-space:nowrap;-webkit-user-select:none;user-select:none}
  .prompt-pick-node:hover{background:#f1f5f9}
  .prompt-pick-leaf{padding:4px 4px;border-radius:4px;cursor:pointer;color:#374151;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .prompt-pick-leaf:hover{background:#dbeafe}
  .prompt-pick-empty{color:#6b7280;padding:6px;font-size:0.85rem}
  .ui-modal .prompt-pick-hint{color:#888;font-size:0.82rem;margin:0.4em 0 0}
  .room-sidebar .ds-save{margin-top:0.8em;padding:0.4em 1em;font:inherit;font-size:0.85rem;border:1px solid #cbd5e1;border-radius:6px;background:#fff;color:#374151;cursor:pointer}
  .room-sidebar .ds-save:hover{background:#f1f5f9}
  .room-sidebar .ds-save:disabled{background:#f8fafc;color:#9ca3af;cursor:default}
  /* Bridge panel troubleshooting: post as the responder, no model turn. */
  .room-sidebar .ds-trouble-help{margin:0.25em 0 0.4em;font-size:0.8rem;color:#6b7280;line-height:1.35}
  .room-sidebar textarea.ds-trouble-text{width:100%;box-sizing:border-box;font:inherit;font-size:0.85rem;line-height:1.4;padding:0.4em;border:1px solid #ccc;border-radius:6px;resize:vertical;min-height:4em}
  .room-sidebar .ds-trouble-row{display:flex;gap:0.4em;flex-wrap:wrap;margin-top:0.4em}
  .room-sidebar .ds-trouble-row button{border:1px solid #cbd5e1;background:#fff;color:#374151;border-radius:6px;padding:0.3em 0.7em;font:inherit;font-size:0.8rem;cursor:pointer}
  .room-sidebar .ds-trouble-row button:hover{background:#f1f5f9}
  .room-sidebar .ds-trouble-row button:disabled{background:#f8fafc;color:#9ca3af;cursor:default}
  .room-sidebar .ds-note{color:#888;font-size:0.85rem}
  .room-sidebar .ctx-link{display:block;margin-top:1em;color:#2563eb;text-decoration:none;font-size:0.92rem}
  .room-sidebar .ctx-link:hover{text-decoration:underline}
  .room-sidebar .ctx-note{margin:0.2em 0 0}
  .room-sidebar .ds-tools{font-size:0.85rem;margin:0 0 0.4em}
  .room-sidebar .ds-label.ds-tools-label{margin-top:1.8em}
  .room-sidebar .ds-tool-row{position:relative}
  .room-sidebar .ds-tool summary{cursor:pointer;padding:0.3em 2.9em 0.3em 0.2em;border-radius:6px;color:#1f2937}
  .room-sidebar .ds-tool summary:hover{background:#f3f4f6}
  .room-sidebar .ds-tool-row.room-off summary{color:#9ca3af}
  .room-sidebar .ds-tool-count{float:right;font-size:0.72rem;color:#92400e;margin-top:0.15em}
  .room-sidebar .ds-switch{position:absolute;right:0.2em;top:0.35em;width:2.1em;height:1.2em;cursor:pointer}
  .room-sidebar .ds-switch input{position:absolute;opacity:0;width:0;height:0}
  .room-sidebar .ds-switch span{position:absolute;inset:0;background:#d1d5db;border-radius:1em;transition:background 0.15s}
  .room-sidebar .ds-switch span::before{content:"";position:absolute;width:0.9em;height:0.9em;left:0.15em;top:0.15em;background:#fff;border-radius:50%;transition:transform 0.15s}
  .room-sidebar .ds-switch input:checked + span{background:#2563eb}
  .room-sidebar .ds-switch input:checked + span::before{transform:translateX(0.9em)}
  .room-sidebar .ds-switch input:focus-visible + span{outline:2px solid #93c5fd;outline-offset:1px}
  .room-sidebar .ds-switch input:disabled + span{opacity:0.5;cursor:wait}
  .room-sidebar .ds-tool .ds-note{margin:0.2em 0 0.3em 1.1em}
  .room-sidebar .ds-tool ul{margin:0.15em 0 0.5em;padding-left:2.1em;color:#374151}
  .room-sidebar .ds-tool li{margin:0.1em 0}
  .room-sidebar .ds-tool li.off{color:#9ca3af}
  .room-sidebar .ds-tool .w{font-size:0.68rem;color:#6b7280;border:1px solid #e5e7eb;border-radius:4px;padding:0 0.3em;margin-left:0.3em}
  .room-sidebar .ds-tools-foot{color:#888;font-size:0.78rem;margin:0.3em 0 0}
  .room-sidebar .ds-tools-foot a{color:#2563eb;text-decoration:none}
  .room-sidebar .src-for{color:#888;font-size:0.8rem;margin:0 0 0.6em}
  .room-sidebar .src-for button{font:inherit;color:#2563eb;background:none;border:none;padding:0;cursor:pointer}
  .room-sidebar .src-list{margin:0;padding-left:1.4em}
  .room-sidebar .src-list li{margin:0 0 0.7em}
  .room-sidebar .src-name{font-size:0.9rem;word-break:break-word}
  .room-sidebar .src-meta{color:#6c757d;font-size:0.75rem;margin-top:0.15em}
  .room-sidebar .src-link{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;word-break:break-all;user-select:all}
  /* All / Used / Unused: which of the reply's items the panel lists. */
  .room-sidebar .src-filter{display:flex;margin:0 0 0.8em;border:1px solid #cbd5e1;border-radius:6px;overflow:hidden}
  .room-sidebar .src-filter button{flex:1;font:inherit;font-size:0.8rem;padding:4px 6px;background:#fff;color:#495057;border:none;border-left:1px solid #cbd5e1;cursor:pointer;white-space:nowrap}
  .room-sidebar .src-filter button:first-child{border-left:none}
  .room-sidebar .src-filter button[aria-pressed="true"]{background:#2563eb;color:#fff}
  .room-sidebar .src-list li.src-unused .src-name,
  .room-sidebar .src-list li.src-unused .src-name a{color:#6c757d}
  .room-sidebar .src-tag{display:inline-block;font-size:0.7rem;color:#6c757d;border:1px solid #cbd5e1;border-radius:999px;padding:0 6px;margin-right:0.4em}
  /* History panel: the open room's pages, oldest first (renderHistory). */
  .room-sidebar .hist-nav{display:flex;align-items:center;justify-content:space-between;gap:0.5em;margin:0.4em 0 0.8em;
                          font-size:0.85rem;color:#374151;font-variant-numeric:tabular-nums}
  .room-sidebar .hist-nav button,.room-sidebar .hist-page{border:1px solid #cbd5e1;background:#fff;color:#374151;border-radius:6px;
                          font:inherit;font-size:0.8rem;cursor:pointer;font-variant-numeric:tabular-nums}
  .room-sidebar .hist-nav button{padding:0.3em 0.7em;white-space:nowrap}
  /* The position reads first, on its own line, so Prev/Next fit a narrow panel. */
  .room-sidebar .hist-nav{flex-wrap:wrap}
  .room-sidebar .hist-nav span{order:-1;flex-basis:100%;white-space:nowrap}
  .room-sidebar .hist-nav button:hover,.room-sidebar .hist-page:hover{background:#f1f5f9}
  .room-sidebar .hist-nav button:disabled{background:#f8fafc;color:#9ca3af;cursor:default}
  .room-sidebar .hist-pages{display:flex;flex-wrap:wrap;gap:0.3em}
  .room-sidebar .hist-page{min-width:2.6em;padding:0.25em 0.4em}
  .room-sidebar .hist-page.sel{background:#dbeafe;border-color:#93c5fd;font-weight:600}
  /* A page's hover: start over end, the characters they share dimmed so the
     part that differs is what stands out. */
  .gen-pop .stamp-same{color:#b6bac3}
  /* Top of the log when the room has more than one page: where this page sits
     and the way to the rest. Quiet, like the day dividers. */
  .page-banner{align-self:center;display:flex;gap:0.6em;align-items:center;font-size:0.8rem;color:#8b8b95;
               font-variant-numeric:tabular-nums}
  .page-banner button{border:none;background:none;padding:0;font:inherit;color:#2563eb;cursor:pointer}
  .page-banner button:hover{text-decoration:underline}

  /* In-place message editing (direct rooms only). */
  .msg-edit-area{width:100%;box-sizing:border-box;font:inherit;font-size:0.95rem;line-height:1.4;padding:0.4em;border:1px solid #2563eb;border-radius:6px;resize:vertical;min-height:6em}
  .msg-edit-actions{display:flex;gap:0.4em;margin-top:0.4em}
  .msg-edit-actions .btn-save-edit{padding:0.3em 0.9em;font:inherit;font-size:0.85rem;border:none;border-radius:6px;background:#2563eb;color:#fff;cursor:pointer}
  .msg-edit-actions .btn-save-edit:disabled{background:#9db4e8;cursor:default}
  .msg-edit-actions .btn-cancel-edit{padding:0.3em 0.9em;font:inherit;font-size:0.85rem;border:1px solid #ccc;border-radius:6px;background:#fff;color:#374151;cursor:pointer}

  /* Room-type choice in the new-room modal. */
  .ui-modal .room-type-choices{display:flex;gap:1.2em;margin:0.6em 0 0.2em}
  .ui-modal .room-type-choices label{font-size:0.85rem;color:#333;display:flex;align-items:center;gap:0.4em}
  .ui-modal .room-persona{font-size:0.8rem;color:#666;margin:0.4em 0 0.2em}

  .chat-log{flex:1 1 auto;overflow:auto;padding:1em;display:flex;flex-direction:column;gap:1.1em}
  /* Deep-link target flash (e.g. /assistant "open in chat"). */
  .msg.msg-highlight{animation:pp-msg-flash 2.6s ease-out}
  @keyframes pp-msg-flash{0%{background:#fde68a}30%{background:#fef3c7}100%{background:transparent}}
  .msg-head{font-size:0.85rem;margin-bottom:0.15em}
  .msg-sender{font-weight:600;color:#1a1a2e}
  .msg-type{font-size:0.66rem;text-transform:uppercase;letter-spacing:0.03em;padding:1px 6px;border-radius:999px;margin-left:0.5em;vertical-align:middle}
  .msg-type-human{background:#dbeafe;color:#1e40af}
  .msg-type-agent{background:#e9d5ff;color:#6b21a8}
  .msg-time{color:#888;margin-left:0.5em;cursor:help}
  /* Day divider. The row's own stamp is the clock alone, so the date it
     belongs to is carried once — here, above that day's first message —
     instead of being repeated on every line. Big-endian label so the
     ordering reads the same in any locale. */
  .day-sep{display:flex;align-items:center;gap:0.8em;color:#8b8b95;font-size:0.78rem;letter-spacing:0.04em;user-select:none}
  .day-sep::before,.day-sep::after{content:"";flex:1 1 auto;height:1px;background:#e2e0ea}
  /* Non-"message" rows (debug-router, thinking, …): a muted, dashed bubble with
     a kind badge, so they read as diagnostics rather than real chat. */
  .msg-debug{opacity:0.8;background:#f6f4fb;border:1px dashed #c4b5e0;border-radius:8px;padding:6px 10px}
  .msg-debug .msg-text{font-size:0.85rem;color:#555}
  .msg-kind{font-size:0.66rem;text-transform:uppercase;letter-spacing:0.03em;padding:1px 6px;border-radius:999px;margin-left:0.5em;vertical-align:middle;background:#fde68a;color:#92400e}
  /* A working bubble whose turn has a run to inspect: the whole bubble goes
     to /assistant, so the operator doesn't have to hit the inline link. */
  .msg-progress-linked{cursor:pointer}
  .msg-progress-linked:hover{border-color:#8b78c8;background:#f0ecfa}
  /* assistant trace step (rendered from assistant_run/assistant_step rows) */
  .astep-head{font-weight:600;color:#4338ca}
  .astep-reason{color:#555;margin:2px 0}
  .astep-observation{margin:2px 0;white-space:pre-wrap;overflow-wrap:anywhere;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:0.8rem;background:#eef2ff;border-radius:6px;padding:4px 8px}
  .astep-error{margin:2px 0;color:#b91c1c;white-space:pre-wrap;overflow-wrap:anywhere}
  .astep-final{color:#15803d}
  .astep-label{font-weight:600;text-transform:uppercase;font-size:0.66rem;letter-spacing:0.03em;color:#6366f1}
  /* Wrap long unbroken tokens (big numbers, hashes, urls) instead of growing
     a horizontal scroller on the chat log; pre blocks keep their own
     per-block scrollbar via the .msg-text pre rule below. */
  .msg-text{line-height:1.5;overflow-wrap:anywhere;word-break:break-word}
  /* Collapsible reasoning ("thinking") rows: a small link-style toggle. */
  .thinking-toggle{margin:2px 0 0;padding:0;background:none;border:none;cursor:pointer;font:inherit;
                   font-size:0.8rem;color:#6d28d9;text-decoration:underline;text-underline-offset:2px}
  .thinking-toggle:hover{color:#4c1d95}
  /* Reasoning ("thinking") rows: no bubble, just "Worked for 9s ›" under the
     turn's header; the reply that follows drops its own header and tucks in
     underneath (syncReasoningRows), so a turn reads as one message. Expanded,
     the thoughts sit behind a quiet rule, smaller and greyer than the reply. */
  .reasoning-toggle{display:flex;width:fit-content;align-items:center;gap:0.3em;margin:0 0 0.35em;padding:0;background:none;border:none;
                    cursor:pointer;font:inherit;font-size:0.85rem;color:#8b8b95;font-variant-numeric:tabular-nums}
  .reasoning-toggle:hover{color:#4b5563}
  .reasoning-chevron{display:inline-block;transition:transform 0.15s}
  .reasoning-toggle[aria-expanded="true"] .reasoning-chevron{transform:rotate(90deg)}
  /* A working bubble with no status text has nothing to open. */
  .reasoning-toggle.no-details{cursor:default}
  .reasoning-toggle.no-details .reasoning-chevron{display:none}
  /* What a finished assistant turn cost, behind its "Worked for" line. */
  .run-stats{display:grid;grid-template-columns:max-content max-content;gap:0 1.5em;font-size:0.85rem;color:#6b7280;
             border-left:2px solid #e5e7eb;padding-left:0.8em;margin:0.35em 0 0.5em}
  .run-stats .value{font-family:ui-monospace,monospace;color:#374151;text-align:right}
  .run-stats a{grid-column:1 / -1;color:#0653a8;margin-top:0.2em}
  .msg-reasoning .msg-text{font-size:0.85rem;color:#6b7280;border-left:2px solid #e5e7eb;padding-left:0.8em;margin:0.35em 0 0}
  .msg-reasoning + .msg.msg-joined{margin-top:-0.7em}
  .msg.msg-joined > .msg-head{display:none}
  .msg.msg-superseded{display:none}
  /* One-to-one rooms (one person, one model — syncRoomLayout): a text-message
     layout. The person's messages are right-aligned bubbles at most 80% wide,
     replies run full width, and conversation rows drop the name/badge/time
     header (each side is obvious from where it sits); the clock moves into the
     action row and shows on hover. Diagnostic rows (notices, working bubbles,
     debug) keep their header and bubble. */
  .msg-clock{display:none;font-size:0.78rem;color:#9ca3af;margin-left:0.4em;cursor:help;font-variant-numeric:tabular-nums}
  /* A reading column: a one-to-one room's conversation is at most 48rem wide
     and centered, so replies wrap at a readable length and the person's
     bubble sits near the answer instead of across a wide screen. Done as
     padding on the log, so the scrollbar stays at the window's edge and a
     scroll anywhere over the log still scrolls it; the composer below takes
     the same padding, so its input lines up with the column. On a narrow
     window the padding falls back to the usual 1em. */
  .chat-log.one-to-one,.compose.one-to-one{padding-left:max(1em, calc((100% - 48rem) / 2));
      padding-right:max(1em, calc((100% - 48rem) / 2))}
  .chat-log.one-to-one .msg:not(.msg-debug) > .msg-head{display:none}
  .chat-log.one-to-one .msg:not(.msg-debug) .msg-clock{display:inline}
  /* The action row (copy, edit, delete, menu, tok/s, clock) appears while the
     pointer is over its message, or keyboard focus is inside it, and is
     otherwise transparent — faded, not removed, so rows don't jump as the
     pointer moves; and faded rather than visibility:hidden, which would make
     the buttons unfocusable and so keep a keyboard from ever revealing them.
     Keyboard focus only (:focus-visible): a click leaves focus on what was
     clicked — the "Worked for" toggle, a copy button — and :focus-within
     would then pin the row visible after the pointer had gone.
     Only where a pointer can hover: a touch screen never would, and would
     lose the buttons entirely. */
  @media (hover: hover){
    .chat-log.one-to-one .msg:not(.msg-debug) > .msg-actions{opacity:0;transition:opacity 0.12s}
    .chat-log.one-to-one .msg:not(.msg-debug):hover > .msg-actions,
    .chat-log.one-to-one .msg:not(.msg-debug):has(:focus-visible) > .msg-actions{opacity:1}
  }
  /* The row spans the full width, like a reply's, so hovering anywhere beside
     the bubble reveals its action row; the bubble itself is what is capped at
     80% and pushed to the right. */
  .chat-log.one-to-one .msg[data-sender-type="human"]:not(.msg-debug){position:relative;
      display:flex;flex-direction:column;align-items:flex-end}
  .chat-log.one-to-one .msg[data-sender-type="human"]:not(.msg-debug) > .msg-text{max-width:80%;box-sizing:border-box;
      background:#e7efff;color:#1a1a2e;border-radius:18px;padding:0.55em 1em}
  /* Where a pointer hovers, the person's action row floats just under the
     bubble, right-aligned, taking no space: in flow, its reserved (if
     invisible) height pushed the answer as far from its question as the next
     question is from the answer. Floating, it lands in the empty right side
     of the answer's first line — the short "Worked for" line — and a turn
     reads as a pair. It starts flush at the row's bottom so the pointer
     moves from the bubble onto it without leaving the message; it ignores
     the pointer while hidden, so its invisible box neither reveals itself
     nor blocks the answer underneath; and it carries the page's background
     in case it sits over text. A touch screen keeps it in flow, always shown. */
  @media (hover: hover){
    .chat-log.one-to-one .msg[data-sender-type="human"]:not(.msg-debug) > .msg-actions{position:absolute;top:100%;right:0;
        z-index:1;margin-top:0;padding-top:2px;background:#fff;border-radius:6px;pointer-events:none}
    .chat-log.one-to-one .msg[data-sender-type="human"]:not(.msg-debug):hover > .msg-actions,
    .chat-log.one-to-one .msg[data-sender-type="human"]:not(.msg-debug):has(:focus-visible) > .msg-actions{pointer-events:auto}
    /* The band under the bubble is split: the answer's "Worked for" toggle
       owns its left half, the person's message the right half — a hover zone
       of the message, reaching down to the answer's text, so the pointer
       finds the action row where it appears. Only when the answer opens with
       that toggle line (a reasoning row, a working line, a turn's cost):
       otherwise the band is the answer's first line of text, which stays
       selectable. */
    .chat-log.one-to-one .msg[data-sender-type="human"]:not(.msg-debug):is(
        :has(+ .msg .reasoning-toggle),
        :has(+ .msg.msg-superseded + .msg .reasoning-toggle))::after{content:'';
        position:absolute;top:100%;right:0;width:50%;height:2.4rem}
    /* When the next row does not open with that line — a notice, a reply
       without a turn's cost, the person's next message — there is no empty
       right side to land in, and the floating row would cover the next row's
       first line of text. The message keeps room under itself instead: the
       row's height (1rem buttons, 30px) less the gap the next row already
       starts below, plus a small gap of its own. */
    .chat-log.one-to-one .msg[data-sender-type="human"]:not(.msg-debug):not(
        :has(+ .msg .reasoning-toggle),
        :has(+ .msg.msg-superseded + .msg .reasoning-toggle)){margin-bottom:1.25rem}
  }
  .chat-log.one-to-one .msg[data-sender-type="human"].msg-editing > .msg-edit-area{width:80%}
  /* A right-aligned row reads from its outer edge in: the clock leads. */
  .chat-log.one-to-one .msg[data-sender-type="human"] .msg-clock{order:-1;margin-left:0;margin-right:0.4em}
  /* The working bubble in a one-to-one room is the same quiet "Working for 2s"
     line the reasoning row takes over from — no bubble, badge, header or
     buttons — so the hand-off is seamless rather than a flash of a bubble.
     Any status text the turn writes (the assistant's steps) stays readable. */
  .chat-log.one-to-one .msg[data-kind="progress"]{opacity:1;background:none;border:none;padding:0}
  .chat-log.one-to-one .msg[data-kind="progress"] > .msg-head,
  .chat-log.one-to-one .msg[data-kind="progress"] > .msg-actions{display:none}
  .chat-log.one-to-one .msg[data-kind="progress"] .msg-text:empty{display:none}
  .chat-log.one-to-one .msg-progress-linked:hover{background:none}
  /* An over-long message is clamped to its opening. A pasted document or log
     otherwise owns the whole pane, and scrolling back through the conversation
     means scrolling through all of it. The fade says there is more below
     without a hard cut mid-line. */
  .msg-text.msg-clamped{max-height:24em;overflow:hidden;
                        -webkit-mask-image:linear-gradient(#000 80%,transparent);
                        mask-image:linear-gradient(#000 80%,transparent)}
  .msg-more-toggle{display:inline-block;margin:2px 0 0;padding:0;background:none;border:none;cursor:pointer;
                   font:inherit;font-size:0.8rem;color:#2563eb;text-decoration:underline;text-underline-offset:2px}
  .msg-more-toggle:hover{color:#1d4ed8}
  /* Live-streaming row: a blinking cursor after the text while tokens arrive. */
  .msg-streaming .msg-text::after{content:'▍';margin-left:1px;color:#7c6fb0;animation:pp-blink 1s steps(1) infinite}
  @keyframes pp-blink{50%{opacity:0}}
  .msg-text > :first-child{margin-top:0}
  .msg-text > :last-child{margin-bottom:0}
  .msg-text p{margin:0.4em 0}
  .msg-text ul,.msg-text ol{margin:0.4em 0;padding-left:1.4em}
  .msg-text blockquote{margin:0.4em 0;padding-left:0.8em;border-left:3px solid #ddd;color:#555}
  .msg-text code{background:#eee;padding:1px 4px;border-radius:3px;font-family:ui-monospace,monospace;font-size:90%}
  .msg-text pre{background:#f4f4f4;padding:0.6em;border-radius:5px;overflow:auto}
  .msg-text pre code{background:none;padding:0}
  /* Diagnostic output is often JSON, reasoning, or tool output with long
     unbroken values. Ordinary chat code blocks stay horizontally scrollable
     (per-block), but debug/thinking pre content wraps to the chat width. */
  .msg-debug .msg-text,.msg-reasoning .msg-text{min-width:0}
  .msg-debug .msg-text pre,.msg-reasoning .msg-text pre{white-space:pre-wrap;overflow-wrap:anywhere;
                          word-break:break-word;overflow-x:hidden}
  .msg-text a{color:#0653a8}
  /* Single container that holds the copy button + feedback row. Owns the
     top gap between the message body and the action buttons so every
     child button starts at the same Y. The lucide SVGs inside the
     buttons size via `width="1em"`, inheriting font-size. */
  .msg-actions{display:flex;gap:0.15em;align-items:center;margin-top:calc(0.3em + 2px)}
  .copy-btn{font-size:1rem;color:#6c757d;background:none;border:1px solid transparent;border-radius:4px;padding:5px;cursor:pointer;line-height:1.4;display:inline-flex;align-items:center}
  .copy-btn:hover{color:#1a1a2e;border-color:#cbd5e1}

  /* A Both-mode turn: the loop's reply and the plan mode's alternative as
     Response A and Response B, in an order set per pair. */
  .ab-pair{border:1px solid #e5e7eb;border-radius:10px;padding:0.5em 0.6em;margin:0.4em 0}
  .ab-cols{display:grid;grid-template-columns:1fr 1fr;gap:0.8em}
  @media (max-width: 900px){.ab-cols{grid-template-columns:1fr}}
  .ab-col{min-width:0}
  .ab-col > .msg{margin:0}
  .ab-head{font-size:0.78rem;color:#6b7280;text-transform:uppercase;letter-spacing:0.03em;margin:0 0 0.2em}
  .ab-head a{text-transform:none;letter-spacing:0;margin-left:0.4em}
  .ab-choice{display:flex;flex-wrap:wrap;gap:0.4em;align-items:center;margin-top:0.5em;font-size:0.85rem}
  .ab-choice button{border:1px solid #d1d5db;background:#fff;border-radius:6px;padding:3px 10px;cursor:pointer;font-size:0.85rem}
  .ab-choice button:hover{background:#f3f4f6}
  .ab-choice button.chosen{background:#e0e7ff;border-color:#818cf8}
  .ab-choice .ab-reveal{color:#6b7280;text-decoration:underline;cursor:pointer;background:none;border:none;padding:3px 4px}
  .ab-choice .ab-status{color:#6b7280}
  /* How long each took gives the arms away (the loop runs more calls), so
     the Worked-for line waits for the reveal. */
  .ab-pair:not(.ab-revealed) .reasoning-toggle{display:none}
  .fb-row{display:inline-flex;gap:0.15em}
  .fb-btn{font-size:1rem;color:#6c757d;background:none;border:1px solid transparent;border-radius:4px;padding:5px;cursor:pointer;line-height:1.4;display:inline-flex;align-items:center}
  .fb-btn:hover{color:#1a1a2e;border-color:#cbd5e1}
  .fb-btn.fb-selected-up{color:#15803d;border-color:#15803d}
  .fb-btn.fb-selected-down{color:#b91c1c;border-color:#b91c1c}
  .fb-btn:disabled{opacity:0.6;cursor:default}
  /* A reply's sources (meta.sources): a pill at the end of its action row,
     shown and hidden with the rest of the row, opening the Sources panel;
     outlined while the panel lists this reply. */
  .sources-btn{font-size:0.8rem;color:#495057;background:#f1f3f5;border:1px solid transparent;border-radius:999px;padding:3px 10px;margin-left:0.35em;cursor:pointer;display:inline-flex;align-items:center;gap:0.35em;line-height:1.4}
  .sources-btn:hover{color:#1a1a2e;border-color:#cbd5e1}
  .sources-btn.sources-shown{color:#2563eb;border-color:#2563eb}
  .sources-btn svg{display:block}
  .copy-btn svg, .fb-btn svg{display:block}
  /* Generation speed under a direct-chat reply; hover/focus opens the
     detailed stats popover (buildGenerationBadge). */
  .gen-badge{font-family:ui-monospace,monospace;font-size:0.8rem;color:#6c757d;padding:3px 8px;margin-left:0.3em;
             border:1px solid transparent;border-radius:999px;cursor:default;white-space:nowrap}
  .gen-badge:hover,.gen-badge:focus{color:#1a1a2e;border-color:#cbd5e1;outline:none}
  /* Same surface as .room-menu (the … menus), so it reads as one of them. */
  .gen-pop{position:fixed;z-index:1000;background:#fff;color:#333;border:1px solid #d1d5db;border-radius:8px;
           box-shadow:0 6px 18px rgba(0,0,0,0.14);padding:0.5em 0.85em;font-size:0.85rem;min-width:13em;
           font-family:system-ui,sans-serif}
  .gen-pop .row{display:flex;justify-content:space-between;gap:1.5em;line-height:1.7}
  .gen-pop .label{color:#6c757d}
  .gen-pop .value{font-family:ui-monospace,monospace;color:#1a1a2e}
  .gen-pop hr{border:none;border-top:1px solid #e5e7eb;margin:0.35em 0}

  .compose{display:flex;gap:0.5em;align-items:flex-end;padding:0.75em 1em;background:#fff;border-top:1px solid #e5e7eb}
  /* Auto-grows with content (see autoGrow): one line by default, up to 10 rows
     (line-height 1.4em + 0.5em*2 padding + 2px border, border-box), then scrolls. */
  .compose textarea{flex:1 1 auto;box-sizing:border-box;padding:0.5em;font-family:inherit;font-size:1rem;line-height:1.4;
                    border:1px solid #ccc;border-radius:6px;resize:none;overflow-y:auto;
                    min-height:calc(1.4em + 1em + 2px);max-height:calc(14em + 1em + 2px)}
  .compose button{padding:0.5em 1.2em;font-size:1rem;border:none;border-radius:6px;background:#2563eb;color:#fff;cursor:pointer}
  .compose button:hover{background:#1d4ed8}
  .compose button:disabled{background:#9db4e8;cursor:default}
  /* Stop: the composer's secondary button, shown only while a direct-room
     turn is in flight (syncStopButton). Grey so Send stays the primary. */
  .compose #stop-btn{background:#6b7280}
  .compose #stop-btn:hover{background:#4b5563}
  .compose #stop-btn:disabled{background:#b3b8c2}
  .compose #stop-btn[hidden]{display:none}

  /* Dictate: the mic between the textarea and Send. Quiet until used, so
     Send stays the primary; red and pulsing while it records, blue while the
     mic opens or the clip is transcribed. touch-action:none keeps a held
     finger from scrolling the page out from under the press. */
  .compose .dictate-wrap{position:relative;display:flex}
  .compose #dictate-btn{background:none;color:#6b7280;padding:0.45em;font-size:1.2rem;display:inline-flex;
                        align-items:center;justify-content:center;touch-action:none;user-select:none;-webkit-user-select:none}
  .compose #dictate-btn:hover{background:#eef0f6;color:#1a1a2e}
  .compose #dictate-btn.busy{background:none;color:#2563eb;cursor:progress}
  .compose #dictate-btn.busy svg{animation:dictate-busy 0.9s ease-in-out infinite}
  .compose #dictate-btn.recording{background:#dc2626;color:#fff;animation:dictate-pulse 1.2s ease-out infinite}
  @keyframes dictate-pulse{0%{box-shadow:0 0 0 0 rgba(220,38,38,0.5)}100%{box-shadow:0 0 0 9px rgba(220,38,38,0)}}
  @keyframes dictate-busy{0%,100%{opacity:1}50%{opacity:0.35}}
  .dictate-tip{position:absolute;bottom:calc(100% + 8px);right:0;white-space:nowrap;background:#1f2937;color:#fff;
               border-radius:8px;padding:0.5em 0.75em;font-size:0.85rem;line-height:1.4;pointer-events:none;
               opacity:0;transition:opacity 0.12s;z-index:20;box-shadow:0 6px 18px rgba(0,0,0,0.18)}
  .dictate-tip small{display:block;color:#9ca3af;font-size:0.78rem}
  .dictate-wrap:hover .dictate-tip,#dictate-btn:focus-visible + .dictate-tip,
  #dictate-btn.recording + .dictate-tip,#dictate-btn.busy + .dictate-tip{opacity:1}
  /* The open settings menu sits where the tooltip would. */
  body:has(.dictate-menu:not([hidden])) .dictate-tip{opacity:0}
  .dictate-menu{min-width:230px;max-width:340px}
  .dictate-menu .menu-head{font-size:0.75rem;color:#6b7280;padding:0.45em 0.6em 0.15em}
  .dictate-menu hr{border:none;border-top:1px solid #e5e7eb;margin:0.25em 0;width:100%}
  .dictate-menu .item{display:flex;justify-content:space-between;align-items:center;gap:1.2em}
  .dictate-menu .item .name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .dictate-menu .item .mark{color:#2563eb;flex:0 0 1em;text-align:right}
  .dictate-menu .item:disabled{color:#9ca3af;cursor:default;background:none}
  .dictate-menu .item .note{color:#b45309}
  .dictate-menu .item .model{color:#6b7280}

  /* Folder-contents table (shown in room-main instead of a chat). The chat-log
     and compose set display:flex at class specificity, which beats the UA
     [hidden]{display:none}, so the hidden attribute needs explicit rules to
     actually hide them when the folder table takes over the pane. */
  .chat-log[hidden]{display:none}
  .compose[hidden]{display:none}
  .folder-detail{flex:1 1 auto;overflow:auto;padding:1em}
  .folder-detail h2{margin:0 0 0.8em;font-size:1.1rem;color:#1a1a2e}
  .folder-detail table{width:100%;border-collapse:collapse;font-size:0.9rem}
  .folder-detail th,.folder-detail td{text-align:left;padding:0.45em 0.7em;border-bottom:1px solid #eee;vertical-align:top}
  .folder-detail th{color:#6b7280;font-weight:600;font-size:0.8rem;text-transform:uppercase;letter-spacing:0.03em}
  .folder-detail td.fd-num{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
  .folder-detail td.fd-time{white-space:nowrap;font-variant-numeric:tabular-nums}
  .folder-detail .fd-name{white-space:nowrap}
  .folder-detail .fd-icon{color:#6b7280;margin-right:0.3em}
  .folder-detail a.fd-details{color:#2563eb;cursor:pointer;text-decoration:none}
  .folder-detail a.fd-details:hover{text-decoration:underline}
  .folder-detail .fd-empty{color:#888;font-style:italic}
  /* Transient bottom-right toast (e.g. "Room id copied: …"), matching /cron,
     /kanban and /memory. */
  .chat-toast{position:fixed;bottom:18px;right:18px;max-width:380px;background:#1f2937;color:#fff;
    padding:10px 14px;border-radius:8px;font-size:0.9rem;box-shadow:0 4px 14px rgba(0,0,0,0.3);
    z-index:2000;opacity:0;transition:opacity .25s;pointer-events:none}
  .chat-toast.show{opacity:1}
  /* Write-proposal card (confirm/reject) */
  .write-proposal{margin-top:.4rem;padding:.4rem .6rem;border:1px solid #d1d5db;
    border-radius:6px;display:flex;gap:.5rem;align-items:center;flex-wrap:wrap}
  .write-proposal .wp-cap{font-weight:600}
  .write-proposal button{cursor:pointer}
  .write-proposal .wp-confirm{background:#2563eb;color:#fff;border:none;
    border-radius:4px;padding:.2rem .6rem}
  .write-proposal .wp-reject{background:#fff;color:#b91c1c;border:1px solid #b91c1c;
    border-radius:4px;padding:.2rem .6rem}
  .write-proposal .wp-completed{color:#15803d}
  .write-proposal .wp-rejected{color:#b91c1c}
  .write-proposal .wp-failed{color:#b45309}
  .write-proposal .wp-step{margin-left:auto;font-size:.85em}
  .write-proposal .wp-result-link{margin-left:.6rem;font-size:.85em}
  .write-proposal .wp-result{flex-basis:100%;font-size:.85em}
</style>
{% include "_nav.html" %}
<style>.pp-nav{margin-bottom:0}</style>
<div class="chat-split">
  <div class="rooms">
    <div class="rooms-head">
      <span>
        <button class="new-folder-btn" id="new-folder-btn" type="button">+ Folder</button>
        <button class="new-room-btn" id="new-room-btn" type="button">+ New chat</button>
      </span>
    </div>
    <div id="rooms"></div>
    <div class="chat-root-drop" id="chat-root-drop">Move to top level</div>
  </div>
  <div class="room-main">
    <div class="chat-log" id="chat-log"></div>
    <div class="folder-detail" id="folder-detail" hidden>
      <h2 id="folder-detail-title"></h2>
      <table>
        <thead>
          <tr><th>Name</th><th>Agents</th><th class="fd-num">Messages</th><th>Last message</th><th></th></tr>
        </thead>
        <tbody id="folder-detail-rows"></tbody>
      </table>
    </div>
    <form class="compose" id="compose" onsubmit="return false;">
      <textarea id="msg-input" rows="1" placeholder="Write a message…  (Enter to send, Shift+Enter for newline)"></textarea>
      <span class="dictate-wrap">
        <button type="button" id="dictate-btn" aria-label="Dictate" aria-haspopup="menu"><svg xmlns="http://www.w3.org/2000/svg" width="1em" height="1em" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19v3"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><rect x="9" y="2" width="6" height="13" rx="3"/></svg></button>
        <span class="dictate-tip" role="tooltip"><span id="dictate-tip-main"></span><small>Right-click for microphone and language</small></span>
      </span>
      <button type="button" id="stop-btn" hidden>⏹ Stop</button>
      <button type="submit">Send</button>
    </form>
  </div>
  <div class="ui-modal-backdrop" id="ui-modal-backdrop" hidden></div>

  <div class="ui-modal" id="chat-folder-modal" hidden>
    <h3 id="chat-folder-title">New folder</h3>
    <input type="text" id="chat-folder-input" placeholder="Folder name" autocomplete="off">
    <div class="modal-actions">
      <button type="button" class="btn-cancel" id="chat-folder-cancel">Cancel</button>
      <button type="button" class="btn-primary" id="chat-folder-create" disabled>Create</button>
    </div>
  </div>

  <div class="ui-modal" id="chat-rename-modal" hidden>
    <h3>Rename room</h3>
    <input type="text" id="chat-rename-input" autocomplete="off">
    <div class="modal-actions">
      <button type="button" class="btn-cancel" id="chat-rename-cancel">Cancel</button>
      <button type="button" class="btn-primary" id="chat-rename-confirm" disabled>Rename</button>
    </div>
  </div>

  <div class="ui-modal" id="chat-delete-modal" hidden>
    <h3 id="chat-delete-title">Delete</h3>
    <p id="chat-delete-msg"></p>
    <p style="margin-bottom:0.3em">Type <strong id="chat-delete-name"></strong> to confirm:</p>
    <input type="text" id="chat-delete-input" autocomplete="off">
    <div class="modal-actions">
      <button type="button" class="btn-cancel" id="chat-delete-cancel">Cancel</button>
      <button type="button" class="btn-danger" id="chat-delete-confirm" disabled>Delete</button>
    </div>
  </div>

  <div class="ui-modal" id="chat-room-modal" hidden>
    <h3 id="chat-room-title">New chat</h3>
    <input type="text" id="chat-room-input" placeholder="Room name" autocomplete="off">
    <div class="room-type-choices">
      <label><input type="radio" name="chat-room-type" value="assistant" checked> Assistant</label>
      <label><input type="radio" name="chat-room-type" value="direct"> Direct</label>
      <label><input type="radio" name="chat-room-type" value="agents"> Group chat</label>
    </div>
    <div class="room-persona" id="chat-room-persona"></div>
    <div class="agents" id="chat-room-agents">
      <span class="lbl">Add agents</span>
      <div id="agent-list"></div>
    </div>
    <div class="modal-actions">
      <button type="button" class="btn-cancel" id="chat-room-cancel">Cancel</button>
      <button type="button" class="btn-primary" id="chat-room-create" disabled>Create</button>
    </div>
  </div>

  <div class="ui-modal" id="chat-prompt-modal" hidden>
    <h3>Choose system prompt</h3>
    <div class="prompt-pick-tree" id="chat-prompt-tree"></div>
    <p class="prompt-pick-hint">Stored prompts are managed on the
      <a href="/prompt" target="_blank">Prompt</a> page. Click one to link it
      to this chat; its current content is used from the next reply on.</p>
    <div class="modal-actions">
      <button type="button" class="btn-cancel" id="chat-prompt-cancel">Cancel</button>
    </div>
  </div>

  <div class="ui-modal" id="chat-persona-modal" hidden>
    <h3>Choose persona</h3>
    <div class="prompt-pick-tree" id="chat-persona-tree"></div>
    <p class="prompt-pick-hint">Personas are managed on the
      <a href="/persona" target="_blank">Persona</a> page. Click one to link it
      to this room; the assistant speaks with its current text from the next
      reply on.</p>
    <div class="modal-actions">
      <button type="button" class="btn-cancel" id="chat-persona-cancel">Cancel</button>
    </div>
  </div>

  <div class="ui-modal" id="chat-persona-version-modal" hidden>
    <h3>Pin to a version</h3>
    <div class="prompt-pick-tree" id="chat-persona-version-list"></div>
    <p class="prompt-pick-hint">Pinning stops this room following later edits
      to the persona. Release it with &ldquo;Follow newest&rdquo;.</p>
    <div class="modal-actions">
      <button type="button" class="btn-cancel" id="chat-persona-version-cancel">Cancel</button>
    </div>
  </div>

  <div class="room-sidebar">
    <select id="sidebar-mode" class="sidebar-mode" title="Which panel the sidebar shows">
      <option value="members">Members</option>
      <option value="stats">Stats</option>
      <option value="settings">Settings</option>
      <option value="bridge">Bridge</option>
      <option value="history">History</option>
      <option value="sources">Sources</option>
      <option value="context">Context</option>
      <option value="export">Export</option>
    </select>
    <div id="room-sidebar"></div>
  </div>
</div>
<div id="chat-toast" class="chat-toast"></div>

<!-- Client-side markdown (marked) + sanitize (DOMPurify) + JSON syntax highlighting (highlight.js). -->
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@highlightjs/cdn-assets@11.9.0/styles/github.min.css">
<script src="https://cdn.jsdelivr.net/npm/marked@12.0.2/marked.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/dompurify@3.1.6/dist/purify.min.js"></script>
<script src="/static/markdown-tags.js"></script>
<script src="https://cdn.jsdelivr.net/npm/@highlightjs/cdn-assets@11.9.0/highlight.min.js"></script>
<script>
const roomsEl = document.getElementById('rooms');
const log = document.getElementById('chat-log');
const sidebarEl = document.getElementById('room-sidebar');
const sidebarModeSel = document.getElementById('sidebar-mode');
const splitEl = document.querySelector('.chat-split');
const form = document.getElementById('compose');
const input = document.getElementById('msg-input');
const stopBtn = document.getElementById('stop-btn');
const newRoomBtn = document.getElementById('new-room-btn');
const agentListEl = document.getElementById('agent-list');

// Lucide icons (https://lucide.dev/) — inline SVG so `stroke="currentColor"`
// inherits the button's text color, and width/height in em scales with
// the button's font-size. These are the upstream icons verbatim.
const LUCIDE_COPY_SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="1em" height="1em" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg>';
const LUCIDE_CHECK_SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="1em" height="1em" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg>';
const LUCIDE_THUMBS_UP_SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="1em" height="1em" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z"/><path d="M7 10v12"/></svg>';
const LUCIDE_THUMBS_DOWN_SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="1em" height="1em" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z"/><path d="M17 14V2"/></svg>';
const LUCIDE_MORE_HORIZONTAL_SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="1em" height="1em" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/></svg>';
const LUCIDE_PENCIL_SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="1em" height="1em" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z"/><path d="m15 5 4 4"/></svg>';
const LUCIDE_LINK_SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="1em" height="1em" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>';
const LUCIDE_TRASH_SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="1em" height="1em" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/><line x1="10" x2="10" y1="11" y2="17"/><line x1="14" x2="14" y1="11" y2="17"/></svg>';
const CHAT_ICON_FOLDER = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/></svg>';
const CHAT_ICON_FOLDER_OPEN = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 14 1.45-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.55 6a2 2 0 0 1-1.94 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.93a2 2 0 0 1 1.66.9l.82 1.2a2 2 0 0 0 1.66.9H18a2 2 0 0 1 2 2v2"/></svg>';

let rooms = [];                 // [{uuid, name, member_count, last_message_id, room_type, model_uuid}]
let folders = [];               // [{id, name, parentId}]
let treeVersion = null;         // optimistic-concurrency token from /chat/api/tree
let chatDefaultModel = null;    // global chat.default_model uuid (rooms without a model use it)
let dragNode = null;            // {type:'folder'|'room', id} during a drag
const FOLDER_EXPAND_KEY = 'chat.expandedFolders';
let expandedFolders = {};       // folderId -> false when collapsed (default expanded)
try {
  const saved = JSON.parse(localStorage.getItem(FOLDER_EXPAND_KEY) || '{}');
  if (saved && typeof saved === 'object') expandedFolders = saved;
} catch (e) {}
function saveExpandState(){
  try { localStorage.setItem(FOLDER_EXPAND_KEY, JSON.stringify(expandedFolders)); } catch (e) {}
}
function folderById(id){ return folders.find(f => f.id === id) || null; }
function childFolders(parentId){ return folders.filter(f => (f.parentId || null) === parentId); }
// Root level also surfaces a room whose folderId names a folder that isn't in
// `folders` (e.g. the folder was deleted via the admin, orphaning the row). The
// server rejects it in every tree save, so if it stayed invisible here the
// operator could never reach it to move or delete it and every structural edit
// would 400 forever (notes/ui-tree-persistence.md).
function roomsInFolder(id){
  const target = id || null;
  if (target === null){
    return rooms.filter(r => {
      const fid = r.folderId || null;
      return fid === null || !folderById(fid);
    });
  }
  return rooms.filter(r => (r.folderId || null) === target);
}
// The top-most room in left-panel render order: depth-first, subfolders before
// rooms (mirrors renderRooms). Used as the default selection — NOT rooms[0],
// which is global position order and can sit below entire folders in the tree.
function firstRoomInTree(parentId){
  parentId = parentId || null;
  for (const f of childFolders(parentId)){
    const r = firstRoomInTree(f.id);
    if (r) return r;
  }
  const rs = roomsInFolder(parentId);
  return rs.length ? rs[0].uuid : null;
}
function isExpanded(id){ return expandedFolders[id] !== false; }
let currentRoom = null;         // uuid of the open room
let selectedFolder = null;      // folder id whose contents table is shown (null = none)
let roomDetailsMap = new Map(); // room uuid -> {agents, message_count, last_message_at}
let lastId = 0;                 // highest message id rendered in currentRoom
let renderedIds = new Set();    // message ids already in the log (dedup)
let streamingBase = {};         // message id -> last full row dict (for live in-place updates)
// The open room's history pages (/pages, db.room_message_pages): oldest first,
// cut back from the newest row so the newest page is always full. The log
// shows one page; currentPageNo is which. Only the newest page is live — an
// older page is history, and rows arriving meanwhile wait on the newest.
let roomPages = [];
let currentPageNo = 0;
// Set while a batch of rows is being appended, so the per-row bookkeeping
// that scans the whole log runs once per batch instead of once per row.
let bulkAppending = false;
let expandedSections = new Set(); // collapsible-row ids (thinking/debug) the user expanded
let collapsedSections = new Set(); // working-bubble ids the user closed (they start open)
const unread = {};              // room uuid -> unread count (rooms not open)
let deferredDeletedMessageIds = new Set();
let agentsLoaded = false;
// The sidebar is always shown beside an open room; what it remembers is WHICH
// panel was last used. Visiting a room where that panel doesn't apply shows
// another one (effectiveSidebarMode) without losing the choice.
const SIDEBAR_MODE_KEY = 'chat.sidebarMode';
let sidebarMode = 'members';    // 'members' | 'stats' | 'settings' | 'bridge' | 'history' | 'sources' | 'context' | 'export'
// The reply the Sources panel lists, by message uuid: set by its pill, cleared
// on a room switch. null lists the newest reply in view that has sources.
let sourcesMessageUuid = null;
// Which of that reply's items the panel lists: 'all' | 'used' | 'unused'.
const SOURCES_FILTER_KEY = 'chat_sources_filter';
let sourcesFilter = 'all';
try {
  const savedFilter = localStorage.getItem(SOURCES_FILTER_KEY);
  if (savedFilter === 'used' || savedFilter === 'unused') sourcesFilter = savedFilter;
} catch (e) {}
try {
  const saved = localStorage.getItem(SIDEBAR_MODE_KEY);
  if (saved === 'members' || saved === 'stats' || saved === 'settings'
      || saved === 'bridge' || saved === 'history' || saved === 'sources'
      || saved === 'context' || saved === 'export'){
    sidebarMode = saved;
  }
} catch (e) {}
syncSidebarModeOptions();

// --- when a message was written -------------------------------------------
//
// A row's own stamp is the clock alone ("16:58"): in a log read top to bottom
// the date is the same for screens at a time, so repeating it on every line is
// noise. The date is carried once instead, by a divider above the first
// message of each day, and in full by the stamp's hover title.
//
// Everything here reads `created_at` (tz-aware, unrounded) rather than the
// server's pre-rounded `timestamp` string, because the title needs seconds and
// sub-second digits that the rounded form has already thrown away. `timestamp`
// stays the fallback for a row whose `created_at` is missing or unparseable.
function messageDate(m){
  const d = new Date(m.created_at || '');
  return isNaN(d.getTime()) ? null : d;
}
function pad2(n){ return (n < 10 ? '0' : '') + n; }

// The local day a row belongs to, as a YYYY-MM-DD key. Dividers are placed by
// comparing these keys, never Date objects — two instants in the same day are
// not equal, their keys are.
function messageDayKey(m){
  const d = messageDate(m);
  if (!d) return (m.timestamp || '').slice(0, 10);
  return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
}

// "2026 August 30". Year first so the ordering is unambiguous in any locale,
// but the month NAME comes from the browser's locale rather than a hardcoded
// table of English months.
function formatDayLabel(d){
  return d.getFullYear() + ' '
    + d.toLocaleDateString(undefined, {month: 'long'}) + ' ' + d.getDate();
}

// What the row shows: the clock, nothing else.
function formatClock(m){
  const d = messageDate(m);
  if (!d) return (m.timestamp || '').slice(11) || (m.timestamp || '');
  return pad2(d.getHours()) + ':' + pad2(d.getMinutes());
}

// What hovering the row's stamp shows: the full date, seconds, and two digits
// of the millisecond field — enough to order two rows written in the same
// minute, which the visible clock alone cannot do.
function formatFullStamp(m){
  const d = messageDate(m);
  if (!d) return m.timestamp || '';
  return messageDayKey(m) + ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes())
    + ':' + pad2(d.getSeconds()) + '.' + pad2(Math.floor(d.getMilliseconds() / 10));
}

function makeDaySeparator(dayKey, label){
  const el = document.createElement('div');
  el.className = 'day-sep';
  el.dataset.day = dayKey;
  const span = document.createElement('span');
  span.textContent = label;
  el.appendChild(span);
  return el;
}

// The day of the last message in the log. Walks back from the end rather than
// querying the whole log: after an append the newest message is the last
// element, or one hop behind a divider, so this is O(1) in practice.
function lastRenderedDay(){
  for (let el = log.lastElementChild; el; el = el.previousElementSibling){
    if (el.classList.contains('msg')) return el.dataset.day || null;
  }
  return null;
}

// Append a built row, preceded by its day divider when it opens a new date.
// Every path that adds a message to the log goes through here, so a divider
// can never be missed for a row that arrived by SSE rather than initial load.
function appendMessageNode(node, m){
  const day = node.dataset.day;
  if (day && day !== lastRenderedDay()){
    const d = messageDate(m);
    log.appendChild(makeDaySeparator(day, d ? formatDayLabel(d) : day));
  }
  log.appendChild(node);
  if (bulkAppending) return;  // appendMessages syncs once for the batch
  syncStopButton();
  syncReasoningRows();
}

// A divider earns its place only while a message of its day follows it and
// none precedes it. Removing rows can strand one — a progress bubble is
// deleted when the real reply lands, and it may have been the only message of
// its day — so re-check the whole log after any removal.
function pruneDaySeparators(){
  let shownDay = null;
  Array.from(log.children).forEach((el) => {
    if (el.classList.contains('msg')){ shownDay = el.dataset.day || shownDay; return; }
    if (!el.classList.contains('day-sep')) return;
    let next = el.nextElementSibling;
    while (next && !next.classList.contains('msg')) next = next.nextElementSibling;
    const heads = !!next && next.dataset.day === el.dataset.day
      && shownDay !== el.dataset.day;
    if (!heads) el.remove();
  });
}

// Append a message unless it's already rendered. A message can arrive via two
// racing paths (the post's own fetchNew and the SSE push), so dedup by id
// rather than relying on the `after` cursor being current.
function appendMessage(m){
  if (renderedIds.has(m.id)) return;
  renderedIds.add(m.id);
  if (m.kind === 'alternative') placeAlternative(m);
  else appendMessageNode(makeMessage(m), m);
  lastId = Math.max(lastId, m.id);
}

// --- Both mode: Response A and Response B -----------------------------------
// The plan mode's answer arrives as an "alternative" row naming the loop reply
// it answers beside (meta.alternative_of). The two are folded into one block,
// Response A and Response B, in an order fixed per pair by the loop reply's
// uuid, so a reload shows the same order. The arms stay unnamed until the
// operator chooses, or asks to reveal them.
const AB_CHOICES = [['a', 'A is better'], ['b', 'B is better'], ['tie', 'Tie'], ['both_bad', 'Both bad']];

function abLoopFirst(loopUuid){
  const hex = String(loopUuid || '').replace(/-/g, '');
  return parseInt(hex.slice(-2) || '0', 16) % 2 === 0;
}

function abRunLink(m){
  const run = (m.meta || {}).assistant_run_uuid;
  if (!run) return null;
  const a = document.createElement('a');
  a.href = '/assistant?id=' + encodeURIComponent(run);
  a.target = '_blank';
  a.rel = 'noopener';
  a.textContent = 'run';
  a.title = 'Open the run behind this answer on /assistant';
  return a;
}

function placeAlternative(m){
  const meta = m.meta || {};
  const altNode = makeMessage(Object.assign({}, m, {kind: 'message'}));
  altNode.dataset.kind = 'alternative';
  const fb = altNode.querySelector('.fb-row');
  if (fb) fb.remove();  // thumbs rate conversation replies; this pair has its own buttons
  const loopNode = meta.alternative_of
    ? log.querySelector('.msg[data-uuid="' + meta.alternative_of + '"]') : null;
  if (!loopNode){
    // The loop reply is not on this page (an older page, or deleted).
    appendMessageNode(altNode, m);
    return;
  }
  const pinned = isNearBottom();
  const loopRow = loopNode._row || {uuid: meta.alternative_of, meta: {}};
  const loopFirst = abLoopFirst(meta.alternative_of);
  const pair = document.createElement('div');
  pair.className = 'msg ab-pair';
  pair.dataset.day = loopNode.dataset.day || '';
  pair.dataset.kind = 'message';
  pair.dataset.sender = loopNode.dataset.sender || '';
  pair.dataset.senderType = loopNode.dataset.senderType || '';
  loopNode.replaceWith(pair);
  const cols = document.createElement('div');
  cols.className = 'ab-cols';
  pair.appendChild(cols);
  const sides = loopFirst
    ? [['loop', loopNode, loopRow], ['plan', altNode, m]]
    : [['plan', altNode, m], ['loop', loopNode, loopRow]];
  const heads = [];
  sides.forEach(([arm, node, row], i) => {
    const col = document.createElement('div');
    col.className = 'ab-col';
    const head = document.createElement('div');
    head.className = 'ab-head';
    head.textContent = 'Response ' + (i === 0 ? 'A' : 'B');
    heads.push([head, arm, row, i === 0 ? 'A' : 'B']);
    col.append(head, node);
    cols.appendChild(col);
  });
  const shownFirst = loopFirst ? 'loop' : 'plan';
  const bar = document.createElement('div');
  bar.className = 'ab-choice';
  const status = document.createElement('span');
  status.className = 'ab-status';
  const buttons = {};
  const reveal = () => {
    pair.classList.add('ab-revealed');
    heads.forEach(([head, arm, row, letter]) => {
      head.textContent = 'Response ' + letter + ': ' + (arm === 'loop' ? 'Loop' : 'Plan');
      const link = abRunLink(row);
      if (link) head.appendChild(link);
    });
    revealBtn.remove();
  };
  const show = (choice) => {
    Object.entries(buttons).forEach(([k, b]) => b.classList.toggle('chosen', k === choice));
    status.textContent = choice ? 'Saved.' : '';
    if (choice) reveal();
  };
  // A choice is stored by arm; the buttons speak in letters.
  const toArm = (key) => key === 'a' ? shownFirst
    : key === 'b' ? (shownFirst === 'loop' ? 'plan' : 'loop') : key;
  const toKey = (choice) => choice === shownFirst ? 'a'
    : (choice === 'loop' || choice === 'plan') ? 'b' : choice;
  AB_CHOICES.forEach(([key, label]) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = label;
    b.addEventListener('click', async () => {
      try {
        await postJSON('/chat/api/messages/' + encodeURIComponent(m.uuid) + '/preference',
          {choice: toArm(key), shown_first: shownFirst});
        show(key);
      } catch (e) {
        status.textContent = 'Could not save: ' + e.message;
      }
    });
    buttons[key] = b;
    bar.appendChild(b);
  });
  const revealBtn = document.createElement('button');
  revealBtn.type = 'button';
  revealBtn.className = 'ab-reveal';
  revealBtn.textContent = 'Reveal';
  revealBtn.title = 'Show which answer is the loop and which the plan, without choosing';
  revealBtn.addEventListener('click', reveal);
  bar.append(revealBtn, status);
  pair.appendChild(bar);
  if (meta.preference) { show(toKey(meta.preference)); status.textContent = ''; }
  if (pinned) log.scrollTop = log.scrollHeight;
}

// Append a batch of rows (a page, or what arrived since the cursor). The
// pairing of reasoning rows with replies scans the whole log, so it runs once
// here rather than after each row — per row it made a long room quadratic.
function appendMessages(msgs){
  bulkAppending = true;
  try { msgs.forEach(appendMessage); }
  finally { bulkAppending = false; }
  syncStopButton();
  syncReasoningRows();
}

function removeDeletedMessages(ids){
  ids.forEach((id) => {
    const node = log.querySelector('[data-message-id="' + id + '"]');
    if (node) node.remove();
    renderedIds.delete(id);
  });
  pruneDaySeparators();
  syncStopButton();
  syncReasoningRows();
}

// How close to the bottom still counts as "following the conversation". This
// is the pivot for every live update: inside it, new rows scroll into view;
// outside it, the reader is looking at something and nothing may move. A few
// lines of slack, so resting a scroll a hair off the end still follows.
const FOLLOW_THRESHOLD_PX = 80;

function isNearBottom(){
  return log.scrollHeight - log.scrollTop - log.clientHeight < FOLLOW_THRESHOLD_PX;
}

// Pin the log to its newest message. Sets the scroll now AND again on the next
// frame: opening the room can resize the log a beat later (the sidebar toggling
// narrows it and rewraps text taller, images finishing load, etc.), and a
// single post-append scroll would land a line short of the true bottom.
function scrollLogToBottom(){
  log.scrollTop = log.scrollHeight;
  requestAnimationFrame(() => { log.scrollTop = log.scrollHeight; });
}

// Insert a message node, or update it in place if its id is already shown.
// Used for live streaming updates (the same row's text grows over time).
//
// A streaming row re-arrives about every 150 milliseconds (the writer's flush
// throttle, chat/streaming.py) with nothing new but text, so the cheap-looking
// "rebuild the node" costs more than it looks: it destroys the very button the
// operator is pressing. A click only fires when its mousedown and its mouseup
// land on the SAME element, so every press that straddles a flush is swallowed
// — which is why "Expand to view thoughts" did nothing until the model stopped
// thinking. So while a row streams and its shape is unchanged, refresh the text
// alone: the buttons, their listeners, and any text the operator selected all
// survive. Only streaming rows take that path — a settled row is rebuilt, which
// is what discards the edit textarea startEditMessage leaves in the node.
function upsertMessage(m){
  const existing = log.querySelector('[data-message-id="' + m.id + '"]');
  if (!existing && !onNewestPage()) return;  // a new row belongs to the newest page
  const pinned = isNearBottom();
  if (existing && m.streaming && existing.dataset.renderKey === messageRenderKey(m)){
    existing._row = m;  // what the copy button reads, so it copies live text
    fillMessageBody(existing.querySelector('.msg-text'), m);
    if (pinned) log.scrollTop = log.scrollHeight;
    return;
  }
  if (m.kind === 'alternative'){
    if (!existing){
      renderedIds.add(m.id);
      lastId = Math.max(lastId, m.id);
      placeAlternative(m);
    }
    return;
  }
  const node = makeMessage(m);
  if (existing){
    existing.replaceWith(node);
    syncStopButton();  // a row settling is how a turn ends on screen
    syncReasoningRows();
  } else {
    renderedIds.add(m.id);
    lastId = Math.max(lastId, m.id);
    appendMessageNode(node, m);
  }
  if (pinned) log.scrollTop = log.scrollHeight;
}

// ---- Stop button ----
// Whether the open direct room has a turn in flight is read off the log
// itself rather than tracked as a flag: the working bubble (a progress row)
// or a row still streaming means the responder is busy. Every path that
// changes the log calls syncStopButton, so the button can never outlive
// the turn or miss one that arrived by push. Agents rooms never show it.
let stopPending = false;   // POST /stop sent; its effect not yet on screen
function turnInFlight(){
  if (!currentRoomIsDirect()) return false;
  return !!log.querySelector('.msg[data-kind="progress"], .msg.msg-streaming');
}
function syncStopButton(){
  const busy = turnInFlight();
  if (!busy) stopPending = false;
  stopBtn.hidden = !busy;
  stopBtn.disabled = stopPending;
  stopBtn.textContent = stopPending ? 'Stopping…' : '⏹ Stop';
}
// Abandon the turn: queued items are dropped and the worker on the room
// cuts its stream (the notice it posts, and the rows settling, are what
// clear the button). The label holds 'Stopping…' until then. When no
// worker was on the room the API settles it itself; fetch so that notice
// shows without waiting on the stream.
async function stopTurn(){
  if (!currentRoom || stopPending) return;
  const room = currentRoom;
  stopPending = true;
  syncStopButton();
  try {
    await postJSON('/chat/api/rooms/' + room + '/stop', {});
  } catch (e) {
    stopPending = false;
    syncStopButton();
    chatToast('Could not stop: ' + e.message);
    return;
  }
  await fetchNew(room);
  input.focus();
}
stopBtn.addEventListener('click', stopTurn);

// Handle a streaming NOTIFY ({message_id, kind, streaming, text?}): grow the
// thinking/answer bubble in place. The notify inlines `text` when small; when
// it's absent (first sighting, or text too large to inline) we fetch the
// authoritative row by id. Keeps a base dict per id so subsequent inlined
// updates need no HTTP.
async function applyStreamingUpdate(d){
  let base = streamingBase[d.message_id];
  if (!base || d.text === undefined){
    let m;
    try { m = await getJSON('/chat/api/rooms/' + d.room_uuid + '/messages/' + d.message_id); }
    catch (_) { return; }
    if (d.room_uuid !== currentRoom) return;
    base = m;
  } else {
    base = Object.assign({}, base, {text: d.text, streaming: d.streaming, kind: d.kind});
  }
  streamingBase[d.message_id] = base;
  upsertMessage(base);
  if (!base.streaming) delete streamingBase[d.message_id];
}

// A failed request says who failed it. Rainbox marks every response with
// X-Rainbox; anything else answering on this port (macOS AirPlay Receiver
// answers an empty 403 while Rainbox restarts) is named by its Server header.
async function rainboxFetch(url, opts){
  let r;
  try { r = await fetch(url, opts); }
  catch (e) { throw new Error('Rainbox is not answering. It may be restarting'); }
  if (r.ok) return r;
  if (r.headers.get('X-Rainbox')) throw new Error(url + ' -> ' + r.status);
  const who = r.headers.get('Server') || 'another server';
  throw new Error('Rainbox is not answering; ' + who + ' replied ' + r.status
                  + ' on this port instead. Rainbox may be restarting');
}
async function getJSON(url){
  return (await rainboxFetch(url)).json();
}
async function postJSON(url, body){
  const r = await rainboxFetch(url, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
  });
  return r.json();
}
async function putJSON(url, body){
  const r = await rainboxFetch(url, {
    method: 'PUT',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
  });
  return r.json();
}
// The open room's row from the tree payload (carries room_type + model_uuid).
function currentRoomObj(){
  return rooms.find(r => r.uuid === currentRoom) || null;
}
function currentRoomIsDirect(){
  const r = currentRoomObj();
  return !!(r && r.room_type === 'direct');
}
// A group chat is stored as room_type 'agents': the only type whose members
// the operator picks, so the only one with a Members panel.
function currentRoomIsGroup(){
  const r = currentRoomObj();
  return !!(r && r.room_type === 'agents');
}

// One person talking to one model: every direct and assistant room, and a
// group room whose only member besides the person is a single agent. Those read as a
// text-message thread (the one-to-one CSS); a group room keeps the
// name-on-every-row transcript, since there the speaker isn't implied.
function isOneToOneRoom(){
  const r = currentRoomObj();
  return !!r && (r.room_type === 'direct' || r.room_type === 'assistant'
                 || r.member_count === 2);
}
function syncRoomLayout(){
  const oneToOne = isOneToOneRoom();
  log.classList.toggle('one-to-one', oneToOne);
  form.classList.toggle('one-to-one', oneToOne);  // the composer joins the reading column
}

// Send an up/down rating on a single agent message. The button row's data
// attributes carry the message uuid and the current selection. Disables
// both buttons during the request to prevent double-post; on success, the
// chosen button gets a `.fb-selected-up` or `.fb-selected-down` class.
async function ppPostFeedback(rowEl, rating){
  const messageUuid = rowEl.dataset.messageUuid;
  const buttons = rowEl.querySelectorAll('.fb-btn');
  buttons.forEach(b => b.disabled = true);
  try {
    const resp = await fetch('/chat/api/messages/' + messageUuid + '/feedback', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({rating: rating, comment: ''}),
    });
    if (!resp.ok) throw new Error('feedback ' + resp.status);
    // Clear any prior selection, then mark the new one.
    const upBtn = rowEl.querySelector('.fb-btn[data-fb=up]');
    const dnBtn = rowEl.querySelector('.fb-btn[data-fb=down]');
    if (upBtn) upBtn.classList.remove('fb-selected-up');
    if (dnBtn) dnBtn.classList.remove('fb-selected-down');
    const sel = rating === 'upvote' ? upBtn : dnBtn;
    if (sel) sel.classList.add(rating === 'upvote' ? 'fb-selected-up' : 'fb-selected-down');
  } catch (e) {
    alert('Feedback failed: ' + e.message);
  } finally {
    buttons.forEach(b => b.disabled = false);
  }
}

// Render markdown to sanitized HTML. DOMPurify strips dangerous markup
// (scripts, event handlers, etc.) so message text can't inject. Falls back to
// plain escaped text if the CDN libs failed to load.
let markdownTagsInstalled = false;
function renderMarkdown(src){
  if (window.marked && window.DOMPurify){
    // A tag that is not formatting HTML (<hello>, <thinking>) is shown as
    // text instead of vanishing — see static/markdown-tags.js.
    if (!markdownTagsInstalled && window.markdownTags){
      window.markdownTags.installTagEscaping(marked, { breaks: true, gfm: true });
      markdownTagsInstalled = true;
    }
    // breaks:true — a single newline is a hard line break (chat/GFM style), so a
    // typed message renders with the same line breaks the operator entered.
    // Without it marked collapses a single newline to a space (only a blank
    // line would break), so multi-line input looked joined together.
    return DOMPurify.sanitize(marked.parse(src, { breaks: true, gfm: true }));
  }
  const tmp = document.createElement('div');
  tmp.textContent = src;
  return tmp.innerHTML;
}

// Copy through the legacy selection path, and report whether the browser
// actually did it. A `true` from document.execCommand is not proof of a copy:
// the call can be proxied by an extension that returns true and never touches
// the clipboard. The browser's own `copy` event is the proof — it fires only
// when the copy really happens — so this listens for it and reports what it
// saw. Returns 'ok', 'blocked' (claimed success, nothing copied), or
// 'unavailable' (the path cannot run here: no execCommand, no focus, or no
// user gesture left after an awaited fetch).
function verifiedCopy(text){
  if (!document.execCommand) return 'unavailable';
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  const previous = document.activeElement;
  ta.select();
  let copied = false;
  const witness = () => { copied = true; };
  document.addEventListener('copy', witness, true);
  let claimed = false;
  try { claimed = document.execCommand('copy'); } catch (e) { claimed = false; }
  document.removeEventListener('copy', witness, true);
  document.body.removeChild(ta);
  if (previous && previous.focus) previous.focus();
  if (claimed && copied) return 'ok';
  return claimed ? 'blocked' : 'unavailable';
}

// Copy to the clipboard and confirm via the bottom-right toast. The
// confirmation stays out of the document flow on purpose: a button that swaps
// its own label to "Copied" changes width/height, which reflows the message log
// and scrolls it under the reader.
// `message` overrides the default toast text; `onCopied` runs once the text is
// on the clipboard (used to flash the checkmark) — on success only, so a copy
// that did not happen leaves no checkmark claiming it did.
// The verified path is tried first because it is the only one whose outcome the
// browser confirms. navigator.clipboard.writeText resolves identically whether
// the write happened or was intercepted, so "Copied" on that path is a claim
// rather than a fact — and claiming a copy that did not happen is the worst
// outcome available: the reader pastes what was on the clipboard before and
// reads a stale answer as this one, never told that anything failed.
function copyText(text, message, onCopied){
  const report = (ok) => {
    if (ok){
      chatToast(message || 'Copied to clipboard');
      if (onCopied) onCopied();
      return;
    }
    chatToast('Could not copy — select the text and copy it manually');
  };
  const doCopy = (t) => {
    t = (t == null) ? '' : String(t);
    const status = verifiedCopy(t);
    if (status !== 'unavailable'){ report(status === 'ok'); return; }
    if (navigator.clipboard && navigator.clipboard.writeText){
      navigator.clipboard.writeText(t).then(() => report(true), () => report(false));
    } else {
      report(false);
    }
  };
  // `text` may be a string, or a function returning a string/Promise (used by
  // debug-assistant rows to copy the resolved trace, not the raw pointer).
  const resolved = (typeof text === 'function') ? text() : text;
  if (resolved && typeof resolved.then === 'function') resolved.then(doCopy);
  else doCopy(resolved);
}

// Transient bottom-right toast (matches /cron, /kanban, /memory).
let chatToastTimer = null;
function chatToast(text){
  const el = document.getElementById('chat-toast');
  el.textContent = text;
  el.classList.add('show');
  clearTimeout(chatToastTimer);
  chatToastTimer = setTimeout(() => el.classList.remove('show'), 5000);
}
// Copy a room/folder uuid to the clipboard, naming the kind in the toast —
// consistent with the other tree panels.
function copyIdToast(uuid, kind){
  copyText(uuid, kind + ' id copied: ' + uuid);
}

// Pretty-print JSON for display; fall back to the raw text if it doesn't parse.
function prettyJson(text){
  try { return JSON.stringify(JSON.parse(text), null, 2); }
  catch (_) { return text; }
}

// Apply highlight.js JSON syntax coloring to a <code> element. hljs escapes the
// content itself, so this stays XSS-safe; no-op if the CDN didn't load.
function highlightJson(codeEl){
  codeEl.classList.add('language-json');
  if (window.hljs) hljs.highlightElement(codeEl);
}

// Pretty-print any markdown code block whose contents are valid JSON.
function prettyPrintJsonBlocks(rootEl){
  rootEl.querySelectorAll('pre code').forEach((code) => {
    try {
      code.textContent = JSON.stringify(JSON.parse(code.textContent), null, 2);
      highlightJson(code);
    } catch (_) { /* not JSON — leave it as-is */ }
  });
}

// Swap the copy icon for a checkmark briefly, so the click is
// acknowledged on the button itself. The check inherits the button's own color
// like every other icon here. Both icons are 1em in the same 24x24 viewBox, so
// the swap leaves the button's size alone and nothing reflows (unlike the
// "Copied" text this replaced — see copyText). Re-clicking restarts the flash
// rather than letting an older timer restore the icon early.
function flashCopied(btn){
  clearTimeout(btn._copiedTimer);
  btn.innerHTML = LUCIDE_CHECK_SVG;
  btn._copiedTimer = setTimeout(() => {
    btn.innerHTML = LUCIDE_COPY_SVG;
  }, 250);
}

// Copies the original markdown source, not the rendered HTML. Appends
// into a container (typically the .msg-actions row) rather than the
// .msg directly so the copy + feedback buttons share one parent and one
// margin-top.
// `source` is the text to copy, or a function returning it — a getter for
// callers whose text changes after the button is built (a streaming row).
function addCopyButton(container, source){
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'copy-btn';
  btn.title = 'Copy';
  btn.innerHTML = LUCIDE_COPY_SVG;
  btn.addEventListener('click', () => copyText(
    typeof source === 'function' ? source() : source,
    'Message copied',
    () => flashCopied(btn)));
  container.appendChild(btn);
}

// Position a fixed-position kebab menu near its anchor, clamped inside the
// viewport: preferred spot is below the anchor; if that would overflow the
// bottom edge the menu flips above it (messages at the bottom of the log,
// rooms at the bottom of the tree). Left/right are clamped with a margin.
// Unhides the menu first so its offsetWidth/Height are measurable.
function placeMenu(menu, anchorRect, alignRight){
  menu.hidden = false;
  const margin = 6;
  let left = alignRight ? (anchorRect.right - menu.offsetWidth) : anchorRect.left;
  left = Math.max(margin, Math.min(left, window.innerWidth - menu.offsetWidth - margin));
  let top = anchorRect.bottom + 4;
  if (top + menu.offsetHeight > window.innerHeight - margin){
    top = anchorRect.top - menu.offsetHeight - 4;  // flip above the anchor
  }
  top = Math.max(margin, top);
  menu.style.left = left + 'px';
  menu.style.top = top + 'px';
}

// A duration for the stats popover: "398ms", "5.09s", "1m 05s".
function formatDurationMs(ms){
  if (ms < 1000) return Math.round(ms) + 'ms';
  const s = ms / 1000;
  if (s < 10) return s.toFixed(2) + 's';
  if (s < 60) return s.toFixed(1) + 's';
  const whole = Math.round(s);
  return Math.floor(whole / 60) + 'm ' + String(whole % 60).padStart(2, '0') + 's';
}

// The "85.4 tok/s" badge for a reply carrying meta.generation (stored by the
// direct chat agent, chat/generation_stats.py), with a popover of the detailed
// stats on hover or keyboard focus. Rows whose value the server didn't report
// are left out. A speed counted from chunks rather than reported tokens is
// marked ≈. The popover is position:fixed so the log's scroll box can't clip
// it, placed above the badge unless that would leave the viewport.
function buildGenerationBadge(gen){
  const badge = document.createElement('span');
  badge.className = 'gen-badge';
  badge.tabIndex = 0;
  const approx = gen.tokens_estimated ? '≈' : '';
  badge.textContent = gen.tokens_per_second != null
    ? approx + gen.tokens_per_second.toFixed(1) + ' tok/s'
    : formatDurationMs(gen.total_ms);
  const pop = document.createElement('div');
  pop.className = 'gen-pop';
  pop.setAttribute('role', 'tooltip');
  pop.hidden = true;
  const row = (label, value) => {
    if (value == null) return;
    const r = document.createElement('div');
    r.className = 'row';
    const l = document.createElement('span');
    l.className = 'label';
    l.textContent = label;
    const v = document.createElement('span');
    v.className = 'value';
    v.textContent = value;
    r.appendChild(l);
    r.appendChild(v);
    pop.appendChild(r);
  };
  const ms = (x) => x == null ? null : formatDurationMs(x);
  const rate = (x) => x == null ? null : x.toFixed(1) + ' tok/s';
  row('Prompt tokens', gen.prompt_tokens);
  row('Prompt eval', ms(gen.prompt_ms));
  row('Prompt speed', rate(gen.prompt_tokens_per_second));
  row('Generation', ms(gen.generation_ms));
  row('Speed', gen.tokens_per_second == null ? null : approx + rate(gen.tokens_per_second));
  row('Tokens', gen.completion_tokens != null ? gen.completion_tokens
                : (gen.chunks ? '≈' + gen.chunks : null));
  row('First token', ms(gen.first_token_ms));
  pop.appendChild(document.createElement('hr'));
  row('Total', ms(gen.total_ms));
  row('Chunks', gen.chunks);
  const show = () => {
    pop.hidden = false;
    const a = badge.getBoundingClientRect();
    const margin = 6;
    let left = a.left + a.width / 2 - pop.offsetWidth / 2;
    left = Math.max(margin, Math.min(left, window.innerWidth - pop.offsetWidth - margin));
    let top = a.top - pop.offsetHeight - 6;
    if (top < margin) top = a.bottom + 6;  // no room above: drop below
    pop.style.left = left + 'px';
    pop.style.top = top + 'px';
  };
  const hide = () => { pop.hidden = true; };
  badge.addEventListener('mouseenter', show);
  badge.addEventListener('mouseleave', hide);
  badge.addEventListener('focus', show);
  badge.addEventListener('blur', hide);
  badge.appendChild(pop);
  return badge;
}

// The message overflow (...) menu. Reuses the .room-menu styling + the global
// click/Escape dismiss handler (see below), and anchors as position:fixed under
// the kebab like the room/folder menus. Items: copy the message UUID, and (in
// direct rooms) Retry — ask the model again from this turn.
function buildMessageMenu(m){
  const uuid = m.uuid;
  const wrap = document.createElement('div');
  wrap.className = 'msg-menu-wrap';
  const kebab = document.createElement('button');
  kebab.type = 'button';
  kebab.className = 'copy-btn';
  kebab.title = 'Message actions';
  kebab.setAttribute('aria-label', 'Message actions');
  kebab.setAttribute('aria-haspopup', 'menu');
  kebab.innerHTML = LUCIDE_MORE_HORIZONTAL_SVG;
  const menu = document.createElement('div');
  menu.className = 'room-menu msg-id-menu';
  menu.setAttribute('role', 'menu');
  menu.hidden = true;
  // The assistant run behind this row. The progress bubble carried this link
  // while the turn worked but is reaped once the reply lands — and a reply
  // worth questioning is exactly when the trace is wanted. It opens in a new
  // tab, so reading the trace never takes the reader out of the conversation.
  const runUuid = (m.meta || {}).assistant_run_uuid;
  if (runUuid){
    const inspect = document.createElement('a');
    inspect.className = 'item';
    inspect.setAttribute('role', 'menuitem');
    inspect.href = '/assistant?id=' + encodeURIComponent(runUuid);
    inspect.target = '_blank';
    inspect.rel = 'noopener';
    inspect.addEventListener('click', () => { menu.hidden = true; });
    inspect.textContent = 'Inspect ↗';
    inspect.title = 'Open the assistant run that produced this message in a new tab';
    menu.appendChild(inspect);
  }
  if (currentRoomIsDirect() && !m.streaming){
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.className = 'item';
    retry.setAttribute('role', 'menuitem');
    retry.textContent = 'Retry';
    retry.title = 'Ask the model again from this turn (pick another model in Settings first if you like)';
    retry.addEventListener('click', (e) => {
      e.stopPropagation();
      menu.hidden = true;
      retryFromMessage(m);
    });
    menu.appendChild(retry);
  }
  const item = document.createElement('button');
  item.type = 'button';
  item.className = 'item';
  item.setAttribute('role', 'menuitem');
  item.textContent = 'Copy message id';
  item.addEventListener('click', (e) => {
    e.stopPropagation();
    copyIdToast(uuid, 'Message');
    menu.hidden = true;
  });
  menu.appendChild(item);
  kebab.addEventListener('click', (e) => {
    e.stopPropagation();
    const willOpen = menu.hidden;
    document.querySelectorAll('.room-menu').forEach(m => { m.hidden = true; });
    if (willOpen){
      // Reparent the fixed menu to <body> before showing it. Debug rows set
      // opacity:0.8, which makes the bubble a stacking context that traps a
      // nested z-index — the menu would then paint *under* later messages no
      // matter how high its z-index. Living directly under <body> puts it in
      // the root stacking context, where z-index:1000 wins. Sweep any earlier
      // parked menu first so at most one lives in <body> at a time.
      document.querySelectorAll('body > .room-menu.msg-id-menu').forEach(m => m.remove());
      document.body.appendChild(menu);
      // Anchor at the kebab, right edges aligned so it doesn't overflow off
      // the right of the message column; clamped to the viewport.
      placeMenu(menu, kebab.getBoundingClientRect(), true);
    }
  });
  wrap.appendChild(kebab);
  wrap.appendChild(menu);
  return wrap;
}


// ---- write-proposal card (confirm / reject) ----

function renderProposalCard(m) {
  const meta = m.meta || {};
  if (!meta.write_intent) return null;
  const wrap = document.createElement('div');
  wrap.className = 'write-proposal';
  const cap = meta.capability || 'write';
  const state = meta.intent_state || 'proposed';
  if (state === 'proposed') {
    const capSpan = document.createElement('span');
    capSpan.className = 'wp-cap';
    capSpan.textContent = cap;
    wrap.appendChild(capSpan);
    const confirmBtn = document.createElement('button');
    confirmBtn.type = 'button';
    confirmBtn.className = 'wp-confirm';
    confirmBtn.textContent = 'Confirm';
    wrap.appendChild(confirmBtn);
    const rejectBtn = document.createElement('button');
    rejectBtn.type = 'button';
    rejectBtn.className = 'wp-reject';
    rejectBtn.textContent = 'Reject';
    wrap.appendChild(rejectBtn);
    if (meta.step_link) {
      const a = document.createElement('a');
      a.className = 'wp-step';
      a.setAttribute('href', meta.step_link);
      a.textContent = 'View step ↗';
      wrap.appendChild(a);
    }
    const base = '/chat/api/assistant/write-intents/' + encodeURIComponent(meta.write_intent) + '/';
    confirmBtn.addEventListener('click', () => proposalAct(wrap, base + 'confirm', cap, meta.step_link));
    rejectBtn.addEventListener('click',  () => proposalAct(wrap, base + 'reject',  cap, meta.step_link));
  } else {
    proposalFillStatus(wrap, cap, state, meta.step_link, meta.result_link);
  }
  return wrap;
}

function proposalFillStatus(wrap, cap, state, stepLink, resultLink) {
  wrap.innerHTML = '';
  const capSpan = document.createElement('span');
  capSpan.className = 'wp-cap';
  capSpan.textContent = cap;
  wrap.appendChild(capSpan);
  const label = {completed: '✓ Confirmed', rejected: '✕ Rejected',
                 failed: '⚠ Failed'}[state] || '… working';
  const stateSpan = document.createElement('span');
  stateSpan.className = 'wp-state wp-' + state;
  stateSpan.textContent = label;
  wrap.appendChild(stateSpan);
  if (stepLink) {
    const a = document.createElement('a');
    a.className = 'wp-step';
    a.setAttribute('href', stepLink);
    a.textContent = 'View step ↗';
    wrap.appendChild(a);
  }
  // A confirmed write that created something (a reminder's cron job) links to it.
  if (resultLink) {
    const a = document.createElement('a');
    a.className = 'wp-result-link';
    a.setAttribute('href', resultLink);
    a.textContent = cap === 'set_reminder' ? 'View reminder ↗' : 'View result ↗';
    wrap.appendChild(a);
  }
}

async function proposalAct(wrap, url, cap, stepLink) {
  wrap.querySelectorAll('button').forEach(b => { b.disabled = true; });
  let j = {};
  try {
    const r = await fetch(url, {method: 'POST'});
    j = await r.json();
  } catch (e) {
    j = {ok: false, text: 'network error'};
  }
  const isConfirm = url.endsWith('/confirm');
  const state = isConfirm ? (j.ok ? 'completed' : 'failed') : (j.ok ? 'rejected' : 'proposed');
  const resultLink = (j.data && j.data.link) || null;
  proposalFillStatus(wrap, cap, state, stepLink, resultLink);
  if (j.text) {
    const t = document.createElement('div');
    t.className = 'wp-result muted';
    t.textContent = j.text;
    wrap.appendChild(t);
  }
}

// How long a working bubble has been working, as the operator reads it:
// seconds alone under a minute, then minutes and seconds, then hours — the
// unit that changes every second is always the last one, so the line reads as
// a running clock at any length. A count still running reads "Working for";
// a settled one, "Worked for".
function formatWorkedFor(seconds, working){
  const s = Math.max(0, Math.floor(seconds));
  const lead = working ? 'Working for ' : 'Worked for ';
  if (s < 60) return lead + s + 's';
  const m = Math.floor(s / 60), rs = s % 60;
  if (m < 60) return lead + m + 'm ' + rs + 's';
  return lead + Math.floor(m / 60) + 'h ' + (m % 60) + 'm ' + rs + 's';
}

// A reasoning row's toggle label. Once the reply that follows it exists, the
// time from the turn's start to the reply's first token (the reply row is
// created on its stream's first token, chat/streaming.py) — frozen. Before
// that, while the row streams, it counts up live off the shared ticker. A
// settled row with no reply after it (a stopped turn) has no end to measure.
function setReasoningLabel(node, reply){
  const label = node.querySelector('.reasoning-label');
  if (!label) return;
  const row = node._row || {};
  // The turn's start (its working bubble, stamped on the row by the direct
  // chat agent), so the count carries on from the bubble's instead of
  // restarting; a row without it counts from its own first token.
  const start = Date.parse((row.meta || {}).turn_started_at || row.created_at || '');
  const end = reply ? Date.parse((reply._row || {}).created_at || '') : NaN;
  if (!isNaN(start) && !isNaN(end)){
    delete label.dataset.workedSince;
    label.textContent = formatWorkedFor(Math.max(0, end - start) / 1000);
  } else if (!reply && row.streaming && !isNaN(start)){
    label.dataset.workedSince = String(start);
    label.textContent = formatWorkedFor((Date.now() - start) / 1000, true);
  } else {
    delete label.dataset.workedSince;
    label.textContent = 'Thoughts';
  }
}

// Pair each reasoning row with the reply its turn streamed right after it (the
// next row in the log, a kind 'message' from the same sender): the reasoning
// takes the reply's duration for its label, and the reply drops its header so
// the two read as one message. A working bubble right before its own reasoning
// is hidden — the reasoning line counts up in its place, and the bubble is
// deleted once the reply lands anyway. Re-run after anything adds, rebuilds or
// removes rows — pairing is by adjacency, so any of those can make or break a
// pair.
function syncReasoningRows(){
  log.querySelectorAll('.msg.msg-joined, .msg.msg-superseded').forEach(
    (n) => n.classList.remove('msg-joined', 'msg-superseded'));
  const sameSender = (a, b) => a && a.classList.contains('msg')
    && a.dataset.sender === b.dataset.sender;
  log.querySelectorAll('.msg[data-kind="thinking"]').forEach((node) => {
    const next = node.nextElementSibling;
    const reply = sameSender(next, node) && next.dataset.kind === 'message' ? next : null;
    if (reply) reply.classList.add('msg-joined');
    const prev = node.previousElementSibling;
    if (sameSender(prev, node) && prev.dataset.kind === 'progress') prev.classList.add('msg-superseded');
    setReasoningLabel(node, reply);
  });
}

// A "Worked for 9s ›" toggle: a label (filled by the caller, or counted up
// by the ticker below when it carries data-worked-since) and a chevron that
// turns while the toggle is open (aria-expanded). The reasoning line, the
// working bubble and a finished assistant turn all use it, so the three read
// as one control.
function buildWorkedToggle(){
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'reasoning-toggle';
  btn.setAttribute('aria-expanded', 'false');
  const label = document.createElement('span');
  label.className = 'reasoning-label';
  const chevron = document.createElement('span');
  chevron.className = 'reasoning-chevron';
  chevron.textContent = '›';
  btn.appendChild(label);
  btn.appendChild(chevron);
  return btn;
}

// A working bubble's "Working for 21s" toggle, counting from the row's own
// created_at, not from when this page happened to see it: a reload, a second
// tab, or a browser opened mid-turn all have to show the same elapsed time.
// The bubble's status text (the assistant's step, cost and inspect link) is
// what it opens to — open by default while the turn works; the reply that
// replaces the bubble starts closed. A bubble with no status has nothing to
// open, so it is just the count.
function addWorkingToggle(msg, body, m){
  const toggle = buildWorkedToggle();
  const label = toggle.querySelector('.reasoning-label');
  const since = Date.parse(m.created_at || '');
  if (!isNaN(since)){
    label.dataset.workedSince = String(since);
    label.textContent = formatWorkedFor((Date.now() - since) / 1000, true);
  }
  msg.insertBefore(toggle, body);
  if (!(m.text || '').trim()){
    toggle.classList.add('no-details');
    toggle.disabled = true;
    return;
  }
  const apply = (open) => {
    toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    body.style.display = open ? '' : 'none';
  };
  apply(!collapsedSections.has(m.id));
  toggle.addEventListener('click', () => {
    const open = collapsedSections.has(m.id);
    if (open) collapsedSections.delete(m.id); else collapsedSections.add(m.id);
    apply(open);
  });
}

// A finished assistant turn's "Worked for 1m 2s ›" line above its reply,
// from meta.run_stats (agents/assistant.py _final_meta): closed by default,
// opening to what the turn cost and a link to its trace.
function addRunStatsToggle(msg, body, m){
  const stats = (m.meta || {}).run_stats;
  if (!stats || m.streaming) return;
  const toggle = buildWorkedToggle();
  toggle.querySelector('.reasoning-label').textContent = stats.duration_ms != null
    ? formatWorkedFor(stats.duration_ms / 1000) : 'Worked';
  const details = document.createElement('div');
  details.className = 'run-stats';
  const row = (label, value) => {
    if (value == null) return;
    const l = document.createElement('span');
    l.textContent = label;
    const v = document.createElement('span');
    v.className = 'value';
    v.textContent = typeof value === 'number' ? value.toLocaleString() : value;
    details.appendChild(l);
    details.appendChild(v);
  };
  row('Steps', stats.steps);
  row('LLM calls', stats.llm_calls);
  row('Tokens in', stats.input_tokens);
  row('Tokens out', stats.output_tokens);
  row('Speed', stats.tokens_per_second == null ? null
      : stats.tokens_per_second.toLocaleString() + ' tok/s');
  const runUuid = (m.meta || {}).assistant_run_uuid;
  if (runUuid){
    const a = document.createElement('a');
    a.href = '/assistant?id=' + encodeURIComponent(runUuid);
    a.target = '_blank';
    a.rel = 'noopener';
    a.textContent = 'Inspect ↗';
    a.title = 'Open the assistant run that produced this message in a new tab';
    details.appendChild(a);
  }
  // Above everything that leads into the reply's text — including the
  // "show less" toggle a long reply carries just above it.
  const lead = body.previousElementSibling;
  const anchor = lead && lead.classList.contains('msg-more-toggle') ? lead : body;
  msg.insertBefore(toggle, anchor);
  msg.insertBefore(details, anchor);
  const apply = (open) => {
    toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    details.style.display = open ? '' : 'none';
  };
  // Keyed apart from the row's id: a long reply's "show all" is in the same
  // set under the bare id, and opening one must not open the other.
  const key = 'run-stats:' + m.id;
  apply(expandedSections.has(key));
  toggle.addEventListener('click', () => {
    const open = !expandedSections.has(key);
    if (open) expandedSections.add(key); else expandedSections.delete(key);
    apply(open);
  });
}

// One timer for every working bubble on the page, rather than one per bubble:
// the rows are rebuilt on each status update, and per-row intervals would have
// to be cancelled at exactly the moments a rebuild makes easy to miss. This
// reads the DOM instead, so a bubble that is gone simply stops being counted.
setInterval(() => {
  const lines = log.querySelectorAll('.reasoning-label[data-worked-since]');
  lines.forEach((line) => {
    line.textContent = formatWorkedFor(
      (Date.now() - Number(line.dataset.workedSince)) / 1000, true);
  });
}, 1000);

// The shape a row's DOM was built for. Two rows of the same id with the same
// key differ in text only, which upsertMessage can refresh in place; anything
// here changing needs a rebuilt node. `kind` decides the badge and whether the
// row collapses, `content_type` decides the body's markup, and settling out of
// `streaming` is what earns a row its edit / delete / feedback / retry
// affordances.
function messageRenderKey(m){
  return [m.kind || 'message', m.content_type || 'markdown',
          m.streaming ? 'live' : 'settled'].join('|');
}

// How much of a message is shown before the reader has to ask for the rest.
// Two limits because one is not enough: a pasted log is many short lines, a
// pasted document can be one line thousands of characters long — clamping only
// by line count leaves the second one filling the pane.
const MSG_PEEK_LINES = 24;
const MSG_PEEK_CHARS = 2000;
// This template is a Python string, so a backslash escape written here would be
// consumed before the browser ever sees the script. The newline comes from its
// code point instead.
const MSG_NL = String.fromCharCode(10);

// Whether a message is long enough that showing it whole buries the
// conversation around it.
function isOverlongMessage(text){
  const s = text || '';
  return s.length > MSG_PEEK_CHARS || s.split(MSG_NL).length > MSG_PEEK_LINES;
}

// What the reader gives up by leaving a message collapsed, in units they can
// see: a bare "show more" cannot tell 3 held-back lines from 3000. A pasted
// document that is one very long line has no line count worth reading, so it
// is measured in characters alone.
function peekLabel(text){
  const s = text || '';
  const lines = s.split(MSG_NL).length;
  const chars = s.length.toLocaleString() + ' characters';
  return lines > 1
    ? 'show all ' + lines.toLocaleString() + ' lines (' + chars + ')'
    : 'show the whole message (' + chars + ')';
}

// Render a message's text into its body element: a JSON code block for
// content_type 'json' (textContent, never innerHTML, keeps it safe), markdown
// otherwise. Split out of makeMessage so a streaming update can refresh the
// text without touching anything else in the row.
function fillMessageBody(body, m){
  const wake = m.kind === 'wake' ? ((m.meta || {}).wake || null) : null;
  if (wake && wake.source === 'continue_button'){
    // A wake-up's text is the notice the assistant reads; the chat shows
    // what happened, and keeps the notice on hover.
    body.textContent = 'Continue' + (wake.count > 1 ? ' ' + wake.index + ' of ' + wake.count : '')
      + ': woke the assistant.';
    body.title = m.text;
    return;
  }
  if (m.content_type === 'json'){
    // debug-assistant rows are content_type:json — the full step state,
    // inspected as JSON (no markdown rendering to hide anything).
    const pre = document.createElement('pre');
    const code = document.createElement('code');
    code.textContent = prettyJson(m.text);
    highlightJson(code);
    pre.appendChild(code);
    body.replaceChildren(pre);
  } else {
    body.innerHTML = renderMarkdown(m.text);
    prettyPrintJsonBlocks(body);
  }
}

function makeMessage(m){
  const msg = document.createElement('div');
  // Anything other than a real "message" (e.g. "debug-memory", "thinking",
  // or in-flight "progress") renders as a muted debug bubble with a kind
  // badge.
  const isDebug = m.kind && m.kind !== 'message';
  // Reasoning is the exception: it belongs to the reply that follows it, so it
  // renders as that turn's quiet "Worked for" line, not a diagnostic bubble.
  const isReasoning = m.kind === 'thinking';
  msg.className = isReasoning ? 'msg msg-reasoning' : isDebug ? 'msg msg-debug' : 'msg';
  // Collapsible rows and the noun used in their toggle labels: reasoning rows
  // collapse "thoughts", any debug-* row collapses "debug". Other kinds
  // (message, progress) aren't collapsible.
  const collapseNoun = m.kind === 'thinking' ? 'thoughts'
    : (m.kind && m.kind.indexOf('debug-') === 0) ? 'debug' : null;
  // A row still streaming gets a live cursor (CSS) and no feedback buttons yet.
  if (m.streaming) msg.classList.add('msg-streaming');
  // Tag the DOM node with its message id so the SSE handler can remove it
  // when the server reports it was deleted (used for progress rows), and with
  // the shape it was built for so a streaming update knows whether it can
  // refresh the text in place. `_row` is the newest row the node is showing.
  msg.dataset.messageId = String(m.id);
  msg.dataset.uuid = m.uuid || '';  // what an A/B alternative finds its pair by
  msg.dataset.renderKey = messageRenderKey(m);
  msg.dataset.kind = m.kind || 'message';  // what syncStopButton reads
  msg.dataset.sender = m.sender_uuid || '';  // what syncReasoningRows pairs on
  msg.dataset.senderType = m.sender_type || '';  // which side a one-to-one room puts it on
  // The day this row belongs to, so appending the next one can tell whether a
  // divider is due without re-parsing dates already computed here.
  msg.dataset.day = messageDayKey(m);
  msg._row = m;

  const head = document.createElement('div');
  head.className = 'msg-head';
  const s = document.createElement('span');
  s.className = 'msg-sender';
  s.textContent = m.sender_name;
  const badge = document.createElement('span');
  badge.className = 'msg-type msg-type-' + m.sender_type;
  badge.textContent = m.sender_type;
  const t = document.createElement('span');
  t.className = 'msg-time';
  t.textContent = formatClock(m);
  t.title = formatFullStamp(m);
  head.appendChild(s);
  head.appendChild(badge);
  head.appendChild(t);
  if (isDebug && !isReasoning){
    const k = document.createElement('span');
    k.className = 'msg-kind';
    k.textContent = m.kind;
    head.appendChild(k);
  }

  const body = document.createElement('div');
  body.className = 'msg-text';
  fillMessageBody(body, m);

  msg.appendChild(head);
  // Collapsible rows (thinking / debug-*) are collapsed by default. A toggle
  // sits above the body, and a second one below it (only while expanded) so a
  // long block can be collapsed from either end. The expanded set is keyed by
  // message id so the state survives the live re-renders while streaming.
  let toggleTop = null, toggleBottom = null;
  if (collapseNoun){
    if (isReasoning){
      // The label is filled by setReasoningLabel: live while thinking, then
      // frozen at the duration once the reply starts.
      toggleTop = buildWorkedToggle();
      msg.appendChild(toggleTop);
      setReasoningLabel(msg, null);
    } else {
      toggleTop = document.createElement('button');
      toggleTop.type = 'button';
      toggleTop.className = 'thinking-toggle';
      msg.appendChild(toggleTop);
    }
  }
  msg.appendChild(body);
  // An over-long message is clamped to its opening, with a toggle under the
  // fade naming what is held back and a second one above the body so it can be
  // collapsed again without scrolling back to the end. Collapsible rows
  // (thinking / debug-*) already hide their whole body, so they keep that
  // toggle rather than gaining a second one inside it. A streaming row is left
  // alone: its text grows every 150ms through the in-place patch above, which
  // would leave the label counting a message that has since moved on — it gets
  // clamped when it settles and the row is rebuilt.
  let moreTop = null, moreBottom = null;
  if (!collapseNoun && !m.streaming && isOverlongMessage(m.text)){
    moreTop = document.createElement('button');
    moreTop.type = 'button';
    moreTop.className = 'msg-more-toggle';
    moreTop.textContent = 'show less';
    msg.insertBefore(moreTop, body);
    moreBottom = document.createElement('button');
    moreBottom.type = 'button';
    moreBottom.className = 'msg-more-toggle';
    msg.appendChild(moreBottom);
  }
  // Working bubbles say how long they have been at it, counting up.
  if (m.kind === 'progress') addWorkingToggle(msg, body, m);
  // A finished assistant turn: its "Worked for" line, opening to its cost.
  addRunStatsToggle(msg, body, m);
  // Write-proposal card (confirm / reject) — only on messages that carry meta.write_intent.
  const proposalCard = renderProposalCard(m);
  if (proposalCard) msg.appendChild(proposalCard);
  if (collapseNoun){
    toggleBottom = document.createElement('button');
    toggleBottom.type = 'button';
    toggleBottom.className = 'thinking-toggle';
    msg.appendChild(toggleBottom);
  }
  // Actions row: copy on the left, feedback ▲/▼ to its right. One
  // container owns the gap above the buttons so both share the same Y.
  const actions = document.createElement('div');
  actions.className = 'msg-actions';
  // Copy = the message's stored text, uniformly for every row (debug-assistant
  // text is now the full trace, so no per-kind special-casing). Read through
  // the node rather than closing over this render's text: a streaming row is
  // refreshed in place, so `m` here goes stale while `_row` stays current.
  addCopyButton(actions, () => (msg._row || m).text);
  // Edit (pencil) + delete (trash): direct rooms only — the operator can
  // rewrite or remove their own and the model's earlier turns. Agent rooms
  // never show them (the server refuses too). Editing applies to real
  // conversation turns (kind='message'); delete is on EVERY settled row —
  // notices, thinking, and debug rows are the operator's to clear out too.
  if (currentRoomIsDirect() && !m.streaming){
    if (!isDebug && m.kind === 'message'){
      const editBtn = document.createElement('button');
      editBtn.type = 'button';
      editBtn.className = 'copy-btn msg-edit-btn';
      editBtn.title = 'Edit message';
      editBtn.innerHTML = LUCIDE_PENCIL_SVG;
      editBtn.addEventListener('click', () => startEditMessage(m, msg, body, actions));
      actions.appendChild(editBtn);
    }
    const delBtn = document.createElement('button');
    delBtn.type = 'button';
    delBtn.className = 'copy-btn msg-delete-btn';
    delBtn.title = 'Delete message';
    delBtn.innerHTML = LUCIDE_TRASH_SVG;
    delBtn.addEventListener('click', () => deleteMessage(m, delBtn));
    actions.appendChild(delBtn);
  }
  // Feedback row: only on agent user-facing replies. Never on human
  // messages or diagnostic rows (debug-memory / debug-query / progress /
  // thinking) — those aren't conversation outputs. Not in direct rooms
  // either: feedback rates the responder agents, and a direct chat has none
  // (the operator steers by editing/deleting messages instead).
  if (!currentRoomIsDirect() && !isDebug && m.sender_type === 'agent' && m.kind === 'message' && !m.streaming){
    const fb = document.createElement('div');
    fb.className = 'fb-row';
    fb.dataset.messageUuid = m.uuid;
    const up = document.createElement('button');
    up.type = 'button';
    up.className = 'fb-btn';
    up.dataset.fb = 'up';
    up.title = 'Upvote';
    up.innerHTML = LUCIDE_THUMBS_UP_SVG;
    up.addEventListener('click', () => ppPostFeedback(fb, 'upvote'));
    const dn = document.createElement('button');
    dn.type = 'button';
    dn.className = 'fb-btn';
    dn.dataset.fb = 'down';
    dn.title = 'Downvote';
    dn.innerHTML = LUCIDE_THUMBS_DOWN_SVG;
    dn.addEventListener('click', () => ppPostFeedback(fb, 'downvote'));
    fb.appendChild(up);
    fb.appendChild(dn);
    // Restore prior vote state from the server (so a reload shows it).
    if (m.feedback === 'upvote')   up.classList.add('fb-selected-up');
    if (m.feedback === 'downvote') dn.classList.add('fb-selected-down');
    actions.appendChild(fb);
  }
  // Overflow (...) menu, always present: "Copy message id" copies the UUID;
  // direct rooms also get "Retry" (re-ask the model from this turn).
  actions.appendChild(buildMessageMenu(m));
  // Sources pill: on the same line as the actions, after them. It counts the
  // sources the reply cited; a reply that cited none but checked items counts
  // those as unused.
  const sources = replySources(m, 'used');
  const unused = replySources(m, 'unused');
  if ((sources.length || unused.length) && !m.streaming){
    const pill = document.createElement('button');
    pill.type = 'button';
    pill.className = 'sources-btn';
    pill.dataset.messageUuid = m.uuid;
    pill.title = 'Show what this reply rests on (' + sources.length + ' used, '
      + unused.length + ' unused)';
    pill.innerHTML = LUCIDE_LINK_SVG;
    pill.appendChild(document.createTextNode(!sources.length ? unused.length + ' unused'
      : sources.length === 1 ? '1 source' : sources.length + ' sources'));
    pill.addEventListener('click', () => openSources(m.uuid));
    actions.appendChild(pill);
  }
  const gen = (m.meta || {}).generation;
  if (gen && !m.streaming) actions.appendChild(buildGenerationBadge(gen));
  // The header's clock, for layouts that hide the header (one-to-one rooms).
  const clock = document.createElement('span');
  clock.className = 'msg-clock';
  clock.textContent = formatClock(m);
  clock.title = formatFullStamp(m);
  actions.appendChild(clock);
  msg.appendChild(actions);
  // A working bubble backed by a run takes a click anywhere on it to that
  // run's trace: the operator watching the seconds tick is exactly the one who
  // wants to see what they are paying for, and asking them to hit the inline
  // link inside a two-line bubble is a smaller target than the bubble itself.
  // The trace opens in a new tab — the turn is still running here, and the
  // reader must not be taken out of the conversation to watch it — and so do
  // the links in the bubble's status text (its "inspect ↗"). The row's own
  // controls keep their clicks, and a click that ends a text selection isn't
  // a click.
  const progressRunUuid = m.kind === 'progress'
    ? (m.meta || {}).assistant_run_uuid : null;
  if (m.kind === 'progress'){
    body.querySelectorAll('a[href]').forEach((a) => {
      a.target = '_blank';
      a.rel = 'noopener';
    });
  }
  if (progressRunUuid){
    const href = '/assistant?id=' + encodeURIComponent(progressRunUuid);
    msg.classList.add('msg-progress-linked');
    msg.title = 'Open the assistant run behind this in a new tab';
    msg.addEventListener('click', (e) => {
      if (e.target.closest('a, button, input, textarea')) return;
      if (String(window.getSelection() || '')) return;
      window.open(href, '_blank', 'noopener');
    });
  }
  if (toggleTop){
    const apply = (expanded) => {
      if (isReasoning){
        toggleTop.setAttribute('aria-expanded', expanded ? 'true' : 'false');
      } else {
        toggleTop.textContent = expanded ? ('Collapse to hide ' + collapseNoun) : ('Expand to view ' + collapseNoun);
      }
      toggleBottom.textContent = 'Collapse to hide ' + collapseNoun;
      body.style.display = expanded ? '' : 'none';
      actions.style.display = expanded ? '' : 'none';
      // The bottom toggle is only meaningful once the body is shown.
      toggleBottom.style.display = expanded ? '' : 'none';
    };
    const toggle = () => {
      const expanded = !expandedSections.has(m.id);
      if (expanded) expandedSections.add(m.id); else expandedSections.delete(m.id);
      apply(expanded);
    };
    apply(expandedSections.has(m.id));
    toggleTop.addEventListener('click', toggle);
    toggleBottom.addEventListener('click', toggle);
  }
  if (moreBottom){
    // Same expanded-id set as the collapsible rows above: a row is either
    // collapsible or clamped, never both, so they cannot collide. Keying by
    // message id is what carries the choice across the rebuilds that an edit,
    // a retry, or a settling stream trigger.
    const label = peekLabel(m.text);
    const apply = (expanded) => {
      body.classList.toggle('msg-clamped', !expanded);
      moreTop.style.display = expanded ? '' : 'none';
      moreBottom.textContent = expanded ? 'show less' : label;
    };
    const toggle = () => {
      const expanded = !expandedSections.has(m.id);
      if (expanded) expandedSections.add(m.id); else expandedSections.delete(m.id);
      apply(expanded);
    };
    apply(expandedSections.has(m.id));
    moreTop.addEventListener('click', toggle);
    moreBottom.addEventListener('click', toggle);
  }
  return msg;
}

// Swap a message bubble's rendered body for an edit textarea with Save/Cancel.
// Save PUTs the new text (direct rooms only, enforced server-side) and
// re-renders the bubble from the server's updated row; Cancel re-renders the
// original. Both paths rebuild the node via upsertMessage, so no partial DOM
// state can linger.
function startEditMessage(m, msgEl, bodyEl, actionsEl){
  const room = currentRoom;
  // A one-to-one bubble is only as wide as its text; the editor needs room.
  // Both ways out rebuild the row, which drops the class again.
  msgEl.classList.add('msg-editing');
  bodyEl.style.display = 'none';
  actionsEl.style.display = 'none';
  // A long message is being edited whole in the textarea, so its show-all /
  // show-less toggles have nothing left to act on. Both paths out of the edit
  // rebuild the row via upsertMessage, which brings them back.
  msgEl.querySelectorAll('.msg-more-toggle').forEach(b => { b.style.display = 'none'; });
  const ta = document.createElement('textarea');
  ta.className = 'msg-edit-area';
  ta.value = m.text;
  const row = document.createElement('div');
  row.className = 'msg-edit-actions';
  const save = document.createElement('button');
  save.type = 'button';
  save.className = 'btn-save-edit';
  save.textContent = 'Save';
  const cancel = document.createElement('button');
  cancel.type = 'button';
  cancel.className = 'btn-cancel-edit';
  cancel.textContent = 'Cancel';
  row.appendChild(save);
  row.appendChild(cancel);
  msgEl.insertBefore(ta, bodyEl);
  msgEl.insertBefore(row, bodyEl);
  ta.focus();
  cancel.addEventListener('click', () => {
    if (room === currentRoom) upsertMessage(m);
  });
  const doSave = async () => {
    const text = ta.value.trim();
    if (!text){ ta.focus(); return; }
    save.disabled = true;
    try {
      const updated = await putJSON('/chat/api/rooms/' + room + '/messages/' + m.id, { text });
      if (room === currentRoom) upsertMessage(updated);
    } catch (e) {
      save.disabled = false;
      alert('Edit failed: ' + e.message);
    }
  };
  save.addEventListener('click', doSave);
  // Enter saves, Shift+Enter inserts a newline, Escape cancels — the same
  // keys the compose box uses to send.
  ta.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !save.disabled){
      e.preventDefault();
      doSave();
    } else if (e.key === 'Escape'){
      e.stopPropagation();  // cancel the edit only, not a modal elsewhere
      if (room === currentRoom) upsertMessage(m);
    }
  });
}

// Delete a message from a direct room. The row is gone from the next turn's
// history, so the model won't see it again. The DELETE's own NOTIFY also
// reaches other open tabs (message_id 0 + the id in deleted_progress_ids),
// so removal here is just the immediate local echo.
async function deleteMessage(m, btn){
  if (!window.confirm('Delete this message? This cannot be undone.')) return;
  const room = currentRoom;
  btn.disabled = true;
  try {
    const r = await fetch('/chat/api/rooms/' + room + '/messages/' + m.id, {method: 'DELETE'});
    if (!r.ok) throw new Error('DELETE -> ' + r.status);
    // A reply takes its reasoning row with it; the server names both.
    const d = await r.json();
    if (room === currentRoom) removeDeletedMessages(d.deleted_ids || [m.id]);
  } catch (e) {
    btn.disabled = false;
    alert('Delete failed: ' + e.message);
  }
}

// Retry: ask the model again from this turn (direct rooms only) — e.g. after
// a timeout or a low-quality answer, typically having picked another model in
// the Settings sidebar first. The server rewinds to the turn's anchor (the
// clicked message when it's the operator's own, else the last user message
// before it) and deletes everything after it, so when later messages include
// the operator's own turns we confirm before losing them.
async function retryFromMessage(m){
  const room = currentRoom;
  // What gets deleted: rows after the clicked human message, or the clicked
  // model row and everything after it (any human rows in between are
  // impossible — the anchor is the last human turn before the model row).
  const afterId = (m.sender_type === 'human' && m.kind === 'message') ? m.id : m.id - 1;
  let following = [];
  try { following = await getJSON('/chat/api/rooms/' + room + '/messages?after=' + afterId); }
  catch (e) { alert('Retry failed: ' + e.message); return; }
  if (room !== currentRoom) return;  // room switched while loading
  const userCount = following.filter(
    r => r.sender_type === 'human' && r.kind === 'message').length;
  if (userCount > 0){
    const noun = userCount === 1 ? '1 of your own messages' : userCount + ' of your own messages';
    if (!window.confirm('Retrying from here deletes everything after this turn — '
        + 'including ' + noun + '. Continue?')) return;
  }
  try {
    const d = await postJSON('/chat/api/rooms/' + room + '/messages/' + m.id + '/retry', {});
    if (room === currentRoom && d.deleted_ids) removeDeletedMessages(d.deleted_ids);
    // Retried from an older page: the rewind cut the pages after it, and the
    // new reply arrives on the newest — re-read the pages and go there.
    if (room === currentRoom && !onNewestPage()){
      try { roomPages = await getJSON('/chat/api/rooms/' + room + '/pages'); } catch (_) {}
      if (room === currentRoom) await openPage(roomPages.length);
    }
    chatToast('Retrying — asking the model again…');
  } catch (e) {
    alert('Retry failed: ' + e.message);
  }
}

function renderRooms(){
  roomsEl.innerHTML = '';
  if (!rooms.length && !folders.length){
    const p = document.createElement('p');
    p.className = 'note';
    p.textContent = 'No rooms yet — create one above.';
    roomsEl.appendChild(p);
    return;
  }
  const rootUl = document.createElement('ul');
  childFolders(null).forEach(f => rootUl.appendChild(folderLi(f)));
  roomsInFolder(null).forEach(r => {
    const li = document.createElement('li');
    li.appendChild(roomNode(r));
    rootUl.appendChild(li);
  });
  roomsEl.appendChild(rootUl);
}

// ---- folder-contents table (right pane) ----
// Show the folder-contents table in room-main, hiding the chat. Sets the title
// to the selected folder's name, then fetches fresh room stats and renders the
// recursive subtree. Mirrors /cron's folder-details pane.
async function showFolderDetail(){
  if (selectedFolder === null){ hideFolderDetail(); return; }
  const detail = document.getElementById('folder-detail');
  document.getElementById('chat-log').hidden = true;
  document.getElementById('compose').hidden = true;
  // Clear the right sidebar so no chatroom info (members, stats) leaks into
  // the folder view — currentRoom is null here, so renderSidebar() empties it.
  renderSidebar();
  detail.hidden = false;
  const f = folderById(selectedFolder);
  document.getElementById('folder-detail-title').textContent =
    f ? ('Folder: ' + f.name) : 'Folder';
  // Refetch on each selection so counts/times stay current.
  try {
    const details = await getJSON('/chat/api/rooms/details');
    roomDetailsMap = new Map((details || []).map(d => [d.uuid, d]));
  } catch (e) {
    roomDetailsMap = new Map();
  }
  if (selectedFolder === null) return;  // user navigated away while fetching
  renderFolderDetailRows();
}

// Restore the chat view (called when a room is opened).
function hideFolderDetail(){
  document.getElementById('folder-detail').hidden = true;
  document.getElementById('chat-log').hidden = false;
  document.getElementById('compose').hidden = false;
}

// Render the selected folder's recursive subtree as depth-indented rows.
function renderFolderDetailRows(){
  const tbody = document.getElementById('folder-detail-rows');
  tbody.innerHTML = '';
  const rootFolders = childFolders(selectedFolder);
  const rootRooms = roomsInFolder(selectedFolder);
  if (!rootFolders.length && !rootRooms.length){
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 5;
    td.className = 'fd-empty';
    td.textContent = 'empty folder';
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }
  // Pre-order walk: each folder's rooms, then recurse into its subfolders.
  const walk = (folderId, depth) => {
    childFolders(folderId).forEach(sub => {
      tbody.appendChild(folderDetailFolderRow(sub, depth));
      walk(sub.id, depth + 1);
    });
    roomsInFolder(folderId).forEach(r => {
      tbody.appendChild(folderDetailRoomRow(r, depth));
    });
  };
  walk(selectedFolder, 0);
}

function fdIndent(depth){ return '\\u00A0\\u00A0'.repeat(depth); }

function fdDetailsLink(onClick){
  const a = document.createElement('a');
  a.className = 'fd-details';
  a.textContent = 'Details';
  a.addEventListener('click', onClick);
  return a;
}

// A subfolder row: name (indented) + Details link that drills into it.
function folderDetailFolderRow(f, depth){
  const tr = document.createElement('tr');
  const nameTd = document.createElement('td');
  nameTd.className = 'fd-name';
  const indent = document.createElement('span');
  indent.textContent = fdIndent(depth);
  const ic = document.createElement('span');
  ic.className = 'fd-icon';
  ic.innerHTML = CHAT_ICON_FOLDER;
  nameTd.appendChild(indent);
  nameTd.appendChild(ic);
  nameTd.appendChild(document.createTextNode(' ' + f.name));
  tr.appendChild(nameTd);
  tr.appendChild(document.createElement('td'));               // agents (blank)
  const mTd = document.createElement('td'); mTd.className = 'fd-num'; tr.appendChild(mTd);  // messages (blank)
  const lTd = document.createElement('td'); lTd.className = 'fd-time'; tr.appendChild(lTd);  // last message (blank)
  const actTd = document.createElement('td');
  actTd.appendChild(fdDetailsLink(() => {
    selectedFolder = f.id;
    currentRoom = null;
    renderRooms();
    showFolderDetail();
    chatSyncUrl();
  }));
  tr.appendChild(actTd);
  return tr;
}

// A room row: name (indented) + agents + message count + last message time,
// plus a Details link that opens the chatroom (reuses selectRoom).
function folderDetailRoomRow(r, depth){
  const d = roomDetailsMap.get(r.uuid) || {};
  const tr = document.createElement('tr');
  const nameTd = document.createElement('td');
  nameTd.className = 'fd-name';
  nameTd.textContent = fdIndent(depth) + r.name;
  tr.appendChild(nameTd);
  const agentsTd = document.createElement('td');
  agentsTd.textContent = (d.agents || []).join(', ');
  tr.appendChild(agentsTd);
  const mTd = document.createElement('td');
  mTd.className = 'fd-num';
  mTd.textContent = (d.message_count != null) ? d.message_count : '';
  tr.appendChild(mTd);
  const lastTd = document.createElement('td');
  lastTd.className = 'fd-time';
  lastTd.textContent = d.last_message_at ? d.last_message_at : '—';
  tr.appendChild(lastTd);
  const actTd = document.createElement('td');
  actTd.appendChild(fdDetailsLink(() => { selectRoom(r.uuid); }));
  tr.appendChild(actTd);
  return tr;
}

// A folder row: the folder icon flips open when expanded and the folder has
// children. Click toggles expand/collapse. Ported from cronFolderLi.
function folderLi(f){
  const li = document.createElement('li');
  const kids = childFolders(f.id);
  const kidRooms = roomsInFolder(f.id);
  const hasKids = (kids.length + kidRooms.length) > 0;
  const expanded = isExpanded(f.id);
  // A real anchor so CMD/Ctrl/middle click opens the folder view in a new
  // tab; a plain click is intercepted below and selects/toggles in-page.
  const node = document.createElement('a');
  node.className = 'chat-node' + (selectedFolder === f.id ? ' sel' : '');
  node.href = '/chat?id=' + encodeURIComponent(f.id);
  const icon = document.createElement('span');
  icon.className = 'chat-ficon';
  icon.innerHTML = (expanded && hasKids) ? CHAT_ICON_FOLDER_OPEN : CHAT_ICON_FOLDER;
  const label = document.createElement('span');
  label.className = 'chat-folder-label';
  label.textContent = f.name;
  node.appendChild(icon);
  node.appendChild(label);
  node.title = f.name;
  node.addEventListener('click', (e) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;  // browser handles new tab/window
    e.preventDefault();
    // First click selects the folder (shows its contents table); clicking the
    // already-selected folder toggles its expand/collapse (mirrors /cron).
    const wasSelected = (selectedFolder === f.id);
    if (wasSelected){
      expandedFolders[f.id] = !isExpanded(f.id);
      saveExpandState();
    } else {
      selectedFolder = f.id;
      currentRoom = null;  // a folder and a room are never selected at once
    }
    renderRooms();
    showFolderDetail();
    chatSyncUrl();
  });
  makeDraggable(node, 'folder', f.id);
  makeFolderDrop(node, f.id);
  node.appendChild(buildFolderMenu(f.id));
  li.appendChild(node);
  if (expanded && hasKids){
    const ul = document.createElement('ul');
    kids.forEach(c => ul.appendChild(folderLi(c)));
    kidRooms.forEach(r => { const rli = document.createElement('li'); rli.appendChild(roomNode(r)); ul.appendChild(rli); });
    li.appendChild(ul);
  }
  return li;
}

// A room row — keeps the existing .room-row/.room markup (name, sub, unread,
// kebab) so selection/menus look identical to today, wrapped for drag-drop.
function roomNode(r){
  const isActive = r.uuid === currentRoom;
  const row = document.createElement('div');
  row.className = 'room-row' + (isActive ? ' active' : '');
  // A real anchor so CMD/Ctrl/middle click opens the chat in a new tab; a
  // plain click is intercepted below and selects the room in-page instead.
  const btn = document.createElement('a');
  btn.className = 'room' + (isActive ? ' active' : '');
  btn.href = '/chat?id=' + encodeURIComponent(r.uuid);
  btn.draggable = false;  // the row is the drag source, not the link's URL
  btn.dataset.room = r.uuid;
  const name = document.createElement('span');
  name.className = 'room-name';
  name.textContent = r.name;
  btn.appendChild(name);
  const n = unread[r.uuid] || 0;
  if (n > 0){
    const dot = document.createElement('span');
    dot.className = 'unread';
    dot.textContent = n;
    btn.appendChild(dot);
  }
  btn.addEventListener('click', (e) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;  // browser handles new tab/window
    e.preventDefault();
    selectRoom(r.uuid);
  });
  row.appendChild(btn);
  if (isActive) row.appendChild(buildRoomMenu(r.uuid));
  makeDraggable(row, 'room', r.uuid);
  makeRoomDrop(row, r.uuid);
  return row;
}

// ---- drag & drop (ported from static/cron.js) ----
function folderInSubtree(candidateId, rootId){
  let cur = folderById(candidateId);
  while (cur){
    if (cur.id === rootId) return true;
    cur = cur.parentId ? folderById(cur.parentId) : null;
  }
  return false;
}
function moveFolder(folderId, targetParentId, atStart){
  targetParentId = targetParentId || null;
  if (folderId === targetParentId) return;
  if (targetParentId && folderInSubtree(targetParentId, folderId)) return;  // no cycles
  const f = folderById(folderId);
  if (!f) return;
  f.parentId = targetParentId;
  folders = folders.filter(x => x.id !== folderId);
  if (atStart){
    const i = folders.findIndex(x => (x.parentId || null) === targetParentId);
    if (i < 0) folders.push(f); else folders.splice(i, 0, f);
  } else {
    let at = folders.length;
    for (let i = folders.length - 1; i >= 0; i--){
      if ((folders[i].parentId || null) === targetParentId){ at = i + 1; break; }
    }
    folders.splice(at, 0, f);
  }
  saveTree();
}
function moveFolderBeside(folderId, targetFolderId, after){
  if (folderId === targetFolderId) return;
  const target = folderById(targetFolderId);
  if (!target) return;
  const newParent = target.parentId || null;
  if (newParent && folderInSubtree(newParent, folderId)) return;  // no cycles
  const f = folderById(folderId);
  if (!f) return;
  f.parentId = newParent;
  folders = folders.filter(x => x.id !== folderId);
  const ti = folders.findIndex(x => x.id === targetFolderId);
  if (ti < 0) folders.push(f);
  else folders.splice(after ? ti + 1 : ti, 0, f);
  saveTree();
}
function moveRoom(roomUuid, targetFolderId, beforeRoomUuid){
  targetFolderId = targetFolderId || null;
  const idx = rooms.findIndex(r => r.uuid === roomUuid);
  if (idx < 0) return;
  const room = rooms.splice(idx, 1)[0];
  room.folderId = targetFolderId;
  let insertAt = beforeRoomUuid ? rooms.findIndex(r => r.uuid === beforeRoomUuid) : -1;
  if (insertAt < 0){
    insertAt = rooms.length;
    for (let i = rooms.length - 1; i >= 0; i--){
      if ((rooms[i].folderId || null) === targetFolderId){ insertAt = i + 1; break; }
    }
  }
  rooms.splice(insertAt, 0, room);
  saveTree();
}
function makeDraggable(el, type, id){
  el.draggable = true;
  el.addEventListener('dragstart', e => {
    dragNode = {type: type, id: id};
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', id);  // Firefox needs data to start a drag
    el.classList.add('chat-dragging');
    document.querySelector('.rooms').classList.add('dragging-on');  // reveal root drop zone
    e.stopPropagation();
  });
  el.addEventListener('dragend', () => {
    dragNode = null;
    document.querySelector('.rooms').classList.remove('dragging-on');
    renderRooms();
  });
}
function dropInto(folderId, atStart){
  if (!dragNode) return;
  const dragged = dragNode;
  if (dragged.type === 'room'){
    let beforeUuid = null;
    if (atStart){
      const first = rooms.find(r =>
        (r.folderId || null) === (folderId || null) && r.uuid !== dragged.id);
      beforeUuid = first ? first.uuid : null;
    }
    moveRoom(dragged.id, folderId, beforeUuid);
  } else {
    moveFolder(dragged.id, folderId, atStart);
  }
  if (folderId){ expandedFolders[folderId] = true; saveExpandState(); }
  dragNode = null;
  renderRooms();
}
function makeFolderDrop(node, folderId){
  const zoneOf = e => {
    if (dragNode && dragNode.type === 'room') return 'into';
    const r = node.getBoundingClientRect();
    const y = e.clientY - r.top;
    if (y < r.height / 3) return 'before';
    if (y > r.height * 2 / 3) return 'after';
    return 'into';
  };
  const okFor = z => {
    if (!dragNode) return false;
    if (dragNode.type === 'room') return z === 'into';
    if (folderId === dragNode.id) return false;
    if (z === 'into') return !folderInSubtree(folderId, dragNode.id);
    const t = folderById(folderId);
    const np = t ? (t.parentId || null) : null;
    return !(np && folderInSubtree(np, dragNode.id));
  };
  const clear = () => node.classList.remove('chat-drop-before', 'chat-drop-after', 'chat-drop-target');
  node.addEventListener('dragover', e => {
    if (!dragNode) return;
    e.stopPropagation();
    const z = zoneOf(e);
    if (!okFor(z)){ clear(); return; }
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    node.classList.toggle('chat-drop-before', z === 'before');
    node.classList.toggle('chat-drop-after', z === 'after');
    node.classList.toggle('chat-drop-target', z === 'into');
  });
  node.addEventListener('dragleave', clear);
  node.addEventListener('drop', e => {
    if (!dragNode) return;
    e.stopPropagation();
    const z = zoneOf(e);
    if (!okFor(z)){ clear(); return; }
    e.preventDefault();
    clear();
    if (z === 'into'){
      dropInto(folderId, false);
    } else {
      moveFolderBeside(dragNode.id, folderId, z === 'after');
      dragNode = null;
      renderRooms();
    }
  });
}
function makeRoomDrop(node, roomUuid){
  const isAfter = e => {
    const r = node.getBoundingClientRect();
    return (e.clientY - r.top) > r.height / 2;
  };
  node.addEventListener('dragover', e => {
    if (!dragNode) return;
    e.preventDefault(); e.stopPropagation();
    e.dataTransfer.dropEffect = 'move';
    const after = isAfter(e);
    node.classList.toggle('chat-drop-after', after);
    node.classList.toggle('chat-drop-before', !after);
  });
  node.addEventListener('dragleave', () => node.classList.remove('chat-drop-before', 'chat-drop-after'));
  node.addEventListener('drop', e => {
    if (!dragNode) return;
    e.preventDefault(); e.stopPropagation();
    const after = isAfter(e);
    node.classList.remove('chat-drop-before', 'chat-drop-after');
    dropOnRoom(roomUuid, after);
  });
}
function dropOnRoom(targetUuid, after){
  if (!dragNode) return;
  if (dragNode.type === 'room' && dragNode.id === targetUuid) return;  // onto itself
  const dragged = dragNode;
  const target = rooms.find(r => r.uuid === targetUuid);
  const targetFolder = target ? (target.folderId || null) : null;
  if (dragged.type === 'room'){
    let beforeUuid = targetUuid;
    if (after){
      const ti = rooms.findIndex(r => r.uuid === targetUuid);
      beforeUuid = (ti + 1 < rooms.length) ? rooms[ti + 1].uuid : null;
    }
    if (beforeUuid === dragged.id) beforeUuid = null;
    moveRoom(dragged.id, targetFolder, beforeUuid);
  } else {
    moveFolder(dragged.id, targetFolder);
  }
  dragNode = null;
  renderRooms();
}
function wireRootDrop(el, atStart){
  el.addEventListener('dragover', e => {
    if (dragNode){ e.preventDefault(); e.stopPropagation(); e.dataTransfer.dropEffect = 'move'; el.classList.add('over'); }
  });
  el.addEventListener('dragleave', () => el.classList.remove('over'));
  el.addEventListener('drop', e => {
    if (dragNode){ e.preventDefault(); e.stopPropagation(); el.classList.remove('over'); dropInto(null, atStart); }
  });
}

// ---- persistence: debounced PUT of the tree (notes/ui-tree-persistence.md) ----
// The PUT only ever updates rows that already exist; creation and deletion are
// their own immediate requests. Any failure re-hydrates so the client converges
// on server truth instead of drifting.
let saveTimer = null;
let saveChain = Promise.resolve();   // serializes PUTs; every save appends to it
function saveTree(){
  renderRooms();
  if (saveTimer) clearTimeout(saveTimer);
  saveTimer = setTimeout(saveTreePush, 300);
}
function saveTreePush(){
  if (saveTimer){ clearTimeout(saveTimer); saveTimer = null; }
  saveChain = saveChain.then(doSaveTree);
  return saveChain;
}
// Per notes/ui-tree-persistence.md: "Flush or await a pending tree PUT before
// issuing a create or delete." Nothing else orders them against each other,
// and the two responses race — a PUT landing after the create/delete would put
// a stale token back, and 409 the next save for no visible reason.
function flushPendingTreeSave(){
  if (saveTimer) return saveTreePush();
  return saveChain;
}
async function doSaveTree(){
  if (!treeVersion){ await loadRooms(currentRoom); return; }  // no token -> re-hydrate, never blind-PUT
  const body = {
    folders: folders.map(f => ({id: f.id, name: f.name, parentId: f.parentId || null})),
    rooms: rooms.map(r => ({uuid: r.uuid, folderId: r.folderId || null})),
    version: treeVersion,
  };
  try {
    const resp = await fetch('/chat/api/tree', {
      method: 'PUT', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body),
    });
    const data = await resp.json();
    if (resp.status === 409){ await loadRooms(currentRoom); return; }  // stale -> re-hydrate
    // A 400 means our payload disagreed with the server about which rows
    // exist — re-hydrate rather than retry the same bad shape.
    if (!resp.ok) throw new Error(data.error || ('PUT /chat/api/tree -> ' + resp.status));
    treeVersion = data.version;
  } catch (e) {
    await loadRooms(currentRoom);  // recover to server truth on any error
  }
}

// The selected room's overflow (...) menu. Rename/Mute/Archive are placeholders
// (they just close the menu); Delete confirms and removes the room.
function buildRoomMenu(roomUuid){
  const wrap = document.createElement('div');
  wrap.className = 'room-actions';
  const kebab = document.createElement('button');
  kebab.type = 'button';
  kebab.className = 'room-kebab';
  kebab.setAttribute('aria-label', 'Room actions');
  kebab.setAttribute('aria-haspopup', 'menu');
  // Dots are drawn via CSS (.room-kebab::before) so they sit exactly on mid-y.
  const menu = document.createElement('div');
  menu.className = 'room-menu';
  menu.setAttribute('role', 'menu');
  menu.hidden = true;
  // Only wired-up items are shown (Mute/Archive are not implemented yet).
  [['Rename', ''], ['Copy room id', ''], ['Delete', 'danger']].forEach(([label, mod]) => {
    const item = document.createElement('button');
    item.type = 'button';
    item.className = 'item' + (mod ? ' ' + mod : '');
    item.setAttribute('role', 'menuitem');
    item.textContent = label;
    item.addEventListener('click', (e) => {
      e.stopPropagation();
      menu.hidden = true;
      if (label === 'Rename') openChatRenameModal(roomUuid);
      else if (label === 'Copy room id') copyIdToast(roomUuid, 'Room');
      else if (label === 'Delete') deleteRoom(roomUuid);
    });
    menu.appendChild(item);
  });
  kebab.addEventListener('click', (e) => {
    e.stopPropagation();  // don't let the row's click re-select / dismiss
    const willOpen = menu.hidden;
    document.querySelectorAll('.room-menu').forEach(m => { m.hidden = true; });
    if (willOpen){
      // Anchor the fixed menu at the kebab, left edges aligned; viewport-clamped.
      placeMenu(menu, kebab.getBoundingClientRect(), false);
    }
  });
  wrap.appendChild(kebab);
  wrap.appendChild(menu);
  return wrap;
}

// Folder kebab: New chat and Create subfolder (both created inside this
// folder), Rename folder, Copy folder id, Delete. The wrap is laid out
// (display:flex) but its visibility is governed by CSS — shown only when the
// folder node is selected (.chat-node.sel) or hovered, mirroring the rooms'
// active-only kebab.
function buildFolderMenu(folderId){
  const wrap = document.createElement('div');
  wrap.className = 'room-actions';
  wrap.style.display = 'flex';  // keep it laid out; CSS controls visibility
  const kebab = document.createElement('button');
  kebab.type = 'button';
  kebab.className = 'room-kebab';
  kebab.setAttribute('aria-label', 'Folder actions');
  const menu = document.createElement('div');
  menu.className = 'room-menu';
  menu.setAttribute('role', 'menu');
  menu.hidden = true;
  [['New chat', ''], ['Create subfolder', ''], ['Rename folder', ''], ['Copy folder id', ''], ['Delete', 'danger']].forEach(([label, mod]) => {
    const item = document.createElement('button');
    item.type = 'button';
    item.className = 'item' + (mod ? ' ' + mod : '');
    item.setAttribute('role', 'menuitem');
    item.textContent = label;
    item.addEventListener('click', (e) => {
      e.stopPropagation();
      e.preventDefault();  // the menu sits inside the folder's anchor — never follow it
      menu.hidden = true;
      if (label === 'New chat') openRoomModal(folderId);
      else if (label === 'Create subfolder') openFolderModal({mode: 'create', parentId: folderId});
      else if (label === 'Copy folder id') copyIdToast(folderId, 'Folder');
      else if (label === 'Delete') confirmDeleteFolder(folderId);
      else if (label === 'Rename folder') renameFolder(folderId);
    });
    menu.appendChild(item);
  });
  kebab.addEventListener('click', (e) => {
    e.stopPropagation();
    e.preventDefault();  // the kebab sits inside the folder's anchor — never follow it
    const willOpen = menu.hidden;
    document.querySelectorAll('.room-menu').forEach(m => { m.hidden = true; });
    if (willOpen){
      placeMenu(menu, kebab.getBoundingClientRect(), false);
    }
  });
  wrap.appendChild(kebab);
  wrap.appendChild(menu);
  return wrap;
}

// Inline-rename a folder: reuse the folder-create modal in "rename" mode.
function renameFolder(folderId){
  const f = folderById(folderId);
  if (!f) return;
  openFolderModal({mode: 'rename', folderId: folderId, current: f.name});
}

// ---- folder create / rename modal ----
let folderModalState = null;  // {mode:'create'|'rename', folderId?, parentId?, current?}
function openFolderModal(opts){
  folderModalState = opts || {mode: 'create', parentId: null};
  const parent = folderModalState.parentId ? folderById(folderModalState.parentId) : null;
  document.getElementById('chat-folder-title').textContent =
    folderModalState.mode === 'rename' ? 'Rename folder'
      : parent ? 'New subfolder in ' + parent.name : 'New folder';
  const input = document.getElementById('chat-folder-input');
  input.value = folderModalState.current || '';
  document.getElementById('chat-folder-create').textContent =
    folderModalState.mode === 'rename' ? 'Rename' : 'Create';
  document.getElementById('chat-folder-create').disabled = !input.value.trim();
  document.getElementById('ui-modal-backdrop').hidden = false;
  document.getElementById('chat-folder-modal').hidden = false;
  input.focus();
  input.select();
}
function closeFolderModal(){
  document.getElementById('chat-folder-modal').hidden = true;
  document.getElementById('ui-modal-backdrop').hidden = true;
  folderModalState = null;
}
async function confirmFolderModal(){
  const name = document.getElementById('chat-folder-input').value.trim();
  if (!name || !folderModalState) return;
  if (folderModalState.mode === 'rename'){
    const f = folderById(folderModalState.folderId);
    if (f){ f.name = name; saveTree(); }   // rename persists via the tree PUT
    closeFolderModal();
    return;
  }
  // create: POST, then re-hydrate so the new folder gets a server position.
  try {
    await flushPendingTreeSave();
    const resp = await fetch('/chat/api/folders', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({name: name, parent_uuid: folderModalState.parentId || null}),
    });
    if (!resp.ok) throw new Error('POST /chat/api/folders -> ' + resp.status);
  } catch (e) { alert(e); return; }
  // Open the parent, so the new subfolder is in view.
  if (folderModalState.parentId){
    expandedFolders[folderModalState.parentId] = true;
    saveExpandState();
  }
  closeFolderModal();
  await loadRooms(currentRoom);
}
document.getElementById('new-folder-btn').addEventListener('click', () => openFolderModal({mode: 'create', parentId: null}));
document.getElementById('chat-folder-cancel').addEventListener('click', closeFolderModal);
document.getElementById('chat-folder-create').addEventListener('click', confirmFolderModal);
document.getElementById('chat-folder-input').addEventListener('input', e => {
  document.getElementById('chat-folder-create').disabled = !e.target.value.trim();
});
document.getElementById('chat-folder-input').addEventListener('keydown', e => {
  if (e.key === 'Enter'){ e.preventDefault(); confirmFolderModal(); }
});

// ---- type-to-confirm destructive delete (folder or room) ----
let deleteModalState = null;  // {kind:'folder'|'room', id, name}
function fmtCount(n){ return Number(n).toLocaleString(); }
// A preview whose can_delete is false names the chat bridges bound to the
// room(s); the dialog explains and Delete stays disabled whatever is typed —
// the server's RESTRICT key would refuse it anyway.
function bridgeBlockerText(preview){
  const names = (preview.bindings || []).map(b => b.connector_name + ' (' + b.address_key + ')');
  return 'Cannot delete: ' + (names.length === 1 ? 'a chat bridge binding' : names.length + ' chat bridge bindings') +
    ' on /bridges still reference' + (names.length === 1 ? 's' : '') + ' ' +
    (preview.room_count != null ? 'rooms in this folder' : 'this room') + ': ' + names.join(', ') +
    '. Remove the binding' + (names.length === 1 ? '' : 's') + ' first.';
}
function openDeleteModal(state, message, confirmName, blocked){
  deleteModalState = state;
  document.getElementById('chat-delete-title').textContent =
    state.kind === 'folder' ? 'Delete folder' : 'Delete room';
  document.getElementById('chat-delete-msg').textContent = message;
  document.getElementById('chat-delete-name').textContent = confirmName;
  const input = document.getElementById('chat-delete-input');
  input.value = '';
  const confirmBtn = document.getElementById('chat-delete-confirm');
  confirmBtn.disabled = true;
  input.oninput = () => { confirmBtn.disabled = blocked || (input.value !== confirmName); };
  document.getElementById('ui-modal-backdrop').hidden = false;
  document.getElementById('chat-delete-modal').hidden = false;
  input.focus();
}
function closeDeleteModal(){
  document.getElementById('chat-delete-modal').hidden = true;
  document.getElementById('ui-modal-backdrop').hidden = true;
  deleteModalState = null;
}
async function confirmDeleteFolder(folderId){
  const f = folderById(folderId);
  if (!f) return;
  let preview;
  try {
    preview = await getJSON('/chat/api/folders/' + folderId + '/delete-preview');
  } catch (e) { alert(e); return; }
  const blocked = preview.can_delete === false;
  const msg = blocked ? bridgeBlockerText(preview) : 'Are you sure you want to delete ' +
    fmtCount(preview.room_count) + (preview.room_count === 1 ? ' chatroom' : ' chatrooms') +
    ' containing ' + fmtCount(preview.message_count) +
    (preview.message_count === 1 ? ' message' : ' messages') + '? This cannot be undone.';
  openDeleteModal({kind: 'folder', id: folderId, name: f.name}, msg, f.name, blocked);
}
async function deleteRoom(uuid){
  const room = rooms.find(r => r.uuid === uuid);
  if (!room) return;
  let preview;
  try {
    preview = await getJSON('/chat/api/rooms/' + uuid + '/delete-preview');
  } catch (e) { alert(e); return; }
  const blocked = preview.can_delete === false;
  const msg = blocked ? bridgeBlockerText(preview) : 'Are you sure you want to delete # ' + preview.room_name + ' containing ' +
    fmtCount(preview.message_count) +
    (preview.message_count === 1 ? ' message' : ' messages') + '? This cannot be undone.';
  openDeleteModal({kind: 'room', id: uuid, name: preview.room_name}, msg, preview.room_name, blocked);
}
async function performConfirmedDelete(){
  if (!deleteModalState) return;
  const {kind, id} = deleteModalState;
  const url = kind === 'folder' ? '/chat/api/folders/' + id : '/chat/api/rooms/' + id;
  try {
    await flushPendingTreeSave();
    const r = await fetch(url, {method: 'DELETE'});
    if (r.status === 409){
      // A binding was added after the preview: the server refused. Say who.
      const d = await r.json().catch(() => ({}));
      const who = (d.blockers || []).map(b => b.connector_name + ' (' + b.address_key + ')').join(', ');
      throw new Error((d.error || 'refused') + (who ? ': ' + who : ''));
    }
    if (!r.ok) throw new Error('DELETE ' + url + ' -> ' + r.status);
  } catch (e) { alert(e); return; }
  if (kind === 'room') delete unread[id];
  closeDeleteModal();
  // Was the open room removed? Directly (room delete) or because its folder
  // (which may have held it) was deleted. Clear currentRoom BEFORE re-hydrating
  // so loadRooms doesn't try to reselect the now-deleted room — it auto-selects
  // rooms[0] in a single pass.
  const hadOpenRoom = currentRoom;
  if (kind === 'room' && currentRoom === id) currentRoom = null;
  if (kind === 'folder' && selectedFolder === id) selectedFolder = null;
  await loadRooms(currentRoom);
  chatSyncUrl();  // reflect the post-delete selection (clears a stale ?id=)
  // If the open room is gone after re-hydration (room delete, or a folder
  // delete that contained it) and nothing got auto-selected, clear the pane.
  if (hadOpenRoom && !rooms.some(r => r.uuid === hadOpenRoom) && !currentRoom){
    log.innerHTML = '';
    renderSidebar();
  }
}
document.getElementById('chat-delete-cancel').addEventListener('click', closeDeleteModal);
document.getElementById('chat-delete-confirm').addEventListener('click', performConfirmedDelete);

// Dismiss any open room overflow menu on an outside click or Escape.
document.addEventListener('click', () => {
  document.querySelectorAll('.room-menu').forEach(m => { m.hidden = true; });
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') document.querySelectorAll('.room-menu').forEach(m => { m.hidden = true; });
});

// The id of the node currently inspected (room > folder > none). A single
// ?id=<uuid> mirrors it (like /cron's ?id=), addressing either a room or a
// folder — uuids are globally unique across kinds.
function chatCurrentSelectionId(){
  if (currentRoom) return currentRoom;
  if (selectedFolder) return selectedFolder;
  return null;
}
function chatSyncUrl(){
  const url = new URL(window.location);
  url.searchParams.delete('room');  // migrate off the old per-kind param
  url.searchParams.delete('msg');   // a one-shot deep-link anchor, already consumed
  const id = chatCurrentSelectionId();
  if (id) url.searchParams.set('id', id); else url.searchParams.delete('id');
  history.replaceState(null, '', url);
}

async function selectRoom(uuid, scrollMsgId){
  currentRoom = uuid;
  sourcesMessageUuid = null;
  selectedFolder = null;  // opening a room clears any folder selection
  hideFolderDetail();     // swap the right pane back to the chat view
  unread[uuid] = 0;
  lastId = 0;
  renderedIds = new Set();
  streamingBase = {};
  expandedSections = new Set();
  collapsedSections = new Set();
  roomPages = [];
  currentPageNo = 0;
  chatSyncUrl();          // mirror the open room into ?id= so a reload reopens it
  renderRooms();
  syncSidebarModeOptions();
  log.innerHTML = '';
  syncStopButton();  // the previous room's button must not survive the switch
  syncRoomLayout();
  draftLoad(uuid);        // each room keeps its own unsent text
  input.focus();
  // Open on the newest page — or, for a deep link, the page holding it.
  let pages = [];
  try { pages = await getJSON('/chat/api/rooms/' + uuid + '/pages'); } catch (_) {}
  if (uuid !== currentRoom) return;  // room switched while loading
  roomPages = pages;
  currentPageNo = pageHolding(Number(scrollMsgId)) || pages.length;
  const msgs = await getJSON(pageRowsUrl(uuid));
  if (uuid !== currentRoom) return;  // room switched while loading
  appendMessages(msgs);
  syncPageBanner();
  renderSidebar();  // members/stats reflect the now-open room — resizes the log,
                    // so toggle it BEFORE scrolling or we land a line short.
  scrollLogToBottom();
  if (scrollMsgId) scrollToMessage(scrollMsgId);
}

// Deep-link scroll: bring a specific message (by its int id, the DOM's
// data-message-id) into view and flash it. Runs after the open's
// scroll-to-bottom settles (and a sidebar resize), so it wins the final scroll.
function scrollToMessage(msgId){
  let tries = 0;
  const go = () => {
    const el = log.querySelector('[data-message-id="' + msgId + '"]');
    if (el){
      el.scrollIntoView({behavior: 'smooth', block: 'center'});
      el.classList.add('msg-highlight');
      setTimeout(() => el.classList.remove('msg-highlight'), 2600);
    } else if (tries++ < 5){
      setTimeout(go, 80);  // the message may still be rendering/laying out
    }
  };
  setTimeout(go, 80);
}

// Pull rows posted since `lastId`. Arriving messages must never move a reader
// who has scrolled back: follow the tail only for someone already sitting at
// it, so a live run streams into view while reading older history stays put.
// `opts.force` is for the operator's own send — they just wrote the newest
// message, so take them to it wherever they were.
async function fetchNew(uuid, opts){
  if (uuid !== currentRoom) return;
  if (!onNewestPage()) return;  // an older page is history; new rows wait on the newest
  const msgs = await getJSON('/chat/api/rooms/' + uuid + '/messages?after=' + lastId);
  if (uuid !== currentRoom || !msgs.length || !onNewestPage()) return;  // re-check after await
  // Measured BEFORE the append and after the await: appending grows
  // scrollHeight, so the same reading taken afterwards would call someone who
  // was at the bottom "scrolled up" and strand them one screen short.
  const follow = (opts && opts.force) || isNearBottom();
  appendMessages(msgs);
  growNewestPage(msgs);
  if (follow) scrollLogToBottom();
  if (activeSidebarMode() === 'stats') renderStats();  // keep the live message count fresh
  // An unpinned Sources panel follows the newest reply with sources.
  if (activeSidebarMode() === 'sources' && !sourcesMessageUuid) renderSources();
}

async function loadRooms(selectUuid, scrollMsgId){
  const tree = await getJSON('/chat/api/tree');
  folders = (tree && tree.folders) || [];
  rooms = (tree && tree.rooms) || [];
  treeVersion = (tree && tree.version) || null;
  chatDefaultModel = (tree && tree.default_model_uuid) || null;
  renderRooms();
  // A deep-linked id may name a FOLDER (?id=<folder>) — select its contents
  // table instead of a room.
  if (selectUuid && folders.some(f => f.id === selectUuid)){
    selectedFolder = selectUuid;
    currentRoom = null;
    renderRooms();
    showFolderDetail();
    chatSyncUrl();
    return;
  }
  let target = selectUuid || currentRoom;
  // Fall back to the top-most room in the hierarchy when nothing is requested,
  // or when the requested one is missing (e.g. a stale ?id= for a deleted room).
  if (!target || !rooms.some(r => r.uuid === target)){
    target = firstRoomInTree(null);
  }
  if (target) await selectRoom(target, scrollMsgId);
  else chatSyncUrl();  // nothing to open (no rooms) — clear a stale ?id=
}

// The composer's text is kept per room in localStorage as it is typed, so a
// send that fails, a reload or a crashed tab never costs a typed message. The
// draft is dropped only once the server has the message.
const DRAFT_PREFIX = 'chat-draft:';
function draftSave(){
  if (!currentRoom) return;
  try {
    if (input.value) localStorage.setItem(DRAFT_PREFIX + currentRoom, input.value);
    else localStorage.removeItem(DRAFT_PREFIX + currentRoom);
  } catch (_) { /* storage unavailable (private mode) or full */ }
}
function draftLoad(uuid){
  let text = '';
  try { text = localStorage.getItem(DRAFT_PREFIX + uuid) || ''; } catch (_) {}
  input.value = text;
  autoGrow();
}
function draftDrop(uuid){
  try { localStorage.removeItem(DRAFT_PREFIX + uuid); } catch (_) {}
}

async function send(){
  const text = input.value.trim();
  const room = currentRoom;
  if (!text || !room) return;
  input.value = '';
  autoGrow();  // collapse back to one line after sending
  try {
    await postJSON('/chat/api/rooms/' + room + '/messages', { text });
  } catch (e) {
    // The composer was cleared optimistically, so a failed POST silently ate
    // what was typed and left the room looking like nothing happened. Put the
    // text back and say so — losing a message with no error is the worst of
    // both outcomes.
    input.value = text;
    autoGrow();
    input.focus();
    chatToast('Message not sent: ' + e.message + ' — your text is back in the box.');
    return;
  }
  // Text typed into this room while the send was in flight is a new draft.
  if (room === currentRoom && input.value) draftSave();
  else draftDrop(room);
  // don't wait for the SSE round-trip; force the scroll because this row is
  // the operator's own — they are following the conversation, not reading back.
  // Sent from an older page, the conversation continues on the newest: go there.
  if (!onNewestPage()) await openPage(roomPages.length);
  else await fetchNew(currentRoom, {force: true});
  input.focus();
}

form.addEventListener('submit', send);

// ---- room rename modal (notes/ui-modal-rename.md) ----
// Opened from the room's ... menu; all editing happens in the modal, so a
// typed-but-unconfirmed name can't be silently lost. The room's name is shown
// on its row in the left panel, so the pane itself carries no title bar.
let chatRenameOriginal = null;   // the stored name at open (null = modal closed)
let chatRenameRoom = null;       // the uuid of the room being renamed
function openChatRenameModal(roomUuid){
  const room = rooms.find(r => r.uuid === roomUuid);
  if (!room) return;
  chatRenameRoom = roomUuid;
  chatRenameOriginal = room.name;
  const input = document.getElementById('chat-rename-input');
  input.value = room.name;
  syncChatRenameConfirm();
  document.getElementById('ui-modal-backdrop').hidden = false;
  document.getElementById('chat-rename-modal').hidden = false;
  input.focus();
  input.setSelectionRange(input.value.length, input.value.length);
}
function closeChatRenameModal(){
  document.getElementById('chat-rename-modal').hidden = true;
  document.getElementById('ui-modal-backdrop').hidden = true;
  chatRenameOriginal = null;
  chatRenameRoom = null;
}
// Rename is enabled only for a non-empty name that actually differs.
function syncChatRenameConfirm(){
  const v = document.getElementById('chat-rename-input').value.trim();
  document.getElementById('chat-rename-confirm').disabled =
    v === '' || chatRenameOriginal === null || v === chatRenameOriginal;
}
async function confirmChatRenameModal(){
  const room = rooms.find(r => r.uuid === chatRenameRoom);
  const v = document.getElementById('chat-rename-input').value.trim();
  if (!room || !v || v === chatRenameOriginal) return;
  try {
    await postJSON('/chat/api/rooms/' + room.uuid + '/rename', { name: v });
  } catch (e) {
    alert('Rename failed: ' + e.message);
    return;
  }
  room.name = v;
  closeChatRenameModal();
  renderRooms();  // reflect the new name in the left panel
  chatToast('Renamed to “' + v + '”');
}
document.getElementById('chat-rename-cancel').addEventListener('click', closeChatRenameModal);
document.getElementById('chat-rename-confirm').addEventListener('click', confirmChatRenameModal);
document.getElementById('chat-rename-input').addEventListener('input', syncChatRenameConfirm);
document.getElementById('chat-rename-input').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !document.getElementById('chat-rename-confirm').disabled){
    e.preventDefault(); confirmChatRenameModal();
  }
});

// Members edits a group chat's agents; assistant and direct rooms have fixed
// members, so it maps to Settings there. Bridge posts as the direct-chat
// responder, which only a direct room has: map it to Settings elsewhere.
// Settings itself exists for every room type — the model picker + system
// prompt for a direct room, the persona picker otherwise — so it is never
// mapped away. Stats/Export are shared.
function effectiveSidebarMode(){
  const direct = currentRoomIsDirect();
  if (!currentRoomIsGroup() && sidebarMode === 'members') return 'settings';
  if (!direct && sidebarMode === 'bridge') return 'settings';
  return sidebarMode;
}
// What the right pane is actually showing: the mapped mode, or 'hidden' when
// no room is open (the folder view has nothing for a panel to be about).
function activeSidebarMode(){
  return currentRoom ? effectiveSidebarMode() : 'hidden';
}
function persistSidebarPrefs(){
  try {
    localStorage.setItem(SIDEBAR_MODE_KEY, sidebarMode);
  } catch (e) {}
}
// Keep the select honest for the open room: hide the option that doesn't
// apply to its type, and point the value at what is actually displayed.
// Members only applies to a group chat (the one type with editable members)
// and Bridge only to a direct room (the one responder to post as), so each is
// hidden elsewhere; Settings applies to every room type, so it's always shown.
function syncSidebarModeOptions(){
  const direct = currentRoomIsDirect();
  const membersOpt = sidebarModeSel.querySelector('option[value="members"]');
  membersOpt.hidden = membersOpt.disabled = !currentRoomIsGroup();
  const bridgeOpt = sidebarModeSel.querySelector('option[value="bridge"]');
  bridgeOpt.hidden = bridgeOpt.disabled = !direct;
  if (currentRoom) sidebarModeSel.value = effectiveSidebarMode();
}

// Right sidebar: members / stats / settings / bridge / history / sources / context / export.
async function renderSidebar(){
  const mode = activeSidebarMode();
  // Only the Sources panel marks a pill as the one it lists.
  log.querySelectorAll('.sources-shown').forEach(b => b.classList.remove('sources-shown'));
  if (mode === 'hidden'){
    splitEl.classList.remove('sidebar-open');
    sidebarEl.innerHTML = '';
    return;
  }
  splitEl.classList.add('sidebar-open');
  if (mode === 'members') await renderMembers();
  else if (mode === 'stats') renderStats();
  else if (mode === 'settings') await renderSettingsPanel();
  else if (mode === 'bridge') renderBridgePanel();
  else if (mode === 'history') renderHistory();
  else if (mode === 'sources') renderSources();
  else if (mode === 'context') renderContext();
  else if (mode === 'export') renderExport();
}

// The Context panel: links to the pages that show what the assistant is, or
// is going to be, given about this room. One entry per kind of context: a
// link, and under it a line saying what the page holds.
const CONTEXT_PAGES = [
  {
    label: 'Chatroom chunk summaries',
    href: room => '/assistant/housekeeping/room/' + encodeURIComponent(room),
    note: 'The room’s messages in chunks, each summarized after a turn. '
      + 'The page also shows the summaries as text for the assistant’s prompt, '
      + 'with the number of characters. A turn is given them when assistant.room_background is on.',
  },
];
function renderContext(){
  const room = currentRoom;
  sidebarEl.innerHTML = '';
  const lede = document.createElement('p');
  lede.className = 'ds-note';
  lede.textContent = 'What the assistant knows about this room besides its newest messages.';
  sidebarEl.appendChild(lede);
  CONTEXT_PAGES.forEach(page => {
    const a = document.createElement('a');
    a.className = 'ctx-link';
    a.href = page.href(room);
    a.textContent = page.label;
    sidebarEl.appendChild(a);
    const note = document.createElement('p');
    note.className = 'ds-note ctx-note';
    note.textContent = page.note;
    sidebarEl.appendChild(note);
  });
}

// Open the Sources panel on one reply.
function openSources(messageUuid){
  sourcesMessageUuid = messageUuid;
  sidebarMode = 'sources';
  persistSidebarPrefs();
  syncSidebarModeOptions();
  renderSidebar();
}

// A reply's items: 'used' are the sources it cited (meta.sources), 'unused'
// the items its reads showed that it did not cite (meta.unused_sources).
function replySources(row, which){
  const list = ((row && row.meta) || {})[which === 'used' ? 'sources' : 'unused_sources'];
  return Array.isArray(list) ? list : [];
}

// The reply the Sources panel lists: the chosen one while it is in view, else
// the newest reply in view that has sources, used or unused.
function sourcedRow(){
  const rows = [...log.querySelectorAll('.msg')].map(el => el._row)
    .filter(r => r && (replySources(r, 'used').length || replySources(r, 'unused').length));
  const chosen = sourcesMessageUuid && rows.find(r => r.uuid === sourcesMessageUuid);
  return chosen || (rows.length ? rows[rows.length - 1] : null);
}

// The Sources panel: the items one reply rests on (meta.sources, checked and
// resolved by agents/reply_sources.py) and the items its turn checked without
// citing (meta.unused_sources), filtered by All / Used / Unused, numbered,
// each linked to its page when it has one, with its kind and its link to copy.
function renderSources(){
  sidebarEl.innerHTML = '';
  const row = sourcedRow();
  if (!row){
    const note = document.createElement('p');
    note.className = 'ds-note';
    note.textContent = 'No reply in view lists sources.';
    sidebarEl.appendChild(note);
    return;
  }
  log.querySelectorAll('.sources-btn').forEach(b => {
    if (b.dataset.messageUuid === row.uuid) b.classList.add('sources-shown');
  });
  const forLine = document.createElement('p');
  forLine.className = 'src-for';
  const go = document.createElement('button');
  go.type = 'button';
  go.textContent = 'the reply at ' + (row.timestamp || '');
  go.title = 'Scroll to this reply';
  go.addEventListener('click', () => scrollToMessage(row.id));
  forLine.appendChild(document.createTextNode('For '));
  forLine.appendChild(go);
  sidebarEl.appendChild(forLine);
  const used = replySources(row, 'used');
  const unused = replySources(row, 'unused');
  const filter = document.createElement('div');
  filter.className = 'src-filter';
  filter.setAttribute('role', 'group');
  filter.setAttribute('aria-label', 'Which sources to list');
  [['all', 'All', used.length + unused.length], ['used', 'Used', used.length],
   ['unused', 'Unused', unused.length]].forEach(([value, label, count]) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = label + ' ' + count;
    b.setAttribute('aria-pressed', sourcesFilter === value ? 'true' : 'false');
    b.addEventListener('click', () => {
      sourcesFilter = value;
      try { localStorage.setItem(SOURCES_FILTER_KEY, value); } catch (e) {}
      renderSources();
    });
    filter.appendChild(b);
  });
  sidebarEl.appendChild(filter);
  const shown = [];
  if (sourcesFilter !== 'unused') used.forEach(s => shown.push([s, false]));
  if (sourcesFilter !== 'used') unused.forEach(s => shown.push([s, true]));
  if (!shown.length){
    const note = document.createElement('p');
    note.className = 'ds-note';
    note.textContent = sourcesFilter === 'used' ? 'This reply cited nothing.'
      : 'Every item this reply checked, it cited.';
    sidebarEl.appendChild(note);
    return;
  }
  const list = document.createElement('ol');
  list.className = 'src-list';
  shown.forEach(([source, isUnused]) => {
    const item = document.createElement('li');
    if (isUnused) item.className = 'src-unused';
    const name = document.createElement('div');
    name.className = 'src-name';
    const label = source.name || source.link || '';
    // A diary link opens on its page, also on replies stored before diary
    // sources carried that page.
    const url = source.url || (String(source.link || '').startsWith('diary:')
      ? '/diary/passage?citation=' + encodeURIComponent(source.link) : null);
    if (url){
      const a = document.createElement('a');
      a.href = url;
      a.target = '_blank';
      a.rel = 'noopener';
      a.textContent = label;
      name.appendChild(a);
    } else {
      name.textContent = label;
    }
    const meta = document.createElement('div');
    meta.className = 'src-meta';
    if (isUnused && sourcesFilter === 'all'){
      const tag = document.createElement('span');
      tag.className = 'src-tag';
      tag.textContent = 'unused';
      tag.title = 'Checked this turn; the reply did not cite it';
      meta.appendChild(tag);
    }
    meta.appendChild(document.createTextNode((source.kind || '') + ' · '));
    const link = document.createElement('span');
    link.className = 'src-link';
    link.textContent = source.link || '';
    meta.appendChild(link);
    item.appendChild(name);
    item.appendChild(meta);
    list.appendChild(item);
  });
  sidebarEl.appendChild(list);
}

// Settings has two shapes: a direct room configures the model it talks to and
// its system prompt; an agents room picks which persona the assistant speaks
// with. Neither applies to the other room type.
async function renderSettingsPanel(){
  if (currentRoomIsDirect()) return renderDirectSettings();
  return renderAgentsSettings();
}

// Persona picker for an agents room: one section per persona-capable member.
// Today that is the assistant; a room with a math assistant and a physics
// assistant renders one section each, from the same response. Fetched on open
// (user activity, not polling). Applied from that member's next reply.
async function renderAgentsSettings(){
  const room = currentRoom;
  sidebarEl.innerHTML = '';
  let data;
  try {
    data = await getJSON('/chat/api/rooms/' + room + '/personas');
  } catch (e) {
    const err = document.createElement('p');
    err.className = 'ds-note';
    err.textContent = 'Could not load personas.';
    sidebarEl.appendChild(err);
    return;
  }
  if (room !== currentRoom || activeSidebarMode() !== 'settings') return;  // changed while loading
  const members = data.members || [];
  if (!members.length){
    const note = document.createElement('p');
    note.className = 'ds-note';
    note.textContent = 'No assistant in this room, so there is no persona to set.';
    sidebarEl.appendChild(note);
    return;
  }
  members.forEach(m => renderPersonaMemberSection(m, members.length > 1));
  await renderAnswerModeSection(room);
  if (room !== currentRoom || activeSidebarMode() !== 'settings') return;
  renderContinueSection(room);
  await renderToolsSection(room);
}

// Answer mode: how the assistant answers a request in this room. Loop is the
// step-by-step loop; Plan plans its reads up front and runs them; Both runs
// the loop and then the plan on the same request and shows the two answers as
// Response A and Response B (docs/superpowers/specs/2026-12-07-answer-mode-ab-design.md).
const ANSWER_MODE_LABELS = {loop: 'Loop', plan: 'Plan', both: 'Both (A/B)'};
const ANSWER_MODE_HELP = {
  loop: 'Decides one read at a time, then replies.',
  plan: 'Plans its reads up front, runs them, then answers. Every call is on /assistant.',
  both: 'Runs the loop, then the plan, on the same request. You choose the better answer.',
};

function answerTallyText(tally){
  const t = tally || {};
  return 'Chosen so far: loop ' + (t.loop || 0) + ', plan ' + (t.plan || 0)
    + ', tie ' + (t.tie || 0) + ', both bad ' + (t.both_bad || 0) + '.';
}

async function renderAnswerModeSection(room){
  let data;
  try {
    data = await getJSON('/chat/api/rooms/' + room + '/answer-mode');
  } catch (e) {
    return;  // a room without an assistant has no answer mode
  }
  if (room !== currentRoom || activeSidebarMode() !== 'settings') return;
  const label = document.createElement('span');
  label.className = 'ds-label ds-tools-label';
  label.textContent = 'Answer mode';
  sidebarEl.appendChild(label);
  const sel = document.createElement('select');
  sel.className = 'ds-model';
  sel.setAttribute('aria-label', 'Answer mode');
  (data.modes || []).forEach((mode) => {
    const opt = document.createElement('option');
    opt.value = mode;
    opt.textContent = ANSWER_MODE_LABELS[mode] || mode;
    sel.appendChild(opt);
  });
  sel.value = data.mode;
  sidebarEl.appendChild(sel);
  const help = document.createElement('p');
  help.className = 'ds-trouble-help';
  help.textContent = ANSWER_MODE_HELP[data.mode] || '';
  sidebarEl.appendChild(help);
  const tally = document.createElement('p');
  tally.className = 'ds-note';
  tally.textContent = answerTallyText(data.tally);
  sidebarEl.appendChild(tally);
  sel.addEventListener('change', async () => {
    const before = data.mode;
    sel.disabled = true;
    try {
      data = await putJSON('/chat/api/rooms/' + room + '/answer-mode', {mode: sel.value});
      sel.value = data.mode;
      help.textContent = ANSWER_MODE_HELP[data.mode] || '';
      tally.textContent = answerTallyText(data.tally);
    } catch (e) {
      sel.value = before;
      alert('Could not change the answer mode: ' + e.message);
    } finally {
      sel.disabled = false;
    }
  });
}

// Continue: wake the assistant without writing to it. One press is a series
// of 1 to 3 wake-ups, the first at once and each later one a sleep after the
// reply before it, so the machine cools in between. The server carries the
// series (webapp/chat_continue.py); this draws its state and asks again only
// while one is in progress.
const CONTINUE_COUNT_KEY = 'chat.continueCount';
const CONTINUE_SLEEP_KEY = 'chat.continueSleep';
const CONTINUE_SLEEPS = [[30, '30 s'], [60, '1 m'], [120, '2 m']];
let continuePollTimer = null;

function renderContinueSection(room){
  const picker = (labelText, key, options, dflt) => {
    const label = document.createElement('span');
    label.className = 'ds-label';
    label.textContent = labelText;
    sidebarEl.appendChild(label);
    const sel = document.createElement('select');
    sel.className = 'ds-model';
    options.forEach(([value, text]) => {
      const opt = document.createElement('option');
      opt.value = String(value);
      opt.textContent = text;
      sel.appendChild(opt);
    });
    let saved = null;
    try { saved = localStorage.getItem(key); } catch (_) {}
    sel.value = options.some(([value]) => String(value) === saved) ? saved : String(dflt);
    sel.addEventListener('change', () => {
      try { localStorage.setItem(key, sel.value); } catch (_) {}
    });
    sidebarEl.appendChild(sel);
    return sel;
  };
  const head = document.createElement('span');
  head.className = 'ds-label ds-tools-label';
  head.textContent = 'Continue';
  sidebarEl.appendChild(head);
  const help = document.createElement('p');
  help.className = 'ds-trouble-help';
  help.textContent = 'Wakes the assistant to carry on by itself, without a message from you.';
  sidebarEl.appendChild(help);
  const countSel = picker('Continue count', CONTINUE_COUNT_KEY,
    [[1, '1'], [2, '2'], [3, '3']], 1);
  const sleepSel = picker('Sleep duration', CONTINUE_SLEEP_KEY, CONTINUE_SLEEPS, 60);
  const row = document.createElement('div');
  row.className = 'ds-trouble-row';
  const go = document.createElement('button');
  go.type = 'button';
  go.textContent = 'Continue';
  const cancel = document.createElement('button');
  cancel.type = 'button';
  cancel.textContent = 'Cancel';
  cancel.title = 'Stops the wake-ups still to come. The turn in progress finishes.';
  cancel.hidden = true;
  row.append(go, cancel);
  sidebarEl.appendChild(row);
  const status = document.createElement('p');
  status.className = 'ds-note';
  sidebarEl.appendChild(status);

  const url = '/chat/api/rooms/' + room + '/continue';
  const shown = () => room === currentRoom && activeSidebarMode() === 'settings'
    && status.isConnected;
  function draw(state){
    const active = !!(state && state.active);
    go.disabled = active;
    countSel.disabled = active;
    sleepSel.disabled = active;
    cancel.hidden = !active;
    if (!active){
      status.textContent = (state && state.ended) || '';
      return;
    }
    const where = state.index + ' of ' + state.count;
    status.textContent = state.phase === 'sleeping'
      ? 'Sleeping ' + state.seconds_left + ' s before wake-up ' + (state.index + 1) + ' of ' + state.count + '.'
      : 'Wake-up ' + where + ': the assistant is working.';
  }
  async function refresh(){
    clearTimeout(continuePollTimer);
    let state = null;
    try { state = await getJSON(url); } catch (_) { return; }
    if (!shown()) return;
    draw(state);
    if (state.active) continuePollTimer = setTimeout(refresh, 2000);
  }
  go.addEventListener('click', async () => {
    go.disabled = true;
    try {
      draw(await postJSON(url, {
        count: Number(countSel.value), sleep_seconds: Number(sleepSel.value)}));
    } catch (e) {
      status.textContent = 'Could not continue: ' + e.message;
    }
    refresh();
  });
  cancel.addEventListener('click', async () => {
    cancel.disabled = true;
    try { await rainboxFetch(url, {method: 'DELETE'}); } catch (_) {}
    cancel.disabled = false;
    refresh();
  });
  refresh();
}

// Families the operator has opened in the Tools list, kept across redraws
// (a switch or a persona change redraws it).
const openToolFamilies = new Set();

// The assistant's tools in this room, one switch per family, as a turn here
// would get them: the room's switches, the global on/off setting, and the
// diary checked for this room. A switch only narrows what Settings allows,
// so a tool turned off there stays off here whatever the switch says.
async function renderToolsSection(room){
  let data;
  try {
    data = await getJSON('/chat/api/rooms/' + room + '/tools');
  } catch (e) {
    return;
  }
  if (room !== currentRoom || activeSidebarMode() !== 'settings') return;  // changed while loading
  if (!(data.tools || []).length) return;

  const label = document.createElement('span');
  // Extra room above: Tools is its own section, not another persona line.
  label.className = 'ds-label ds-tools-label';
  label.textContent = 'Tools';
  sidebarEl.appendChild(label);
  const list = document.createElement('div');
  list.className = 'ds-tools';
  sidebarEl.appendChild(list);
  drawToolFamilies(list, room, data.tools);

  const foot = document.createElement('p');
  foot.className = 'ds-tools-foot';
  foot.append('Switches apply to this room only. A tool turned off in ');
  const a = document.createElement('a');
  a.href = '/config';
  a.target = '_blank';
  a.textContent = 'Settings';
  foot.append(a, ' stays off in every room.');
  sidebarEl.appendChild(foot);
}

function drawToolFamilies(list, room, families){
  list.innerHTML = '';
  families.forEach(f => {
    const total = f.tools.length;
    const on = f.tools.filter(t => t.on).length;
    const row = document.createElement('div');
    row.className = 'ds-tool-row' + (f.room_on ? '' : ' room-off');

    const d = document.createElement('details');
    d.className = 'ds-tool';
    d.open = openToolFamilies.has(f.family);
    d.addEventListener('toggle', () => {
      if (d.open) openToolFamilies.add(f.family); else openToolFamilies.delete(f.family);
    });
    const sum = document.createElement('summary');
    sum.textContent = f.label;
    // Switched on, but not every tool runs: say how many do.
    if (f.room_on && on < total){
      const count = document.createElement('span');
      count.className = 'ds-tool-count';
      count.textContent = on ? on + ' of ' + total : 'unavailable';
      count.title = on ? 'Some tools are turned off in Settings.' : (f.note || 'Turned off in Settings.');
      sum.appendChild(count);
    }
    d.appendChild(sum);

    // Switched off here: said once for the family, not on every tool. A
    // family that starts off (the diary) brings its own wording.
    const note = f.room_on ? f.note : (f.note || 'Switched off in this room.');
    if (note){
      const p = document.createElement('p');
      p.className = 'ds-note';
      p.textContent = note;
      d.appendChild(p);
    }
    if (f.sources && f.sources.length){
      const src = document.createElement('p');
      src.className = 'ds-note';
      src.textContent = (f.room_on ? 'Readable here: ' : 'Readable here once switched on: ') + f.sources.map(
        x => x.enabled ? x.name : x.name + ' (off)').join(', ');
      d.appendChild(src);
    }
    const ul = document.createElement('ul');
    f.tools.forEach(t => {
      const li = document.createElement('li');
      li.className = t.on ? 'on' : 'off';
      li.textContent = t.summary;
      li.title = t.name + (t.on ? '' : ' (' + t.off_reason + ')');
      if (t.write){
        const w = document.createElement('span');
        w.className = 'w';
        w.textContent = 'writes';
        w.title = 'Changes data.';
        li.appendChild(w);
      }
      if (!t.on && f.room_on){
        const why = document.createElement('span');
        why.textContent = ' (' + t.off_reason + ')';
        li.appendChild(why);
      }
      ul.appendChild(li);
    });
    d.appendChild(ul);
    row.appendChild(d);

    // The switch sits beside the summary, not in it, so flipping it does not
    // also open or close the family.
    const sw = document.createElement('label');
    sw.className = 'ds-switch';
    sw.title = (f.room_on ? 'Turn ' : 'Let the assistant use ') + f.label +
      (f.room_on ? ' off in this room' : ' tools in this room');
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.checked = !!f.room_on;
    box.setAttribute('aria-label', f.label + ' in this room');
    box.addEventListener('change', () => setRoomToolFamily(list, room, f.family, box));
    sw.append(box, document.createElement('span'));
    row.appendChild(sw);
    list.appendChild(row);
  });
}

// Store one switch, then redraw the list from what the server holds, so the
// panel never shows a state that did not save.
async function setRoomToolFamily(list, room, family, box){
  box.disabled = true;
  try {
    const data = await putJSON('/chat/api/rooms/' + room + '/tools/' + encodeURIComponent(family),
      {on: box.checked});
    if (room === currentRoom) drawToolFamilies(list, room, data.tools || []);
  } catch (e) {
    box.checked = !box.checked;
    box.disabled = false;
    alert('Could not change the switch: ' + e.message);
  }
}

// One member's persona controls. `showName` labels the section with the
// member's name — needed only when the room has more than one.
function renderPersonaMemberSection(m, showName){
  const label = document.createElement('span');
  label.className = 'ds-label';
  label.textContent = showName ? m.name + ' \\u2014 persona' : 'Persona';
  sidebarEl.appendChild(label);

  const line = document.createElement('div');
  line.className = 'ds-prompt-mode';
  if (!m.persona_uuid){
    const none = document.createElement('span');
    none.className = 'src';
    none.textContent = '(none \\u2014 this assistant has no persona)';
    line.appendChild(none);
  } else {
    const a = document.createElement('a');
    a.href = '/persona?id=' + encodeURIComponent(m.persona_uuid);
    a.target = '_blank';
    if (m.persona_exists === false){
      a.textContent = '(deleted)';
      a.className = 'gone';
      a.title = 'The linked persona was deleted on the Persona page.';
    } else {
      a.textContent = m.persona_name;
    }
    line.appendChild(a);
  }
  sidebarEl.appendChild(line);

  const actions = document.createElement('div');
  actions.className = 'ds-prompt-mode';
  const pick = document.createElement('button');
  pick.type = 'button';
  pick.textContent = m.persona_uuid ? 'Change persona\\u2026' : 'Choose persona\\u2026';
  pick.addEventListener('click', () => openPersonaPicker(m.user_uuid));
  actions.appendChild(pick);
  if (m.persona_uuid){
    const unlink = document.createElement('button');
    unlink.type = 'button';
    unlink.textContent = 'Unlink';
    unlink.addEventListener('click', () => setMemberPersona(m.user_uuid, null));
    actions.appendChild(unlink);
  }
  sidebarEl.appendChild(actions);

  if (m.persona_uuid && m.persona_exists !== false){
    const vlabel = document.createElement('span');
    vlabel.className = 'ds-label';
    vlabel.textContent = 'Version';
    sidebarEl.appendChild(vlabel);
    const vline = document.createElement('div');
    vline.className = 'ds-prompt-mode';
    const state = document.createElement('span');
    state.className = 'src';
    state.textContent = m.persona_following
      ? 'following newest'
      : 'pinned to ' + (m.persona_revision_saved_at || '').slice(0, 16).replace('T', ' ');
    vline.appendChild(state);
    const pin = document.createElement('button');
    pin.type = 'button';
    pin.textContent = 'Pin to a version\\u2026';
    pin.addEventListener('click',
      () => openPersonaVersionPicker(m.user_uuid, m.persona_uuid));
    vline.appendChild(pin);
    if (!m.persona_following){
      const follow = document.createElement('button');
      follow.type = 'button';
      follow.textContent = 'Follow newest';
      follow.addEventListener('click',
        () => pinMemberPersonaRevision(m.user_uuid, null));
      vline.appendChild(follow);
    }
    sidebarEl.appendChild(vline);
  }
}

// Writes. Both re-render the panel from the server, so what the sidebar shows
// is always what the member actually holds.
async function setMemberPersona(userUuid, personaUuid){
  try {
    await putJSON('/chat/api/rooms/' + currentRoom + '/members/' + userUuid + '/persona',
      {persona_uuid: personaUuid});
  } catch (e) {
    alert('Persona update failed: ' + e.message);
  }
  await renderAgentsSettings();
}

async function pinMemberPersonaRevision(userUuid, revisionUuid){
  try {
    await putJSON('/chat/api/rooms/' + currentRoom + '/members/' + userUuid + '/persona',
      {persona_revision_uuid: revisionUuid});
  } catch (e) {
    alert('Persona version update failed: ' + e.message);
  }
  await renderAgentsSettings();
}

// Settings panel for a direct room: which model it talks to + its system
// prompt. Both apply from the next turn on. Fetched on open (user activity,
// not polling).
async function renderDirectSettings(){
  const room = currentRoom;
  sidebarEl.innerHTML = '';
  let settings, models;
  try {
    [settings, models] = await Promise.all([
      getJSON('/chat/api/rooms/' + room + '/settings'),
      getJSON('/chat/api/models'),
    ]);
  } catch (_) { return; }
  if (room !== currentRoom || activeSidebarMode() !== 'settings') return;  // changed while loading
  const modelLabel = document.createElement('span');
  modelLabel.className = 'ds-label';
  modelLabel.textContent = 'Model';
  sidebarEl.appendChild(modelLabel);
  const sel = document.createElement('select');
  sel.className = 'ds-model';
  const none = document.createElement('option');
  none.value = '';
  // No per-room model means the global default (chat.default_model on
  // /config) answers; say which one so the blank state isn't alarming.
  const dfltModel = settings.default_model_uuid
    ? models.find(mm => mm.uuid === settings.default_model_uuid) : null;
  none.textContent = dfltModel ? '(default — ' + dfltModel.label + ')' : '(no model)';
  sel.appendChild(none);
  // An unavailable model cannot answer, so it is noise in the picker. The one
  // exception is the model this room already holds: dropping it would leave
  // the select showing some other model the room is not actually using, so it
  // stays, labelled, until the operator picks something else.
  models.filter(mm => mm.available || mm.uuid === settings.model_uuid).forEach(mm => {
    const opt = document.createElement('option');
    opt.value = mm.uuid;
    opt.textContent = mm.label + (mm.available ? '' : ' (unavailable)');
    sel.appendChild(opt);
  });
  sel.value = settings.model_uuid || '';
  sidebarEl.appendChild(sel);
  // Per-room reply timeout. Empty = the model config's request_timeout (or
  // 60s) — raise it for long conversations where prompt processing alone can
  // exceed the default.
  const timeoutLabel = document.createElement('span');
  timeoutLabel.className = 'ds-label';
  timeoutLabel.textContent = 'Request timeout (seconds)';
  sidebarEl.appendChild(timeoutLabel);
  const timeoutInput = document.createElement('input');
  timeoutInput.type = 'number';
  timeoutInput.className = 'ds-timeout';
  timeoutInput.min = '1';
  timeoutInput.step = '1';
  timeoutInput.placeholder = 'default (model config, else 60)';
  if (settings.request_timeout) timeoutInput.value = settings.request_timeout;
  sidebarEl.appendChild(timeoutInput);
  // Per-room history window: how many kind="message" rows (yours and the
  // model's, newest first) the model sees. Empty = the whole room.
  const windowLabel = document.createElement('span');
  windowLabel.className = 'ds-label';
  windowLabel.textContent = 'History window (messages)';
  sidebarEl.appendChild(windowLabel);
  const windowInput = document.createElement('input');
  windowInput.type = 'number';
  windowInput.className = 'ds-window';
  windowInput.min = '1';
  windowInput.step = '1';
  windowInput.placeholder = 'all';
  if (settings.history_window) windowInput.value = settings.history_window;
  sidebarEl.appendChild(windowInput);
  const promptLabel = document.createElement('span');
  promptLabel.className = 'ds-label';
  promptLabel.textContent = 'System prompt';
  sidebarEl.appendChild(promptLabel);
  // The prompt is either a LINKED stored version (picked from the /prompt
  // tree; its content is resolved fresh each turn) or the room's own free
  // text. Linking keeps the free text around, so Unlink restores it.
  const modeRow = document.createElement('div');
  modeRow.className = 'ds-prompt-mode';
  sidebarEl.appendChild(modeRow);
  const ta = document.createElement('textarea');
  ta.className = 'ds-prompt';
  sidebarEl.appendChild(ta);
  let customText = settings.system_prompt || '';
  let linked = settings.prompt_uuid
    ? {uuid: settings.prompt_uuid, name: settings.prompt_name || '',
       exists: settings.prompt_exists !== false}
    : null;
  ta.addEventListener('input', () => { if (!linked) customText = ta.value; });
  // Read-only preview of the linked version's current content (what the next
  // reply will actually send; the turn itself resolves server-side).
  async function showLinkedPreview(uuid){
    ta.value = '';
    ta.placeholder = 'Loading stored prompt…';
    let d = null;
    try { d = await getJSON('/prompt/api/prompts/' + uuid); } catch (_) { return; }
    if (room !== currentRoom || activeSidebarMode() !== 'settings') return;
    if (linked && linked.uuid === uuid) ta.value = (d && d.content) || '';
  }
  function renderPromptSource(){
    modeRow.innerHTML = '';
    if (linked){
      const a = document.createElement('a');
      a.href = '/prompt?id=' + encodeURIComponent(linked.uuid);
      a.target = '_blank';
      if (linked.exists){
        a.textContent = linked.name || 'stored prompt';
        a.title = 'Open this prompt on the Prompt page';
      } else {
        a.textContent = '(deleted prompt)';
        a.className = 'gone';
        a.title = 'The linked version was deleted on the Prompt page; no system message is sent.';
      }
      modeRow.appendChild(a);
      const change = document.createElement('button');
      change.type = 'button';
      change.textContent = 'Change…';
      change.addEventListener('click', () => openPromptPicker(applyPick));
      modeRow.appendChild(change);
      const unlink = document.createElement('button');
      unlink.type = 'button';
      unlink.textContent = 'Unlink';
      unlink.title = "Go back to this chat's own free-text prompt";
      unlink.addEventListener('click', () => { linked = null; renderPromptSource(); });
      modeRow.appendChild(unlink);
      ta.disabled = true;
      if (linked.exists){ showLinkedPreview(linked.uuid); }
      else { ta.value = ''; ta.placeholder = 'No system message will be sent.'; }
    } else {
      const src = document.createElement('span');
      src.className = 'src';
      src.textContent = 'Custom text';
      modeRow.appendChild(src);
      const choose = document.createElement('button');
      choose.type = 'button';
      choose.textContent = 'Choose stored prompt…';
      choose.addEventListener('click', () => openPromptPicker(applyPick));
      modeRow.appendChild(choose);
      ta.disabled = false;
      ta.placeholder = 'Empty = no system message';
      ta.value = customText;
    }
  }
  function applyPick(p){
    linked = {uuid: p.uuid, name: p.name, exists: true};
    renderPromptSource();
  }
  renderPromptSource();
  const save = document.createElement('button');
  save.type = 'button';
  save.className = 'ds-save';
  save.textContent = 'Save';
  save.addEventListener('click', async () => {
    save.disabled = true;
    try {
      const t = parseInt(timeoutInput.value, 10);
      const w = parseInt(windowInput.value, 10);
      await putJSON('/chat/api/rooms/' + room + '/settings', {
        system_prompt: customText,
        model_uuid: sel.value || null,
        prompt_uuid: linked ? linked.uuid : null,
        request_timeout: Number.isFinite(t) && t > 0 ? t : null,
        history_window: Number.isFinite(w) && w > 0 ? w : null,
      });
      const r = rooms.find(x => x.uuid === room);
      if (r) r.model_uuid = sel.value || null;
      chatToast('Settings saved — applies from the next reply.');
    } catch (e) {
      alert('Save failed: ' + e.message);
    } finally {
      save.disabled = false;
    }
  });
  sidebarEl.appendChild(save);
}

// Bridge panel (direct rooms only): tools for the Discord/Telegram bridges
// that forward this room.
function renderBridgePanel(){
  const room = currentRoom;
  sidebarEl.innerHTML = '';
  // Troubleshooting: post into this room AS the responder, with no
  // model turn. The rows are ordinary progress/message/notice rows, so the
  // bridges (Discord, Telegram) forward them like a real turn — press
  // progress a few times, then reply, and watch the far side edit one bubble
  // in place and then replace it. That is the bot posting on its own, not
  // answering a message.
  const troubleHead = document.createElement('span');
  troubleHead.className = 'ds-label';
  troubleHead.textContent = 'Troubleshooting';
  sidebarEl.appendChild(troubleHead);
  const troubleHelp = document.createElement('div');
  troubleHelp.className = 'ds-trouble-help';
  troubleHelp.textContent = 'Posts into this room as the responder, without a model turn. Bridges (Discord, Telegram) forward these like real replies.';
  sidebarEl.appendChild(troubleHelp);
  const troubleText = document.createElement('textarea');
  troubleText.className = 'ds-trouble-text';
  troubleText.placeholder = 'Message text';
  sidebarEl.appendChild(troubleText);
  const troubleRow = document.createElement('div');
  troubleRow.className = 'ds-trouble-row';
  sidebarEl.appendChild(troubleRow);
  [['progress', 'Post as progress', 'ds-trouble-progress'],
   ['message', 'Post as reply', 'ds-trouble-reply'],
   ['notice', 'Post as notice', 'ds-trouble-notice']].forEach(([kind, label, cls]) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = cls;
    b.textContent = label;
    b.addEventListener('click', async () => {
      const text = troubleText.value;
      if (kind !== 'progress' && !text.trim()){ chatToast('Reply/notice needs text'); return; }
      b.disabled = true;
      try {
        await postJSON('/chat/api/rooms/' + room + '/troubleshooting-post', {kind: kind, text: text});
        chatToast('Posted as ' + (kind === 'message' ? 'reply' : kind) + '.');
      } catch (e) {
        alert('Post failed: ' + e.message);
      } finally {
        b.disabled = false;
      }
    });
    troubleRow.appendChild(b);
  });
}

async function renderMembers(){
  const room = currentRoom;
  let members, agents;
  try {
    [members, agents] = await Promise.all([
      getJSON('/chat/api/rooms/' + room + '/members'),
      getJSON('/chat/api/agents'),
    ]);
  } catch (_) { return; }
  if (room !== currentRoom || activeSidebarMode() !== 'members') return;  // changed while loading
  const memberUuids = new Set(members.map(m => m.uuid));
  const humans = members.filter(m => m.user_type === 'human');
  sidebarEl.innerHTML = '';
  // The picker is the panel's title, so the count goes on its entry.
  sidebarModeSel.querySelector('option[value="members"]').textContent = 'Members (' + members.length + ')';
  const ul = document.createElement('ul');
  ul.className = 'member-list';
  // Humans: always members, rendered read-only (no toggle).
  humans.forEach(m => {
    const li = document.createElement('li');
    const name = document.createElement('span');
    name.className = 'member-name';
    name.textContent = m.name;
    const badge = document.createElement('span');
    badge.className = 'msg-type msg-type-' + m.user_type;
    badge.textContent = m.user_type;
    li.appendChild(name);
    li.appendChild(badge);
    ul.appendChild(li);
  });
  // Agents: every agent is a checkbox; checked = member. Toggling adds/removes live.
  agents.forEach(a => {
    const li = document.createElement('li');
    const label = document.createElement('label');
    label.className = 'member-toggle';
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.value = a.uuid;
    cb.checked = memberUuids.has(a.uuid);
    cb.addEventListener('change', () => toggleMember(room, a.uuid, cb));
    const name = document.createElement('span');
    name.className = 'member-name';
    name.textContent = a.name;
    label.appendChild(cb);
    label.appendChild(name);
    li.appendChild(label);
    ul.appendChild(li);
  });
  sidebarEl.appendChild(ul);
}

// Add (checkbox now checked) or remove (now unchecked) an agent from a room.
// Optimistic: the checkbox is already flipped; on failure we revert it.
async function toggleMember(room, agentUuid, cb){
  const wantMember = cb.checked;
  cb.disabled = true;
  try {
    let resp;
    if (wantMember){
      resp = await fetch('/chat/api/rooms/' + room + '/members', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({user_uuid: agentUuid}),
      });
    } else {
      resp = await fetch('/chat/api/rooms/' + room + '/members/' + agentUuid, {
        method: 'DELETE',
      });
    }
    if (!resp.ok) throw new Error('member toggle -> ' + resp.status);
    // Reflect the new count in the left room list locally (no full reload).
    const r = rooms.find(x => x.uuid === room);
    if (r){ r.member_count += wantMember ? 1 : -1; renderRooms(); }
    if (room === currentRoom) syncRoomLayout();  // joining/leaving can make it one-to-one
    // Rebuild the panel so the heading count stays accurate (also re-enables).
    if (room === currentRoom && activeSidebarMode() === 'members') renderMembers();
  } catch (e) {
    cb.checked = !wantMember;  // revert on failure
    cb.disabled = false;
  }
}

function statRow(label, value){
  const d = document.createElement('div');
  d.className = 'stat';
  const s = document.createElement('span'); s.textContent = label;
  const b = document.createElement('b'); b.textContent = value;
  d.appendChild(s); d.appendChild(b);
  return d;
}

// ---- history pages ----
function onNewestPage(){
  return !roomPages.length || currentPageNo >= roomPages.length;
}
function roomRowCount(){
  return roomPages.reduce((n, p) => n + p.count, 0);
}
// The page number holding message `id`, or 0 when no page does.
function pageHolding(id){
  if (!id) return 0;
  const p = roomPages.find(p => p.first_id <= id && id <= p.last_id);
  return p ? p.page : 0;
}
// The read for the current page. The newest page is open-ended, so a row
// posted after the page list was fetched still lands on it.
function pageRowsUrl(room){
  const base = '/chat/api/rooms/' + room + '/messages?after=';
  const p = roomPages[currentPageNo - 1];
  if (!p) return base + '0';
  return base + (p.first_id - 1) + (onNewestPage() ? '' : '&through=' + p.last_id);
}
// Rows that arrived on the newest page extend it in place (pages are cut
// again on the next room open), so counts and its date range stay true.
function growNewestPage(msgs){
  if (!msgs.length) return;
  const last = msgs[msgs.length - 1];
  const p = roomPages[roomPages.length - 1];
  if (!p){
    roomPages = [{page: 1, first_id: msgs[0].id, last_id: last.id,
                  first_at: msgs[0].created_at, last_at: last.created_at, count: msgs.length}];
    currentPageNo = 1;
  } else {
    p.last_id = Math.max(p.last_id, last.id);
    p.last_at = last.created_at;
    p.count += msgs.length;
  }
  if (activeSidebarMode() === 'history') renderHistory();
}
// Show page `n` of the open room in place of the current one.
async function openPage(n){
  const room = currentRoom;
  if (!room || n < 1 || n > roomPages.length) return;
  currentPageNo = n;
  lastId = 0;
  renderedIds = new Set();
  streamingBase = {};
  log.innerHTML = '';
  const msgs = await getJSON(pageRowsUrl(room));
  if (room !== currentRoom || currentPageNo !== n) return;  // moved on meanwhile
  appendMessages(msgs);
  syncPageBanner();
  scrollLogToBottom();
  if (activeSidebarMode() === 'history') renderHistory();
}
// The quiet line at the top of a paged room's log: on the newest page, that
// older history exists and where; on an older page, which one this is and the
// way back to the live conversation.
function syncPageBanner(){
  const old = log.querySelector('.page-banner');
  if (old) old.remove();
  if (roomPages.length < 2) return;
  const banner = document.createElement('div');
  banner.className = 'page-banner';
  const text = document.createElement('span');
  const go = document.createElement('button');
  go.type = 'button';
  if (onNewestPage()){
    const older = roomRowCount() - roomPages[roomPages.length - 1].count;
    text.textContent = older.toLocaleString() + ' older messages';
    go.textContent = 'History';
    go.addEventListener('click', () => {
      sidebarMode = 'history';
      persistSidebarPrefs();
      syncSidebarModeOptions();
      renderSidebar();
    });
  } else {
    text.textContent = 'Page ' + currentPageNo + ' of ' + roomPages.length;
    go.textContent = 'Newest ›';
    go.addEventListener('click', () => openPage(roomPages.length));
  }
  banner.appendChild(text);
  banner.appendChild(go);
  log.insertBefore(banner, log.firstChild);
}
// "2026-10-26 00:41" in local time.
function formatStamp(iso){
  const d = new Date(iso || '');
  if (isNaN(d)) return '';
  return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate())
    + ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
}
// A page's span for its hover: both ends with dates, or the second as a
// clock alone when the page sits within one day.
function formatPageRange(p){
  const a = formatStamp(p.first_at), b = formatStamp(p.last_at);
  const end = a.slice(0, 10) === b.slice(0, 10) ? b.slice(11) : b;
  return a + ' – ' + end;
}

// One stamp of a page's range for its hover, its first `shared` characters
// (the prefix it has in common with the other end) dimmed.
function stampLine(text, shared){
  const line = document.createElement('div');
  line.className = 'value';
  const same = document.createElement('span');
  same.className = 'stamp-same';
  same.textContent = text.slice(0, shared);
  line.appendChild(same);
  line.appendChild(document.createTextNode(text.slice(shared)));
  return line;
}

// History panel: Prev (older) / Next (newer) and every page by number, oldest
// first, the shown one marked. Hovering a number shows the page's date range
// and size in the same light popover as the tok/s stats.
function renderHistory(){
  sidebarEl.innerHTML = '';
  if (!roomPages.length){
    const note = document.createElement('p');
    note.className = 'ds-note';
    note.textContent = 'No messages yet.';
    sidebarEl.appendChild(note);
    return;
  }
  const nav = document.createElement('div');
  nav.className = 'hist-nav';
  const prev = document.createElement('button');
  prev.type = 'button';
  prev.className = 'hist-prev';
  prev.textContent = '‹ Prev';
  prev.title = 'Older messages';
  prev.disabled = currentPageNo <= 1;
  prev.addEventListener('click', () => openPage(currentPageNo - 1));
  const where = document.createElement('span');
  where.textContent = 'Page ' + currentPageNo + ' of ' + roomPages.length;
  const next = document.createElement('button');
  next.type = 'button';
  next.className = 'hist-next';
  next.textContent = 'Next ›';
  next.title = 'Newer messages';
  next.disabled = onNewestPage();
  next.addEventListener('click', () => openPage(currentPageNo + 1));
  nav.appendChild(prev);
  nav.appendChild(where);
  nav.appendChild(next);
  sidebarEl.appendChild(nav);
  const grid = document.createElement('div');
  grid.className = 'hist-pages';
  const pop = document.createElement('div');
  pop.className = 'gen-pop';
  pop.setAttribute('role', 'tooltip');
  pop.hidden = true;
  roomPages.forEach((p) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'hist-page' + (p.page === currentPageNo ? ' sel' : '');
    b.textContent = String(p.page);
    b.setAttribute('aria-label', 'Page ' + p.page + ', ' + formatPageRange(p));
    b.addEventListener('click', () => openPage(p.page));
    const show = () => {
      pop.textContent = '';
      const a = formatStamp(p.first_at), z = formatStamp(p.last_at);
      let shared = 0;
      while (shared < a.length && a[shared] === z[shared]) shared++;
      pop.appendChild(stampLine(a, shared));
      pop.appendChild(stampLine(z, shared));
      const size = document.createElement('div');
      size.className = 'label';
      size.textContent = 'Page ' + p.page + ' · ' + p.count + ' messages'
        + (p.page === roomPages.length ? ' · newest' : '');
      pop.appendChild(size);
      pop.hidden = false;
      const r = b.getBoundingClientRect();
      const margin = 6;
      let left = r.left + r.width / 2 - pop.offsetWidth / 2;
      left = Math.max(margin, Math.min(left, window.innerWidth - pop.offsetWidth - margin));
      let top = r.top - pop.offsetHeight - 6;
      if (top < margin) top = r.bottom + 6;
      pop.style.left = left + 'px';
      pop.style.top = top + 'px';
    };
    const hide = () => { pop.hidden = true; };
    b.addEventListener('mouseenter', show);
    b.addEventListener('mouseleave', hide);
    b.addEventListener('focus', show);
    b.addEventListener('blur', hide);
    grid.appendChild(b);
  });
  sidebarEl.appendChild(grid);
  sidebarEl.appendChild(pop);
}

function renderStats(){
  const room = rooms.find(r => r.uuid === currentRoom);
  sidebarEl.innerHTML = '';
  // The room's whole history, not the one page in the log; the newest page
  // grows as rows arrive (growNewestPage), so the count stays live.
  sidebarEl.appendChild(statRow('Messages', roomRowCount()));
  sidebarEl.appendChild(statRow('Members', room ? room.member_count : 0));
}

// Export panel: download or copy the room's history as a JSON document.
// Scope (all / last N) and metadata level (full / minimal) map straight onto
// the /export endpoint's query params; nothing is fetched until a button is
// clicked, so the export always reflects the room's messages at that moment.
// The selections persist in localStorage, so the panel reopens the way it was
// last used (across rooms and reloads).
const EXPORT_PREFS_KEY = 'chat.exportPrefs';
function loadExportPrefs(){
  const prefs = {scope: 'all', lastN: 20, metadata: 'full'};
  try {
    const saved = JSON.parse(localStorage.getItem(EXPORT_PREFS_KEY) || '{}');
    if (saved.scope === 'all' || saved.scope === 'last') prefs.scope = saved.scope;
    const n = parseInt(saved.lastN, 10);
    if (Number.isFinite(n) && n > 0) prefs.lastN = n;
    if (saved.metadata === 'full' || saved.metadata === 'minimal') prefs.metadata = saved.metadata;
  } catch (e) {}
  return prefs;
}
function saveExportPrefs(prefs){
  try { localStorage.setItem(EXPORT_PREFS_KEY, JSON.stringify(prefs)); } catch (e) {}
}
function renderExport(){
  const room = currentRoom;
  const roomObj = currentRoomObj();
  const prefs = loadExportPrefs();
  sidebarEl.innerHTML = '';

  const scopeLabel = document.createElement('span');
  scopeLabel.className = 'ds-label';
  scopeLabel.textContent = 'Messages';
  sidebarEl.appendChild(scopeLabel);
  const scopeSel = document.createElement('select');
  scopeSel.className = 'ds-model';
  [['all', 'All messages'], ['last', 'Last N messages']].forEach(([v, label]) => {
    const opt = document.createElement('option');
    opt.value = v;
    opt.textContent = label;
    scopeSel.appendChild(opt);
  });
  scopeSel.value = prefs.scope;
  sidebarEl.appendChild(scopeSel);
  const nInput = document.createElement('input');
  nInput.type = 'number';
  nInput.className = 'ds-timeout';
  nInput.min = '1';
  nInput.step = '1';
  nInput.value = String(prefs.lastN);
  nInput.title = 'How many of the newest messages to export';
  nInput.style.display = prefs.scope === 'last' ? '' : 'none';
  nInput.style.marginTop = '0.4em';
  sidebarEl.appendChild(nInput);
  scopeSel.addEventListener('change', () => {
    nInput.style.display = scopeSel.value === 'last' ? '' : 'none';
    prefs.scope = scopeSel.value;
    saveExportPrefs(prefs);
  });
  nInput.addEventListener('input', () => {
    const n = parseInt(nInput.value, 10);
    if (Number.isFinite(n) && n > 0){ prefs.lastN = n; saveExportPrefs(prefs); }
  });

  const metaLabel = document.createElement('span');
  metaLabel.className = 'ds-label';
  metaLabel.textContent = 'Metadata';
  sidebarEl.appendChild(metaLabel);
  const metaSel = document.createElement('select');
  metaSel.className = 'ds-model';
  [['full', 'Full (uuids, dates, usernames, model)'],
   ['minimal', 'Minimal (user / assistant, text only)']].forEach(([v, label]) => {
    const opt = document.createElement('option');
    opt.value = v;
    opt.textContent = label;
    metaSel.appendChild(opt);
  });
  metaSel.value = prefs.metadata;
  metaSel.addEventListener('change', () => {
    prefs.metadata = metaSel.value;
    saveExportPrefs(prefs);
  });
  sidebarEl.appendChild(metaSel);

  const fmtLabel = document.createElement('span');
  fmtLabel.className = 'ds-label';
  fmtLabel.textContent = 'Output format';
  sidebarEl.appendChild(fmtLabel);
  const fmt = document.createElement('p');
  fmt.className = 'ds-note';
  fmt.style.margin = '0';
  fmt.textContent = 'JSON';
  sidebarEl.appendChild(fmt);

  // null = invalid "last N" input (already alerted about).
  function exportUrl(){
    let url = '/chat/api/rooms/' + room + '/export?metadata=' + metaSel.value;
    if (scopeSel.value === 'last'){
      const n = parseInt(nInput.value, 10);
      if (!Number.isFinite(n) || n <= 0){
        alert('Enter how many messages to export (a positive number).');
        nInput.focus();
        return null;
      }
      url += '&limit=' + n;
    }
    return url;
  }
  function exportFilename(){
    const slug = ((roomObj && roomObj.name) || 'room')
      .toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'room';
    return 'chat-' + slug + '-' + new Date().toISOString().slice(0, 10) + '.json';
  }

  const actions = document.createElement('div');
  actions.style.display = 'flex';
  actions.style.gap = '0.5em';
  const dl = document.createElement('button');
  dl.type = 'button';
  dl.className = 'ds-save';
  dl.textContent = 'Download';
  dl.addEventListener('click', async () => {
    const url = exportUrl();
    if (!url) return;
    dl.disabled = true;
    try {
      const data = await getJSON(url);
      const blob = new Blob([JSON.stringify(data, null, 2)], {type: 'application/json'});
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = exportFilename();
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(a.href);
    } catch (e) {
      alert('Export failed: ' + e.message);
    } finally {
      dl.disabled = false;
    }
  });
  actions.appendChild(dl);
  const cp = document.createElement('button');
  cp.type = 'button';
  cp.className = 'ds-save';
  cp.textContent = 'Copy to clipboard';
  cp.addEventListener('click', () => {
    const url = exportUrl();
    if (!url) return;
    // copyText accepts a promise-returning source, so the fetch resolves first
    // and the toast fires once the JSON is actually on the clipboard.
    copyText(() => getJSON(url).then(d => JSON.stringify(d, null, 2)),
             'Room history copied to clipboard');
  });
  actions.appendChild(cp);
  sidebarEl.appendChild(actions);
}

sidebarModeSel.addEventListener('change', () => {
  sidebarMode = sidebarModeSel.value;
  persistSidebarPrefs();
  renderSidebar();
});

// Grow the textarea to fit its content (CSS max-height caps it at 10 rows and
// switches to scrolling beyond that). Reset to 'auto' first so it can shrink.
function autoGrow(){
  input.style.height = 'auto';
  input.style.height = input.scrollHeight + 'px';
}
input.addEventListener('input', autoGrow);
input.addEventListener('input', draftSave);
autoGrow();

// Arrow up in an empty composer recalls the newest human message shown in the
// log; further presses walk to older ones, arrow down walks back and past the
// newest returns to the empty box. The walk lasts only while the box still
// holds exactly what was recalled: once the text is edited the arrows move the
// caret as usual. A recalled text is not saved as a draft until it is edited.
let recallIndex = -1;    // position in recallTexts(), -1 = not recalling
let recallShown = '';    // what the last recall put in the box
function recallTexts(){
  const texts = [];
  log.querySelectorAll('.msg').forEach((el) => {
    const m = el._row;
    if (!m || m.sender_type !== 'human' || (m.kind || 'message') !== 'message') return;
    if (m.text && texts[texts.length - 1] !== m.text) texts.push(m.text);
  });
  return texts.reverse();  // newest first
}
function recallStep(dir){
  const walking = recallIndex >= 0 && input.value === recallShown;
  if (!walking){
    recallIndex = -1;
    if (input.value !== '' || dir < 0) return false;
  }
  const texts = recallTexts();
  const next = recallIndex + dir;
  if (next >= texts.length) return walking;  // at the oldest: stay put
  recallIndex = next;
  recallShown = next < 0 ? '' : texts[next];
  input.value = recallShown;
  autoGrow();
  input.setSelectionRange(input.value.length, input.value.length);
  return true;
}

// Enter sends; Shift+Enter inserts a newline (textarea default).
input.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey){
    e.preventDefault();
    send();
    return;
  }
  if ((e.key === 'ArrowUp' || e.key === 'ArrowDown') && !e.isComposing
      && !e.shiftKey && !e.altKey && !e.ctrlKey && !e.metaKey){
    if (recallStep(e.key === 'ArrowUp' ? 1 : -1)) e.preventDefault();
  }
});

// Start typing anywhere on the page and the composer takes it. Nothing else on
// this page consumes bare printable keys — the chat log is its own scroller, so
// a keystroke with the composer unfocused went nowhere and the first characters
// of a message were simply lost until the box was clicked.
//
// The keystroke is NOT replayed by hand. Moving focus during keydown without
// preventDefault leaves the browser to deliver the character into the newly
// focused textarea itself, which is what keeps dead keys, IME composition,
// key-repeat and undo history behaving exactly as they do when the box was
// focused by hand; inserting the character manually would break all four.
function typingGoesToAnotherField(el){
  if (!el || el.isContentEditable) return !!el;
  return el.tagName === 'INPUT' || el.tagName === 'TEXTAREA'
      || el.tagName === 'SELECT';
}
// Whether input aimed at `target` belongs in the composer instead.
function composerTakesStrayInput(target){
  if (typingGoesToAnotherField(target)) return false;
  // An open modal owns the keyboard even when its own field lost focus, and the
  // folder view hides the composer — in both cases there is nothing to type in.
  if (!document.getElementById('ui-modal-backdrop').hidden) return false;
  if (form.hidden) return false;
  return true;
}
document.addEventListener('keydown', (e) => {
  // A modifier means a command (Ctrl+A, Cmd+R); Shift alone is just a capital.
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.isComposing) return;
  // One character wide: letters, digits, punctuation, space. Escape, Tab,
  // Enter, Backspace and the arrows report longer names and stay with the page.
  if (e.key.length !== 1) return;
  if (!composerTakesStrayInput(e.target)) return;
  input.focus();
});

// The arrows recall earlier messages from anywhere on the page too, under the
// same rules as inside the composer, and focus lands in it so the recalled
// text can be edited or sent. The composer's own handler covers the focused
// case; this one takes the rest.
document.addEventListener('keydown', (e) => {
  if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
  if (e.shiftKey || e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
  if (!composerTakesStrayInput(e.target)) return;
  if (!recallStep(e.key === 'ArrowUp' ? 1 : -1)) return;
  e.preventDefault();
  input.focus();
});

// Paste anywhere on the page and the composer takes it too. Cmd+V / Ctrl+V
// works like a typed key: focus moves on keydown and the browser's own paste
// then lands in the textarea, with its undo history intact. Some pastes arrive
// without that keystroke — the Edit menu, the context menu, a layout where V
// sits elsewhere — so the paste event itself is the fallback: text aimed at
// the page rather than a field is inserted into the composer at its caret.
document.addEventListener('keydown', (e) => {
  if (!(e.metaKey || e.ctrlKey) || e.altKey) return;
  if (e.key.toLowerCase() !== 'v') return;
  if (!composerTakesStrayInput(e.target)) return;
  input.focus();
});
document.addEventListener('paste', (e) => {
  if (!composerTakesStrayInput(e.target)) return;
  const text = e.clipboardData ? e.clipboardData.getData('text/plain') : '';
  if (!text) return;
  e.preventDefault();
  input.focus();
  // insertText goes through the editor, so undo and the input event (autoGrow)
  // behave as for a real paste; setRangeText is the fallback where it is gone.
  if (!document.execCommand('insertText', false, text)){
    input.setRangeText(text, input.selectionStart, input.selectionEnd, 'end');
    input.dispatchEvent(new Event('input', {bubbles: true}));
  }
});

// ---- dictation ----
// The mic beside the composer records while it is held (or between two clicks,
// per its menu), sends the clip to one of the speech-to-text proxies and
// inserts the transcript at the caret; nothing is sent to the room until the
// operator presses Send. Right-click opens its settings: microphone, engine,
// spoken language, hold or click.
//
// Idle cost is nil: the mic opens on the press and closes on the release, the
// animations run only while a clip is recorded or transcribed, and the
// engines are asked whether they are up only when the menu opens.
const DICTATE_ENGINES = {{ stt_engines|tojson }};
// The languages the current profile declares; "Auto" sends none.
const DICTATE_LANGUAGES = {{ dictate_languages|tojson }};
const DICTATE_PREFS_KEY = 'chat-dictate';
const DICTATE_DEVICE_KEY = 'stt_device_id';  // the mic the STT demo pages remember
const DICTATE_MIN_MS = 300;  // a shorter press is a stray tap, not speech
{{ to_wav_js|safe }}
const dictateBtn = document.getElementById('dictate-btn');
const dictatePrefs = {engine: 'gemma4', language: '', hold: true};
try { Object.assign(dictatePrefs, JSON.parse(localStorage.getItem(DICTATE_PREFS_KEY) || '{}')); } catch (_) {}
function dictateSavePrefs(){
  try { localStorage.setItem(DICTATE_PREFS_KEY, JSON.stringify(dictatePrefs)); } catch (_) {}
}
function dictateEngine(){
  return DICTATE_ENGINES.find(e => e.id === dictatePrefs.engine) || DICTATE_ENGINES[0];
}
// The language to name to the engine: '' for Auto, for an engine that takes
// none, and for a remembered tag the profile no longer declares.
function dictateLanguage(){
  if (!dictateEngine().language) return '';
  return DICTATE_LANGUAGES.includes(dictatePrefs.language) ? dictatePrefs.language : '';
}
function dictateDevice(){
  try { return localStorage.getItem(DICTATE_DEVICE_KEY) || ''; } catch (_) { return ''; }
}

let dictateState = 'idle';   // 'opening' (the mic) | 'recording' | 'transcribing'
let dictateWanted = false;   // the press is still down, or the click-toggle is on
let dictateRecorder = null;
let dictateStartedAt = 0;
function dictateSetState(state){
  dictateState = state;
  dictateBtn.classList.toggle('recording', state === 'recording');
  dictateBtn.classList.toggle('busy', state === 'opening' || state === 'transcribing');
  dictateSyncTip();
}
function dictateSyncTip(){
  const hold = dictatePrefs.hold;
  document.getElementById('dictate-tip-main').textContent =
    dictateState === 'recording' ? (hold ? 'Release to transcribe' : 'Click to stop and transcribe')
    : dictateState === 'transcribing' ? 'Transcribing…'
    : dictateState === 'opening' ? 'Opening the microphone…'
    : hold ? 'Press and hold to dictate' : 'Click to dictate';
}
dictateSyncTip();

// The remembered mic, or the browser's default when it is unplugged.
async function dictateOpenMic(){
  const id = dictateDevice();
  if (id){
    try { return await navigator.mediaDevices.getUserMedia({audio: {deviceId: {exact: id}}}); }
    catch (e) {
      if (e.name !== 'OverconstrainedError' && e.name !== 'NotFoundError') throw e;
      chatToast('The chosen microphone is not connected — using the default one.');
    }
  }
  return await navigator.mediaDevices.getUserMedia({audio: true});
}

async function dictateStart(){
  if (dictateState !== 'idle') return;
  const room = currentRoom;
  if (!room) return;
  if (!navigator.mediaDevices || !window.MediaRecorder){
    chatToast('This browser cannot record audio here.');
    return;
  }
  dictateWanted = true;
  dictateSetState('opening');
  let stream;
  try { stream = await dictateOpenMic(); }
  catch (e) {
    dictateSetState('idle');
    chatToast('Microphone unavailable: ' + (e.message || e.name));
    return;
  }
  if (!dictateWanted){  // let go before the mic was open (or while the browser asked permission)
    stream.getTracks().forEach(t => t.stop());
    dictateSetState('idle');
    if (dictatePrefs.hold) chatToast('Hold the button while you speak.');
    return;
  }
  const chunks = [];
  const recorder = new MediaRecorder(stream);
  recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
  recorder.onstop = () => {
    stream.getTracks().forEach(t => t.stop());
    dictateRecorder = null;
    if (performance.now() - dictateStartedAt < DICTATE_MIN_MS){
      dictateSetState('idle');
      chatToast(dictatePrefs.hold ? 'Hold the button while you speak.' : 'That was too short to transcribe.');
      return;
    }
    dictateTranscribe(new Blob(chunks, {type: recorder.mimeType || 'audio/webm'}), room);
  };
  recorder.start();
  dictateRecorder = recorder;
  dictateStartedAt = performance.now();
  dictateSetState('recording');
}

function dictateStop(){
  dictateWanted = false;
  if (dictateRecorder && dictateRecorder.state === 'recording') dictateRecorder.stop();
}

async function dictateTranscribe(blob, room){
  dictateSetState('transcribing');
  const engine = dictateEngine();
  try {
    const fd = new FormData();
    // The Ollama engines decode WAV only; Whisper takes the recorder's own format.
    if (engine.wav) fd.append('audio', await ppToWav(blob), 'clip.wav');
    else fd.append('audio', blob, blob.type.indexOf('ogg') >= 0 ? 'clip.ogg' : 'clip.webm');
    const language = dictateLanguage();
    if (language) fd.append('language', language);
    const r = await fetch(engine.transcribe, {method: 'POST', body: fd});
    let j = {};
    try { j = await r.json(); } catch (_) {}
    if (!r.ok) throw new Error(j.error || ('the engine answered ' + r.status));
    const text = (j.text || '').trim();
    if (text) dictateInsert(text, room);
    else chatToast('No speech heard.');
  } catch (e) {
    chatToast('Dictation failed (' + engine.name + '): ' + e.message);
  } finally {
    dictateSetState('idle');
  }
}

// Put the transcript at the caret, replacing a selection, with a space on
// either side where it would otherwise run into a word.
function dictateInsert(text, room){
  if (room !== currentRoom){
    // The room was switched while the clip was transcribed: the words belong
    // to the draft of the room they were spoken in.
    try {
      const old = localStorage.getItem(DRAFT_PREFIX + room) || '';
      localStorage.setItem(DRAFT_PREFIX + room, old ? old.trimEnd() + ' ' + text : text);
    } catch (_) {}
    chatToast('Dictation kept in the draft of the room it was spoken in.');
    return;
  }
  input.focus();
  const before = input.value.slice(0, input.selectionStart);
  const after = input.value.slice(input.selectionEnd);
  if (before && before.slice(-1).trim() !== '') text = ' ' + text;
  if (after && after.charAt(0).trim() !== '') text += ' ';
  // insertText goes through the editor: undo works, and the input event
  // grows the box and saves the draft.
  if (!document.execCommand('insertText', false, text)){
    input.setRangeText(text, input.selectionStart, input.selectionEnd, 'end');
    input.dispatchEvent(new Event('input', {bubbles: true}));
  }
}

// The press must not take the caret out of the composer.
dictateBtn.addEventListener('mousedown', (e) => e.preventDefault());
dictateBtn.addEventListener('pointerdown', (e) => {
  // Ctrl+click is the Mac's right-click: it opens the menu, it does not record.
  if (!dictatePrefs.hold || e.button !== 0 || e.ctrlKey) return;
  try { dictateBtn.setPointerCapture(e.pointerId); } catch (_) {}
  dictateStart();
});
['pointerup', 'pointercancel'].forEach((name) => {
  dictateBtn.addEventListener(name, () => { if (dictatePrefs.hold) dictateStop(); });
});
dictateBtn.addEventListener('click', () => {
  if (dictatePrefs.hold) return;  // the press and release already did it
  if (dictateState === 'idle') dictateStart();
  else dictateStop();
});
// Held from the keyboard: Space or Enter down records, up transcribes.
dictateBtn.addEventListener('keydown', (e) => {
  if (!dictatePrefs.hold || (e.key !== ' ' && e.key !== 'Enter')) return;
  e.preventDefault();
  if (!e.repeat) dictateStart();
});
dictateBtn.addEventListener('keyup', (e) => {
  if (!dictatePrefs.hold || (e.key !== ' ' && e.key !== 'Enter')) return;
  e.preventDefault();
  dictateStop();
});
// A release that happens in another window never reaches the button.
window.addEventListener('blur', () => { if (dictatePrefs.hold) dictateStop(); });
dictateBtn.addEventListener('contextmenu', (e) => {
  e.preventDefault();
  openDictateMenu();
});

// A language tag's name in the browser's own language, from the browser.
function dictateLanguageLabel(tag){
  try {
    const name = new Intl.DisplayNames([navigator.language], {type: 'language'}).of(tag);
    if (name && name !== tag) return name + ' (' + tag + ')';
  } catch (_) {}
  return tag;
}

function dictateMenuHead(menu, text){
  const head = document.createElement('div');
  head.className = 'menu-head';
  head.textContent = text;
  menu.appendChild(head);
}
function dictateMenuItem(menu, label, checked, onPick){
  const item = document.createElement('button');
  item.type = 'button';
  item.className = 'item';
  item.setAttribute('role', 'menuitemradio');
  item.setAttribute('aria-checked', checked ? 'true' : 'false');
  const name = document.createElement('span');
  name.className = 'name';
  name.textContent = label;
  const mark = document.createElement('span');
  mark.className = 'mark';
  mark.textContent = checked ? '✓' : '';
  item.append(name, mark);
  item.addEventListener('click', onPick);
  menu.appendChild(item);
  return item;
}

// Built afresh on every opening, so it always shows the mics plugged in now.
// A pick closes it through the page's outside-click handler for .room-menu.
async function openDictateMenu(){
  document.querySelectorAll('.room-menu').forEach(m => { m.hidden = true; });
  document.querySelectorAll('body > .dictate-menu').forEach(m => m.remove());
  let mics = [];
  try {
    mics = (await navigator.mediaDevices.enumerateDevices())
      .filter(d => d.kind === 'audioinput' && d.label);
  } catch (_) {}
  const menu = document.createElement('div');
  menu.className = 'room-menu dictate-menu';
  menu.setAttribute('role', 'menu');

  dictateMenuHead(menu, 'Microphone');
  if (!mics.length){
    // The browser names its microphones only once the site may use one, so
    // this asks a single time, closes the stream and lists them.
    dictateMenuItem(menu, 'Show microphones…', false, async (e) => {
      e.stopPropagation();
      try {
        const s = await navigator.mediaDevices.getUserMedia({audio: true});
        s.getTracks().forEach(t => t.stop());
      } catch (err) {
        menu.hidden = true;
        chatToast('The browser refused the microphone: ' + (err.message || err.name));
        return;
      }
      openDictateMenu();
    });
  } else {
    // Chrome lists the system default as an entry of its own; elsewhere it is added.
    const hasDefault = mics.some(d => d.deviceId === 'default');
    const rows = hasDefault ? mics : [{deviceId: '', label: 'System default'}].concat(mics);
    const saved = dictateDevice();
    const active = rows.some(d => d.deviceId === saved) ? saved : (hasDefault ? 'default' : '');
    rows.forEach((d) => {
      dictateMenuItem(menu, d.label, d.deviceId === active, () => {
        try { localStorage.setItem(DICTATE_DEVICE_KEY, d.deviceId); } catch (_) {}
      });
    });
  }

  menu.appendChild(document.createElement('hr'));
  dictateMenuHead(menu, 'Transcribe with');
  DICTATE_ENGINES.forEach((engine) => {
    const item = dictateMenuItem(menu, engine.name, engine.id === dictateEngine().id, () => {
      dictatePrefs.engine = engine.id;
      dictateSavePrefs();
    });
    // Asked now: the model the engine runs, written beside its name so it can
    // be matched against the one the room already holds in memory (a second
    // model means loading and swapping), or why it cannot be used.
    fetch(engine.health).then(r => r.json()).catch(() => ({})).then((j) => {
      const why = !j.reachable ? 'not running' : (engine.need && !j[engine.need]) ? 'cannot hear' : '';
      const note = document.createElement('span');
      note.className = why ? 'note' : 'model';
      note.textContent = ' — ' + (why || j.model || '');
      if (why || j.model) item.querySelector('.name').appendChild(note);
    });
  });

  menu.appendChild(document.createElement('hr'));
  const takesLanguage = dictateEngine().language;
  dictateMenuHead(menu, takesLanguage ? 'Language' : 'Language — ' + dictateEngine().name + ' decides itself');
  const language = dictateLanguage();
  [''].concat(DICTATE_LANGUAGES).forEach((tag) => {
    const item = dictateMenuItem(menu, tag ? dictateLanguageLabel(tag) : 'Auto', tag === language, () => {
      dictatePrefs.language = tag;
      dictateSavePrefs();
    });
    item.disabled = !takesLanguage;
  });
  if (!DICTATE_LANGUAGES.length){
    const link = document.createElement('a');
    link.className = 'item';
    link.href = '/profile';
    link.textContent = 'Declare languages on the profile…';
    menu.appendChild(link);
  }

  menu.appendChild(document.createElement('hr'));
  dictateMenuItem(menu, 'Hold to record', dictatePrefs.hold, () => {
    dictatePrefs.hold = !dictatePrefs.hold;
    dictateSavePrefs();
    dictateSyncTip();
  });

  document.body.appendChild(menu);
  placeMenu(menu, dictateBtn.getBoundingClientRect(), true);
}

async function loadAgents(){
  const agents = await getJSON('/chat/api/agents');
  agentListEl.innerHTML = '';
  agents.forEach(a => {
    const label = document.createElement('label');
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.value = a.uuid;
    label.appendChild(cb);
    label.appendChild(document.createTextNode(a.name));
    agentListEl.appendChild(label);
  });
  agentsLoaded = true;
}

// ---- new chat modal ----
function selectedRoomType(){
  const checked = document.querySelector('input[name="chat-room-type"]:checked');
  return checked ? checked.value : 'assistant';
}
// Assistant and direct rooms have fixed members, so the agent picker only
// applies to a group chat; the persona line only to an assistant room.
function syncRoomTypeUI(){
  const type = selectedRoomType();
  document.getElementById('chat-room-agents').hidden = (type !== 'agents');
  document.getElementById('chat-room-persona').hidden = (type !== 'assistant');
}
// Say which persona a new assistant room will speak with, before Create:
// a room born without one answers in the model's own voice.
async function loadRoomPersonaLine(){
  const el = document.getElementById('chat-room-persona');
  el.textContent = '';
  let persona = null;
  try { persona = (await getJSON('/chat/api/new-room-defaults')).persona; }
  catch (e) { el.textContent = 'Could not read the default persona.'; return; }
  const link = document.createElement('a');
  link.href = '/config';
  link.target = '_blank';
  if (persona){
    el.append('Speaks as ' + persona.name + ' (the default persona in ');
    link.textContent = 'Settings';
    el.append(link, ').');
  } else {
    el.append('No default persona is set, so the room starts with none. ');
    link.textContent = 'Set one in Settings';
    el.append(link, '.');
  }
}
document.querySelectorAll('input[name="chat-room-type"]').forEach(radio => {
  radio.addEventListener('change', syncRoomTypeUI);
});
// The folder a new room goes into: set by a folder's "New chat" menu item,
// null (top level) from the "+ New chat" button.
let roomModalFolder = null;
async function openRoomModal(folderId){
  roomModalFolder = folderId || null;
  const folder = roomModalFolder ? folderById(roomModalFolder) : null;
  document.getElementById('chat-room-title').textContent =
    folder ? 'New chat in ' + folder.name : 'New chat';
  const input = document.getElementById('chat-room-input');
  input.value = '';
  if (!agentsLoaded) await loadAgents();
  agentListEl.querySelectorAll('input:checked').forEach(cb => { cb.checked = false; });
  document.querySelector('input[name="chat-room-type"][value="assistant"]').checked = true;
  syncRoomTypeUI();
  loadRoomPersonaLine();
  document.getElementById('chat-room-create').disabled = true;
  document.getElementById('ui-modal-backdrop').hidden = false;
  document.getElementById('chat-room-modal').hidden = false;
  input.focus();
}
function closeRoomModal(){
  document.getElementById('chat-room-modal').hidden = true;
  document.getElementById('ui-modal-backdrop').hidden = true;
}
async function confirmRoomModal(){
  const input = document.getElementById('chat-room-input');
  const name = input.value.trim();
  if (!name){ input.focus(); return; }
  const room_type = selectedRoomType();
  const member_uuids = room_type !== 'agents' ? []
    : Array.from(agentListEl.querySelectorAll('input:checked')).map(cb => cb.value);
  try {
    await flushPendingTreeSave();
    const res = await postJSON('/chat/api/rooms',
      { name, member_uuids, room_type, folder_uuid: roomModalFolder });
    // Open the folder, as a drop into it does, so the new room is in view.
    if (roomModalFolder){ expandedFolders[roomModalFolder] = true; saveExpandState(); }
    closeRoomModal();
    await loadRooms(res.uuid);
  } catch (err) {
    alert('Create room failed: ' + err);
  }
}
newRoomBtn.addEventListener('click', () => openRoomModal(null));
document.getElementById('chat-room-cancel').addEventListener('click', closeRoomModal);
document.getElementById('chat-room-create').addEventListener('click', confirmRoomModal);
document.getElementById('chat-room-input').addEventListener('input', e => {
  document.getElementById('chat-room-create').disabled = !e.target.value.trim();
});
document.getElementById('chat-room-input').addEventListener('keydown', e => {
  if (e.key === 'Enter'){ e.preventDefault(); confirmRoomModal(); }
});

// ---- stored-prompt picker (Settings sidebar): the /prompt folder tree in a
// modal. Read-only: folders expand/collapse on click (default expanded),
// clicking a prompt hands {uuid, name} to the opener and closes. The pick is
// pending sidebar state until the Save button persists it.
let promptPickerOnPick = null;
const promptPickerExpanded = {};  // folder id -> false when collapsed
async function openPromptPicker(onPick){
  promptPickerOnPick = onPick;
  const treeEl = document.getElementById('chat-prompt-tree');
  treeEl.innerHTML = '<div class="prompt-pick-empty">loading&hellip;</div>';
  document.getElementById('ui-modal-backdrop').hidden = false;
  document.getElementById('chat-prompt-modal').hidden = false;
  let data = null;
  try { data = await getJSON('/prompt/api/tree'); } catch (_) {}
  if (document.getElementById('chat-prompt-modal').hidden) return;  // closed while loading
  if (!data){
    treeEl.innerHTML = '<div class="prompt-pick-empty">Could not load the prompt tree.</div>';
    return;
  }
  renderPromptPicker(data.folders || [], data.prompts || []);
}
function closePromptPicker(){
  document.getElementById('ui-modal-backdrop').hidden = true;
  document.getElementById('chat-prompt-modal').hidden = true;
  promptPickerOnPick = null;
}
function renderPromptPicker(folders, prompts){
  const treeEl = document.getElementById('chat-prompt-tree');
  if (!folders.length && !prompts.length){
    treeEl.innerHTML = '<div class="prompt-pick-empty">No stored prompts yet — ' +
      'create some on the <a href="/prompt" target="_blank">Prompt</a> page.</div>';
    return;
  }
  const childFolders = pid => folders.filter(f => (f.parentId || null) === pid);
  const promptsIn = id => prompts.filter(p => (p.folderId || null) === id);
  const isOpen = id => promptPickerExpanded[id] !== false;
  const leafDiv = p => {
    const el = document.createElement('div');
    el.className = 'prompt-pick-leaf';
    el.textContent = p.name;
    el.addEventListener('click', () => {
      const cb = promptPickerOnPick;
      closePromptPicker();
      if (cb) cb(p);
    });
    return el;
  };
  const folderLi = f => {
    const li = document.createElement('li');
    const kids = childFolders(f.id);
    const leaves = promptsIn(f.id);
    const hasKids = (kids.length + leaves.length) > 0;
    const node = document.createElement('div');
    node.className = 'prompt-pick-node';
    const ic = document.createElement('span');
    ic.className = 'chat-ficon';
    ic.innerHTML = (isOpen(f.id) && hasKids) ? CHAT_ICON_FOLDER_OPEN : CHAT_ICON_FOLDER;
    const label = document.createElement('span');
    label.textContent = f.name;
    node.appendChild(ic);
    node.appendChild(label);
    node.addEventListener('click', () => {
      promptPickerExpanded[f.id] = !isOpen(f.id);
      renderPromptPicker(folders, prompts);
    });
    li.appendChild(node);
    if (isOpen(f.id) && hasKids){
      const ul = document.createElement('ul');
      kids.forEach(c => ul.appendChild(folderLi(c)));
      leaves.forEach(p => { const pli = document.createElement('li'); pli.appendChild(leafDiv(p)); ul.appendChild(pli); });
      li.appendChild(ul);
    }
    return li;
  };
  const ul = document.createElement('ul');
  childFolders(null).forEach(f => ul.appendChild(folderLi(f)));
  promptsIn(null).forEach(p => { const li = document.createElement('li'); li.appendChild(leafDiv(p)); ul.appendChild(li); });
  treeEl.replaceChildren(ul);
}
document.getElementById('chat-prompt-cancel').addEventListener('click', closePromptPicker);

// ---- persona picker (Settings sidebar, agents rooms): a read-only render of
// the /persona tree, flattened to "folder / name" rows rather than the prompt
// picker's expandable tree — there's nothing to browse here, just one pick.
// Clicking a row links that persona to the member the picker was opened for,
// starting the member in follow-newest. The member is held in a module-level
// variable, the same way promptPickerOnPick holds the prompt picker's
// callback. Mirrors openPromptPicker/closePromptPicker/renderPromptPicker.
let personaPickerMember = null;
async function openPersonaPicker(userUuid){
  personaPickerMember = userUuid;
  const treeEl = document.getElementById('chat-persona-tree');
  treeEl.innerHTML = '<div class="prompt-pick-empty">loading\\u2026</div>';
  document.getElementById('ui-modal-backdrop').hidden = false;
  document.getElementById('chat-persona-modal').hidden = false;
  let data = null;
  try { data = await getJSON('/persona/api/tree'); } catch (_) {}
  if (document.getElementById('chat-persona-modal').hidden) return;  // closed while loading
  if (!data){
    treeEl.innerHTML = '<div class="prompt-pick-empty">Could not load the persona tree.</div>';
    return;
  }
  renderPersonaPicker(data.folders || [], data.personas || []);
}
function closePersonaPicker(){
  document.getElementById('ui-modal-backdrop').hidden = true;
  document.getElementById('chat-persona-modal').hidden = true;
  personaPickerMember = null;
}
function renderPersonaPicker(folders, personas){
  const treeEl = document.getElementById('chat-persona-tree');
  if (!folders.length && !personas.length){
    treeEl.innerHTML = '<div class="prompt-pick-empty">No personas yet \\u2014 ' +
      'create one on the <a href="/persona" target="_blank">Persona</a> page.</div>';
    return;
  }
  const folderName = (id) => {
    const f = folders.find(x => x.id === id);
    return f ? f.name + ' / ' : '';
  };
  const member = personaPickerMember;
  treeEl.innerHTML = '';
  personas.forEach(p => {
    const el = document.createElement('div');
    el.className = 'prompt-pick-leaf';
    el.textContent = folderName(p.folderId) + p.name;
    el.addEventListener('click', async () => {
      closePersonaPicker();
      await setMemberPersona(member, p.uuid);
    });
    treeEl.appendChild(el);
  });
}
document.getElementById('chat-persona-cancel').addEventListener('click', closePersonaPicker);

// The linked persona's revisions, newest first; clicking one pins the room.
// Mirrors the persona picker above.
let personaVersionPickerMember = null;
async function openPersonaVersionPicker(userUuid, personaUuid){
  personaVersionPickerMember = userUuid;
  const listEl = document.getElementById('chat-persona-version-list');
  listEl.innerHTML = '<div class="prompt-pick-empty">loading\\u2026</div>';
  document.getElementById('ui-modal-backdrop').hidden = false;
  document.getElementById('chat-persona-version-modal').hidden = false;
  let data = null;
  try { data = await getJSON('/persona/api/personas/' + personaUuid + '/revisions'); } catch (_) {}
  if (document.getElementById('chat-persona-version-modal').hidden) return;  // closed while loading
  if (!data){
    listEl.innerHTML = '<div class="prompt-pick-empty">Could not load the versions.</div>';
    return;
  }
  const member = personaVersionPickerMember;
  listEl.innerHTML = '';
  (data.revisions || []).forEach(r => {
    const el = document.createElement('div');
    el.className = 'prompt-pick-leaf';
    const when = (r.created_at || '').slice(0, 16).replace('T', ' ');
    el.textContent = when + (r.current ? ' (newest)' : '') + ' \\u2014 ' + r.preview;
    el.addEventListener('click', async () => {
      closePersonaVersionPicker();
      await pinMemberPersonaRevision(member, r.uuid);
    });
    listEl.appendChild(el);
  });
}
function closePersonaVersionPicker(){
  document.getElementById('ui-modal-backdrop').hidden = true;
  document.getElementById('chat-persona-version-modal').hidden = true;
  personaVersionPickerMember = null;
}
document.getElementById('chat-persona-version-cancel').addEventListener('click', closePersonaVersionPicker);

// Close whichever chat modal is open; each close fn clears its own state.
function closeOpenModal(){
  if (!document.getElementById('chat-folder-modal').hidden) closeFolderModal();
  if (!document.getElementById('chat-delete-modal').hidden) closeDeleteModal();
  if (!document.getElementById('chat-room-modal').hidden) closeRoomModal();
  if (!document.getElementById('chat-prompt-modal').hidden) closePromptPicker();
  if (!document.getElementById('chat-rename-modal').hidden) closeChatRenameModal();
  if (!document.getElementById('chat-persona-modal').hidden) closePersonaPicker();
  if (!document.getElementById('chat-persona-version-modal').hidden) closePersonaVersionPicker();
}
// Has the user typed/checked anything in the currently open modal? If so we
// refuse the accidental dismiss paths (outside-click / Esc) so no input is lost.
function openModalDirty(){
  if (!document.getElementById('chat-folder-modal').hidden){
    return document.getElementById('chat-folder-input').value !== ((folderModalState && folderModalState.current) || '');
  }
  if (!document.getElementById('chat-delete-modal').hidden){
    return document.getElementById('chat-delete-input').value !== '';
  }
  if (!document.getElementById('chat-room-modal').hidden){
    return document.getElementById('chat-room-input').value !== ''
      || agentListEl.querySelectorAll('input:checked').length > 0;
  }
  // Rename: dirty once the typed name differs from the stored one — only the
  // explicit Rename/Cancel buttons close it then.
  if (!document.getElementById('chat-rename-modal').hidden){
    return document.getElementById('chat-rename-input').value !== (chatRenameOriginal || '');
  }
  return false;
}
// Dismiss by clicking the shared backdrop (outside any open card) or pressing
// Esc — but only when the modal is untouched, so an accidental click/keystroke
// can't discard typed-in data. The Cancel button stays an explicit way out.
function dismissOpenModalIfClean(){
  if (!openModalDirty()) closeOpenModal();
}
document.getElementById('ui-modal-backdrop').addEventListener('click', dismissOpenModalIfClean);
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') dismissOpenModalIfClean();
});

// Live updates: the server pushes {room_uuid, message_id, event, kind, ...}
// on every message insert/update/edit/delete. EventSource ignores `:` comment
// lines (the keepalives), so only real events reach onmessage.

// Reflect one room's unread count in the left panel WITHOUT renderRooms().
// A full rebuild replaces every room anchor; done per SSE event while another
// room is active, it can destroy the node between mousedown and mouseup so
// clicks on rooms never land. Patch the single badge in place instead — any
// later full render reads unread[] and agrees.
function bumpUnreadBadge(roomUuid){
  const btn = roomsEl.querySelector('.room[data-room="' + roomUuid + '"]');
  if (!btn) return;  // row not rendered (room inside a collapsed folder)
  const n = unread[roomUuid] || 0;
  let dot = btn.querySelector('.unread');
  if (n <= 0){
    if (dot) dot.remove();
    return;
  }
  if (!dot){
    dot = document.createElement('span');
    dot.className = 'unread';
    btn.appendChild(dot);
  }
  dot.textContent = n;
}

function startStream(){
  const es = new EventSource('/chat/stream');
  // On every (re)connect, pull anything posted while the stream was down — so a
  // dropped connection can't silently strand messages (e.g. an agent reply that
  // would otherwise only surface on your next post).
  es.onopen = () => {
    if (!currentRoom) return;
    if (document.hidden) return;
    fetchNew(currentRoom);
  };
  es.onmessage = (e) => {
    let d;
    try { d = JSON.parse(e.data); } catch (_) { return; }
    if (!d.room_uuid) return;
    if (d.room_uuid === currentRoom){
      const deleted = Array.isArray(d.deleted_progress_ids) ? d.deleted_progress_ids : [];
      if (document.hidden){
        deleted.forEach((id) => deferredDeletedMessageIds.add(id));
        return;
      }
      // Remove any progress rows the server just deleted (auto-cleared when
      // the agent posted its real reply). Drop them from the DOM and from
      // renderedIds so they don't linger or block a future re-add.
      removeDeletedMessages(deleted);
      // A streaming notify carries the `streaming` flag — update that one bubble
      // in place. Everything else uses the append-after-cursor path.
      if (d.streaming !== undefined){
        applyStreamingUpdate(d);
      } else {
        fetchNew(currentRoom);
      }
    } else {
      // Only a NEW real message counts as unread: event 'insert' of
      // kind 'message'. Streaming token batches (event 'update') reuse one
      // message_id and must not re-count it; edits, deletions, and
      // debug/thinking/progress rows aren't new messages at all.
      if (d.event === 'insert' && d.kind === 'message'){
        unread[d.room_uuid] = (unread[d.room_uuid] || 0) + 1;
        bumpUnreadBadge(d.room_uuid);
      }
    }
  };
  es.onerror = () => {
    // While readyState is CONNECTING the browser is already retrying on its own;
    // only when it has given up (CLOSED) do we rebuild the stream ourselves.
    if (es.readyState === EventSource.CLOSED) setTimeout(startStream, 3000);
  };
}

// Browsers throttle/suspend EventSource in backgrounded tabs; catch up on refocus.
document.addEventListener('visibilitychange', () => {
  if (document.hidden || !currentRoom) return;
  if (deferredDeletedMessageIds.size){
    removeDeletedMessages(deferredDeletedMessageIds);
    deferredDeletedMessageIds = new Set();
  }
  // Reconcile any rows that were mid-stream while the tab was hidden (their
  // in-place updates were skipped): refetch each by id so it shows final text.
  const room = currentRoom;
  log.querySelectorAll('.msg-streaming').forEach((node) => {
    const id = node.dataset.messageId;
    if (!id) return;
    getJSON('/chat/api/rooms/' + room + '/messages/' + id)
      .then((m) => { if (room === currentRoom) upsertMessage(m); })
      .catch(() => {});
  });
  fetchNew(currentRoom);
});

// Root drop targets: the "Move to top level" zone + empty space in the rooms
// panel both move a dragged node to the root level.
wireRootDrop(document.getElementById('chat-root-drop'), false);
(function wireRoomsContainerRootDrop(){
  const panel = document.querySelector('.rooms');
  panel.addEventListener('dragover', e => {
    if (dragNode){ e.preventDefault(); e.dataTransfer.dropEffect = 'move'; }
  });
  panel.addEventListener('drop', e => {
    if (dragNode){ e.preventDefault(); dropInto(null, false); }
  });
})();

// Deep link: ?id=<uuid> reopens that room or folder on load (mirrors /cron).
// ?msg=<message-id> additionally scrolls to + highlights that message (e.g. the
// /assistant inspector's "open in chat" link to a run's triggering message).
(function(){
  const p = new URLSearchParams(window.location.search);
  loadRooms(p.get('id'), p.get('msg'));
})();
startStream();
</script>
"""
