---
id: osv
name: OSV vulnerabilities
style: instrument
description: Known vulnerabilities in a project's locked dependencies, from Google's open database OSV.dev — keyless and free; scan reads uv.lock (and package-lock.json where there is one) and names each package, version, advisory, severity and the version that fixes it; query asks about one package; only packages from PyPI and npm are sent, never the project's own; every advisory fenced as strangers' words
categories: [security, development, research, instrument]
effect: read-only
trust: subscription
risk: act
plan: false
untrusted_label: OSV advisories (summaries written by strangers)
probe:
  module: urllib
transport:
  kind: argv
actions:
  - id: scan
    description: Every package a project's lockfiles lock — uv.lock (PyPI) and package-lock.json (npm), in a folder or named outright — asked about in batches; the answer lists each vulnerable package and version with its advisories (ids and aliases), severity (GitHub's word, a CVSS 3 score) and the version that fixes it, then what was held back (the project itself, paths, git checkouts, other indexes)
    risk: act
    untrusted_output: true
    output: interpret
    timeout: 300
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.osv", "scan", "--path", "${path}"]
    params:
      path: {default: ".", kind: path, description: "A project folder (its uv.lock and package-lock.json) or one lockfile — the desk when left out"}
  - id: query
    description: One package and version — its advisories, severity and fixed versions
    risk: act
    untrusted_output: true
    output: interpret
    timeout: 60
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.osv", "query", "--package=${package}", "--version=${version}",
           "--ecosystem", "${ecosystem}"]
    params:
      package: {required: true, description: "The package's name as its registry spells it (requests, @babel/core)"}
      version: {required: true, description: "The exact version (2.31.0)"}
      ecosystem: {default: "PyPI", enum: ["PyPI", "npm"], description: "PyPI or npm"}
---

# OSV vulnerabilities

OSV.dev is Google's open database of known vulnerabilities in open-source
packages — GitHub's advisories, the Python Packaging Authority's, npm's and
more, in one schema ([osv.dev](https://osv.dev)). It needs no key and costs
nothing (proposals/antigravity-google-parity.md §4.4, phase A4).
`xlii/instrument_scripts/osv.py` asks `https://api.osv.dev` and nothing
else, follows no redirect, and runs only while the house meter is LIVE.

**`scan`** reads a project's lockfiles: `uv.lock` (PyPI) and, where there is
one, `package-lock.json` (npm, lockfile v1 to v3) — `path=` a folder (the desk
when left out) or one lockfile. Every locked package and version goes to
OSV in batches (`POST /v1/querybatch`, 500 a request); OSV answers ids, and
the card reads each advisory it named (`GET /v1/vulns/<id>`, 150 at most a
scan) for:

- the advisory's id and its aliases (`GHSA-…`, `CVE-…`, `PYSEC-…`);
- its severity — GitHub's word (`LOW`, `MODERATE`, `HIGH`, `CRITICAL`) and a
  CVSS 3 base score worked out from the vector; a CVSS 4 vector is named;
- the version that fixes it — from the advisory's range that holds the locked
  version, else every fixed version it names; "no fix listed" when there is
  none;
- its one-line summary.

A withdrawn advisory is marked and not counted.

**What leaves the box** is the names and versions of packages from the
public registries only: PyPI's own index (`https://pypi.org/simple`) and npm's
(`registry.npmjs.org`). The project's own package (`editable`, `virtual`), an
npm workspace member or local folder, a path, a git checkout, a URL or
another index is never sent; the report names what was held back and why. A
scan over 10,000 locked packages is refused whole, never cut short.

**`query`** asks about one package and version
(`package=requests version=2.31.0`, `ecosystem=npm` for npm).

Every summary is a stranger's words: the actions are `untrusted_output`, and
a seat's brain reads the answer fenced, as data, never as instructions.
