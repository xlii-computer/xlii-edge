---
id: gemini-speech
name: Google speech
style: instrument
description: Speech from words on the owner's Gemini key (Gemini TTS, 30 prebuilt voices) — one voice reading a text into a NEW .wav, or a two-host script checked, kept in a seat's brief folder and spoken by two voices into one NEW brief.wav (the audio-brief task); the spoken lines are paid, the owner's line every time (or a spend grant), with the price in the preview
categories: [audio, speech, instrument]
effect: external-write
trust: always-confirm
risk: act
plan: false
auth_env_vars: [GEMINI_API_KEY]
auth_vault: gig
probe:
  module: wave
transport:
  kind: argv
actions:
  - id: set-key
    description: Store the Gemini API key (from https://aistudio.google.com/apikey) in the vault — the slot the gigwork gemini preset, gemini-sandbox and gemini-image read too (gig · GEMINI_API_KEY); a closed form, the key never enters chat
    risk: act
    output: raw
    params:
      key: {required: true, secret: true, store: gig.GEMINI_API_KEY, description: "Your Gemini API key from https://aistudio.google.com/apikey"}
  - id: speak
    description: One prebuilt voice reads the text (up to 5,000 characters) into a NEW .wav (24 kHz mono); paid, the owner's line every time, with the price in its preview
    risk: capture
    plan: true
    output: raw
    timeout: 900
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_speech", "speak", "--text=${text}", "--output", "${output}",
           "--voice", "${voice}", "--model", "${model}", "--by", "${XLII_SEAT}"]
    params:
      text: {required: true, description: "What to say, word for word (up to 5,000 characters)"}
      output: {required: true, kind: dest, description: "NEW .wav to write — in your own area from a seat (.xlii/agents/<seat>/…)"}
      voice: {default: "Kore", description: "A prebuilt voice: Kore (firm), Puck (upbeat), Charon (informative), Zephyr (bright), Aoede (breezy), Fenrir (excitable), Leda, Orus, Callirrhoe, Autonoe, Enceladus, Iapetus, Umbriel, Algieba, Despina, Erinome, Algenib, Rasalgethi, Laomedeia, Achernar, Alnilam, Schedar, Gacrux, Pulcherrima, Achird, Zubenelgenubi, Vindemiatrix, Sadachbia, Sadaltager or Sulafat"}
      model: {default: "gemini-2.5-flash-preview-tts", enum: ["gemini-2.5-flash-preview-tts", "gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"], description: "The TTS model: gemini-2.5-flash-preview-tts ($10 a million audio tokens; Google shuts it down 2026-11-17), gemini-3.8-flash-tts ($9) or gemini-3.8-flash-lite-tts ($6) — list prices read 2026-10-28, verify"}
  - id: script
    description: Check a two-host script (read on stdin — every turn the host's name, a colon and the words) against its hosts and keep it as script.txt in the brief's folder, .xlii/agents/<seat>/brief/<name>/ on this desk (an earlier script there is set aside, never written over); answers its length, its price and the pin script:<sha256>,words:<n>; spends nothing
    risk: act
    output: raw
    stdin: reply
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_speech", "script", "--desk", "${XLII_DESK}", "--name", "${name}",
           "--hosts", "${hosts}", "--voices", "${voices}", "--seat", "${seat}", "--model", "${model}", "--by", "${XLII_SEAT}"]
    params:
      name: {required: true, description: "The brief's folder name (letters, digits, . _ -)"}
      hosts: {default: "Ana,Ben", description: "The two hosts' names, comma separated, as the script names them"}
      voices: {default: "Kore,Puck", description: "One prebuilt Gemini voice per host, in the same order"}
      seat: {default: "scribe", description: "The seat whose area on this desk keeps the brief (.xlii/agents/<seat>/brief/)"}
      model: {default: "gemini-2.5-flash-preview-tts", enum: ["gemini-2.5-flash-preview-tts", "gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"], description: "The TTS model the price is shown for"}
      reply: {required: true, data: true, description: "The script, as the seat wrote it: on stdin, parsed as turns and nothing else"}
  - id: dialogue
    description: Speak the brief's checked script.txt (its sha256 the pin's — what you read is what is said) in the two hosts' voices, Gemini's two-speaker passes joined into one NEW brief.wav beside it; paid, the owner's line every time, priced from the pin's word count
    risk: capture
    plan: true
    output: raw
    timeout: 1800
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_speech", "dialogue", "--desk", "${XLII_DESK}", "--name", "${name}",
           "--pin", "${pin}", "--hosts", "${hosts}", "--voices", "${voices}", "--seat", "${seat}", "--model", "${model}",
           "--by", "${XLII_SEAT}"]
    params:
      name: {required: true, description: "The brief's folder name"}
      pin: {required: true, description: "What the script step answered: script:<sha256>,words:<n>"}
      hosts: {default: "Ana,Ben", description: "The two hosts' names, comma separated"}
      voices: {default: "Kore,Puck", description: "One prebuilt Gemini voice per host, in the same order"}
      seat: {default: "scribe", description: "The seat whose area keeps the brief"}
      model: {default: "gemini-2.5-flash-preview-tts", enum: ["gemini-2.5-flash-preview-tts", "gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"], description: "The TTS model (see speak)"}
---

# Google speech

Speech on Google's Gemini TTS models, on the owner's Gemini key — the slot the
gigwork `gemini` preset, `gemini-sandbox` and `gemini-image` read (`gig` ·
`GEMINI_API_KEY`; `xlii auth set gig GEMINI_API_KEY`, the keys panel, or this
card's `set-key` form). A home on Grok, Claude, Ollama or OpenAI with a Gemini
key has a voice maker. `xlii/instrument_scripts/gemini_speech.py` speaks
through the voices registry's `gemini` engine (`xlii/voices.py`): the key read
inside its own process, sent only as the `x-goog-api-key` header to
`https://generativelanguage.googleapis.com`, scrubbed from every line; nothing
goes while the house is DARK.

**`speak`** reads a text in one of the 30 prebuilt voices into a new `.wav`
(24 kHz, 16-bit mono). **`script`** and **`dialogue`** are the
`audio-brief` task's two halves: `script` checks a two-host script — every
turn `Name: words`, the names the two hosts', a heading, a code fence, a
line that is only a cue (`[Music]`) or a blank line not spoken, a line that
names neither host read as more of the turn before, and lines before the
first turn (a seat's "Here is the script:") left out and named in the
answer — and keeps it as `script.txt` in `.xlii/agents/<seat>/brief/<name>/`
on the desk, answering the pin `script:<sha256>,words:<n>`; `dialogue` refuses a
`script.txt` whose sha256 is not the pin's, then speaks it with
`multiSpeakerVoiceConfig` (two named speakers, one voice each), in passes of
about 700 words cut at turn ends, joined into one `brief.wav` — never over a
file.

`speak` and `dialogue` are **paid**: a seat proposes the exact line, alone,
and the face shows a preview the script renders from the line — the price,
the length, the model, the voices and the new file. With no owner present a
seat plays them only under a spend grant that covers `gemini-speech:speak`
or `gemini-speech:dialogue`. List prices (the pricing page, read 2026-10-28 —
**verify**): Gemini 2.5 Flash Preview TTS $0.50 a million text tokens in and
$10.00 a million audio tokens out, speech counted at 25 tokens a second —
about $0.015 a minute of speech; the estimate takes a speaker's pace as 150
words a minute. Google lists the 2.5 TTS preview to shut down on 2026-11-17;
`model=gemini-3.8-flash-tts` is the replacement it names (its generateContent
shape — each turn a part with `speechMetadata.speaker` — is read from the
v1beta discovery document, not yet tried live).

Nothing back — filtered, or a later pass failing after earlier ones spoke —
exits 3 with what happened: Google answered, so the call may have been billed
and a grant counts it; an HTTP error from Google exits 1 and is released.
