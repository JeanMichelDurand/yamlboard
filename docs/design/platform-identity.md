# The reader's identity on a hosting platform

Status: **not built**. Decided on 2026-12-30: the design below is the one to build, once someone can test it on a real Databricks or
Snowflake account. Until then the board ignores what the platform says of the reader, and, without
`access.yml`, everyone the platform lets in sees every report, except those with row-level security, which are not offered.

## The question

Databricks Apps and Snowpark Container Services sign people in before the board, and send it their name in a header:
`X-Forwarded-Email`, `Sf-Context-Current-User`. Could `access.yml` use it, rather than a second sign-in?

## The risk

These headers are text, with no signature. Whoever reaches the board's port without going through the platform's proxy can write
any name: another container, a service inside the same account, or anyone at all when the same configuration is started on an
ordinary server. They would get that person's rights and rows. Snowflake says itself not to trust its header on internal calls.

## Decisions

1. **The name in a header is never trusted**, not even with a setting that asks for it: the board cannot check that nothing else
   reaches its port.
2. **The platform's token is what counts.** The board asks the platform whose it is, so a forged name gives nothing.
   - Databricks sends the reader's token in `X-Forwarded-Access-Token` when the app has user authorization. The board asks the
     workspace who it belongs to.
   - Snowflake sends `Sf-Context-Current-User-Token` to a service with caller's rights (`executeAsCaller`). The board opens a
     connection with it and the service's own token, and reads `current_user()`.
3. **The host it asks is in the board's configuration**, never taken from the request.
4. **It is written in `access.yml`**, never detected. No token, or one that the platform refuses: no report.
5. **The token is not logged, stored or shown**, and serves for nothing else: queries still run with the datasource's account.
6. **Rights come from emails, domains or user names**: neither platform sends groups.
7. **These people have an issuer of their own**, so that the [storage](storage.md) does not take them for the accounts of an OpenID
   Connect provider.

## To find out on a real account

- Whether both headers reach the request that opens Streamlit's websocket, the one that `st.context.headers` shows.
- What a session does when its token expires while the page stays open, and when the reader changes account.
- Whether the board can check that the token was issued for this very app. A real token can be replayed: another app that received
  it could present it here. Without that check, this design is not enough.
- The least scope that lets the board ask Databricks who the reader is.
- Whether Snowflake's user name is enough, or the email must be read too, and with which privilege.
- The time that the check adds to the opening of a page: one call per session is the aim.
