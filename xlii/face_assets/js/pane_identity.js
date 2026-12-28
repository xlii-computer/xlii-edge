// Face click identity — first-open overlay vs server slot occupancy.
//
// The skins picker is a client-only occupant of a visual slot. The server
// does not mount it. First click mousedown on that slot sends focus_slot
// against an empty server occupant; the reply is pane_focus:"" (the
// close-dock signal). That mismatch is STALE_OVERLAY_WINDOW.
//
// A pane_action captured against a pre-rebuild Dock instance must not run
// on the post-rebuild instance (STALE_DOCK_GEN_WINDOW).

export const STALE_OVERLAY_WINDOW = "stale-overlay-vs-empty-slot-focus";
export const STALE_DOCK_GEN_WINDOW = "stale-dock-gen-vs-rebuilt-pane-instance";

export function overlayIsOpen(state) {
  return !!(state && state.local && state.local.id);
}

/** Old predicate. First-open empty pane_focus nulls openPane → overlay gone. */
export function overlayVisibleCoupledToOpenPane(state) {
  return !!(state && state.local && state.openPane === state.local.id);
}

export function shouldSendFocusSlot(state, slot) {
  if (!overlayIsOpen(state)) return true;
  return slot !== state.localSlot;
}

export function shouldApplyPaneFocus(state) {
  // Overlay is not a server occupant. Occupancy-echo pane_focus (empty, or
  // the other slot's pane) must not dismiss it. A real server take-over of
  // the overlay's visual slot is applySlots occupancy, not pane_focus.
  return !overlayIsOpen(state);
}

export function serverOccupantDismissesOverlay(state, nextSlots) {
  if (!overlayIsOpen(state) || !state.localSlot) return false;
  const occupied = String((nextSlots && nextSlots[state.localSlot]) || "");
  return !!(occupied && occupied !== state.local.id);
}

export function clickSendIdentity(state, extra) {
  extra = extra || {};
  const slots = (state && state.slots) || {};
  return {
    window: extra.window || STALE_OVERLAY_WINDOW,
    localId: (state && state.local && state.local.id) || "",
    localSlot: (state && state.localSlot) || "",
    localToken: (state && state.localToken) || 0,
    openPane: (state && state.openPane) || null,
    slots: { a: slots.a || "", b: slots.b || "" },
    focusSlot: (state && state.focusSlot) || "",
    dockGen: (state && state.dockGen) || 0,
    slotGen: (state && state.slotGen) || 0,
    paneId: extra.paneId || "",
    paneIid: extra.paneIid || "",
    address: extra.address || "",
  };
}

export function overlayFocusIsStale(send, resolve) {
  if (!send || !send.localId) return false;
  const overlaySlot = send.localSlot;
  const serverView = (resolve && resolve.slots && overlaySlot)
    ? (resolve.slots[overlaySlot] || "")
    : "";
  if (serverView && serverView !== send.localId) return false;
  return String((resolve && resolve.paneId) || "") !== send.localId;
}

function isStream(v) {
  return v === "stream" || (typeof v === "string" && v.startsWith("stream:"));
}

/** Where a client-only panel (the Themes picker) sits — panel-hub H6: every
 *  road into a panel is the takeover. It covers the TAPE's slot, or the panel
 *  already holding it, never the empty side beside them (tape | themes | hub
 *  was three columns, 2026-09-28). A pinned slot is "keep this here": then the
 *  focused unpinned pane's slot, else the empty side. Pure — the node test
 *  runs it on real states. */
export function localPanelSlot(state) {
  // The client-only overlay (Themes picker) is NOT a server slot: its whole
  // click-identity contract (pane_identity + click_identity.py) was written
  // for the overlay living in an EMPTY slot against a blank server occupant
  // (local_slot=b, pane_focus:"" is occupancy echo, not a dismiss). H6.1
  // briefly moved it onto the tape's slot to match server-pane takeover — but
  // then the overlay sat on top of the live `stream`, which reads as a foreign
  // occupant that DISMISSES the overlay: the first click was swallowed and the
  // panel could not be closed (2026-09-28). So the overlay prefers an EMPTY
  // side first; it only covers an occupied slot when BOTH are full. Server
  // panes take over the tape through deck.open_panel, not this.
  const slots = (state && state.slots) || {};
  const pins = (state && state.slotPin) || {};
  const a = slots.a || "";
  const b = slots.b || "";
  const pinned = (s) => !!pins[s];
  if (!b && !pinned("b")) return "b";           // empty side first — the proven contract
  if (!a && !pinned("a")) return "a";
  // both slots occupied: cover the tape's slot if one shows the stream, else
  // the focused unpinned pane (last resort — the overlay must land somewhere).
  const streamSlot = isStream(a) ? "a" : isStream(b) ? "b" : "";
  if (streamSlot && !pinned(streamSlot)) return streamSlot;
  const order = [state && state.focusSlot, "a", "b"].filter((s, i, arr) => (s === "a" || s === "b") && arr.indexOf(s) === i);
  for (const s of order) {
    if (slots[s] && !pinned(s)) return s;
  }
  return "b";
}

/** Where a server pane will land when the owner opens it — the SAME rule as
 *  the server's deck.open_panel (panel-hub H6/H6.1), so the click-time
 *  skeleton paints where the panel really goes. The page used to guess with
 *  the old side-by-side rule ("the empty slot"), painted a third column, and
 *  the server's answer then snapped it into the tape's slot (2026-09-29).
 *    1. already showing → that slot
 *    2. the tape is visible and unpinned → take over the tape's slot
 *    3. a pinned tape → beside it (the empty side, else the other slot)
 *    4. no tape visible → replace the focused unpinned pane, else any unpinned pane
 *  Pure — the node test runs it on the server tests' own cases. */
export function panelOpenSlot(state, id) {
  const slots = (state && state.slots) || {};
  const pins = (state && state.slotPin) || {};
  const a = slots.a || "";
  const b = slots.b || "";
  const pinned = (s) => !!pins[s];
  if (id && a === id) return "a";
  if (id && b === id) return "b";
  const streamSlot = isStream(a) ? "a" : isStream(b) ? "b" : "";
  if (streamSlot && !pinned(streamSlot)) return streamSlot;
  if (streamSlot) {
    const other = streamSlot === "a" ? "b" : "a";
    return other;
  }
  const order = [state && state.focusSlot, "a", "b"].filter((s, i, arr) => (s === "a" || s === "b") && arr.indexOf(s) === i);
  for (const s of order) {
    if (slots[s] && !pinned(s)) return s;
  }
  return !b ? "b" : "a";
}

export function paneActionIsStale(sendDockGen, liveDockGen, sendIid, liveIid) {
  if (sendDockGen == null || sendDockGen === "") return false;
  const sg = Number(sendDockGen);
  const lg = Number(liveDockGen);
  if (Number.isFinite(sg) && Number.isFinite(lg) && sg !== lg) return true;
  if (sendIid && liveIid && String(sendIid) !== String(liveIid)) return true;
  return false;
}
