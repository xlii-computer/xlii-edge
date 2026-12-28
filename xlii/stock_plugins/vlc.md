---
id: vlc
name: VLC
style: instrument
description: Media player — the remote-control interface answers text commands over a local TCP port
categories: [media, player, instrument]
effect: local-system
trust: subscription
risk: act
probe:
  binary: cvlc
transport:
  kind: tcp
  protocol: line
  launch: ["cvlc", "--intf", "rc", "--rc-host", "127.0.0.1:${XLII_INSTRUMENT_PORT}"]
  host: "127.0.0.1"
  port: "${XLII_INSTRUMENT_PORT}"
actions:
  - id: play
    description: Add a path or URL and play it
    risk: act
    send: "add ${path}"
    params:
      path: {required: true, kind: path, description: "File path or URL"}
  - id: pause
    description: Toggle pause
    risk: act
    send: "pause"
  - id: stop
    description: Stop the stream
    risk: act
    send: "stop"
  - id: skip
    description: Next item in the playlist
    risk: act
    send: "next"
  - id: volume
    description: Set the volume (0–512; 256 is unity)
    risk: act
    send: "volume ${level}"
    params:
      level: {required: true, description: "0–512"}
  - id: now-playing
    description: The title of what is playing
    risk: observe
    untrusted_output: true
    send: "get_title"
---

# VLC

`cvlc --intf rc --rc-host 127.0.0.1:<port>` opens a line-oriented remote
control on localhost; each action is one command line. Played through
`plugin_call vlc <action>` on a subscribed desk (proposals/instruments.md P1).
