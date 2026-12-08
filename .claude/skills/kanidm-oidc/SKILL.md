---
name: kanidm-oidc
description: Put an app behind Kanidm (idm.wibrow.dev) - register the OAuth2 client, store its secret in Infisical, wire the app's native OIDC or an Envoy Gateway SecurityPolicy, and debug logins (InvalidState, invalid credentials, login loops, duplicate users). Use when the user says "add kanidm to X", "implement SSO/OIDC for X", "X auth is broken", "I get invalid credentials", "login loop", or asks about Kanidm clients, groups, or session length.
argument-hint: <app name>
---

# Kanidm OIDC

Kanidm runs at `kubernetes/apps/pitower/security/kanidm/` with no operator: OAuth2 clients, people and groups live only in Kanidm and are managed with the local `kanidm` CLI, not git.

Check you're logged in first: `just kanidm ls`. If it prints nothing, ask the user to run `! kanidm login -D idm_admin -H https://idm.wibrow.dev`.

## 1. Pick the pattern

1. **App-native OIDC** (preferred): the app has OIDC/OAuth2 settings. Users get a real account in the app.
2. **Gateway OIDC**: the app has no auth or no OIDC. An Envoy `SecurityPolicy` on its HTTPRoute does the login (model: `kubernetes/apps/pitower/selfhosted/homepage/securitypolicy.yaml`). This gates access only; the app sees no user.
3. **LDAP**: the app only speaks LDAP (Jellyfin). LDAPS on `kanidm.security.svc.cluster.local:3636`, base DN `dc=idm,dc=wibrow,dc=dev`, bind DN `dn=token` with a service-account API token. The service account needs `idm_unix_authentication_read` and `idm_people_pii_read`, and each user must be POSIX (`kanidm person posix set <user>`).
4. **API keys** for CLI-only clients with no browser (atuin): Envoy `apiKeyAuth` with a Kanidm service-account token as the key (`selfhosted/atuin/securitypolicy.yaml`).

## 2. Register the client

```sh
just kanidm oidc-client <client> https://<app>.wibrow.dev [<callback>] [<group>]
kanidm system oauth2 disable-consent-prompt <client>
kanidm system oauth2 prefer-short-username <client>
just kanidm oidc-secret <client> /<category>/<app> <SECRET_KEY>
```

- The recipe creates a confidential client, adds the redirect URL, maps `<group>` (default `app_access`) to `openid profile email`, and sets a 30-day refresh token.
- The callback defaults to `<url>/oauth2/callback`, which is the gateway pattern's path. For native OIDC pass the app's own callback; find it in the app's docs or source, don't guess. Strict redirect matching is on, so it must match exactly. Add more with `kanidm system oauth2 add-redirect-url`.
- Admins: `admins` group. To send group membership, also map the `groups` scope: `kanidm system oauth2 update-scope-map <client> app_access openid profile email groups`.
- A role claim for apps that read one: `kanidm system oauth2 update-claim-map <client> <claim> admins admin`, and again for `app_access` with `user` (immich does this).
- Public client (no secret, PKCE only; for MCP clients and SPAs): `kanidm system oauth2 create-public`.

## 3. Wire the app

Kanidm has a **separate issuer per client**. Bare `https://idm.wibrow.dev` 404s on discovery.

| Setting | Value |
|---|---|
| issuer / discovery | `https://idm.wibrow.dev/oauth2/openid/<client>` (+ `/.well-known/openid-configuration`) |
| authorize | `https://idm.wibrow.dev/ui/oauth2` |
| token | `https://idm.wibrow.dev/oauth2/token` |
| userinfo | `https://idm.wibrow.dev/oauth2/openid/<client>/userinfo` |
| client id | `<client>` |
| scopes | `openid profile email` (+ `groups`) |
| groups claim | SPN form: `admins@idm.wibrow.dev`, `app_access@idm.wibrow.dev` |
| signing | ES256 |

- Client secret: from the Infisical key you just wrote, via the app's `ExternalSecret` (`/<category>/<app>/<SECRET_KEY>`). Add `reloader.stakater.com/auto: "true"` to the controller.
- Turn on PKCE (S256) in the app if it has a toggle (open-webui `OAUTH_CODE_CHALLENGE_METHOD: S256`, litellm `GENERIC_CLIENT_USE_PKCE: "true"`).
- If the app's only OAuth config is its admin UI (Immich), render a config file from an `ExternalSecret` template and mount it, so it stays in git.
- Gateway pattern: copy the homepage `SecurityPolicy` (keep `mergeType: StrategicMerge` so the CrowdSec bouncer stays), point `targetRefs` at the app's HTTPRoute and put the secret in a Secret with key `client-secret`.

Then ship: commit to `main` with explicit paths, push, and wait for `kubectl --context=admin@pitower -n argocd get applications.argoproj.io pitower-<category>-<app>` to show Synced and Healthy.

## 4. Verify

```sh
curl -s https://idm.wibrow.dev/oauth2/openid/<client>/.well-known/openid-configuration | jq '{issuer, id_token_signing_alg_values_supported}'
curl -s -o /dev/null -w '%{redirect_url}\n' https://<app>.wibrow.dev/<login path>   # should contain code_challenge
```

Then ask the user to log in. Before they do, check how the app links an OIDC login to an existing account (next section): a first login that creates a duplicate user is harder to undo.

## Failure modes

| Symptom | Cause | Fix |
|---|---|---|
| `InvalidState` page on idm.wibrow.dev, app logs clean | Kanidm enforces PKCE on every client and the app didn't send `code_challenge` | Enable PKCE in the app. Only if it has none: `kanidm system oauth2 warning-insecure-client-disable-pkce <client>` |
| 404 on discovery | Issuer set to bare `idm.wibrow.dev` | Use `/oauth2/openid/<client>` |
| Login loop, or `unsupported algorithm ... got "ES256"` | Client only accepts RS256 (kube-apiserver, older libraries) | Set ES256 in the app if possible, else `kanidm system oauth2 warning-enable-legacy-crypto <client>` and log out fully |
| App says "invalid credentials" but Kanidm's `/oauth2/token` returned 200 | App matched the login to an existing user by email or sub and failed (Mealie: `UNIQUE constraint failed: users.username`) | Read the app's pod logs. Make the stored email equal the Kanidm `mail`, or relink the stored sub |
| Duplicate user after first login | App links accounts by email and the emails differ | Update the app user's email to the person's Kanidm mail before first login |
| `redirect_uri` error | Strict redirect: URL differs in path, trailing slash or scheme | `kanidm system oauth2 get <client>` and add the exact URL |
| Groups missing | `groups` scope not mapped, or app expects bare names | Map `groups`; use the SPN form in the app's admin/allowed lists |
| `email` claim empty | Person has no mail | `kanidm person update <user> -m <address>` |

When a person's Kanidm `mail` changes, every app that matches on email (Mealie, Immich, ...) needs its stored address updated in the same change. Apps that store the subject (Paperless allauth `socialaccount_socialaccount.uid`, Miniflux `users.openid_connect_id`, Ghostfolio `"User"."thirdPartyId"`) need the sub updated when moving from another IdP; get it with `kanidm person get <user>` (`uuid`).
