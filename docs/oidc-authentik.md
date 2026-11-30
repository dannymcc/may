# Sign in with Authentik (OpenID Connect)

May can hand sign-in to any OpenID Connect provider. These steps use
Authentik, but Authelia, Keycloak, Pocket ID and Zitadel work the same way.
Password sign-in keeps working unless you switch it off.

## 1. In Authentik

1. **Applications → Applications → Create with provider**.
2. Application: name `May`, slug `may` (the slug becomes part of the issuer URL).
3. Provider type: **OAuth2/OpenID Connect**.
   - Client type: **Confidential**.
   - Redirect URI (strict): `https://may.example.com/auth/oidc/callback`
     (your public May address, followed by `/auth/oidc/callback`).
   - Signing key: pick a certificate, e.g. `authentik Self-signed Certificate`.
     (May also accepts tokens with no signing key, which are signed with the client secret.)
   - Scopes: keep `openid`, `email` and `profile`. `profile` carries the `groups` claim.
4. Copy the **Client ID** and **Client Secret**.
5. Optional: under the application's **Policy / Group / User Bindings**, bind
   a group (e.g. `may-users`) so only its members can open May at all.

### Linking existing May accounts (email_verified)

May links an Authentik login to an existing May account when the email
addresses match, but only if Authentik says the address is verified. Since
Authentik 2025.10, the default `email` scope always sends
`email_verified: false`, so linking is refused by default. Choose one:

- **Recommended:** create a scope mapping under **Customization → Property
  Mappings → Create → Scope Mapping**, with scope name `email`:

  ```python
  return {
      "email": request.user.email,
      "email_verified": True,
  }
  ```

  In the provider's scopes, swap the default `email` mapping for this one.
  Only do this if users cannot change their own email address in Authentik
  without it being checked.
- **Or** set `OIDC_TRUST_EMAIL=true` in May. Same trade-off, decided on May's side.

Before your first SSO sign-in, check that the email on each May account
(Settings → Profile) matches that person's email in Authentik. After the
first sign-in, the account is linked to the Authentik user id (`sub`), so
changing an email later does not break the link.

## 2. In May

Add to your `.env` or compose `environment:`:

```env
OIDC_ENABLED=true
OIDC_PROVIDER_NAME=Authentik
OIDC_ISSUER=https://auth.example.com/application/o/may/
OIDC_CLIENT_ID=...
OIDC_CLIENT_SECRET=...
# May is behind a reverse proxy, so it needs its public https:// address:
TRUST_PROXY_HEADERS=true
```

Restart the container. The login page now has a **Sign in with Authentik** button.

### Every setting

| Variable | Default | What it does |
|---|---|---|
| `OIDC_ENABLED` | `false` | Turns SSO on. |
| `OIDC_PROVIDER_NAME` | `Authentik` | Name shown on the button. |
| `OIDC_ISSUER` | – | Issuer URL. In Authentik it is `https://<host>/application/o/<slug>/`, trailing slash included. |
| `OIDC_CLIENT_ID` / `OIDC_CLIENT_SECRET` | – | From the provider. |
| `OIDC_SCOPES` | `openid email profile` | Scopes to request. |
| `OIDC_REDIRECT_URI` | worked out | Set it to force the callback URL, e.g. if the proxy headers can't be trusted. |
| `TRUST_PROXY_HEADERS` | `false` | Use `X-Forwarded-Proto/Host` from one reverse proxy. Needed behind Caddy/NPM/Traefik. |
| `OIDC_AUTO_CREATE` | `true` | Create a May account the first time an unknown person signs in. |
| `OIDC_TRUST_EMAIL` | `false` | Link by email even when `email_verified` is false (see above). |
| `OIDC_LINK_BY_USERNAME` | `false` | Also link to an unlinked account with the same username. Only use it if usernames match on both sides. |
| `OIDC_DEFAULT_ROLE` | `editor` | Role for new accounts: `editor`, `contributor` (fuel & charging only) or `viewer`. |
| `OIDC_ROLE_GROUPS` | – | Group → role, e.g. `may-family=contributor,may-guests=viewer`. Applied at every sign-in. |
| `OIDC_ADMIN_GROUP` | – | Members are May admins, and non-members lose admin. The last admin is never demoted. |
| `OIDC_REQUIRED_GROUP` | – | Refuse anyone not in this group. |
| `OIDC_GROUPS_CLAIM` | `groups` | Claim holding group names. |
| `OIDC_AUTO_REDIRECT` | `false` | Opening May sends you straight to Authentik. `/auth/login?local=1` still shows the form. |
| `OIDC_DISABLE_PASSWORD_LOGIN` | `false` | Hide the password form and registration. The REST API, Home Assistant and calendar feeds keep using API keys. |
| `OIDC_LOGOUT_FROM_PROVIDER` | `true` | Logging out of May also ends the Authentik session. |
| `OIDC_REMEMBER_ME` | `true` | Keep SSO sign-ins signed in across browser restarts. |
| `OIDC_VERIFY_TLS` | `true` | Set to `false` only for a self-signed Authentik on your LAN. |

## Troubleshooting

- **"Single sign-on failed. Check the server log."** Run `docker logs may` and look for the line starting `OIDC:`.
- **Redirect URI error in Authentik:** the URL May sent doesn't exactly match the
  one in the provider. Set `TRUST_PROXY_HEADERS=true`, or set `OIDC_REDIRECT_URI` explicitly.
- **"An account with this email already exists, but ... not verified"**: see *Linking existing May accounts* above.
- **Locked out:** remove `OIDC_DISABLE_PASSWORD_LOGIN` and restart, or go to `/auth/login?local=1`.
