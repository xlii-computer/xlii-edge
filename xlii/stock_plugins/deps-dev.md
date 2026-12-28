---
id: deps-dev
name: Open Source Insights (deps.dev)
style: instrument
description: Package versions, licenses, advisories, transitive dependency counts and OpenSSF Scorecard health from Google's Open Source Insights (deps.dev) — keyless and free; complements osv with license, dependency-graph and repo-health checks; every response fenced as strangers' words
categories: [security, development, research, instrument]
effect: read-only
trust: subscription
risk: act
plan: false
untrusted_label: deps.dev package metadata (summaries and links from registries)
probe:
  module: urllib
transport:
  kind: argv
actions:
  - id: package
    description: Look up a package on PyPI, npm, Cargo, Go or Maven — its default release, total version count and recent versions
    risk: act
    untrusted_output: true
    output: interpret
    timeout: 60
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.deps_dev", "package", "--package=${package}", "--ecosystem", "${ecosystem}"]
    params:
      package: {required: true, description: "The package's name as its registry spells it (requests, express, serde)"}
      ecosystem: {default: "PyPI", enum: ["PyPI", "npm", "Cargo", "Go", "Maven"], description: "Registry ecosystem"}
  - id: version
    description: Inspect one package version — its declared licenses, known advisory IDs, source links, transitive dependency count and OpenSSF Scorecard score
    risk: act
    untrusted_output: true
    output: interpret
    timeout: 60
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.deps_dev", "version", "--package=${package}", "--version=${version}", "--ecosystem", "${ecosystem}"]
    params:
      package: {required: true, description: "The package's name as its registry spells it"}
      version: {required: true, description: "Exact version string (e.g. 2.32.3)"}
      ecosystem: {default: "PyPI", enum: ["PyPI", "npm", "Cargo", "Go", "Maven"], description: "Registry ecosystem"}
---

# Open Source Insights (deps.dev)

Google's Open Source Insights ([deps.dev](https://deps.dev)) indexes open-source
packages across PyPI, npm, Cargo, Go and Maven, combining registry metadata,
resolved dependency graphs, license declarations, OSV advisory links and
OpenSSF Scorecard repository health scores. It needs no API key and costs
nothing.

- **`package`** (`package=requests`, `ecosystem=PyPI`) reports the package's
  default version, total version count and recent versions.
- **`version`** (`package=requests version=2.32.3`) reports declared licenses,
  known advisory IDs, upstream links, transitive dependency count and OpenSSF
  Scorecard score when linked to GitHub or GitLab.

All metadata returned from public registries is fenced as `untrusted_output`.
