// The Commander's treemap: what a directory is made of, by size on disk.
// The tree comes from native/dirsize (its format is described there).
(function (root) {
  'use strict';

  // Place items (largest first) in a rectangle, each with an area after its
  // size and as square as can be. Returns [{node, x, y, w, h}].
  function squarify(nodes, x, y, w, h) {
    const items = nodes.filter(n => n.s > 0).sort((a, b) => b.s - a.s);
    const total = items.reduce((sum, n) => sum + n.s, 0);
    const out = [];
    if (!total || w <= 0 || h <= 0) return out;
    const scale = w * h / total;
    const worst = (big, small, sum, side) =>
      Math.max(side * side * big / (sum * sum), sum * sum / (side * side * small));
    let i = 0;
    while (i < items.length) {
      const side = Math.min(w, h), big = items[i].s * scale;
      let j = i + 1, sum = big, small = big;
      while (j < items.length) {
        const next = items[j].s * scale;
        if (worst(big, next, sum + next, side) > worst(big, small, sum, side)) break;
        sum += next;
        small = next;
        j++;
      }
      const thick = sum / side;
      let run = 0;
      for (; i < j; i++) {
        const len = items[i].s * scale / thick;
        out.push(w >= h ? { node: items[i], x, y: y + run, w: thick, h: len }
          : { node: items[i], x: x + run, y, w: len, h: thick });
        run += len;
      }
      if (w >= h) { x += thick; w -= thick; } else { y += thick; h -= thick; }
    }
    return out;
  }

  // What a file is, for its colour.
  const KINDS = [
    ['image', '#bbf7d0', /\.(a?png|jpe?g|gif|webp|avif|svg|bmp|ico|tiff?|heic|jxl|psd|raw|dng|cr2|nef)$/i],
    ['video', '#fecaca', /\.(mp4|m4v|mov|webm|ogv|mkv|avi|mpe?g)$/i],
    ['audio', '#fde68a', /\.(mp3|wav|m4a|aac|og[ga]|opus|flac|aiff?|caf)$/i],
    ['archive, disk image', '#e9d5ff', /\.(zip|gz|tgz|bz2|xz|zst|7z|rar|tar|dmg|iso|whl|jar|pack|pkg)$/i],
    ['model, data', '#a5f3fc', /\.(safetensors|gguf|onnx|pt|pth|bin|npy|npz|parquet|arrow|sqlite3?|db|csv|jsonl?|h5)$/i],
    ['program', '#fed7aa', /\.(so|dylib|a|o|rlib|rmeta|exe|dll|node|wasm|class|pyc|metallib)$/i],
    ['text, code', '#bfdbfe', /\.(txt|md|py|pyi|js|mjs|cjs|jsx|ts|tsx|css|html?|rs|c|cc|cpp|h|hpp|go|java|rb|sh|swift|m|mm|toml|ya?ml|xml|map|lock|log|pdf|tex|sql|ipynb)$/i],
  ];
  const OTHER = ['other', '#e5e7eb'];
  const kindOf = name => KINDS.find(k => k[2].test(name)) || OTHER;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { squarify, kindOf };
    return;
  }

  const HEAD = 17, GAP = 2;

  function make(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }

  // Show `tree` in the element `box`. `path` is the directory's path and
  // `size` writes a number of bytes. Returns {zoomOut}: false at the top.
  function show(box, tree, path, size) {
    const crumbs = make('div', 'tm-crumbs'), map = make('div', 'tm-map'), legend = make('div', 'tm-legend');
    KINDS.concat([OTHER]).forEach(([name, colour]) => {
      const item = make('span', '', name), swatch = make('i');
      swatch.style.background = colour;
      item.prepend(swatch);
      legend.append(item);
    });
    box.replaceChildren(crumbs, map, legend);
    let trail = [tree];   // from the top to the directory that fills the map
    const share = bytes => {
      const pct = 100 * bytes / (trail[trail.length - 1].s || 1);
      return (pct >= 10 ? pct.toFixed(0) : pct.toFixed(1)) + '%';
    };

    // `above` is the directories between the one that fills the map and `node`.
    function cell(node, at, above) {
      const e = make('div', 'tm-cell');
      const w = at.w - GAP, h = at.h - GAP;
      Object.assign(e.style, { left: at.x + 'px', top: at.y + 'px', width: w + 'px', height: h + 'px' });
      const name = node.rest ? node.rest.toLocaleString() + ' smaller items' : node.n;
      e.title = above.concat([{ n: name }]).map(n => n.n).join('/') + '\n' + size(node.s) + ', ' + share(node.s) +
        (node.k ? '\n' + node.c.toLocaleString() + ' items' : '');
      if (w > 34 && h > 14) e.append(make('span', 'tm-name', name + (node.k ? '/' : '')));
      if (node.k) {
        e.classList.add('dir');
        e.zoom = above.concat([node]);
        if (w > 20 && h > HEAD + 12) {
          squarify(node.k, GAP, HEAD, w - GAP, h - HEAD).forEach(b => {
            if (b.w > 3 && b.h > 3) e.append(cell(b.node, b, above.concat([node])));
          });
        }
      } else {
        e.style.background = node.rest ? '#f3f4f6' : kindOf(node.n)[1];
      }
      if (!node.k && w > 50 && h > 30) e.append(make('span', 'tm-size', size(node.s)));
      if (node.k && w > 110 && h > 14) e.firstChild.append(make('span', 'tm-size', size(node.s)));
      return e;
    }

    function draw() {
      const here = trail[trail.length - 1];
      map.replaceChildren(...squarify(here.k, 0, 0, map.clientWidth + GAP, map.clientHeight + GAP)
        .filter(b => b.w > 3 && b.h > 3).map(b => cell(b.node, b, [])));
      if (!map.firstChild) map.append(make('div', 'cmd-note', 'Nothing here takes up space on the disk.'));
      crumbs.replaceChildren();
      trail.forEach((node, i) => {
        if (i) crumbs.append(' › ');
        const b = make(i === trail.length - 1 ? 'b' : 'button', '', node.n);
        if (b.tagName === 'BUTTON') {
          b.type = 'button';
          b.addEventListener('click', () => { trail = trail.slice(0, i + 1); draw(); });
        }
        crumbs.append(b);
      });
      crumbs.append(' — ' + size(here.s) + ', ' + here.c.toLocaleString() + ' items');
      crumbs.title = path;
    }

    map.addEventListener('click', e => {
      const at = e.target.closest('.tm-cell.dir');
      if (!at) return;
      trail = trail.concat(at.zoom);
      draw();
    });
    // A clicked button must not take the keyboard from the panels.
    crumbs.addEventListener('mousedown', e => e.preventDefault());
    // Also the first drawing: an observer reports once when it starts.
    new ResizeObserver(draw).observe(map);

    return {
      zoomOut() {
        if (trail.length === 1) return false;
        trail = trail.slice(0, -1);
        draw();
        return true;
      },
    };
  }

  root.commanderTreemap = { show };
})(typeof window !== 'undefined' ? window : this);
