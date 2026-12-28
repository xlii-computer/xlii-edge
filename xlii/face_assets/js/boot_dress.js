// The page arrives dressed in the owner's saved look (face-launch-curtain,
// 2026-10-01): the face server writes it onto <html> as data-* attributes
// when it serves the page. This module runs first and copies those values
// into the per-origin storage the rest of the face already reads, so every
// reader paints the owner's face on the first frame — under the curtain —
// instead of the stock face changing into it when chrome_state arrives.
// (The desktop face gets a fresh origin, and empty storage, every launch.)

const root = document.documentElement;
const d = root.dataset;

function put(key, val) {
  if (val === undefined || val === null || val === "") return;
  try { localStorage.setItem(key, String(val)); } catch { /* private mode */ }
}

put("xlii-face-skin", d.skin);              // skins.js also reads <html data-skin>
put("xlii.face.bold", d.bold);
put("xlii.face.background", d.bg);
put("xlii.face.hub", d.hubOpen);
put("xlii.face.hubw", d.hubW);
put("xlii-face-split-left", d.split);

export const bootDress = { ...d };
