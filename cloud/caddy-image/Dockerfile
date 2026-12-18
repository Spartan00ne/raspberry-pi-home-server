# Caddy mit DNS-Plugin für Cloudflare (ADR 0004). Das offizielle Image kann
# keine DNS-Challenge, und der Cloud-Speicher ist aus dem Internet nicht
# erreichbar, also auch nicht für die HTTP-Challenge von Let's Encrypt.
#
# Die CI baut das Image für arm64 und pusht es nach GHCR. Der Tag ist der
# Tree-Hash dieses Verzeichnisses (tree-<hash>, siehe scripts/cloud-stack und
# den Job "Caddy-Image bauen" in .github/workflows/ci.yml). Jede Änderung hier
# ergibt also ein neues Image, sonst bleibt es dasselbe.
FROM caddy:2.11.9-builder AS builder

# Versionen gepinnt: tags von github.com/caddy-dns/cloudflare
RUN xcaddy build --with github.com/caddy-dns/cloudflare@v0.2.4

FROM caddy:2.11.9

COPY --from=builder /usr/bin/caddy /usr/bin/caddy
