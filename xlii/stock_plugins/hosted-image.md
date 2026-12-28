---
id: hosted-image
name: Hosted image
style: instrument
description: A NEW picture from a prompt — FLUX.1 schnell hosted by NVIDIA (the owner's NVIDIA key, free, evaluation only) or Cloudflare Workers AI (the token Clef uses, 10,000 free neurons a day), or Stable Diffusion 3 medium on Hugging Face (the owner's HF token, paid credits); the prompt goes to that vendor
categories: [images, instrument]
effect: external-write
trust: subscription
risk: act
plan: false
auth_env_vars: [NVIDIA_API_KEY]
auth_vault: gig
probe:
  module: urllib
transport:
  kind: argv
actions:
  - id: set-key
    description: Store the NVIDIA API key (free at https://build.nvidia.com) in the vault (gig · NVIDIA_API_KEY, the gigwork nvidia preset's slot); a closed form, the key never enters chat
    risk: act
    output: raw
    params:
      key: {required: true, secret: true, store: gig.NVIDIA_API_KEY, description: "Your NVIDIA API key (nvapi-…) from https://build.nvidia.com"}
  - id: generate
    description: Draw one NEW picture from a prompt (FLUX.1 schnell) as a new .png or .jpg; the prompt goes to the vendor
    risk: act
    untrusted_output: true
    output: raw
    timeout: 180
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.hosted_ai", "image", "--provider", "${provider}",
           "--prompt=${prompt}", "--output", "${output}", "--width", "${width}", "--height", "${height}",
           "--steps", "${steps}", "--reference=${reference}"]
    params:
      prompt: {required: true, description: "What to draw: the subject, the medium, the light (at most 2048 characters)"}
      output: {required: true, kind: dest, description: "NEW .png or .jpg to write"}
      provider: {default: "nvidia", enum: ["nvidia", "cloudflare", "huggingface"], description: "nvidia (free, evaluation only), cloudflare (10,000 free neurons a day) or huggingface (Stable Diffusion 3 medium, paid credits)"}
      width: {default: "1024", kind: number, description: "768 to 1344 on NVIDIA (Cloudflare draws its own size)"}
      height: {default: "1024", kind: number, description: "768 to 1344 on NVIDIA"}
      steps: {default: "4", kind: number, description: "Steps: at most 4 on NVIDIA, 8 on Cloudflare; Hugging Face takes at least 20"}
      reference: {default: "", kind: file, accept: [".png", ".jpg", ".jpeg", ".webp"], description: "A picture to draw FROM (a logo, a style): Cloudflare only, FLUX.2 klein 4B (Apache 2.0); shrunk to fit 512×512 before it is sent"}
---

# Hosted image

With a `reference` picture (a logo, a style), Cloudflare draws with FLUX.2
[klein] 4B (Apache 2.0), which takes the picture as well as the prompt; it is
shrunk to fit 512×512 first. That is how the edge release's zodiac splash keeps
the XLII mark.

FLUX.1 schnell on two free hosts. NVIDIA reads the owner's NVIDIA key (`gig`
· `NVIDIA_API_KEY`); Cloudflare reads the token and account id Clef uses
(`cloudflare` · `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`) — a Free
plan answers 429 once the day's 10,000 neurons are spent, and never bills.
The picture is checked to be a PNG or JPEG and written as a NEW file (re-encoded
to the name's format when the host sent the other). The paid twins are
`gemini-image` and `muse-image`. Hugging Face reads the gigwork
`huggingface` preset's token (`gig` · `HF_TOKEN`, "Make calls to Inference
Providers"); a Free account has no credits there (a 402), PRO has $2 a
month. Its terms carry no evaluation-only clause, unlike NVIDIA's: the paid
route for work done for others. `xlii/instrument_scripts/hosted_ai.py`
