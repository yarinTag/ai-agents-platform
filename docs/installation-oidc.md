# AI-61 local installation identity

Use OIDC Authorization Code with S256 PKCE and an internal public client. No
external licensing or vendor login is used by this path. The customer operates
the IdP, internal DNS, trusted clock, ingress, private CA and emergency identity
provider. No vendor support account is created. Never share an administrator
account with support.

## Installation

The operator must provision a same-origin HTTPS dashboard and API. Register the
dashboard origin with a trailing slash as the single redirect URI. Suppress query
strings, cookies, request bodies and authorization headers in logs at every proxy.
Configure the IdP to emit groups in signed ID tokens for the openid scope. Use
stable subject IDs, even after email or display name changes.

Create a protected JSON file using the fields of [Installation](../deploy/oidc_profile.py).

- installation_id, organization_id and positive revision identify the site, tenant
  and trust version. Use a new, strictly higher revision at every rotation.
- issuer, authorization_endpoint and token_endpoint must use one HTTPS authority.
  Set client_id, redirect_uri and address (fixed private IP). Token exchange uses
  the configured IP, TLS hostname and ca_pem only, without redirects or proxies.
- jwks is the approved public signing key set. Keep private material at the IdP.
  subjects maps exact IdP subject strings to distinct existing user IDs.
  required_group gates admission. Roles and department access come from current
  server records. No email linking, group elevation or automatic provisioning.
- Set PLATFORM_INSTALLATION_ID and PLATFORM_OIDC_PROFILE (absolute filename).
  The pilot chart additionally pins PLATFORM_OIDC_SHA256 to the raw file hash
  and PLATFORM_OIDC_TARGET to the private IPv4 address and port. Mount profile.json
  through oidc.profileSecret. Copy the reviewed oidc values into the independent
  inventory. Only API Pods receive this Secret and IdP egress rule.

For an existing initialized SQLite installation, use a trusted administration
host with the same storage authority environment as the application. Stop inbound
traffic before first enrollment. Record the operator and approval in change control.
The initial profile for a new organization must map exactly one subject to a new
administrator ID. No password is set.

```sh
python -m deploy.oidc_admin --database "$ABSOLUTE_DB" --operator "$OPERATOR" \
  --ticket "$CHANGE" --previous initial --first-admin "$SLUG" "$ORG_NAME" "$EMAIL"
```

Omit --first-admin to enroll existing users including an active administrator.
The command prints a digest of the validated profile. Keep it for the next
--previous argument. This digest differs from the raw file checksum used by Helm.
For the [PostgreSQL installation](architecture/postgres-installation-authority.md),
omit --database and --first-admin and use the existing migrated administrator
ID as --operator. Both paths check external backend selection. Never specify a
SQLite database to bypass PostgreSQL authority. Live enrollment remains a gate.

## Lifecycle and recovery

GET /api/v1/auth/oidc/status selects the sign-in mode. POST /api/v1/auth/oidc/start
returns the authorization URL and sets a three-minute Secure HttpOnly flow cookie.
The dashboard removes callback parameters and POSTs code and state to
/api/v1/auth/oidc/finish. A consumed state cannot be retried. No ID token is
returned to the dashboard. A successful session lasts at most 15 minutes and
never outlives the ID token or emergency window. Group changes take effect at
reauthentication. Disable the local account for immediate denial at the next
authenticated request. Separately revoke active attempts and monitor termination.

For key or CA rotation distribute the reviewed next profile, use the previous
activation digest and rerun the command without --first-admin. Reconcile every
replica against the new checksum. Old sessions and stale replicas fail closed.
The diagnostic /oidc-sso endpoints cannot configure installation trust. Missing
configuration after enrollment cannot restore password or API key access.

For emergency recovery obtain independent change approval and use a prearranged
internal recovery IdP. Map exactly one verified subject to an existing active
administrator. Activate the higher revision with --recovery and the prior digest.
Access expires after 900 seconds. Restore the primary profile at a higher revision
before expiry or repeat the offline approval procedure. Audit bootstrap, rotation,
recovery and successful login records. Local OS access and approval separation
are customer controls. Never use this path to reactivate disabled accounts.

Before acceptance test actual IdP login/logout, clock drift, key replacement,
failed TLS, revocation during work and recovery on an isolated installation.
Local tests cover signed tokens, browser challenge handling and transactional
state. They do not exercise a real IdP, browser or live cluster.
