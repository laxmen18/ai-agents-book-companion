function extractInteractive(root = document) {
  const out = [];
  const walk = (node) => {
    // Shadow roots and same-origin iframes are separate trees.
    if (node.shadowRoot) walk(node.shadowRoot);
    if (node.tagName === 'IFRAME') {
      try { walk(node.contentDocument); } catch { out.push(mark(node, 'cross-origin iframe')); }
      return;
    }
    for (const el of node.children ?? []) {
      if (isInteractive(el) && isActuallyVisible(el)) out.push(describe(el));
      walk(el);
    }
  };
  walk(root);
  return out;
}

function isActuallyVisible(el) {
  const r = el.getBoundingClientRect();
  if (r.width < 2 || r.height < 2) return false;
  const s = getComputedStyle(el);
  if (s.display === 'none' || s.visibility === 'hidden' || +s.opacity < 0.05)
    return false;
  // The check people omit: is something else on top of it?
  const mid = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
  return mid === el || el.contains(mid);
}
