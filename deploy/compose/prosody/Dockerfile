# The fabric's XMPP server: Prosody 0.12 from Debian 12 (the official image
# stops at 0.11). OMEMO needs PEP (default); phones need MAM, carbons and
# file share (XEP-0363) for photos.
FROM debian:bookworm-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends prosody lua-unbound ca-certificates openssl \
 && rm -rf /var/lib/apt/lists/*
COPY prosody.cfg.lua /etc/prosody/prosody.cfg.lua
COPY entrypoint.sh /usr/local/bin/xlii-prosody-entrypoint
RUN chmod 0755 /usr/local/bin/xlii-prosody-entrypoint \
 && mkdir -p /var/run/prosody /secrets /certs \
 && chown prosody:prosody /var/run/prosody
EXPOSE 5222 5269 5280
ENTRYPOINT ["/usr/local/bin/xlii-prosody-entrypoint"]
