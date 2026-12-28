---
id: hosted-embed
name: Hosted embed and rerank
style: instrument
description: Vectors for lines of text, and passages put in order of fit to a query — hosted by NVIDIA (nv-embedqa, nv-rerankqa; free, evaluation only), Cloudflare Workers AI (bge; 10,000 free neurons a day) or Hugging Face (MiniLM; paid credits); the text goes to that vendor
categories: [search, retrieval, instrument]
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
    description: Store the NVIDIA API key (free at https://build.nvidia.com) in the vault (gig · NVIDIA_API_KEY); a closed form, the key never enters chat
    risk: act
    output: raw
    params:
      key: {required: true, secret: true, store: gig.NVIDIA_API_KEY, description: "Your NVIDIA API key (nvapi-…) from https://build.nvidia.com"}
  - id: embed
    description: Embed a file's lines (one passage per line, at most 100) into a NEW .json of vectors; the text goes to the vendor
    risk: act
    output: raw
    timeout: 120
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.hosted_ai", "embed", "--provider", "${provider}",
           "--file", "${file}", "--input-type", "${input_type}", "--output", "${output}"]
    params:
      file: {required: true, kind: file, description: "Text file: one passage per line, at most 100"}
      output: {required: true, kind: dest, description: "NEW .json for the vectors"}
      provider: {default: "nvidia", enum: ["nvidia", "cloudflare", "huggingface"], description: "nvidia (nv-embedqa-e5-v5), cloudflare (bge-base-en-v1.5) or huggingface (all-MiniLM-L6-v2)"}
      input_type: {default: "passage", enum: ["passage", "query"], description: "NVIDIA embeds a passage and a query differently"}
  - id: rerank
    description: Put a file's passages (one per line, at most 100) in order of fit to a query, best first, with scores; the text goes to the vendor
    risk: act
    untrusted_output: true
    output: raw
    timeout: 120
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.hosted_ai", "rerank", "--provider", "${provider}",
           "--query=${query}", "--file", "${file}", "--top", "${top}"]
    params:
      query: {required: true, description: "What the passages should answer"}
      file: {required: true, kind: file, description: "Text file: one passage per line, at most 100"}
      provider: {default: "nvidia", enum: ["nvidia", "cloudflare", "huggingface"], description: "nvidia (llama-3.2-nv-rerankqa-1b-v2), cloudflare (bge-reranker-base) or huggingface (ms-marco-MiniLM-L6-v2)"}
      top: {default: "0", kind: number, description: "Keep only the best N (0: all)"}
---

# Hosted embed and rerank

Retrieval models on two free hosts: NVIDIA on the owner's NVIDIA key (`gig` ·
`NVIDIA_API_KEY`), Cloudflare on the token and account id Clef uses,
Hugging Face on the gigwork `huggingface` preset's token (`gig` · `HF_TOKEN`). Vectors
from different models never mix — the .json names its provider and model.
`xlii/instrument_scripts/hosted_ai.py`
