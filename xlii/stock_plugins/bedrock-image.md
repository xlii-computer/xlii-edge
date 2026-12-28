---
id: bedrock-image
name: Amazon Bedrock image (Nova Canvas)
style: instrument
description: Pictures from Amazon Bedrock Nova Canvas on the owner's Bedrock API key — generate a NEW picture from a prompt (TEXT_IMAGE) or strip the background of a picture into a NEW transparent .png (BACKGROUND_REMOVAL); paid, the owner's line every time (or a spend grant), with the price in its preview
categories: [images, instrument]
effect: external-write
trust: always-confirm
risk: act
plan: false
auth_env_vars: [AWS_BEARER_TOKEN_BEDROCK]
auth_vault: gig
probe:
  module: urllib
transport:
  kind: argv
actions:
  - id: set-key
    description: Store the Amazon Bedrock API key in the vault — the same slot the gigwork bedrock preset reads (gig · AWS_BEARER_TOKEN_BEDROCK); a closed form, the key never enters chat
    risk: act
    output: raw
    params:
      key: {required: true, secret: true, store: gig.AWS_BEARER_TOKEN_BEDROCK, description: "Your Amazon Bedrock API key (Bearer token, from the AWS Bedrock console)"}
  - id: generate
    description: Draw one NEW picture from a prompt with Amazon Nova Canvas (amazon.nova-canvas-v1:0) into a new .png; paid, the owner's line every time, with the price in its preview
    risk: capture
    plan: true
    untrusted_output: true
    output: interpret
    timeout: 150
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.bedrock_image", "generate", "--prompt=${prompt}", "--output", "${output}",
           "--aspect", "${aspect}", "--quality", "${quality}", "--negative=${negative}", "--region", "${region}", "--by", "${XLII_SEAT}"]
    params:
      prompt: {required: true, description: "What to draw: the subject, the medium, the light, the lens (up to 1024 characters)"}
      output: {required: true, kind: dest, description: "NEW .png to write — in your own area from a seat (.xlii/agents/iris/sketches/<name>.png)"}
      aspect: {default: "1:1", description: "1:1 (1024x1024), 16:9 (1280x720), 9:16 (720x1280), 4:3 (1024x768), or 3:4 (768x1024)"}
      quality: {default: "standard", description: "standard ($0.04) or premium ($0.06) — AWS Bedrock US list price, verify"}
      negative: {default: "", description: "Optional things to avoid (e.g. blurry, watermark)"}
      region: {default: "us-east-1", description: "AWS Bedrock region hosting Nova Canvas (default us-east-1)"}
  - id: remove-bg
    description: Remove the background from a local picture using Amazon Nova Canvas (BACKGROUND_REMOVAL) and write a NEW transparent .png (the source file is never touched); paid, the owner's line every time, with the price in its preview
    risk: capture
    plan: true
    untrusted_output: true
    output: interpret
    timeout: 150
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.bedrock_image", "remove-bg", "--file", "${file}", "--output", "${output}",
           "--region", "${region}", "--by", "${XLII_SEAT}"]
    params:
      file: {required: true, kind: file, accept: [".png", ".jpg", ".jpeg", ".webp"], description: "The picture to cut out (PNG, JPEG or WebP, at most 10 MiB and 25 MP)"}
      output: {required: true, kind: dest, description: "NEW transparent .png to write — never the source file"}
      region: {default: "us-east-1", description: "AWS Bedrock region hosting Nova Canvas (default us-east-1)"}
---

# Amazon Bedrock image (Nova Canvas)

Pictures from **Amazon Nova Canvas** (`amazon.nova-canvas-v1:0`) on the owner's
Amazon Bedrock API key — the same slot the `bedrock` gigwork preset reads
(`gig` · `AWS_BEARER_TOKEN_BEDROCK`; `xlii auth set gig AWS_BEARER_TOKEN_BEDROCK`,
the keys panel, or this card's `set-key` form). Strictly isolated from `aws`'s
IAM user credentials in `stack_aws`.

`xlii/instrument_scripts/bedrock_image.py` reads the key inside its own process,
sends it only as `Authorization: Bearer` to
`https://bedrock-runtime.<region>.amazonaws.com/model/amazon.nova-canvas-v1%3A0/invoke`,
follows no redirects, and scrubs the key from every line; nothing goes while the
house is DARK.

* **`generate`** runs `TEXT_IMAGE` and re-encodes the returned image via Pillow
  into a NEW `.png`.
* **`remove-bg`** reads one local picture once (`O_NOFOLLOW`, ≤10 MiB, ≤25 MP),
  re-encodes its pixels, calls `BACKGROUND_REMOVAL`, and writes a NEW transparent
  `.png`.

Both actions are **paid** (`plan: true`) with deterministic price previews
($0.04 standard / $0.06 premium — AWS Bedrock US list price read 2026-12-03,
verify against live AWS Bedrock pricing).
