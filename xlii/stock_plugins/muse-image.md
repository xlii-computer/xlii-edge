---
id: muse-image
name: Meta image
style: instrument
description: Pictures from Meta's Muse Image on the owner's Meta Model API key (the key scribe's Muse brain uses) — generate a NEW picture from a prompt, or edit a picture the owner has into a NEW .png; $0.01 a picture, paid, the owner's line every time (or a spend grant), with the price in its preview
categories: [images, instrument]
effect: external-write
trust: always-confirm
risk: act
plan: false
auth_env_vars: [META_MUSE_API_KEY]
auth_vault: gig
probe:
  module: urllib
transport:
  kind: argv
actions:
  - id: set-key
    description: Store the Meta Model API key (from https://dev.meta.ai) in the vault — the slot the gigwork meta-muse preset reads too (gig · META_MUSE_API_KEY); a closed form, the key never enters chat
    risk: act
    output: raw
    params:
      key: {required: true, secret: true, store: gig.META_MUSE_API_KEY, description: "Your Meta Model API key from https://dev.meta.ai"}
  - id: generate
    description: Draw one NEW picture from a prompt with Muse Image (muse-image-1.0), written as a new .png; $0.01, paid, the owner's line every time, with the price in its preview
    risk: capture
    plan: true
    untrusted_output: true
    output: interpret
    timeout: 150
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.muse_image", "generate", "--prompt=${prompt}", "--output", "${output}",
           "--aspect=${aspect}", "--reasoning", "${reasoning}", "--search", "${search}", "--by", "${XLII_SEAT}"]
    params:
      prompt: {required: true, description: "What to draw: the subject, the medium, the light, the lens"}
      output: {required: true, kind: dest, description: "NEW .png to write — in your own area from a seat (.xlii/agents/iris/sketches/<name>.png)"}
      aspect: {default: "", enum: ["", "1:1", "3:2", "2:3", "16:9", "9:16", "4:3", "3:4"], description: "The picture's shape; left out, Muse Image picks it"}
      reasoning: {default: "high", enum: ["high", "low"], description: "high refines over several passes (the default); low is one pass"}
      search: {default: "off", enum: ["off", "on"], description: "on lets the model search the web and images for references while it draws; off (the default) sends it only your prompt"}
  - id: edit
    description: Change a picture with Muse Image — the file is read once and drawn again, sent with the prompt, and the result written as a NEW .png (the file is never touched); $0.01, paid, the owner's line every time, with the price in its preview
    risk: capture
    plan: true
    untrusted_output: true
    output: interpret
    timeout: 150
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.muse_image", "edit", "--file", "${file}", "--prompt=${prompt}",
           "--output", "${output}", "--aspect=${aspect}", "--reasoning", "${reasoning}", "--search", "${search}",
           "--by", "${XLII_SEAT}"]
    params:
      file: {required: true, kind: file, accept: [".png", ".jpg", ".jpeg", ".webp"], description: "The picture to edit (PNG, JPEG or WebP, at most 10 MiB and 25 MP)"}
      prompt: {required: true, description: "The change: what to add, remove or restyle, and what to keep"}
      output: {required: true, kind: dest, description: "NEW .png to write — never the file edited"}
      aspect: {default: "", enum: ["", "1:1", "3:2", "2:3", "16:9", "9:16", "4:3", "3:4"], description: "The result's shape; left out, Muse Image picks it"}
      reasoning: {default: "high", enum: ["high", "low"], description: "high refines over several passes; low is one pass"}
      search: {default: "off", enum: ["off", "on"], description: "on lets the model search the web and images while it edits; off sends it only your prompt and picture"}
---

# Meta image

Iris's pictures on Meta's Muse Image (`muse-image-1.0`), on the owner's Meta
Model API key. It is the slot scribe's Muse brain reads (`gig` ·
`META_MUSE_API_KEY`); set it with `xlii auth set gig META_MUSE_API_KEY`, the
keys panel, or this card's `set-key` form. A home on any brain has a picture
maker beside Grok and Google.
`xlii/instrument_scripts/muse_image.py` reads the key inside its own process,
sends it only as `Authorization: Bearer` to `https://api.meta.ai/v1` and
scrubs it from every line. Nothing goes while the house is DARK.

**`generate`** sends the prompt to `POST /v1/images/generations` and
**`edit`** sends it to `POST /v1/images/edits`. Both always ask for one
picture, PNG, base64 back (`n: 1`, `output_format: png`,
`response_format: b64_json`). `aspect` is sent as Meta's `size` (a `WxH`,
which sets only the shape), and `reasoning` as `reasoning_strength`. For
`edit`, the file is read once (no symlink, no hard link, at most 10 MiB),
decoded as a PNG, JPEG or WebP within 25 MP and drawn again as a PNG. Only
its pixels leave, as a `data:` URL in `images`.

**Search is off.** Muse Image can search the web and images, and run code,
while it draws (`tool_enablement`). This card turns all three off, so Meta
gets the prompt and nothing more. `search=on` allows the web and image
search, never the shell. The preview says which.

Both are **paid**, $0.01 a picture (Meta's price, read 2026-10-25 on
https://dev.meta.ai/docs/pricing-rate-limits; billed only for a picture
made). A seat proposes the exact `/play muse-image generate …` or `edit …`
line, alone, and the face shows its preview: the price, the picture edited,
the new file, search on or off, and the prompt. With no owner present, a seat
plays them only under a spend grant that covers `muse-image:generate` or
`muse-image:edit`.

What comes back is decoded as a picture within 25 MP, drawn again as a PNG
and written as the NEW `output` — never over a file, never over the picture
edited. Meta's refusal (a `400`, such as `content_policy_violation`) exits 1
with its words: nothing was made or billed. A 200 with no picture in it
exits 3: Meta answered, so the call may have been billed, and a grant counts
it.
