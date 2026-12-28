#!/bin/sh
# First start: onboard from the env (one brain key, no prompts) and write
# daemon.toml for daemon@<domain> answering only <owner>@<domain>. Every
# start: run the daemon. State lives on the /data volume.
set -eu
: "${XLII_DOMAIN:?set XLII_DOMAIN in .env}"
OWNER="${XLII_OWNER:-me}"
mkdir -p "$XLII_CONFIG_DIR" "$XLII_STATE_DIR"

if [ ! -s "$XLII_CONFIG_DIR/config.json" ]; then
  if [ -n "${ANTHROPIC_API_KEY:-}" ]; then
    xlii onboard --intent foreign --provider anthropic --storage local --launch-face repl
  elif [ -n "${XAI_MANAGEMENT_API_KEY:-}" ]; then
    xlii onboard --intent xai --storage local --launch-face repl
  else
    echo "xlii-node: set ANTHROPIC_API_KEY (or XAI_MANAGEMENT_API_KEY) in .env" >&2
    exit 1
  fi
fi

DAEMON_TOML="$XLII_CONFIG_DIR/daemon.toml"
if [ ! -s "$DAEMON_TOML" ]; then
  cat > "$DAEMON_TOML" <<TOML
[daemon]
jid = "daemon@${XLII_DOMAIN}"
node_name = "${XLII_NODE_NAME:-node}"
password_env = "XMPP_DAEMON_PASSWORD"

[whitelist]
allowed_jids = ["${OWNER}@${XLII_DOMAIN}"]

[trust]
owner_jids = ["${OWNER}@${XLII_DOMAIN}"]
TOML
fi

# The daemon's keyed launch needs the admin secret (the secure default). No
# one types into a container: take XLII_ADMIN_SECRET from .env, else make one,
# store it in xlii's vault, keep a 0600 copy on the volume, present it as
# $XLII_DAEMON_KEY. Read it later: docker compose exec xlii cat /data/state/admin-secret
ADMIN_FILE="$XLII_STATE_DIR/admin-secret"
if [ ! -s "$ADMIN_FILE" ]; then
  umask 077
  if [ -n "${XLII_ADMIN_SECRET:-}" ]; then
    printf '%s' "$XLII_ADMIN_SECRET" > "$ADMIN_FILE"
  else
    python -c "import secrets; print(secrets.token_urlsafe(24), end='')" > "$ADMIN_FILE"
  fi
  python -c "import sys; from xlii.vault import set_admin_secret; set_admin_secret(open(sys.argv[1]).read())" "$ADMIN_FILE"
fi
XLII_DAEMON_KEY="$(cat "$ADMIN_FILE")"
export XLII_DAEMON_KEY

# The account password Prosody generated (shared secrets volume, read-only here).
for i in $(seq 1 30); do [ -s /secrets/daemon.password ] && break; sleep 1; done
XMPP_DAEMON_PASSWORD="$(cat /secrets/daemon.password)"
export XMPP_DAEMON_PASSWORD
# Trust Caddy's local CA when it issued the certificates (`tls internal`).
if [ -s /secrets/caddy-root.crt ]; then
  cat /etc/ssl/certs/ca-certificates.crt /secrets/caddy-root.crt \
    > "$XLII_STATE_DIR/ca-bundle.crt"
  export SSL_CERT_FILE="$XLII_STATE_DIR/ca-bundle.crt"
fi
exec xlii daemon --config "$DAEMON_TOML"
