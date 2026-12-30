---
title: "Sign-in and rights"
description: "Sign readers in to the yamlboard board with Microsoft Entra ID, Google or any OpenID Connect provider, and show each reader only the reports their account's roles, groups or domain allow."
---

# Sign-in and rights

Readers sign in with their work account, Microsoft Entra ID (Azure AD) or Google, and each sees only the reports
their account allows. Add `access.yml` (or `access.yaml`) next to the reports and install the `auth` extra
(`pip install "yamlboard[auth]"`; the executables and the Docker image have it). Without `access.yml`, nobody signs
in and every report shows to whoever reaches the board; a report naming `rights` then shows to everyone too, and
`yamlboard validate` and the sidebar warn about it.

```yaml
# reports/access.yml
providers:                 # each [auth.<name>] of secrets.toml, with its button's label
  microsoft: Microsoft
  google: Google
tenants: [00000000-0000-0000-0000-000000000000]   # Entra ID: only these tenants' accounts
allow:                     # who may open the board; left out, anyone the providers sign in
  domains: [example.com]
rights:                    # a report's `rights: [dba]` shows it only to the holders of dba
  dba:
    roles: [yamlboard.dba] # Entra ID app roles
    groups: [9a1c2f4e-0000-0000-0000-000000000000]  # Entra ID group object ids
    emails: [ana@example.com]
    domains: [ops.example.com]
```

To give each reader different rows of one report, see [Row-level security](row-level-security.md).

A report without `rights` shows to every reader the board lets in; one with `rights: [dba, finance]`, to the holders
of either. A dashboard drops the charts of reports the reader may not see, and one left with none is not listed. Use
`access.yml` or `access.yaml`, not both. `yamlboard validate` checks `access.yml`
and refuses a report naming a right it does not define. Every key: the [reference](../reference/report-yaml.md#accessyml).

## Tenants

`tenants` is required with a Microsoft Entra ID provider and with any `roles`: the board refuses to start without
it. Any organisation can register its own tenant and give its users an app role named `yamlboard.dba`, so app roles
and the Entra sign-in name count only from the tenants listed. `tenants` binds Entra ID only: Google and other
providers send no tenant, so with several providers, restrict who comes in with `allow` (`yamlboard validate`
warns when it is missing: any account the providers sign in may open the board).

## The providers

They go in `.streamlit/secrets.toml`, in the folder you start `yamlboard run` from:

```toml
[auth]
redirect_uri = "https://board.example.com/oauth2callback"   # the board's address + /oauth2callback
cookie_secret = "a long random string"                       # python -c "import secrets; print(secrets.token_hex(32))"

[auth.microsoft]
client_id = "..."
client_secret = "..."
server_metadata_url = "https://login.microsoftonline.com/<tenant id>/v2.0/.well-known/openid-configuration"

[auth.google]
client_id = "..."
client_secret = "..."
server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"
```

- **Microsoft Entra ID:** App registrations, New registration, single tenant, redirect URI (Web) = `redirect_uri`;
  Certificates & secrets for a client secret. For `roles`, create app roles and assign them in Enterprise
  applications. For `groups`, add a groups claim in Token configuration (past 200 groups Entra sends none: use app
  roles).
- **Google:** Google Cloud console, APIs & Services, Credentials, OAuth client ID (Web application). Google's ID
  token carries no groups: give rights by `emails` or `domains`.
- **Any OpenID Connect provider** (Okta, Auth0, Keycloak…): its `server_metadata_url`, and the `groups` claim if it
  sends one.

## From another application

An application that shows the board in a frame can say who its reader is, with `embed` in place of `providers`, or beside it:
[Embed in your application](../how-to/embed.md).

## What the board trusts

An email only when the provider vouches for it (`email_verified` on Google; on Entra ID the tenant's sign-in name,
`preferred_username`, never the free `email` claim). A broken `access.yml` or a provider missing from `secrets.toml`
stops the board: it never falls back to showing every report. So does an `access.yml` that disappears while the board runs, or a
reports folder it can no longer read: to open to everyone a board that had an `access.yml`, remove the file and restart the board.
The board cannot know of rules it has never seen: when the reports folder is filled after the start (a volume, a copy), put
`access.yml` in it first, or start the board once the folder is complete.
When a deployment changes who may see a report, replace the folder in one step (a link that is switched, as Kubernetes does for a
volume) or copy `access.yml` first: of files copied one by one, the board can read some before and some after.
The dev app and yamlboard lite have no sign-in.

A reader's ID token is read when they sign in and kept in Streamlit's sign-in cookie, valid 30 days (Streamlit 1.61 to 1.64). A change to
`access.yml` applies within a minute to every reader, together with the reports and dashboards of the folder; a change made in Entra ID (a group or an app role taken away)
applies only when the reader signs in again. To shut someone out at once, remove them through `access.yml`, or
change `cookie_secret` and restart the board: every reader signs in again.
