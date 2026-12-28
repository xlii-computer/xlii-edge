// The transport bar (owner, 2026-10-25): Next, Pause and Stop for what is
// playing — the radio station or dj's player on the box's speakers — as
// buttons that run code on the server at once, never a model turn ("the ai
// isnt fast enough or could run into network error").
//
// The server sends `transport {radio, player, note}` when what is on
// changes; a button sends `transport_act {target, verb}`. The radio has no
// station-wide pause: Listen / Mute here is this page's own player (on the
// desk, the stream on 127.0.0.1); on another device the page links the
// station's own phone page instead.

function button(doc, label, title, onClick) {
  const b = doc.createElement("button");
  b.type = "button";
  b.textContent = label;
  b.title = title;
  b.addEventListener("click", onClick);
  return b;
}

function onThisBox(loc) {
  const h = String((loc && loc.hostname) || "");
  return h === "127.0.0.1" || h === "localhost" || h === "::1" || h === "[::1]";
}

export function installTransport({ wire, doc = document, loc = window.location } = {}) {
  const bar = doc.getElementById("transport");
  if (!bar) return { apply() {} };
  const audio = doc.createElement("audio");
  audio.preload = "none";
  let state = { radio: null, player: null };
  let noteTimer = null;

  function send(target, verb) {
    if (wire && typeof wire.send === "function") wire.send({ type: "transport_act", target, verb });
  }

  function listening() { return !audio.paused && !!audio.src; }

  function paint(note) {
    bar.textContent = "";
    const radio = state.radio;
    const player = state.player;
    if (!radio && !player) {
      if (listening()) { audio.pause(); audio.removeAttribute("src"); audio.load(); }
      bar.hidden = true;
      return;
    }
    bar.hidden = false;
    if (radio) {
      const what = doc.createElement("span");
      what.className = "tp-what";
      what.textContent = `radio · ${radio.title || "between tracks"}`;
      what.title = radio.page ? `on the air — ${radio.page}` : "on the air";
      bar.appendChild(what);
      if (onThisBox(loc) && radio.port) {
        const url = `http://127.0.0.1:${radio.port}/radio`;
        bar.appendChild(button(doc, listening() ? "mute" : "listen",
          listening() ? "stop hearing it here — the station plays on" : "hear the station on this device",
          () => {
            if (listening()) { audio.pause(); audio.removeAttribute("src"); audio.load(); }
            else { audio.src = url; audio.play().catch(() => {}); }
            paint();
          }));
      } else if (radio.page) {
        const a = doc.createElement("a");
        a.href = radio.page;
        a.target = "_blank";
        a.rel = "noopener";
        a.textContent = "listen";
        a.title = "the station's own page: a player on this device";
        bar.appendChild(a);
      }
      bar.appendChild(button(doc, "next", "the next track, for every listener", () => send("radio", "next")));
      bar.appendChild(button(doc, "stop", "take the station off the air", () => send("radio", "stop")));
    } else if (listening()) {
      audio.pause(); audio.removeAttribute("src"); audio.load();
    }
    if (player) {
      const what = doc.createElement("span");
      what.className = "tp-what";
      what.textContent = `player · ${player.title || "playing"}${player.paused ? " (paused)" : ""}`;
      bar.appendChild(what);
      bar.appendChild(button(doc, player.paused ? "resume" : "pause",
        player.paused ? "play again on the box's speakers" : "pause the box's speakers",
        () => send("player", player.paused ? "resume" : "pause")));
      bar.appendChild(button(doc, "next", "the next track in the player's list", () => send("player", "next")));
      bar.appendChild(button(doc, "stop", "stop the player", () => send("player", "stop")));
    }
    if (note) {
      const n = doc.createElement("span");
      n.className = "tp-note";
      n.textContent = note;
      bar.appendChild(n);
      if (noteTimer) clearTimeout(noteTimer);
      noteTimer = setTimeout(() => { noteTimer = null; paint(); }, 4000);
    }
  }

  audio.addEventListener("pause", () => paint());
  audio.addEventListener("playing", () => paint());

  return {
    apply(ev) {
      state = { radio: (ev && ev.radio) || null, player: (ev && ev.player) || null };
      paint((ev && ev.note) || "");
    },
  };
}
