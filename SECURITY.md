# Security policy

## Reporting a vulnerability

Please [report it privately](https://github.com/dannymcc/may/security/advisories/new)
using GitHub's private vulnerability reporting. You can also find the form under
**Report a vulnerability** on the repository's Security tab. Include:

- The May version or image tag and the affected feature.
- A short description of the suspected impact and any required permissions.
- A minimal reproduction using a disposable local instance and synthetic data.

Do not include passwords, API keys, access tokens, private instance URLs,
personal information or production data, even in a private report.

If you cannot use the private form, [open a GitHub issue](https://github.com/dannymcc/may/issues/new)
with a title beginning with **Security:**. **GitHub issues are public**, so keep
it high-level and leave out exploit steps. Do not send reports to personal
contact addresses.

## Supported versions

Security fixes target the latest stable release. Update to the latest patch
release before checking whether a problem remains. Older releases do not receive
separate security backports unless a release notice explicitly says otherwise.
Confirmed fixes and any required configuration changes are documented in
[releases](https://github.com/dannymcc/may/releases) and [CHANGELOG.md](CHANGELOG.md).

## Notification destinations

User-configured ntfy and webhook destinations are restricted to public HTTP(S)
addresses by default. DNS answers are checked before connecting, connections use
only those checked addresses, and HTTP redirects are not followed. Configure the
final receiver URL directly. These requests connect directly rather than using
`HTTP_PROXY` or `HTTPS_PROXY` environment settings.

An operator who deliberately uses a receiver on a private LAN can opt in with
`ALLOW_SELFHOSTED_WEBHOOK=1`. This applies to ntfy and webhooks, including names
that resolve to private addresses. Enable it only on an instance whose account
holders you trust: it permits users to send notifications into that network.
Loopback, link-local, multicast, unspecified and reserved destinations remain
blocked. ntfy access tokens still require HTTPS.

## Optional mutual TLS

The [mTLS deployment](docs/mtls.md) verifies client certificates at the reverse proxy before May receives requests. It publishes only the proxy and enables HTTPS-only session cookies. May still requires normal authentication and permissions; it does not trust client-certificate identity headers as credentials.
