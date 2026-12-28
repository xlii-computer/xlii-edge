---
id: gemini-image
name: Google image
style: instrument
description: Pictures from Google on the owner's Gemini key — generate a NEW picture from a prompt with Imagen (or a Gemini image model), or edit a picture the owner has with Gemini's native image editing into a NEW .png; paid, the owner's line every time (or a spend grant), with the price in its preview
categories: [images, instrument]
effect: external-write
trust: always-confirm
risk: act
plan: false
auth_env_vars: [GEMINI_API_KEY]
auth_vault: gig
probe:
  module: urllib
transport:
  kind: argv
actions:
  - id: set-key
    description: Store the Gemini API key (from https://aistudio.google.com/apikey) in the vault — the slot the gigwork gemini preset and gemini-sandbox read too (gig · GEMINI_API_KEY); a closed form, the key never enters chat
    risk: act
    output: raw
    params:
      key: {required: true, secret: true, store: gig.GEMINI_API_KEY, description: "Your Gemini API key from https://aistudio.google.com/apikey"}
  - id: generate
    description: Draw one NEW picture from a prompt — Imagen by default (one flat price per picture, the picture alone back), or a Gemini image model — written as a new .png; paid, the owner's line every time, with the price in its preview
    risk: capture
    plan: true
    untrusted_output: true
    output: interpret
    timeout: 150
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_image", "generate", "--prompt=${prompt}", "--output", "${output}",
           "--model", "${model}", "--aspect", "${aspect}", "--by", "${XLII_SEAT}"]
    params:
      prompt: {required: true, description: "What to draw: the subject, the medium, the light, the lens"}
      output: {required: true, kind: dest, description: "NEW .png to write — in your own area from a seat (.xlii/agents/iris/sketches/<name>.png)"}
      model: {default: "imagen-4.0-generate-001", description: "imagen-4.0-generate-001 ($0.04), imagen-4.0-fast-generate-001 ($0.02), imagen-4.0-ultra-generate-001 ($0.06), imagen-3.0-generate-002, or gemini-2.5-flash-image (≈$0.039) — list prices to verify"}
      aspect: {default: "1:1", description: "1:1, 3:4, 4:3, 9:16 or 16:9 (a Gemini image model also takes 2:3, 3:2, 4:5, 5:4, 21:9)"}
  - id: edit
    description: Change a picture with Gemini's native image editing — the file is read once and drawn again, sent with the prompt, and the result written as a NEW .png (the file is never touched); paid, the owner's line every time, with the price in its preview
    risk: capture
    plan: true
    untrusted_output: true
    output: interpret
    timeout: 150
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_image", "edit", "--file", "${file}", "--prompt=${prompt}",
           "--output", "${output}", "--model", "${model}", "--by", "${XLII_SEAT}"]
    params:
      file: {required: true, kind: file, accept: [".png", ".jpg", ".jpeg", ".webp"], description: "The picture to edit (PNG, JPEG or WebP, at most 10 MiB and 25 MP)"}
      prompt: {required: true, description: "The change: what to add, remove or restyle, and what to keep"}
      output: {required: true, kind: dest, description: "NEW .png to write — never the file edited"}
      model: {default: "gemini-2.5-flash-image", description: "gemini-2.5-flash-image or gemini-2.5-flash-image-preview (Imagen edits only on Vertex AI)"}
---

# Google image

Iris's pictures on Google's image models, on the owner's Gemini key — the slot
the gigwork `gemini` preset and `gemini-sandbox` read (`gig` ·
`GEMINI_API_KEY`; `xlii auth set gig GEMINI_API_KEY`, the keys panel, or this
card's `set-key` form). A home on Grok, Claude, Ollama or OpenAI with no xAI
key still has a picture maker. `xlii/instrument_scripts/gemini_image.py`
reads the key inside its own process, sends it only as the `x-goog-api-key`
header to `https://generativelanguage.googleapis.com` and scrubs it from
every line; nothing goes while the house is DARK.

**`generate`** draws one picture from words. The default is **Imagen**
(`imagen-4.0-generate-001`, `POST /v1beta/models/<model>:predict` with one
sample and the aspect): a text-to-image model with one price per picture that
answers with the picture alone. A **Gemini image** model
(`gemini-2.5-flash-image`) is the other road — `generateContent` with
`responseModalities: ["TEXT", "IMAGE"]` and `imageConfig.aspectRatio` — for a
picture whose words matter, or one that should match an edit's look.

**`edit`** changes a picture the owner has: the file is read once (no symlink,
no hard link, at most 10 MiB), decoded as a PNG, JPEG or WebP within 25 MP and
drawn again as a PNG — only its pixels leave — and sent with the prompt to the
Gemini image model's `generateContent`, Google's native image editing.
Imagen's editing is Vertex AI's, not the Gemini API's, so `edit` takes the
Gemini models only.

Both are **paid**: a seat proposes the exact `/play gemini-image generate …`
or `edit …` line, alone, and the face shows a preview the script renders from
the line — the price, the model, the file edited, the new file and the prompt.
With no owner present a seat plays them only under a spend grant that covers
`gemini-image:generate` or `gemini-image:edit`. List prices (read 2025-10,
**not re-read on this build — verify** on
https://ai.google.dev/gemini-api/docs/pricing): Imagen 4 $0.04 a picture
(Fast $0.02, Ultra $0.06), Imagen 3 $0.03, Gemini 2.5 Flash Image about
$0.039 a picture plus its input tokens.

What comes back is decoded as a picture within 25 MP, drawn again as a PNG
and written as the NEW `output` — never over a file, never over the picture
edited. A Gemini model's words beside its picture are shown quoted and capped
(a stranger's words: a seat gets them fenced). No picture back — filtered, or
the model only answered in words — exits 3 with what it said: Google
answered, so the call may have been billed and a grant counts it; an HTTP
error from Google exits 1 and is released.
