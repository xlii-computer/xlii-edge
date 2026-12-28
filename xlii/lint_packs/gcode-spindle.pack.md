---
id: gcode-spindle
kind: gcode
comparisons: [gcode-spindle]
suffixes: [".nc", ".ngc", ".gcode", ".tap", ".cnc"]
# G-code comments: "( … )" and ";" lines, plus the "%" tape markers.
comments: ["(", ";", "%"]
# Controls accept g01 as well as G01.
ignore_case: true
vocabulary: [M03, M3, M04, M4, M05, M5, M06, M6, G01, G1, G02, G2, G03, G3]
# The spindle is modal: once started it keeps turning until something stops
# it. M05 stops it; on most controls a tool change (M06) stops it too, so the
# next tool needs its own M03/M04.
state:
  - {word: M03, persists: spindle, "off": M05, note: "spindle on (CW) until M05"}
  - {word: M3,  persists: spindle, "off": M5,  note: "spindle on (CW) until M5"}
  - {word: M04, persists: spindle, "off": M05, note: "spindle on (CCW) until M05"}
  - {word: M4,  persists: spindle, "off": M5,  note: "spindle on (CCW) until M5"}
  - {word: M03, persists: spindle, "off": M06, note: "a tool change stops the spindle"}
  - {word: M3,  persists: spindle, "off": M6,  note: "a tool change stops the spindle"}
# A feed move cuts material. Cutting with the spindle stopped breaks tools.
requirements:
  - {word: G01, needs: spindle, note: "a feed move cuts — start the spindle first"}
  - {word: G1,  needs: spindle, note: "a feed move cuts — start the spindle first"}
  - {word: G02, needs: spindle, note: "an arc cuts — start the spindle first"}
  - {word: G2,  needs: spindle, note: "an arc cuts — start the spindle first"}
  - {word: G03, needs: spindle, note: "an arc cuts — start the spindle first"}
  - {word: G3,  needs: spindle, note: "an arc cuts — start the spindle first"}
limits:
  max_rpm: null   # a machine card fills the real envelope
---

# gcode-spindle

A starter CNC pack: **never cut with the spindle stopped.** The spindle is
the classic sticky state. `M03` turns it on and it stays on, line after
line, until `M05` or a tool change (`M06`) stops it. A feed or arc move
(`G01`/`G02`/`G03`) before the spindle is running again is flagged with the
line it happens on. The usual culprit is a tool change that never got its
`M03`.

Try it: `lint sample:spindle-ok.nc` (clean) and `lint sample:spindle-toolchange.nc`
(flags the cut after the second tool change).

What this preview does not do yet: it reads words, not full G-code grammar,
so glued words (`G01X1.0`) and motion carried over from an earlier line
(an `X…` line with no `G01`) are not checked. A shop's own pack can add its
machine's rules, like coolant before cutting or a max RPM.
