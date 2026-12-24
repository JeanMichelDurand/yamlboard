# Embedding: a report in another application, its reader signed by that application

Status: proposed, 2026-12-24. Nothing here is in yamlboard. A prototype shows that it works:
[`prototypes/embedding/`](prototypes/embedding/README.md), outside `src/`. The names (`embed:`, message types) may change.

## Goal

A web application, Angular in the example, shows a report or a dashboard in a frame. Its readers do not sign in again:
the application says who they are, and `access.yml` decides what they see, rights and
[row-level security](row-level-security.md) included.

## How it works

1. The application's page opens the board in an iframe. The address names the report and nothing about the reader.
2. The board shows nothing. It makes a random number for this session, the nonce, and sends it to the page around it
   with `postMessage`, addressed to the listed applications only.
3. The page passes the nonce to its own server, which knows its signed-in reader and returns a signed token.
4. The page hands the token to the frame, with `postMessage` again. It reaches Python over the board's WebSocket.
5. The board checks the token, keeps the identity, drops the token, and opens the report.
6. Halfway through the token's life, the board asks for another, with a new nonce.

The application writes one server route and one component
([Angular](prototypes/embedding/angular/board-embed.component.ts)).

## The token

A JWT signed by the application's **server**. Its private key never reaches a browser, nor the board.

| Part | Rule |
|---|---|
| Algorithm | ES256 or RS256, fixed on the board, never read from the token. No shared secret (HS256): the board could then sign as the application. No unsigned token |
| `typ` | `yamlboard-embed+jwt`, so that another token signed with the same key is not accepted here |
| `kid` | Required: which of the application's keys signed |
| `iss`, `aud` | The application and the board, each compared exactly: a token for the test board does not open production |
| `nonce` | The one this session just made |
| `iat`, `exp` | Required, at most 5 minutes apart, 30 seconds of clock difference allowed. Both are choices, not measurements |
| `sub`, `email` | Required. The email must be in a domain this application may vouch for |
| `name` | Optional, for display |

Any other claim is dropped. This matters: `access.py` grants rights on `hd`, `groups` and `roles`, which it trusts from
an identity provider. An application must not obtain them by adding a claim.

**Keys and rotation.** The board reads the application's public keys from a JWK Set, a file beside `access.yml`, and
refuses a file holding a private key. To rotate: publish the new key beside the old, sign with the new one, remove the
old one after 5 minutes. To revoke, remove the key: no new token passes, and open sessions end within 5 minutes.

**Replay.** The nonce belongs to one session and is used once, whatever the answer. A copied token opens nothing
elsewhere. It needs no list of used tokens, so it also works with several replicas.

## In `access.yml`

```yaml
embed:
  - issuer: https://portal.example.com       # the token's `iss`
    audience: https://board.example.com      # the token's `aud`
    origins: [https://portal.example.com]    # who may frame the board and hand it a token
    keys: portal-keys.json                   # public keys only
    domains: [example.com]                   # the emails this application may vouch for
```

`allow`, `rights` and `reader` keep their meaning. `providers` becomes optional when `embed` is there. With both, a
direct visit signs in as today. The application is trusted for every email of its `domains`: whoever takes its key can
read as any of them. That is why the list is short and explicit.

## Keeping the token out of addresses and logs

It is never in a URL, a header, a cookie or browser storage. It travels in the answer to the application's own
request, two `postMessage` calls and a WebSocket frame. The board logs why a token was refused, never the token.

| Other way | Why not |
|---|---|
| `?token=…` | Stays in history, proxy logs, `Referer` and copied links |
| A cookie set by the board | In a frame from another site it needs `SameSite=None`, and browsers that block third-party cookies drop it. Streamlit's sign-in cookie is always `Lax` |
| A header added by a proxy (`server.trustedUserHeaders`) | Sound when one proxy fronts both. It needs that proxy, and a board reachable only through it |

## Browsers

- **Who may frame the board:** `Content-Security-Policy: frame-ancestors` with the `origins`. Streamlit sends no such
  header. `st.App`, present in 1.61 and 1.64, accepts a middleware that adds it.
- **Messages:** the board answers only its parent window, from a listed origin. The application's component checks the
  frame and its origin too.
- **Cookies and XSRF:** identity does not rest on a cookie, so another site cannot borrow it. Streamlit's XSRF cookie
  is `Lax`, so the browser does not send it from the frame, and every file upload is refused (403): "Open a saved
  view" and "Open a dashboard file" fail when the application is on another site. Proposed: hide them in a frame.
  `server.xsrfCookieSameSite = "none"` over HTTPS should allow them; not tried.
- **The application's route** must check its own session and refuse other origins, like any route that uses a cookie.
- **HTTPS** on both sides in production: the token is readable on the wire otherwise.

## Without a good token: refuse

| Case | The reader sees |
|---|---|
| Opened directly, no `providers` | "This board opens inside its application" |
| No session in the application | The same, and no report |
| Bad token | Nothing opens. After three, the board stops asking and says so. The reason is in the log |
| Bad token during a valid session | Nothing changes: the session runs to its own end |
| Good token, refused by `allow` | "Your account is not allowed here" |

## Sessions that outlive a token

The identity lasts as long as its token. If no new one comes, the board empties the page at `exp`. The server does not
rely on the browser for that: each query checks the end too, a cached one included, because a part of the page can
run again without passing through `gate`.

Each renewal reads `access.yml` again: a right withdrawn, or an email changed by the application, counts within one
renewal even if nobody touches the page. `board.py` reads missing rights as "no access control", so the real version
needs an explicit "refused" state: a query must not run between a refused renewal and the next pass through `gate`.

When the reader signs out of the application, the board empties at the next renewal: 2.5 minutes at most with 5-minute
tokens. The application can also send `yamlboard:end`, or remove the frame, for an immediate end. If another reader
signs in, the session ends before the new one starts. The real version must also clear the first reader's filters,
which the prototype keeps.

## What was checked

2026-12-24, one machine: Chrome 159 headless, Streamlit 1.64.0, Angular 22.3.4, joserfc 1.8.0, DuckDB, plain HTTP, the
application and the board on two different sites (`portal.test`, `board.test`).

| Check | Result |
|---|---|
| Ana sees North, Bob sees South and East, on the report and on a dashboard | Yes |
| A report behind a right: hidden from Ana by menu, address and dashboard; open to Bob | Yes |
| From the sign-in link to Ana's chart, both pages loading | 2.6 to 3.3 s (5 runs, other checks running beside) |
| Token in the addresses the board is opened with, the logs or the session state | None found |
| Tokens of 14 s, page left open for 18 s | Renewed, the page's queries not run again |
| `access.yml` changed while the page is open | Applied at the next renewal, a refusal too |
| Signed out of the application, tokens of 14 s | Emptied after 7 s |
| Application silent | Emptied at the token's end |
| Browser timers disabled, then a click after the end | The query is refused by the server |
| Another reader signs in, same tab | Their rows only |
| Token replayed in another session | Refused |
| Framed by a site not listed | Blocked by Chrome. Without the header: no report, and that site is not asked for a token |
| New key beside the old, then the old removed | Sign-in works at both steps |
| Local storage refused in the frame | The board opens |
| CSV download from the frame | Works |
| A saved view opened from disk in the frame | Fails: 403, see Browsers |
| 18 tests on tokens: wrong claim, key, type or algorithm, unsigned, public key used as a secret | Pass |

**Not assessed:** Firefox, Safari, mobile browsers; HTTPS; a reverse proxy; several replicas; Chrome with third-party
cookies really blocked (refused storage was simulated); three bad tokens in a row, and a bad one during a valid
session, in the browser; an iframe with `sandbox`; RS256 end to end; many readers at
once; Streamlit 1.61 beyond the presence of `st.App`.

## What the prototype taught us

- **The pages must be named before `gate`.** `app.py` calls `st.navigation` after it. A first run that stops to wait for
  a token then loses the page: `/dashboard` opened the Reports page.
- **An address holds a report's title, not its id.** `?report=regional_sales` opens the first report of the list, and
  renaming a report breaks every page embedding it. Embedding needs an address by id.
- **`embed=true` hides Streamlit's menu, not ours.** The logo, the sidebar and the Reports/Dashboards tabs stay.
- **Settings kept in the browser are per folder, not per reader** (`local_settings.py`). Two readers of one browser
  share them. They give no right, but show the other's filters: add the reader to the key, or keep nothing in a frame.
- **Streamlit posts its own messages to any parent page** (page title, state of the run). They held no token, but they
  are one more reason for `frame-ancestors`.

## To build

| Where | What |
|---|---|
| `access.py` | `embed`, its checks, and the identity made from a token |
| A new pure module | The token check, from the prototype's `embed_token.py` |
| `board.py` | `gate` with the component; the end checked by each query |
| `app.py`, `cli.py` | The pages before `gate`; `st.App` and the header |
| `pyproject.toml` | `joserfc` in the `auth` extra by name. It comes with Authlib today |
| `docs/` | A how-to with the Angular component and a server route |

## Decisions for the owner

1. **What an application may vouch for.** Proposed: the email only, within listed domains. Accepting its groups or
   roles saves a list of emails, but lets the application grant rights.
2. **Token life.** Proposed: 5 minutes at most. Shorter ends a session sooner after a sign-out, with more requests.
3. **Where keys come from.** Proposed: a file first. An HTTPS address makes rotation automatic, but the board then
   depends on the application being up.
4. **Framing when `embed` is absent.** Any site can frame a board today. Proposed: refuse other sites by default, with
   a line in the changelog, since it would break whoever frames a board now.
5. **What the frame shows.** Proposed: the report or dashboard alone, without logo, sidebar or tabs. The other choice
   is the whole board, for browsing.
6. **The Angular component.** Proposed: an example to copy. An npm package is one more thing to release and maintain.
7. **When.** In 1.8 with alerts and Plotly, or first in 1.9 as the roadmap allows.

## Out of scope

Streamlit in Snowflake, Databricks Apps, a token that limits its reader to one report (`rights` does it), and drawing
charts in the page without a frame.
