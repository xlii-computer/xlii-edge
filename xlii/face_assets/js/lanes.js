// The coding router's lanes strip (proposals/coding-router.md R3; owner,
// 2026-10-28: "a status bar on the lanes, sure, why not if we can keep it
// discreet and clean"). While the router is on, one quiet strip on the status
// bar: each lane a small mark — signed in, found, cooling until hh:mm, signed
// out, missing — and the lane a step runs on now lit. Hidden while the router
// is off. A click opens the router's pane.
//
// The server sends `router_lanes {on, mode, seats, lanes: [{lane, state,
// until, working, kind, title}]}` when the strip's words change.

/** The strip's marks as data: what each lane shows and its class. */
export function laneMarks(ev) {
  if (!ev || !ev.on || !Array.isArray(ev.lanes)) return [];
  return ev.lanes.map((l) => {
    const state = String(l.state || "");
    const cls = state.replace(/\s+/g, "-") || "found";
    const text = state === "cooling" && l.until ? `${l.lane} ${l.until}` : String(l.lane || "");
    return { text, cls, working: !!l.working, title: String(l.title || l.lane || "") };
  });
}

export function installLanes({ wire, doc = document } = {}) {
  const strip = doc.getElementById("router-lanes");
  if (!strip) return { apply() {} };
  strip.addEventListener("click", () => {
    if (wire && typeof wire.send === "function") wire.send({ type: "open_pane", pane: "router" });
  });
  return {
    apply(ev) {
      const marks = laneMarks(ev);
      strip.textContent = "";
      if (!marks.length) {
        strip.hidden = true;
        return;
      }
      strip.hidden = false;
      strip.title = `coding router · ${ev.mode || ""} — click for its pane`;
      for (const m of marks) {
        const s = doc.createElement("span");
        s.className = `lane lane-${m.cls}${m.working ? " lane-working" : ""}`;
        s.textContent = m.text;
        s.title = m.title;
        strip.appendChild(s);
      }
    },
  };
}
