# Install & first-time setup

## Prerequisites

- Python **3.11+** (Linux or macOS).
- An **xAI management API key** — stored once in xlii's encrypted vault with
  `xlii auth mgmt set` (never in plaintext on disk; an exported
  `XAI_MANAGEMENT_API_KEY` is still read when the vault has none).
- Optional: Tailscale + XMPP only if you want the multi-machine fabric later.

## Install xlii

```bash
git clone <your-repo-url> xlii
cd xlii
python3 -m venv venv
./venv/bin/pip install -e .
xlii onboard    # guided first-run (brain · memory · extras · launch prefs)

After onboard, bare **`xlii`** (no subcommand) opens your default surface — usually
`xlii scratch --tauri`. Change anytime with `xlii onboard --switch`.

Lifecycle at any time:

```bash
xlii onboard --switch    # change brain, memory default, or launch surface
xlii onboard --repair    # re-bind team / reprovision keys
xlii onboard --update      # PyPI + extras freshness + doctor
xlii onboard --leave       # plan-only teardown inventory (nothing deleted)
```
```

A fresh install also offers to set the **admin secret** — one passphrase for
the privilege axis: `/admin unlock` elevates capability-gated commands, and
the same secret authorizes the XMPP daemon launch. Skippable; set or rotate
later with `/admin set-key`. `xlii onboard` shows set/not-set in its
Current-install summary.

For automation or xAI-only scripts, `xlii setup` remains the non-interactive path.
See [home.md](home.md) for the three-axis matrix (brain / memory / extras).

Optional PATH symlink:

```bash
sudo ln -s "$(pwd)/venv/bin/xlii" /usr/local/bin/xlii
```

Optional extras (only if you need them):

```bash
pip install -e ".[mcp]"    # Grok Build / DeepContexts MCP bridge
pip install -e ".[tui]"    # full-screen TUI (`xlii code --tui`)
pip install -e ".[dev]"    # pytest + ruff + Textual ([dev] already pulls [tui])
```

TUI / Textual tests (dozens of modules under `tests/` that `importorskip("textual")`)
need the `[tui]` extra. The `[dev]` extra already depends on `xlii[tui]`, so
`pip install -e ".[dev]"` is enough. `pip install -e ".[dev,tui]"` is equivalent.

## Health check

```bash
xlii doctor
xlii doctor --online   # also probes Collection reachability
```

Fix anything `doctor` prints before continuing.

## First-time provisioning

### xAI home (management key)

Store the management key in the vault (it asks with the input hidden), then
run the wizard (or `xlii setup` for scripts):

```bash
xlii auth mgmt set    # paste the xai-... management key; encrypted at rest
xlii onboard          # guided: team bind + key pool + doctor
# or: xlii setup
```

Team-scoped management keys cannot list all teams — if `xlii setup` fails on
team discovery, run `xlii team discover --verify` first (or paste `team_id`
from console.x.ai with `xlii team set <uuid>`).

`xlii setup` writes `~/.config/xlii/config.json` (mode 600), caches `team_id`,
creates **1 primary + 8 worker** chat keys (tune with `--workers N`), sets 180-day
expiry, and auto-detects orchestrator/worker models. Re-run safely; use `--force`
to re-provision.

Verify:

```bash
xlii status
```

You should see: management key found, team_id, chat keys in the pool, models set.

### Foreign home (no management key)

Parallel first-run when you want an OpenAI-compat larynx without xAI mint:

```bash
export KIMI_API_KEY=...
xlii setup --provider kimi
```

Writes the gigwork provider block + `home.provider`, skips the management API,
runs the companion naming ritual, and does not pin role model fields. Refuses
`--provider xai`. See `/howto home` for the three-axis matrix (brain × memory ×
extras) and Pinecone pairing via `xlii init --storage pinecone`.

If model auto-detection fails, set manually:

```bash
xlii models set --orchestrator <name> --worker <name>
```

## Optional pricing (for `/cost`)

Add a `pricing` map to `~/.config/xlii/config.json` with USD-per-million-token
rates from your xAI dashboard. Without it, token counts still show; cost is omitted.

## Next step

Run `/howto first-session` or `xlii init` + `xlii code` in your project directory.
