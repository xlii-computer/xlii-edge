-- xlii fabric: one VirtualHost, the owner's phone (me@) and the node (daemon@).
-- The domain comes from XLII_DOMAIN; certificates are Caddy's (see compose.yaml).
local domain = os.getenv("XLII_DOMAIN") or "xlii.localhost"

admins = { }
plugin_paths = { }
modules_enabled = {
  "roster"; "saslauth"; "tls"; "dialback"; "disco"; "carbons"; "pep";
  "private"; "blocklist"; "vcard4"; "vcard_legacy"; "version"; "uptime";
  "time"; "ping"; "register"; "mam"; "csi_simple"; "smacks";
}
modules_disabled = { }
allow_registration = false            -- accounts are made by the entrypoint only
c2s_require_encryption = true
s2s_require_encryption = true
s2s_secure_auth = false
authentication = "internal_hashed"
archive_expires_after = "1w"
storage = "internal"
pidfile = "/var/run/prosody/prosody.pid"
log = { info = "*console" }
http_ports = { 5280 }
http_interfaces = { "*" }
https_ports = { }
certificates = "/certs"

VirtualHost (domain)

Component ("upload." .. domain) "http_file_share"
  http_file_share_size_limit = 50*1024*1024
  http_external_url = "https://upload." .. domain .. "/"
