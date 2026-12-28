// Stream background wash: clean steel four-square stamps — talk geo in talk,
// mirrored geo in lab. Same art as the flip control, not the retired letter PNGs.
// Visibility is Options → Show background (localStorage); panes park the node.

export function bindStreamMark() {
  const el = document.getElementById("stream-mark");
  if (!el) return { apply() {} };
  return {
    apply(next) {
      if (next !== "chat" && next !== "code") return;
      el.dataset.posture = next;
    },
  };
}
