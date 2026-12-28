---
id: hosted-speech
name: Hosted speech to text
style: instrument
description: Speech to text with Whisper (large-v3-turbo) hosted by Cloudflare Workers AI (the token Clef uses; 10,000 free neurons a day, about 200 minutes) or Hugging Face (the owner's HF token; paid credits) — the recording goes to that vendor
categories: [audio, speech, instrument]
effect: external-write
trust: subscription
risk: act
plan: false
probe:
  module: urllib
transport:
  kind: argv
actions:
  - id: transcribe
    description: The words in a recording (at most 4 MiB — cut longer ones with the ffmpeg card), back as text or to a NEW .txt or .vtt (timed captions); translate=yes gives English
    risk: act
    untrusted_output: true
    output: raw
    timeout: 180
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.hosted_ai", "transcribe", "--provider", "${provider}",
           "--file", "${file}", "--language=${language}", "--output=${output}"]
    params:
      file: {required: true, kind: file, accept: [".mp3", ".wav", ".ogg", ".m4a", ".flac", ".webm"], description: "The recording"}
      language: {default: "", description: "The spoken language's code (en, es, …) — left out, Whisper guesses"}
      output: {default: "", kind: dest, description: "A NEW .txt, or .vtt for timed captions (Cloudflare only) — left out, the text comes back"}
      provider: {default: "cloudflare", enum: ["cloudflare", "huggingface"], description: "cloudflare (10,000 free neurons a day) or huggingface (the owner's HF token, paid credits)"}
---

# Hosted speech to text

Whisper on Cloudflare Workers AI, free within the day's 10,000 neurons. It
reads the token and account id Clef uses (`cloudflare` ·
`CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`; a token with Workers AI
read). Hugging Face runs the same Whisper on the gigwork `huggingface`
preset's token (`gig` · `HF_TOKEN`). NVIDIA's hosted speech models are gRPC
only, so they are not here.
`xlii/instrument_scripts/hosted_ai.py`
