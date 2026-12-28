# Contributing to xlii

xlii is one person's harness, handed out like a free ingot of steel: take it,
shape it, and if you make it better, send the change back. There is no support
queue — the program explains itself (`/howto`, Howie, the doctor), and the
people who improve it are the community.

## Set up

```bash
git clone https://github.com/xlii-computer/xlii && cd xlii
uv sync --frozen --all-extras      # the exact locked versions (uv.lock), every extra
.venv/bin/xlii onboard             # first run: pick a brain, a memory, a surface
```

`uv.lock` is the truth for versions. A dependency change updates `uv.lock`
(`uv lock`) in the same pull request.

## Before you open a pull request: the gate

```bash
scripts/pr_gate.sh            # ruff · lint-imports · contracts · docs · plugin lint · pytest
scripts/pr_gate.sh --quick    # everything but pytest, while you iterate
```

It is the same set of checks CI runs, in fail-fast order. Run tests only through
it or `.venv/bin/python -m pytest -q` — a bare `pytest` can skip the isolation
that keeps tests away from your real config. A change that touches only
`proposals/` skips pytest, here and in CI.

## Every test says where its claim came from

The first line of a new test's docstring (or a `# source:` comment above it) is
its **source line**:

```
source: spec <document>          the design said so
source: owner <date> "<words>"    the owner asked for it
source: live <what, when>         a real run showed it
source: invariant <sentence>      it must always hold
source: property <sentence>       a property test
source: shape                     pins today's shape; free to change
```

Disagree with what a test pins? Add `disputed: <four words>`. A test written by
the same mind as the code pins what that mind understood; the source line is
how a wrong one gets found. `python scripts/list_tests.py --summary` lists them.

## The house rules the gate enforces

- Faces (`xlii/tui`, `xlii/panes`, the face) import the kernel, never the reverse.
- `Path.home()` lives only in `xlii/project_paths.py`; `keyring` only in `xlii/vault.py`.
- A new `xlii/*.py` module goes into `source_modules` in `pyproject.toml`.
- Every command is documented (`docs/help/commands/`); `python -m xlii.docgen`
  refreshes the generated regions.

Existing exceptions are frozen in `scripts/contract_baselines.json`; the lists
only shrink.

## Pull requests

One branch, one pull request per piece of work. Say what it builds and how you
checked it; list the tests it adds (`python scripts/list_tests.py --new
origin/main`). Small and honest beats big and clever.

## Reporting a bug

In a session, `/buglog` files what just happened; `xlii buglog export <id>`
prints it as an issue body with secrets redacted. The issue form asks for it.
