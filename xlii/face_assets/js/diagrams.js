// Mermaid fences → SVG. Vendored pele (MIT, obsidianmd/pele): Mermaid 12
// syntax drawn as SVG, themed by --pele-* variables that face.css maps onto
// the skin's own colors, so a diagram follows the theme without a redraw.
// The bundle (~700 kB) loads on the first diagram only, never with the face.
// Pele escapes diagram text and filters links and styles itself; a source it
// cannot draw stays on the tape as the code it was, with one line saying why.

let pele = null;

export function loadPele() {
  if (!pele) pele = import("../vendor/pele.js");
  return pele;
}

export function mermaidBlocks(root) {
  return Array.from(root.querySelectorAll("pre > code.language-mermaid"));
}

export function drawBlock(render, code, doc = document) {
  const pre = code.parentElement;
  const source = code.textContent || "";
  try {
    const { svg } = render(source);
    const fig = doc.createElement("div");
    fig.className = "md-diagram";
    fig.innerHTML = svg;
    const src = doc.createElement("details");
    src.className = "md-diagram-src";
    const summary = doc.createElement("summary");
    summary.textContent = "source";
    src.appendChild(summary);
    pre.replaceWith(fig);
    src.appendChild(pre);
    fig.after(src);
    return true;
  } catch (err) {
    const note = doc.createElement("div");
    note.className = "md-diagram-error";
    const why = String((err && err.message) || err).split("\n")[0];
    note.textContent = `diagram not drawn: ${why}`;
    pre.after(note);
    return false;
  }
}

export function renderDiagrams(root, load = loadPele) {
  const blocks = mermaidBlocks(root);
  if (!blocks.length) return Promise.resolve(0);
  return load().then(
    ({ render }) => blocks.filter((code) => drawBlock(render, code)).length,
    () => 0,                       // the bundle did not load: the code blocks stay as they are
  );
}
