---
id: hf-intake
name: Hugging Face intake (porter's model downloads)
style: instrument
description: Porter's Hugging Face downloads through the owner's hf CLI — one repo (a model or a dataset), pinned to its commit, onto the owner's model shelf (hf_models_dir) on the owner's approve; safetensors, gguf and the files beside them unless formats=all; refused when it does not fit the shelf's free space; a durable job downloads it, resumes after a drop and shelves it after a size check
categories: [traffic, huggingface, models, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
probe:
  binary: hf
transport:
  kind: argv
actions:
  - id: look
    description: A repo's files at a revision from the Hub's list — the commit, what formats keep and leave out (pickle weights, code), the size, gated or not, the license, and whether it fits the shelf; nothing is written
    risk: observe
    plan: false
    timeout: 60
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.hf_intake", "look", "--repo", "${repo}", "--kind", "${kind}", "--revision", "${revision}", "--formats", "${formats}"]
    params:
      repo: {required: true, description: "The Hub's org/name (Qwen/Qwen3-8B), as the owner or the asking seat named it"}
      kind: {default: "model", enum: ["model", "dataset"], description: "A model repo or a dataset repo"}
      revision: {default: "main", description: "A branch, a tag or a commit; a download pins it to the commit"}
      formats: {default: "safe", enum: ["safe", "all"], description: "safe: safetensors, gguf and the config/tokenizer/text files; all: every file, pickle weights and code included"}
  - id: download
    description: One repo onto the shelf (hf_models_dir/<org>/<repo>/, datasets under datasets/), the owner's approve — pinned to its commit, refused over the shelf's free space less 10 GB, over porter_hf_gb_per_add when set, onto an occupied folder, or past the day cap; a durable fetch-hf job downloads it into the shelf's .incoming/<id>/, resumes after a drop, checks every file against the Hub's sizes, then moves it on; nothing is opened
    risk: act
    plan: true
    timeout: 120
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.hf_intake", "download", "--repo", "${repo}", "--kind", "${kind}", "--revision", "${revision}", "--formats", "${formats}", "--by", "${XLII_SEAT}"]
    params:
      repo: {required: true, description: "The Hub's org/name, as the owner or the asking seat named it"}
      kind: {default: "model", enum: ["model", "dataset"], description: "A model repo or a dataset repo"}
      revision: {default: "main", description: "A branch, a tag or a commit — pinned to its commit at the approve"}
      formats: {default: "safe", enum: ["safe", "all"], description: "safe (the default) or all — all takes pickle weights and the repo's own Python, never loaded by xlii"}
---

# Hugging Face intake — porter's model downloads

Porter's card for Hugging Face repos (2026-10-29, the owner collecting models
on a NAS share before there is a box to run them). A repo is a stranger's
files: it lands on the owner's model shelf, staged and checked first, never in
a seat's folder. Each action is one fixed verb of
`xlii/instrument_scripts/hf_intake.py`.

- **The shelf.** `hf_models_dir` in the owner's config (a mounted share, say);
  empty means `~/.xlii/models`. A repo lives at `<shelf>/<org>/<repo>/`, a
  dataset at `<shelf>/datasets/<org>/<repo>/`, with an `.xlii-intake.json`
  beside the files naming the commit, the formats and the intake. Staging is
  `<shelf>/.incoming/<id>/` on the same share, so shelving is a rename, not a
  copy.
- **The owner's approve.** `download` is `plan: true`: porter proposes it with
  `propose_play` (one step, the repo named in the ask it was given) and the
  owner's `/play` line runs it, with a preview code renders from the line.
  The approve reads the Hub's file list again and pins the commit, so what
  downloads is what was looked at.
- **What comes in.** `formats=safe` keeps `.safetensors`, `.gguf` and the
  `.json`, `.txt`, `.md`, `.model`, `.tiktoken` and `.jinja` files beside them.
  Pickle weights (`.bin`, `.pt`, `.ckpt`, …) and the repo's own Python can run
  code when something loads them; they come in only on `formats=all`, and the
  preview names them. xlii never loads a downloaded file either way.
- **The caps.** The shelf's free space, less 10 GB, is read before anything
  downloads; `porter_hf_gb_per_add` (0 = none) and `porter_adds_per_day` (one
  day cap with porter's other intakes) are checked under porter's ledger lock.
- **The download.** The stock durable task `fetch-hf` runs `hf download` with
  the approved file names (never a glob), the pinned commit and
  `--local-dir <staging>`, in a throwaway HOME with only the owner's `HF_TOKEN`
  (from the vault, ns `gig`) in its env and every file capped at the
  manifest's largest. A failed try waits five minutes and runs again, for up
  to three days, and `hf download` resumes what is there. Done is every
  approved file present at its listed size and nothing else; one that is not
  holds the whole repo in staging, named in porter's ledger.
