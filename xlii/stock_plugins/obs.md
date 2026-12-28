---
id: obs
name: OBS Studio
style: instrument
description: Streaming and recording — obs-websocket drives scenes, sources and the recorder; turning it on captures a camera or a screen
categories: [video, streaming, recording, instrument]
effect: local-system
trust: always-confirm
risk: capture
auth_env_vars:
  - OBS_WEBSOCKET_PASSWORD
probe:
  binary: obs
  desktop: com.obsproject.Studio
transport:
  kind: tcp
  protocol: websocket
  host: "127.0.0.1"
  port: "4455"
  note: "obs-websocket v5 (ships with OBS 28+); the password is a vault secret, never in this file"
actions:
  - id: scenes
    description: The scene list
    risk: observe
    send: {op: 6, d: {requestType: "GetSceneList"}}
    output: raw
  - id: switch-scene
    description: Switch the program scene
    risk: act
    send: {op: 6, d: {requestType: "SetCurrentProgramScene", requestData: {sceneName: "${scene}"}}}
    params:
      scene: {required: true, description: "Scene name"}
  - id: start-recording
    description: Start recording — captures whatever the scene shows
    risk: capture
    send: {op: 6, d: {requestType: "StartRecord"}}
  - id: stop-recording
    description: Stop recording
    risk: act
    send: {op: 6, d: {requestType: "StopRecord"}}
---

# OBS Studio

The one shipped card whose risk class is *capture*: starting a recording turns
on a camera or a screen grab. That is a different act from an edit with undo
behind it, and the trust tier treats it so — capture never runs unconfirmed.
Listed by the scan (absent on a box without OBS); its websocket framing is
P2, so `plugin_call` refuses it by name until then — propose, do not assume.
