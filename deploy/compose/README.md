# xlii self-host kit — the fabric on one box

Three containers: **Prosody** (the XMPP server your phone signs into),
the **xlii node** (the daemon that answers you — your agent's line in), and
**Caddy** (HTTPS certificates, and the upload endpoint phones use for photos).

## Up in three steps

```bash
cp deploy/compose/.env.example deploy/compose/.env
# edit .env: XLII_DOMAIN (a name whose DNS points at this box) and one brain key
docker compose -f deploy/compose/compose.yaml up -d --build
```

Real certificates: set `XLII_TLS=you@example.com` and open ports 80, 443 and
5222. To try it on a laptop first, `XLII_DOMAIN=fabric.test` with the default
`XLII_TLS=internal` (Caddy's own CA) — not a `*.localhost` name, which
resolvers pin to 127.0.0.1 inside the container.

## Your phone

Sign an XMPP client with OMEMO (Conversations, Monal, Siskin) into
`me@<XLII_DOMAIN>`:

```bash
docker compose -f deploy/compose/compose.yaml exec prosody cat /secrets/me.password
```

Message `daemon@<XLII_DOMAIN>`. Pin your phone's device the first time
(`xlii daemon pair` inside the node: `docker compose … exec xlii xlii daemon pair`).
The daemon answers only `me@`; extra JIDs you allow later are guests.

## What lives where

| Volume | Holds |
|---|---|
| `xlii-data` | the node's config, vault, sessions, memory (`/data`) |
| `prosody-data` | accounts, OMEMO keys, message archive |
| `secrets` | the generated account passwords (the node reads only its own) |
| `caddy-data` | certificates |

The node's admin secret (for `/admin unlock` in a REPL inside the node) is
`/data/state/admin-secret`; set `XLII_ADMIN_SECRET` in `.env` to choose it.
`docker compose down` keeps everything; `down -v` evaporates the body.

## Honest limits

The host can read every volume — a container is a portability rung, not a
sovereignty one. This kit runs the daemon (phone ↔ agent); the public web
page (`xlii serve --public`) and the tailnet glass are separate faces you add
when you want them.
