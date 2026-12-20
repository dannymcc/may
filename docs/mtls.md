# Mutual TLS for self-hosted May

Mutual TLS (mTLS) adds a device certificate check before May's login page. A client must present a certificate issued by your client CA, then sign in to May normally. API keys and garage permissions still apply. May does not treat certificate headers as a login.

The optional [Caddy stack](../deploy/mtls/compose.yml) requires and verifies client certificates for **every HTTPS route**, including the API, calendar feeds, static files and `/health`. The May container has no published host port. Caddy handles public HTTPS certificates automatically; the CA used to admit clients is separate.

## Set up the proxy

Use this standalone stack from a checkout of May:

```bash
cd deploy/mtls
cp .env.example .env
openssl rand -hex 32
```

Set `SECRET_KEY` in `.env` to the generated value and `MAY_DOMAIN` to your domain, such as `may.example.com`. Point its DNS to your server and allow ports 80 and 443 to reach Caddy. Port 80 serves the HTTPS redirect and certificate validation, not May's application routes.

Copy **only your client CA's public certificate** to `deploy/mtls/client-ca.pem`. Keep the CA's private key off the server. Missing or invalid CA files prevent the gate from starting.

```bash
docker compose config --quiet
docker compose run --rm --no-deps caddy caddy validate --config /etc/caddy/Caddyfile
docker compose up -d
```

This Compose file replaces the normal installation stack; do not combine it with the root Compose file, whose published port would provide a direct route around mTLS. Remove any older public May listener, secondary proxy route or tunnel that exposes the backend. May still needs outbound access for integrations, so the backend network permits egress.

For an existing installation, back up your data, stop its May container and set `MAY_DATA_VOLUME` to the existing data volume's name before starting this stack. Never run two May instances against the same SQLite volume. Bind-mounted installations can instead adapt the `may_data` mount to their existing data directory.

## Issue a certificate for each device

Use an existing PKI if you have one. The following OpenSSL example creates a separate, encrypted client CA and a short-lived device certificate. Run it in a private directory on your certificate-management machine, outside the repository. OpenSSL prompts for the CA key's passphrase.

```bash
umask 077
openssl genrsa -aes256 -out client-ca.key 3072
openssl req -new -x509 -key client-ca.key -sha256 -days 3650 \
  -out client-ca.pem -subj '/CN=May client CA' \
  -addext 'basicConstraints=critical,CA:TRUE' \
  -addext 'keyUsage=critical,keyCertSign,cRLSign'

openssl genrsa -out device.key 2048
openssl req -new -key device.key -out device.csr -subj '/CN=May personal device'
cat > device.ext <<'EXT'
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=clientAuth
EXT
openssl x509 -req -in device.csr -CA client-ca.pem -CAkey client-ca.key \
  -CAcreateserial -out device.pem -days 30 -sha256 -extfile device.ext
openssl pkcs12 -export -out may-device.p12 -inkey device.key \
  -in device.pem -certfile client-ca.pem
```

Choose an export password for the `.p12` file. Import it into your device's or browser's client-certificate store, then open May and select the certificate when prompted. Keep each device's private key and export file private. Use a separate certificate per device and renew before expiry.

This basic CA trust setup does not implement individual client-certificate revocation checks. For an incident, replacing the trusted client CA and reissuing certificates removes access for all certificates from the old CA. Use your PKI's revocation-capable verification policy if you need individual revocation; short validity limits the lifetime of a lost device certificate.

## Check the gate

These commands keep normal server-certificate verification enabled. Use your server CA with `--cacert` if you manage private HTTPS certificates.

```bash
# Must fail before an HTTP response from May:
curl --fail https://may.example.com/health

# Must return May's healthy response:
curl --fail --cert device.pem --key device.key https://may.example.com/health
```

Also test a certificate from a different CA: it must fail. A valid device certificate permits access to the login page, not access to another user's records.

May's `SESSION_COOKIE_SECURE=true` setting enables the Secure flag on session and remember-me cookies. This stack sets it automatically. If you also use OIDC, configure its exact HTTPS `OIDC_REDIRECT_URI` as described in the [user guide](guide.md#configuration).

Browsers, API clients, Home Assistant clients and calendar subscribers all need client-certificate support when accessing this hostname. A CDN or another TLS-terminating proxy in front of Caddy changes which client Caddy authenticates; use a direct or TLS-passthrough connection for per-device certificates.

## Adapt an existing reverse proxy

The supplied [Caddyfile](../deploy/mtls/Caddyfile) can also be used with an existing Caddy installation. Provide `MAY_DOMAIN`, `MAY_CLIENT_CA_FILE` and `MAY_UPSTREAM`. For your own server certificate, set **both** `MAY_TLS_CERT_FILE` and `MAY_TLS_KEY_FILE` to paths readable by Caddy; otherwise leave both unset for automatic HTTPS. The bundled Compose stack uses automatic HTTPS.

Keep `mode require_and_verify`, provide a dedicated client CA trust pool, and keep the May backend reachable only from the proxy. The same arrangement works with another proxy that verifies client certificates at its HTTPS listener. No May certificate-header authentication mode is needed.

See the [Caddy TLS documentation](https://caddyserver.com/docs/caddyfile/directives/tls) for client-authentication settings and trust pools.

## Run the integration checks

The tests use disposable local certificates and the actual supplied Caddyfile to exercise May through TLS:

```bash
MAY_TEST_CADDY=/path/to/caddy .venv/bin/pytest tests/test_mtls.py -q
```

They check trusted access, rejection of missing/untrusted/wrong-purpose certificates, forged-header rejection, HTTPS-only cookies, and May's independent login requirement. GitHub Actions runs these checks with the official Caddy Docker distribution.
