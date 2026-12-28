#!/bin/sh
# Make the two fabric accounts once (passwords generated into the shared
# secrets volume, 0600), link Caddy's certificates in, then run Prosody.
set -eu
: "${XLII_DOMAIN:?set XLII_DOMAIN in .env}"
OWNER="${XLII_OWNER:-me}"

gen() { openssl rand -base64 24 | tr -d '/+=' | cut -c1-24; }
for who in daemon "$OWNER"; do
  f="/secrets/$who.password"
  if [ ! -s "$f" ]; then
    umask 077; gen > "$f"
  fi
done
# The node reads its own password from this private volume; the phone's
# stays root-only (read it with `docker compose exec prosody cat /secrets/<owner>.password`).
chmod 0644 /secrets/daemon.password; chmod 0600 "/secrets/$OWNER.password"

# Caddy issues the certificates (ACME, or `tls internal` for a local trial);
# Prosody reads <domain>.crt/.key from /certs.
for host in "$XLII_DOMAIN" "upload.$XLII_DOMAIN"; do
  found=""
  for i in $(seq 1 60); do
    found=$(find /caddy-data/caddy/certificates -path "*/$host/$host.crt" 2>/dev/null | head -1)
    [ -n "$found" ] && break
    sleep 2
  done
  if [ -n "$found" ]; then
    cp "$found" "/certs/$host.crt"; cp "${found%.crt}.key" "/certs/$host.key"
  else
    echo "xlii-prosody: no certificate for $host from Caddy yet — self-signing so the fabric can start" >&2
    openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj "/CN=$host" \
      -keyout "/certs/$host.key" -out "/certs/$host.crt" 2>/dev/null
  fi
done
chown -R prosody:prosody /certs
# A local trial (`tls internal`): the node must trust Caddy's own CA. Its
# private directory is root-only; publish just the public root certificate.
if [ -s /caddy-data/caddy/pki/authorities/local/root.crt ]; then
  cp /caddy-data/caddy/pki/authorities/local/root.crt /secrets/caddy-root.crt
  chmod 0644 /secrets/caddy-root.crt
fi

for who in daemon "$OWNER"; do
  prosodyctl --config /etc/prosody/prosody.cfg.lua register "$who" "$XLII_DOMAIN" "$(cat "/secrets/$who.password")" >/dev/null 2>&1 || true
done
echo "xlii-prosody: accounts daemon@$XLII_DOMAIN and $OWNER@$XLII_DOMAIN are ready"
echo "xlii-prosody: your phone's password: docker compose exec prosody cat /secrets/$OWNER.password"
exec runuser -u prosody -- prosody --config /etc/prosody/prosody.cfg.lua -F
