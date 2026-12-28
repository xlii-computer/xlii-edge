// Seat marks — a seat's face for the strip, the flip button and the reply
// chip: its photo, else its stroke mark, else its initial. No imports and no
// DOM at load, so input.js (and Node-run tests) can import it without the
// whole pane graph (face-panels-modern, 2026-11-01).

const _SVG = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;

/** seat-look L2: the small icon a seat dropped on itself, by name, from
 *  chrome's seat_looks (the strip's own copy first, the window's second). */
export function seatFaceUrl(name, looks) {
  const key = String(name || "");
  if (!key) return "";
  const table = (looks && typeof looks === "object") ? looks
    : ((window.__xliiSeatLooks && typeof window.__xliiSeatLooks === "object") ? window.__xliiSeatLooks : {});
  const look = table[key] || table[key.toLowerCase()];
  const url = look && (look.icon32 || look.icon64 || look.icon);
  return url ? String(url).replace(/["\\]/g, "") : "";
}

// Stock seats (2026-10-03): one stroke mark each, same family as the hub
// strip. A hire with no entry keeps its initial. Names match stock_seats.py.
export const SEAT_ICONS = {
  dj: _SVG('<path d="M9.2 16.6V6.2l8-1.8v8.2"/><circle cx="6.8" cy="16.8" r="2.4"/>'),
  newton: _SVG('<rect x="4.5" y="4.5" width="15" height="15" rx="1.5"/><path d="M4.5 12h15M12 4.5v15"/>'),
  sarah: _SVG('<path d="M4 12h7M11 12l7.5-6M11 12l7.5 6"/>'),
  iris: _SVG('<circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2.3"/><path d="M8.2 8.2l1.4 1.4"/>'),
  gauge: _SVG('<path d="M4.8 16.2a7.6 7.6 0 1 1 14.4 0"/><path d="M12 16.2l4.2-5.2"/><circle cx="12" cy="16.2" r="1.1"/>'),
  mason: _SVG('<path d="M4 9.2h16v10H4z"/><path d="M4 9.2l8-4 8 4M12 5.2v14"/>'),
  scribe: _SVG('<path d="M14.2 4.8l5 5L8.6 20.4 4 19.6l.8-4.6z"/><path d="M12.8 6.2l5 5"/>'),
  stork: _SVG('<path d="M6 3.8h8.2L18.2 8v12.2H6z"/><path d="M14 3.8V8h4.2"/><path d="M12 11.2v5.2M9.4 13.8h5.2"/>'),
  doctor: _SVG('<path d="M2.6 12h4.4l2-5.4 3.6 10.6 2.2-5.2h6.6"/>'),
  howie: _SVG('<path d="M5 5.2h14v13.6H5z"/><path d="M8 9h8M8 12.4h8M8 15.8h5"/>'),
  biff: _SVG('<path d="M4 17.5l4.6-5.2 3.4 2.8 4-5.6 4 3.2"/><path d="M4 20.2h16"/>'),
  paperbot: _SVG('<rect x="4" y="5" width="16" height="14" rx="1.5"/><path d="M8 9h4v4H8z"/><path d="M14.5 9h2.5M14.5 12.5h2.5M8 16h9"/>'),
  courier: _SVG('<rect x="3.5" y="6" width="17" height="12" rx="1.5"/><path d="M3.5 7.5l8.5 6 8.5-6"/>'),
  secretary: _SVG('<rect x="4" y="5.5" width="16" height="14.5" rx="1.5"/><path d="M8 3.5v4M16 3.5v4M4 10h16"/>'),
  stack: _SVG('<path d="M12 4l8 4-8 4-8-4z"/><path d="M4 12l8 4 8-4M4 16l8 4 8-4"/>'),
  atlas: _SVG('<path d="M12 20.5s-6-5.2-6-10a6 6 0 0 1 12 0c0 4.8-6 10-6 10z"/><circle cx="12" cy="10.5" r="2.1"/>'),
  turner: _SVG('<rect x="3.5" y="8" width="4.5" height="8" rx="0.8"/><path d="M8 10h8.5l3 2-3 2H8"/><path d="M12 17.5l2.5 2.5"/>'),
  porter: _SVG('<path d="M12 3.5v9M8.5 9l3.5 3.5L15.5 9"/><path d="M4 13.5v5a1.5 1.5 0 0 0 1.5 1.5h13a1.5 1.5 0 0 0 1.5-1.5v-5"/>'),
  appster: _SVG('<rect x="4" y="4" width="6.5" height="6.5" rx="1.2"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.2"/><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.2"/><path d="M16.75 13.5v6.5M13.5 16.75h6.5"/>'),
  market: _SVG('<path d="M12 4.5v15M8 19.5h8M5 8h14"/><path d="M5 8l-2 5.5h4zM19 8l-2 5.5h4z"/>'),
  mechanic: _SVG('<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L4.5 16.5a1.8 1.8 0 0 0 2.5 2.5l4.8-4.8a4 4 0 0 0 5.4-5.4l-2.2 2.2-2.5-2.5z"/>'),
  quentin: _SVG('<rect x="3.5" y="8.5" width="17" height="11" rx="1.5"/><path d="M3.5 8.5l15.5-4 1.5 4M8 7.3l2.2 1.2M13 6l2.2 1.2"/>'),
};

/** Photo, else the stock stroke, else the initial. The strip and #flip share this. */
export function seatMark(name, looks) {
  const alt = String(name || "");
  const face = seatFaceUrl(name, looks);
  if (face) return { kind: "photo", src: face, alt };
  const svg = SEAT_ICONS[alt.toLowerCase()];
  if (svg) return { kind: "stroke", svg, alt };
  const letter = (alt.charAt(0) || "?").toUpperCase();
  return { kind: "initial", letter, alt: alt || letter };
}

function _flipSvgUri(svg) {
  let s = String(svg || "");
  if (!s.includes("xmlns=")) s = s.replace("<svg ", '<svg xmlns="http://www.w3.org/2000/svg" ');
  s = s.split("currentColor").join("#e6e6ea");
  return "data:image/svg+xml," + encodeURIComponent(s);
}

/** img src for #flip-mark: the look url, else a data-URI of the stroke or initial. */
export function seatFlipSrc(name, looks) {
  const m = seatMark(name, looks);
  if (m.kind === "photo") return m.src;
  if (m.kind === "stroke") return _flipSvgUri(m.svg);
  const letter = m.letter || "?";
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><text x="12" y="16" text-anchor="middle" font-size="14" font-family="sans-serif" fill="#e6e6ea">${letter}</text></svg>`;
  return "data:image/svg+xml," + encodeURIComponent(svg);
}
