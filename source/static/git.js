// /git page logic (vanilla JS, no framework). The HTML shell + CSS live in
// webapp/git_views.py; this file is served at /static/git.js with an mtime
// cache-buster. State hydrates from GET /git/api/tree and structural edits
// save via debounced PUTs; creation and deletion are their own immediate
// requests (notes/ui-tree-persistence.md).

// ---- helpers ----
function gitEscapeHtml(s){
  return (s || '').replace(/[&<>"]/g, c =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
}

// ---- state (in-memory; hydrated from GET /git/api/tree, saved via PUT) ----
let gitFolders = [];           // {id, name, description, parentId, ...}
let gitRepos = [];             // {uuid, name, folderId, path, description, ...}
let gitSelectedFolder = null;  // folder id, or null for "All repositories" / root
let gitSelectedRepo = null;    // repo uuid when a repo is selected
let gitExpanded = {};          // folder id -> false when collapsed (default expanded)
let gitDrag = null;            // {type:'folder'|'repo', id} while a node is dragged

// ---- inlined Lucide icons (https://lucide.dev), self-contained ----
const GIT_ICON_FOLDER = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/></svg>';
const GIT_ICON_FOLDER_OPEN = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 14 1.45-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.55 6a2 2 0 0 1-1.94 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.93a2 2 0 0 1 1.66.9l.82 1.2a2 2 0 0 0 1.66.9H18a2 2 0 0 1 2 2v2"/></svg>';

// ---- lookups ----
function gitFolderById(id){ return gitFolders.find(f => f.id === id) || null; }
function gitRepoByUuid(uuid){ return gitRepos.find(r => r.uuid === uuid) || null; }
function gitChildFolders(parentId){ return gitFolders.filter(f => (f.parentId || null) === (parentId || null)); }
function gitReposInFolder(id){
  const target = id || null;
  if (target === null){
    // Root level also surfaces a repo whose folderId names a folder that isn't
    // in gitFolders (e.g. the folder was deleted via the admin, orphaning the
    // row). The server rejects it in every tree save, so if it stayed invisible
    // here the operator could never reach it to move or delete it and every
    // structural edit would 400 forever.
    return gitRepos.filter(r => {
      const fid = r.folderId || null;
      return fid === null || !gitFolderById(fid);
    });
  }
  return gitRepos.filter(r => (r.folderId || null) === target);
}
function gitIsExpanded(id){ return gitExpanded[id] !== false; }
// Optimistically stamp a node as just-modified; the server sets the
// authoritative updated_at on save and a reload reconciles.
function gitTouch(node){ if (node) node.updated_at = new Date().toISOString(); }

// ---- selection ----
function gitCurrentSelectionId(){
  if (gitSelectedRepo) return gitSelectedRepo;
  if (gitSelectedFolder) return gitSelectedFolder;
  return null;
}
function gitSyncUrl(){
  // Reflect the selection in ?id= so the URL is a shareable deep link.
  const url = new URL(window.location);
  const id = gitCurrentSelectionId();
  if (id) url.searchParams.set('id', id); else url.searchParams.delete('id');
  history.replaceState(null, '', url);
}
function gitSelectFolder(id){
  gitSelectedFolder = id;
  gitSelectedRepo = null;
  gitRenderTree();
  gitRender();
}
function gitSelectRepo(uuid){
  const r = gitRepoByUuid(uuid);
  gitSelectedRepo = uuid;
  gitSelectedFolder = r ? (r.folderId || null) : null;
  gitRenderTree();
  gitRender();
}
function gitSelectNode(type, id){
  if (type === 'repo') gitSelectRepo(id); else gitSelectFolder(id);
}
function gitFolderClick(id){
  // First click selects; clicking the already-selected folder toggles expand.
  const wasSelected = (gitSelectedFolder === id) && !gitSelectedRepo;
  gitSelectedRepo = null;
  if (wasSelected){ gitExpanded[id] = !gitIsExpanded(id); }
  else { gitSelectedFolder = id; }
  gitRenderTree();
  gitRender();
}

// ---- right-pane render ----
function gitRender(){
  gitRenderRename();
  gitRenderFolderDesc();
  gitRenderContents();
  gitRenderRepoDetail();
  gitSyncUrl();
}
// The contents table: the DIRECT children (subfolders + repos) of the selected
// folder, or of the root when nothing/`All repositories` is selected. Hidden
// while a repo is selected (the repo detail pane shows instead).
// Depth-first list of everything under parentId (null = whole tree), in the
// same order as the left tree, each row tagged with its nesting `depth` — like
// /cron's cronFlattenTree (notes/ui-left-panel-tree.md §7).
function gitFlattenTree(parentId){
  parentId = parentId || null;
  const out = [];
  const walk = (f, depth) => {
    out.push({kind: 'folder', node: f, depth: depth});
    gitChildFolders(f.id).forEach(c => walk(c, depth + 1));
    gitReposInFolder(f.id).forEach(r => out.push({kind: 'repo', node: r, depth: depth + 1}));
  };
  gitChildFolders(parentId).forEach(f => walk(f, 0));
  gitReposInFolder(parentId).forEach(r => out.push({kind: 'repo', node: r, depth: 0}));
  return out;
}
function gitRenderContents(){
  const wrap = document.getElementById('git-table-wrap');
  const repoView = !!gitSelectedRepo;
  wrap.hidden = repoView;
  if (repoView) return;
  const tb = document.getElementById('git-rows');
  tb.innerHTML = '';
  // The selected folder's whole subtree (or the entire tree at the root),
  // depth-first and depth-indented, mirroring the left tree.
  const nodes = gitFlattenTree(gitSelectedFolder);
  if (!nodes.length){
    tb.innerHTML = '<tr><td colspan="5"><i>' +
      (gitSelectedFolder === null ? 'no repositories yet' : 'empty folder') + '</i></td></tr>';
    return;
  }
  nodes.forEach(item => {
    const pad = 9 + item.depth * 20;  // indent the name cell by nesting depth, like the tree
    const tr = document.createElement('tr');
    if (item.kind === 'folder'){
      const f = item.node;
      tr.innerHTML =
        '<td class="git-name-cell" style="padding-left:' + pad + 'px">' + gitEscapeHtml(f.name) + '</td>' +
        '<td>Folder</td><td></td><td>' + gitEscapeHtml(f.description || '') + '</td>' +
        '<td><a href="#" class="row-open">Open</a></td>';
      tr.querySelector('.row-open').addEventListener('click', e => { e.preventDefault(); gitSelectFolder(f.id); });
    } else {
      const r = item.node;
      tr.innerHTML =
        '<td class="git-name-cell" style="padding-left:' + pad + 'px">' + gitEscapeHtml(r.name) + '</td>' +
        '<td>Repo</td><td><code>' + gitEscapeHtml(r.path) + '</code></td><td>' + gitEscapeHtml(r.description || '') + '</td>' +
        '<td><a href="#" class="row-open">Open</a></td>';
      tr.querySelector('.row-open').addEventListener('click', e => { e.preventDefault(); gitSelectRepo(r.uuid); });
    }
    tb.appendChild(tr);
  });
}
// Repo detail: filesystem path + current branch header, then the root listing.
// Live data is fetched from /git/api/repos/<uuid>/detail (uuid-guarded so a
// stale response for a previously-selected repo is dropped).
// The file browser with the repository in both panels.
function gitCommanderHref(path){
  const p = encodeURIComponent(path).replace(/%2F/g, '/').replace(/'/g, '%27');
  return '/commander?left=' + p + '&right=' + p;
}
function gitRenderRepoDetail(){
  const el = document.getElementById('git-repo-detail');
  const r = gitSelectedRepo ? gitRepoByUuid(gitSelectedRepo) : null;
  if (!r){ el.hidden = true; return; }
  el.hidden = false;
  el.innerHTML =
    '<div class="git-repo-head">' +
      '<div><span class="muted">Path:</span> <code>' + gitEscapeHtml(r.path) + '</code></div>' +
      '<div><span class="muted">Branch:</span> <span id="git-repo-branch" class="muted">loading…</span></div>' +
      '<div><a href="' + gitCommanderHref(r.path) + '">Open in Commander</a></div>' +
    '</div>' +
    '<div id="git-repo-listing"><span class="muted">loading…</span></div>';
  gitLoadRepoDetail(r.uuid);
}
async function gitLoadRepoDetail(uuid){
  let d = null;
  try {
    const r = await fetch('/git/api/repos/' + encodeURIComponent(uuid) + '/detail');
    d = await r.json();
  } catch (e) { /* fall through to the unavailable message */ }
  if (gitSelectedRepo !== uuid) return;  // selection moved on; drop this response
  const branchEl = document.getElementById('git-repo-branch');
  const listEl = document.getElementById('git-repo-listing');
  if (!branchEl || !listEl) return;
  if (!d || !d.ok){ branchEl.textContent = '(unavailable)'; listEl.innerHTML = '<span class="muted">(repository unavailable)</span>'; return; }
  if (!d.exists){ branchEl.textContent = '(path not found)'; listEl.innerHTML = '<span class="muted">The path no longer exists on disk.</span>'; return; }
  if (!d.isRepo){ branchEl.textContent = '(not a git repo)'; listEl.innerHTML = '<span class="muted">This path is no longer a git repository.</span>'; return; }
  branchEl.textContent = d.branch || '(detached)';
  branchEl.classList.remove('muted');
  if (!d.entries.length){ listEl.innerHTML = '<span class="muted">(empty)</span>'; return; }
  listEl.innerHTML = '<ul class="git-flist">' + d.entries.map(e =>
    '<li><span class="git-ficon">' + (e.isDir ? GIT_ICON_FOLDER : '') + '</span>' +
    gitEscapeHtml(e.name) + (e.isDir ? '/' : '') + '</li>').join('') + '</ul>';
}
// The selected folder's / repo's name, shown as a click-to-rename control that
// doubles as the pane heading. All editing happens in the rename modal —
// Cancel / Rename are the only ways out (notes/ui-modal-rename.md). Renaming
// changes the display name only; for a repo it never touches the directory on
// disk.
function gitRenderRename(){
  const el = document.getElementById('git-node-rename');
  el.innerHTML = '';
  let node = null, kind = null;
  if (gitSelectedRepo){ node = gitRepoByUuid(gitSelectedRepo); kind = 'repo'; }
  else if (gitSelectedFolder !== null){ node = gitFolderById(gitSelectedFolder); kind = 'folder'; }
  if (!node){ el.hidden = true; return; }
  el.hidden = false;
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.id = 'git-rename-display';
  btn.textContent = node.name;
  btn.title = 'Click to edit the name';
  btn.addEventListener('click', () => gitOpenRenameModal(kind, node));
  el.appendChild(btn);
}

// ---- rename modal (notes/ui-modal-rename.md) ----
let gitRenameState = null;   // {kind: 'repo'|'folder', id, original}
function gitOpenRenameModal(kind, node){
  gitRenameState = {kind: kind, id: kind === 'repo' ? node.uuid : node.id,
                    original: node.name};
  document.getElementById('git-rename-title').textContent =
    kind === 'repo' ? 'Rename repository' : 'Rename folder';
  const input = document.getElementById('git-rename-input');
  input.value = node.name;
  gitSyncRenameConfirm();
  document.getElementById('ui-modal-backdrop').hidden = false;
  document.getElementById('git-rename-modal').hidden = false;
  input.focus();
  input.setSelectionRange(input.value.length, input.value.length);
}
function gitCloseRenameModal(){
  document.getElementById('ui-modal-backdrop').hidden = true;
  document.getElementById('git-rename-modal').hidden = true;
  gitRenameState = null;
}
// Rename is enabled only for a non-empty name that actually differs.
function gitSyncRenameConfirm(){
  const v = document.getElementById('git-rename-input').value.trim();
  document.getElementById('git-rename-confirm').disabled =
    v === '' || !gitRenameState || v === gitRenameState.original;
}
function gitConfirmRenameModal(){
  if (!gitRenameState) return;
  const v = document.getElementById('git-rename-input').value.trim();
  if (!v || v === gitRenameState.original) return;
  const node = gitRenameState.kind === 'repo'
    ? gitRepoByUuid(gitRenameState.id) : gitFolderById(gitRenameState.id);
  gitCloseRenameModal();
  if (!node) return;
  node.name = v;
  gitTouch(node);
  gitRenderTree();
  gitRender();
  gitSave();
  gitToast('Renamed to “' + v + '”');
}
// Description (folder or repo): the value itself is the click-to-edit
// control (the same affordance as the rename heading — hover border,
// tooltip); clicking opens the overlay. No separate Edit button.
function gitCurrentDescNode(){
  if (gitSelectedRepo) return gitRepoByUuid(gitSelectedRepo);
  if (gitSelectedFolder !== null) return gitFolderById(gitSelectedFolder);
  return null;
}
function gitFillDescValue(el, text){
  if (text){ el.textContent = text; el.classList.remove('muted'); }
  else { el.textContent = 'no description'; el.classList.add('muted'); }
}
function gitRenderFolderDesc(){
  const el = document.getElementById('git-folder-desc');
  el.innerHTML = '';
  const node = gitCurrentDescNode();
  if (!node){ el.hidden = true; return; }
  el.hidden = false;
  // No "Description:" label: the control is the description, and its
  // empty state says so itself. A 30-character minimum keeps a short or
  // empty value a comfortable target.
  const val = document.createElement('button');
  val.type = 'button'; val.className = 'git-desc-value';
  val.title = 'Click to edit the description';
  gitFillDescValue(val, node.description);
  val.addEventListener('click', gitEditDescription);
  el.appendChild(val);
}
let gitDescOrig = '';
function gitEditDescription(){
  const node = gitCurrentDescNode();
  if (!node) return;
  gitDescOrig = node.description || '';
  document.getElementById('git-desc-input').value = gitDescOrig;
  document.getElementById('ui-modal-backdrop').hidden = false;
  document.getElementById('git-desc-modal').hidden = false;
  document.getElementById('git-desc-input').focus();
}
function gitCloseDescModal(){
  document.getElementById('ui-modal-backdrop').hidden = true;
  document.getElementById('git-desc-modal').hidden = true;
}
function gitSaveDescription(){
  const node = gitCurrentDescNode();
  if (node){ node.description = document.getElementById('git-desc-input').value; gitTouch(node); }
  gitCloseDescModal();
  gitRender();
  gitSave();
}

// ---- left tree ----
function gitRenderTree(){
  document.getElementById('git-all').className =
    'git-node' + ((gitSelectedFolder === null && !gitSelectedRepo) ? ' sel' : '');
  const root = document.getElementById('git-tree-root');
  root.innerHTML = '';
  gitChildFolders(null).forEach(f => root.appendChild(gitFolderLi(f)));
  gitReposInFolder(null).forEach(r => {
    const li = document.createElement('li'); li.appendChild(gitRepoNode(r)); root.appendChild(li);
  });
}
function gitFolderLi(f){
  const li = document.createElement('li');
  const kids = gitChildFolders(f.id);
  const repos = gitReposInFolder(f.id);
  const hasKids = (kids.length + repos.length) > 0;
  const expanded = gitIsExpanded(f.id);
  // A real anchor so CMD/Ctrl/middle click opens the folder view in a new
  // tab; a plain click is intercepted below and selects/toggles in-page.
  const node = document.createElement('a');
  const selected = (gitSelectedFolder === f.id && !gitSelectedRepo);
  node.className = 'git-node' + (selected ? ' sel' : '');
  node.href = '/git?id=' + encodeURIComponent(f.id);
  const icon = document.createElement('span');
  icon.className = 'git-ficon';
  icon.innerHTML = (expanded && hasKids) ? GIT_ICON_FOLDER_OPEN : GIT_ICON_FOLDER;
  const label = document.createElement('span');
  label.className = 'git-folder-label';
  label.textContent = f.name;
  node.appendChild(icon); node.appendChild(label);
  node.addEventListener('click', (e) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;  // browser handles new tab/window
    e.preventDefault();
    gitFolderClick(f.id);
  });
  gitMakeDraggable(node, 'folder', f.id);
  gitMakeFolderDrop(node, f.id);
  // Kebab is rendered on every row but only shown (via CSS) on the selected one,
  // so row heights stay consistent — matches /cron. Add a repo/subfolder via the
  // "+ Repo"/"+ Folder" buttons.
  gitMakeKebab(node, {
    onRename: () => gitKebabRename('folder', f.id),
    onDelete: () => gitConfirmDeleteFolder(f.id),
  });
  li.appendChild(node);
  if (expanded && hasKids){
    const ul = document.createElement('ul');
    kids.forEach(c => ul.appendChild(gitFolderLi(c)));
    repos.forEach(r => { const rli = document.createElement('li'); rli.appendChild(gitRepoNode(r)); ul.appendChild(rli); });
    li.appendChild(ul);
  }
  return li;
}
function gitRepoNode(r){
  // A real anchor so CMD/Ctrl/middle click opens the repo in a new tab; a
  // plain click is intercepted below and selects the repo in-page instead.
  const n = document.createElement('a');
  const selected = (gitSelectedRepo === r.uuid);
  n.className = 'git-repo-node' + (selected ? ' sel' : '');
  n.href = '/git?id=' + encodeURIComponent(r.uuid);
  n.title = r.path || r.name;
  // No repo icon in the tree — every leaf here is a git repo, so the icon is noise.
  const label = document.createElement('span'); label.className = 'git-repo-label'; label.textContent = r.name;
  n.appendChild(label);
  n.addEventListener('click', (e) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;  // browser handles new tab/window
    e.preventDefault();
    gitSelectRepo(r.uuid);
  });
  gitMakeDraggable(n, 'repo', r.uuid);
  gitMakeRepoDrop(n, r.uuid);
  // Kebab on every row, shown (via CSS) only on the selected one — matches /cron.
  gitMakeKebab(n, {
    onRename: () => gitKebabRename('repo', r.uuid),
    onDelete: () => gitConfirmDeleteRepo(r.uuid),
  });
  return n;
}
// Kebab "Rename" selects the node and opens the rename modal on it.
function gitKebabRename(type, id){
  gitSelectNode(type, id);
  const node = type === 'repo' ? gitRepoByUuid(id) : gitFolderById(id);
  if (node) gitOpenRenameModal(type, node);
}
// 3-dot overflow menu. opts: { onRename?, onDelete? }. Folders and repos both
// offer Rename + Delete; add repos/folders via the "+ Repo"/"+ Folder" buttons.
function gitMakeKebab(node, opts){
  opts = opts || {};
  const kebab = document.createElement('button');
  kebab.type = 'button'; kebab.className = 'git-kebab';
  kebab.setAttribute('aria-label', 'Item actions'); kebab.setAttribute('aria-haspopup', 'menu');
  const menu = document.createElement('div');
  menu.className = 'git-menu'; menu.setAttribute('role', 'menu'); menu.hidden = true;
  const items = [];
  if (opts.onRename) items.push(['Rename', opts.onRename, '']);
  if (opts.onDelete) items.push(['Delete', opts.onDelete, 'danger']);
  items.forEach(spec => {
    const item = document.createElement('button');
    item.type = 'button'; item.className = 'item' + (spec[2] ? ' ' + spec[2] : '');
    item.setAttribute('role', 'menuitem');
    item.textContent = spec[0];
    // preventDefault: the menu sits inside the row's anchor — never follow it.
    item.addEventListener('click', e => { e.stopPropagation(); e.preventDefault(); menu.hidden = true; spec[1](); });
    menu.appendChild(item);
  });
  kebab.addEventListener('click', e => {
    e.stopPropagation();
    e.preventDefault();  // the kebab sits inside the row's anchor — never follow it
    const willOpen = menu.hidden;
    document.querySelectorAll('.git-menu').forEach(m => { m.hidden = true; });
    if (willOpen) gitPlaceMenu(menu, kebab.getBoundingClientRect());
  });
  node.appendChild(kebab); node.appendChild(menu);
}

// Position a fixed kebab menu near its anchor, clamped inside the viewport:
// below the anchor when it fits, flipped above when it would overflow the
// bottom edge (nodes at the bottom of a long tree). Unhides the menu first so
// its offsetWidth/Height are measurable.
function gitPlaceMenu(menu, anchorRect){
  menu.hidden = false;
  const margin = 6;
  const left = Math.max(margin,
    Math.min(anchorRect.left, window.innerWidth - menu.offsetWidth - margin));
  let top = anchorRect.bottom + 4;
  if (top + menu.offsetHeight > window.innerHeight - margin){
    top = anchorRect.top - menu.offsetHeight - 4;
  }
  menu.style.left = left + 'px';
  menu.style.top = Math.max(margin, top) + 'px';
}

// ---- add folder / add repo ----
let gitAddFolderAsSub = false;
function gitAddFolder(asSub){
  gitAddFolderAsSub = !!asSub;
  document.getElementById('git-folder-title').textContent = asSub ? 'New subfolder' : 'New folder';
  const input = document.getElementById('git-folder-input');
  input.value = '';
  document.getElementById('git-folder-create').disabled = true;
  document.getElementById('ui-modal-backdrop').hidden = false;
  document.getElementById('git-folder-modal').hidden = false;
  input.focus();
}
function gitCloseFolderModal(){
  document.getElementById('ui-modal-backdrop').hidden = true;
  document.getElementById('git-folder-modal').hidden = true;
}
async function gitAddFolderConfirm(){
  const name = document.getElementById('git-folder-input').value.trim();
  if (!name) return;
  const parentId = gitAddFolderAsSub ? gitSelectedFolder : null;
  try {
    await gitFlushPendingSave();
    const r = await fetch('/git/api/folders', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({name: name, parentId: parentId}),
    });
    const data = await r.json();
    if (!r.ok){ gitToast(data.error || 'Could not create folder.'); return; }
    gitFolders.push(data.folder);
    gitTreeVersion = data.version;
    gitCloseFolderModal();
    if (parentId) gitExpanded[parentId] = true;
    gitSelectFolder(data.folder.id);
  } catch (e) {
    gitToast('Could not create folder.');
  }
}
// The Name field auto-fills from the Path's last component until the user edits
// Name themselves; this flag stops the auto-fill once they've typed their own.
// No Name field: the server names the node after the path's last
// component, and the click-to-rename heading covers everything else.
function gitAddRepo(){
  document.getElementById('git-repo-path').value = '';
  document.getElementById('git-repo-err').textContent = '';
  document.getElementById('git-browse').hidden = true;
  document.getElementById('ui-modal-backdrop').hidden = false;
  document.getElementById('git-repo-modal').hidden = false;
  document.getElementById('git-repo-path').focus();
}

// ---- folder picker inside the Add-repo modal ----
// Browse… asks the server to open the NATIVE folder dialog (POST
// /git/api/pick-folder): the server is this machine, and a page's own
// picker cannot return an absolute path. The dialog blocks that one
// request until the operator chooses or cancels. Where the server has no
// native dialog (501), the in-page listing below takes over.
let gitPickInFlight = false;
async function gitPickFolder(){
  if (gitPickInFlight) return;
  const err = document.getElementById('git-repo-err');
  const wait = document.getElementById('git-browse-wait');
  const btn = document.getElementById('git-browse-btn');
  if (!btn) return;                      // remote browser: no button rendered
  err.textContent = '';
  gitPickInFlight = true; btn.disabled = true; wait.hidden = false;
  try {
    const r = await fetch('/git/api/pick-folder', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({path: document.getElementById('git-repo-path').value.trim()}),
    });
    const data = await r.json();
    if (r.status === 501){ gitBrowseToggle(); return; }
    if (data.ok){ gitBrowseUse(data.path); return; }
    if (!data.cancelled) err.textContent = data.error || 'Could not open the folder dialog.';
  } catch (e) {
    err.textContent = 'Could not reach the server.';
  } finally {
    gitPickInFlight = false; btn.disabled = false; wait.hidden = true;
  }
}
// The in-page fallback: one level at a time from the server (GET
// /git/api/browse), subfolders only, each with a badge when it holds a
// .git. Clicking a folder descends; "Use" fills the Path field with a repo
// folder and closes the picker. It starts at the typed path when that is a
// directory, else at home.
let gitBrowsePath = null;
function gitBrowseToggle(){
  const pane = document.getElementById('git-browse');
  if (!pane.hidden){ pane.hidden = true; return; }
  pane.hidden = false;
  gitBrowseLoad(document.getElementById('git-repo-path').value.trim());
}
async function gitBrowseLoad(path){
  const err = document.getElementById('git-browse-err');
  err.textContent = '';
  let data;
  try {
    const r = await fetch('/git/api/browse?path=' + encodeURIComponent(path || ''));
    data = await r.json();
    if (!r.ok){
      // A typed path that is not a directory: fall back to home rather
      // than show an empty picker.
      if (path){ return gitBrowseLoad(''); }
      err.textContent = data.error || 'Could not list the folder.';
      return;
    }
  } catch (e) {
    err.textContent = 'Could not reach the server.';
    return;
  }
  gitBrowsePath = data.path;
  document.getElementById('git-browse-path').textContent = data.path;
  document.getElementById('git-browse-path').title = data.path;
  document.getElementById('git-browse-up').disabled = !data.parent;
  document.getElementById('git-browse-use').hidden = !data.isRepo;
  const list = document.getElementById('git-browse-list');
  list.textContent = '';
  if (!data.entries.length){
    const li = document.createElement('li');
    li.className = 'git-browse-empty';
    li.textContent = 'No subfolders';
    li.style.cursor = 'default';
    list.appendChild(li);
  }
  for (const entry of data.entries){
    const li = document.createElement('li');
    const full = data.path.replace(/\/$/, '') + '/' + entry.name;
    const name = document.createElement('span');
    name.className = 'name';
    name.textContent = entry.name;
    li.appendChild(name);
    if (entry.isRepo){
      const badge = document.createElement('span');
      badge.className = 'badge';
      badge.textContent = 'git';
      li.appendChild(badge);
      const use = document.createElement('button');
      use.type = 'button';
      use.className = 'btn-primary git-browse-use';
      use.textContent = 'Use';
      use.onclick = (ev) => { ev.stopPropagation(); gitBrowseUse(full); };
      li.appendChild(use);
    }
    li.onclick = () => gitBrowseLoad(full);
    list.appendChild(li);
  }
}
function gitBrowseUp(){
  if (!gitBrowsePath) return;
  const parent = gitBrowsePath.replace(/\/[^/]*$/, '') || '/';
  gitBrowseLoad(parent);
}
function gitBrowseUseCurrent(){
  if (gitBrowsePath) gitBrowseUse(gitBrowsePath);
}
function gitBrowseUse(path){
  const input = document.getElementById('git-repo-path');
  input.value = path;
  document.getElementById('git-browse').hidden = true;
  input.focus();
}
function gitCloseRepoModal(){
  document.getElementById('ui-modal-backdrop').hidden = true;
  document.getElementById('git-repo-modal').hidden = true;
}
// The create endpoint re-validates the path (it is the one that stores it), so
// a bad path comes back as an inline error instead of a created node. The repo
// lands in the currently-selected folder (null = root).
async function gitAddRepoConfirm(){
  const path = document.getElementById('git-repo-path').value.trim();
  const err = document.getElementById('git-repo-err');
  err.textContent = '';
  if (!path){ err.textContent = 'Path is required.'; return; }
  try {
    await gitFlushPendingSave();
    const r = await fetch('/git/api/repos', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({path: path, folderId: gitSelectedFolder}),
    });
    const data = await r.json();
    if (!r.ok){ err.textContent = data.error || 'Not a git repository.'; return; }
    gitRepos.push(data.repo);
    gitTreeVersion = data.version;
    gitCloseRepoModal();
    gitSelectRepo(data.repo.uuid);
  } catch (e) {
    err.textContent = 'Could not reach the server.';
  }
}

// ---- drag & drop (one node at a time) ----
function gitFolderInSubtree(candidateId, rootId){
  let cur = gitFolderById(candidateId);
  while (cur){
    if (cur.id === rootId) return true;
    cur = cur.parentId ? gitFolderById(cur.parentId) : null;
  }
  return false;
}
function gitMoveFolder(folderId, targetParentId, atStart){
  targetParentId = targetParentId || null;
  if (folderId === targetParentId) return;
  if (targetParentId && gitFolderInSubtree(targetParentId, folderId)) return;  // no cycles
  const f = gitFolderById(folderId);
  if (!f) return;
  f.parentId = targetParentId;
  gitFolders = gitFolders.filter(x => x.id !== folderId);
  if (atStart){
    const i = gitFolders.findIndex(x => (x.parentId || null) === targetParentId);
    if (i < 0) gitFolders.push(f); else gitFolders.splice(i, 0, f);
  } else {
    let at = gitFolders.length;
    for (let i = gitFolders.length - 1; i >= 0; i--){
      if ((gitFolders[i].parentId || null) === targetParentId){ at = i + 1; break; }
    }
    gitFolders.splice(at, 0, f);
  }
  gitSave();
}
function gitMoveFolderBeside(folderId, targetFolderId, after){
  if (folderId === targetFolderId) return;
  const target = gitFolderById(targetFolderId);
  if (!target) return;
  const newParent = target.parentId || null;
  if (newParent && gitFolderInSubtree(newParent, folderId)) return;  // no cycles
  const f = gitFolderById(folderId);
  if (!f) return;
  f.parentId = newParent;
  gitFolders = gitFolders.filter(x => x.id !== folderId);
  const ti = gitFolders.findIndex(x => x.id === targetFolderId);
  if (ti < 0) gitFolders.push(f);
  else gitFolders.splice(after ? ti + 1 : ti, 0, f);
  gitSave();
}
function gitMoveRepo(repoUuid, targetFolderId, beforeRepoUuid){
  targetFolderId = targetFolderId || null;
  const idx = gitRepos.findIndex(r => r.uuid === repoUuid);
  if (idx < 0) return;
  const repo = gitRepos.splice(idx, 1)[0];
  repo.folderId = targetFolderId;
  let insertAt = beforeRepoUuid ? gitRepos.findIndex(r => r.uuid === beforeRepoUuid) : -1;
  if (insertAt < 0){
    insertAt = gitRepos.length;
    for (let i = gitRepos.length - 1; i >= 0; i--){
      if ((gitRepos[i].folderId || null) === targetFolderId){ insertAt = i + 1; break; }
    }
  }
  gitRepos.splice(insertAt, 0, repo);
  gitSave();
}
function gitMakeDraggable(el, type, id){
  el.draggable = true;
  el.addEventListener('dragstart', e => {
    gitDrag = {type: type, id: id};
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', id);  // required to start a drag in Firefox
    el.classList.add('git-dragging');
    document.getElementById('git-tree').classList.add('git-dragging-on');  // reveal root drop zone
    e.stopPropagation();
  });
  el.addEventListener('dragend', () => {
    gitDrag = null;
    document.getElementById('git-tree').classList.remove('git-dragging-on');
    gitRenderTree();
  });
}
function gitDropInto(folderId, atStart){
  if (!gitDrag) return;
  const dragged = gitDrag;
  if (dragged.type === 'repo'){
    let beforeUuid = null;
    if (atStart){
      const first = gitRepos.find(r => (r.folderId || null) === (folderId || null) && r.uuid !== dragged.id);
      beforeUuid = first ? first.uuid : null;
    }
    gitMoveRepo(dragged.id, folderId, beforeUuid);
  } else {
    gitMoveFolder(dragged.id, folderId, atStart);
  }
  if (folderId) gitExpanded[folderId] = true;
  gitDrag = null;
  gitSelectNode(dragged.type, dragged.id);  // select the moved node (also renders)
}
function gitMakeFolderDrop(node, folderId){
  // Three zones on a folder: top third = reorder before, bottom third = after
  // (sibling), middle = nest into. Repos always go "into".
  const zoneOf = e => {
    if (gitDrag && gitDrag.type === 'repo') return 'into';
    const r = node.getBoundingClientRect();
    const y = e.clientY - r.top;
    if (y < r.height / 3) return 'before';
    if (y > r.height * 2 / 3) return 'after';
    return 'into';
  };
  const okFor = z => {
    if (!gitDrag) return false;
    if (gitDrag.type === 'repo') return z === 'into';
    if (folderId === gitDrag.id) return false;
    if (z === 'into') return !gitFolderInSubtree(folderId, gitDrag.id);
    const t = gitFolderById(folderId);
    const np = t ? (t.parentId || null) : null;
    return !(np && gitFolderInSubtree(np, gitDrag.id));
  };
  const clear = () => node.classList.remove('git-drop-before', 'git-drop-after', 'git-drop-target');
  node.addEventListener('dragover', e => {
    if (!gitDrag) return;
    e.stopPropagation();
    const z = zoneOf(e);
    if (!okFor(z)){ clear(); return; }
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    node.classList.toggle('git-drop-before', z === 'before');
    node.classList.toggle('git-drop-after', z === 'after');
    node.classList.toggle('git-drop-target', z === 'into');
  });
  node.addEventListener('dragleave', clear);
  node.addEventListener('drop', e => {
    if (!gitDrag) return;
    e.stopPropagation();
    const z = zoneOf(e);
    if (!okFor(z)){ clear(); return; }
    e.preventDefault();
    clear();
    if (z === 'into'){
      gitDropInto(folderId, false);
    } else {
      const draggedId = gitDrag.id;
      gitMoveFolderBeside(gitDrag.id, folderId, z === 'after');
      gitDrag = null;
      gitSelectNode('folder', draggedId);
    }
  });
}
function gitMakeRepoDrop(node, repoUuid){
  const isAfter = e => {
    const r = node.getBoundingClientRect();
    return (e.clientY - r.top) > r.height / 2;
  };
  node.addEventListener('dragover', e => {
    if (!gitDrag) return;
    e.preventDefault(); e.stopPropagation();
    e.dataTransfer.dropEffect = 'move';
    const after = isAfter(e);
    node.classList.toggle('git-drop-after', after);
    node.classList.toggle('git-drop-before', !after);
  });
  node.addEventListener('dragleave', () => node.classList.remove('git-drop-before', 'git-drop-after'));
  node.addEventListener('drop', e => {
    if (!gitDrag) return;
    e.preventDefault(); e.stopPropagation();
    const after = isAfter(e);
    node.classList.remove('git-drop-before', 'git-drop-after');
    gitDropOnRepo(repoUuid, after);
  });
}
function gitDropOnRepo(targetUuid, after){
  if (!gitDrag) return;
  if (gitDrag.type === 'repo' && gitDrag.id === targetUuid) return;
  const dragged = gitDrag;
  const target = gitRepoByUuid(targetUuid);
  const targetFolder = target ? (target.folderId || null) : null;
  if (dragged.type === 'repo'){
    let beforeUuid = targetUuid;
    if (after){
      const ti = gitRepos.findIndex(r => r.uuid === targetUuid);
      beforeUuid = (ti + 1 < gitRepos.length) ? gitRepos[ti + 1].uuid : null;
    }
    if (beforeUuid === dragged.id) beforeUuid = null;
    gitMoveRepo(dragged.id, targetFolder, beforeUuid);
  } else {
    gitMoveFolder(dragged.id, targetFolder);
  }
  gitDrag = null;
  gitSelectNode(dragged.type, dragged.id);
}
function gitWireRootDrop(el, atStart){
  el.addEventListener('dragover', e => {
    if (gitDrag){ e.preventDefault(); e.stopPropagation(); e.dataTransfer.dropEffect = 'move'; el.classList.add('over'); }
  });
  el.addEventListener('dragleave', () => el.classList.remove('over'));
  el.addEventListener('drop', e => {
    if (gitDrag){ e.preventDefault(); e.stopPropagation(); el.classList.remove('over'); gitDropInto(null, atStart); }
  });
}
function gitInitTreeDnD(){
  const root = document.getElementById('git-tree-root');
  root.addEventListener('dragover', e => {
    if (gitDrag){ e.preventDefault(); e.dataTransfer.dropEffect = 'move'; }
  });
  root.addEventListener('drop', e => {
    if (gitDrag){ e.preventDefault(); gitDropInto(null, false); }  // empty space → end of root
  });
  gitWireRootDrop(document.getElementById('git-root-drop'), false);
  document.getElementById('git-all').addEventListener('click', (e) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;  // browser handles new tab/window
    e.preventDefault();
    gitSelectFolder(null);
  });
  // Dismiss any open kebab menu on an outside click or Escape.
  document.addEventListener('click', () => {
    document.querySelectorAll('.git-menu').forEach(m => { m.hidden = true; });
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') document.querySelectorAll('.git-menu').forEach(m => { m.hidden = true; });
  });
}

// ---- delete (removes nodes from RainBox's DB only — never touches the repo on
// disk). The tree PUT can only update existing rows, so removal always goes
// through the dedicated DELETE endpoints below, never through the tree save. ----
let gitDeleteOnConfirm = null;
let gitDeleteRequireName = null;
function gitOpenDeleteModal(opts){
  gitDeleteOnConfirm = opts.onConfirm;
  gitDeleteRequireName = opts.requireName || null;
  document.getElementById('git-delete-title').textContent = opts.title || 'Delete';
  document.getElementById('git-delete-msg').textContent = opts.message;
  const nameRow = document.getElementById('git-delete-name-row');
  const input = document.getElementById('git-delete-input');
  const btn = document.getElementById('git-delete-confirm');
  if (gitDeleteRequireName){
    nameRow.hidden = false;
    document.getElementById('git-delete-name').textContent = gitDeleteRequireName;
    input.value = ''; btn.disabled = true;
  } else {
    nameRow.hidden = true; btn.disabled = false;
  }
  document.getElementById('ui-modal-backdrop').hidden = false;
  document.getElementById('git-delete-modal').hidden = false;
  if (gitDeleteRequireName) input.focus();
}
function gitCloseDeleteModal(){
  document.getElementById('ui-modal-backdrop').hidden = true;
  document.getElementById('git-delete-modal').hidden = true;
  gitDeleteOnConfirm = null;
  gitDeleteRequireName = null;
}
function gitDeleteUpdateState(){
  const input = document.getElementById('git-delete-input');
  document.getElementById('git-delete-confirm').disabled =
    gitDeleteRequireName ? (input.value.trim() !== gitDeleteRequireName) : false;
}
function gitConfirmDeleteRepo(uuid){
  const r = gitRepoByUuid(uuid);
  if (!r) return;
  gitOpenDeleteModal({
    title: 'Delete repository',
    message: 'Remove "' + r.name + '" from RainBox? This does not delete the repository from disk.',
    onConfirm: () => gitDeleteRepo(uuid),
  });
}
function gitConfirmDeleteFolder(id){
  const f = gitFolderById(id);
  if (!f) return;
  const sub = gitFlattenTree(f.id);
  const folderCount = sub.filter(n => n.kind === 'folder').length;
  const repoCount = sub.filter(n => n.kind === 'repo').length;
  if (folderCount + repoCount === 0){
    gitOpenDeleteModal({
      title: 'Delete folder',
      message: 'Delete empty folder "' + f.name + '"?',
      onConfirm: () => gitDeleteFolderById(f.id),
    });
    return;
  }
  const parts = [];
  if (folderCount) parts.push(folderCount + (folderCount === 1 ? ' subfolder' : ' subfolders'));
  if (repoCount) parts.push(repoCount + (repoCount === 1 ? ' repository' : ' repositories'));
  gitOpenDeleteModal({
    title: 'Delete folder',
    message: 'Are you sure you want to delete folder "' + f.name + '" containing ' +
      parts.join(' and ') + '? The repositories are not deleted from disk. This cannot be undone.',
    requireName: f.name,
    onConfirm: () => gitDeleteFolderById(f.id),
  });
}
async function gitDeleteRepo(uuid){
  try {
    await gitFlushPendingSave();
    const r = await fetch('/git/api/repos/' + uuid, {method: 'DELETE'});
    const data = await r.json();
    if (!r.ok){ gitToast(data.error || 'Could not delete.'); return; }
    gitRepos = gitRepos.filter(x => x.uuid !== uuid);
    gitTreeVersion = data.version;
    if (gitSelectedRepo === uuid) gitSelectedRepo = null;
    gitRenderTree();
    gitRender();
    gitToast('Deleted');
  } catch (e) {
    gitToast('Could not delete.');
  }
}
async function gitDeleteFolderById(id){
  const doomedFolder = gitFolderById(id);  // captured before removal, for the parent fallback below
  try {
    await gitFlushPendingSave();
    const r = await fetch('/git/api/folders/' + id, {method: 'DELETE'});
    const data = await r.json();
    if (!r.ok){ gitToast(data.error || 'Could not delete.'); return; }
    // The server cascaded the subtree; mirror that locally instead of re-fetching.
    const folderIds = new Set([id]);
    let grew = true;
    while (grew){
      grew = false;
      gitFolders.forEach(c => {
        if (c.parentId && folderIds.has(c.parentId) && !folderIds.has(c.id)){
          folderIds.add(c.id); grew = true;
        }
      });
    }
    gitFolders = gitFolders.filter(x => !folderIds.has(x.id));
    gitRepos = gitRepos.filter(x => !folderIds.has(x.folderId));
    gitTreeVersion = data.version;
    if (gitSelectedRepo && !gitRepoByUuid(gitSelectedRepo)) gitSelectedRepo = null;
    // Land on the deleted folder's parent, not the root, so the operator stays in context.
    if (folderIds.has(gitSelectedFolder)){
      gitSelectedFolder = (doomedFolder && doomedFolder.parentId) || null;
    }
    gitRenderTree();
    gitRender();
    gitToast('Deleted');
  } catch (e) {
    gitToast('Could not delete.');
  }
}
document.getElementById('git-delete-input').addEventListener('input', gitDeleteUpdateState);
document.getElementById('git-delete-input').addEventListener('keydown', e => {
  if (e.key === 'Enter' && !document.getElementById('git-delete-confirm').disabled){
    e.preventDefault();
    document.getElementById('git-delete-confirm').click();
  }
});
document.getElementById('git-delete-confirm').addEventListener('click', () => {
  const fn = gitDeleteOnConfirm;
  gitCloseDeleteModal();
  if (fn) fn();
});

// ---- persistence ----
async function gitLoadTree(){
  try {
    const r = await fetch('/git/api/tree');
    const data = await r.json();
    gitFolders = (data && data.folders) || [];
    gitRepos = (data && data.repos) || [];
    gitTreeVersion = (data && data.version) || null;
  } catch (e) {
    // Hydration failed: keep version null so a PUT of this empty state is
    // refused by the server (400) instead of wiping the real tree.
    gitFolders = []; gitRepos = []; gitTreeVersion = null;
  }
}
let gitToastTimer = null;
function gitToast(text){
  const el = document.getElementById('git-toast');
  el.textContent = text;
  el.classList.add('show');
  clearTimeout(gitToastTimer);
  gitToastTimer = setTimeout(() => el.classList.remove('show'), 5000);
}
let gitSaveTimer = null;
let gitTreeVersion = null;     // token from hydrate; PUTs echo it (stale → 409)
let gitSaveInFlight = false;
let gitSaveQueued = false;
let gitSaveChain = null;       // promise for the active PUT (+ any queued follow-up), or null when idle
function gitSave(){
  clearTimeout(gitSaveTimer);
  gitSaveTimer = setTimeout(gitSavePush, 250);  // coalesce bursts into one PUT
}
// Per notes/ui-tree-persistence.md: "Flush or await a pending tree PUT before
// issuing a create or delete." Nothing else orders a tree PUT against a
// create/delete, and the two responses race — if the older PUT's response
// lands after the create/delete's fresher token, it overwrites that token with
// a stale one and the next save 409s for no reason the operator can see.
// Cancels a pending debounce timer and runs that save immediately, or awaits a
// save already in flight (including one queued behind it). A no-op when
// nothing is pending.
function gitFlushPendingSave(){
  if (gitSaveTimer){
    clearTimeout(gitSaveTimer);
    gitSaveTimer = null;
    return gitSavePush();
  }
  return gitSaveChain || Promise.resolve();
}
// After a re-hydrate the fresh data may no longer contain the selected
// folder/repo (e.g. the rejected edit was the move that put it there). Clear
// whichever selection no longer resolves so render doesn't point at a row that
// isn't in the tree anymore.
function gitReconcileSelectionAfterReload(){
  if (gitSelectedRepo && !gitRepoByUuid(gitSelectedRepo)) gitSelectedRepo = null;
  if (gitSelectedFolder && !gitFolderById(gitSelectedFolder)) gitSelectedFolder = null;
}
async function gitReloadAndRepaint(message){
  await gitLoadTree();
  gitReconcileSelectionAfterReload();
  gitRenderTree();
  gitRender();
  gitToast(message);
}
// Returns the promise for this save (or, if one was already in flight, the
// promise for that one — which folds in this call via gitSaveQueued once it
// settles). gitFlushPendingSave relies on that: awaiting the returned/chained
// promise always means "no tree PUT is outstanding anymore".
function gitSavePush(){
  if (gitSaveInFlight){ gitSaveQueued = true; return gitSaveChain; }  // serialize PUTs
  gitSaveInFlight = true;
  const run = (async () => {
    try {
      const r = await fetch('/git/api/tree', {
        method: 'PUT',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          folders: gitFolders.map(f => ({
            id: f.id, name: f.name, description: f.description || '',
            parentId: f.parentId || null})),
          repos: gitRepos.map(r => ({
            uuid: r.uuid, name: r.name, description: r.description || '',
            folderId: r.folderId || null})),
          version: gitTreeVersion,
        }),
      });
      const j = await r.json().catch(() => null);
      if (r.status === 409){
        // Another tab/editor changed the tree; their version wins — re-hydrate
        // and repaint so the screen matches what the server just accepted.
        await gitReloadAndRepaint(
          'Git tree was changed elsewhere — reloaded. Your last edit was not saved.');
        return;
      }
      if (!r.ok){
        // A 400 here means our payload disagreed with the server about which
        // rows exist — re-hydrate rather than retry the same bad shape, and
        // repaint so the rejected edit doesn't linger on screen.
        await gitReloadAndRepaint(
          'Save refused: ' + ((j && j.error) || ('HTTP ' + r.status)) + ' — reloaded.');
        return;
      }
      gitTreeVersion = j.version;
    } catch (e) {
      // Network error: we can't tell whether the server applied the change, so
      // re-hydrate and repaint rather than leave the client's guess on screen.
      await gitReloadAndRepaint('Save failed — reloaded.');
    } finally {
      gitSaveInFlight = false;
      // A save requested while we were in flight gets its own immediate push
      // here, not a fresh 250ms debounce — and this run doesn't resolve until
      // that one does too, so anything awaiting it (gitFlushPendingSave) sees
      // the whole chain settle before the token is treated as final.
      if (gitSaveQueued){
        gitSaveQueued = false;
        gitSaveChain = gitSavePush();
        await gitSaveChain;
      } else {
        gitSaveChain = null;
      }
    }
  })();
  gitSaveChain = run;
  return run;
}

// ---- dirty-guarded dismissal (clicking backdrop / Esc) ----
function gitOpenModalDirty(){
  if (!document.getElementById('git-folder-modal').hidden){
    return document.getElementById('git-folder-input').value.trim() !== '';
  }
  if (!document.getElementById('git-repo-modal').hidden){
    return document.getElementById('git-repo-path').value.trim() !== '';
  }
  if (!document.getElementById('git-desc-modal').hidden){
    return document.getElementById('git-desc-input').value !== gitDescOrig;
  }
  // Delete: dirty only when the type-to-confirm box is in use and non-empty;
  // a plain yes/no delete is never dirty.
  if (!document.getElementById('git-delete-modal').hidden){
    return gitDeleteRequireName
      ? document.getElementById('git-delete-input').value.trim() !== '' : false;
  }
  // Rename: dirty once the typed name differs from the stored one — only the
  // explicit Rename/Cancel buttons close it then.
  if (!document.getElementById('git-rename-modal').hidden){
    return document.getElementById('git-rename-input').value
      !== ((gitRenameState && gitRenameState.original) || '');
  }
  return false;
}
function gitCloseOpenModal(){
  if (!document.getElementById('git-folder-modal').hidden){ gitCloseFolderModal(); return; }
  if (!document.getElementById('git-repo-modal').hidden){ gitCloseRepoModal(); return; }
  if (!document.getElementById('git-desc-modal').hidden){ gitCloseDescModal(); return; }
  if (!document.getElementById('git-delete-modal').hidden){ gitCloseDeleteModal(); return; }
  if (!document.getElementById('git-rename-modal').hidden){ gitCloseRenameModal(); return; }
}
function gitDismissIfClean(){ if (!gitOpenModalDirty()) gitCloseOpenModal(); }

// ---- wiring + initial paint ----
gitInitTreeDnD();
document.getElementById('git-rename-input').addEventListener('input', gitSyncRenameConfirm);
document.getElementById('git-rename-input').addEventListener('keydown', e => {
  if (e.key === 'Enter' && !document.getElementById('git-rename-confirm').disabled){
    e.preventDefault(); gitConfirmRenameModal();
  }
});
document.getElementById('git-folder-input').addEventListener('input', () => {
  document.getElementById('git-folder-create').disabled =
    document.getElementById('git-folder-input').value.trim() === '';
});
document.getElementById('git-folder-input').addEventListener('keydown', e => {
  if (e.key === 'Enter' && !document.getElementById('git-folder-create').disabled){
    e.preventDefault(); gitAddFolderConfirm();
  }
});
document.getElementById('git-repo-path').addEventListener('keydown', e => {
  if (e.key === 'Enter'){ e.preventDefault(); gitAddRepoConfirm(); }
});
document.getElementById('ui-modal-backdrop').addEventListener('click', gitDismissIfClean);
// Escape always cancels the Add-repository modal — a typed path is not
// work worth guarding — and follows the dirty guard everywhere else.
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  if (!document.getElementById('git-repo-modal').hidden){ gitCloseRepoModal(); return; }
  gitDismissIfClean();
});
gitLoadTree().then(() => {
  // Deep link: ?id=<uuid> selects that folder or repo on load.
  const wantId = new URLSearchParams(window.location.search).get('id');
  if (wantId && gitFolderById(wantId)){
    gitSelectFolder(wantId);
  } else if (wantId && gitRepoByUuid(wantId)){
    gitSelectRepo(wantId);
  } else {
    gitRenderTree();
    gitRender();
  }
});
