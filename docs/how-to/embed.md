---
title: "Embed a report in your own web application"
description: "Embed a yamlboard report or dashboard in another web application, Angular for example: its readers do not sign in again, and see the rows their rights and row-level security allow."
---

# Embed in your application

Your application shows a report or a dashboard in a frame. Its readers do not sign in again: your server says who they are
with a short-lived signed token, and `access.yml` decides what each one sees, [rights](../concepts/sign-in.md) and
[row-level security](../concepts/row-level-security.md) included.

!!! note
    Tested in Chromium, over plain HTTP and behind an HTTPS proxy (Traefik, a self-signed certificate, two replicas), all on
    one machine. **Not tried**: Firefox, Safari, mobile browsers. The Angular component ran on Angular 22.

## Try it

```bash
pip install "yamlboard[auth]"
python examples/embedding/portal.py &       # an application of one page, which writes its public key for the board
yamlboard run examples/embedding/reports --server.address 127.0.0.1 --server.port 8501
```

Open `http://localhost:4200`: Ana sees the North, Bob the South and the East.
[`examples/embedding/`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/embedding) has these files.

## 1. In `access.yml`

```yaml
embed:
  - issuer: https://portal.example.com       # your application's name in the token, `iss`
    audience: https://reports.example.com    # this board's name in the token, `aud`: another for each board
    origins: [https://portal.example.com]    # the sites that may show the board in a frame
    keys: portal-keys.json                   # your application's public keys, beside this file
    domains: [example.com]                   # the emails your application may vouch for
rights:
  managers: {emails: [bob@example.com]}
reader:
  regions:
    - {values: [North], emails: [ana@example.com]}
```

Restart the board: with `embed`, it starts another way, to send the header that limits who may frame it. `yamlboard validate`
checks the file and the keys.

`allow`, `rights` and `reader` work as with a sign-in, by email and by domain. A token gives no group and no role: rights stay
in `access.yml`. With `providers` too, people can also sign in on the board itself; without, it opens in your application only.

Two things `access.yml` does not do for a frame:

- `tenants` does not limit its readers: a token names no Microsoft tenant. `domains` does; for fewer people, add `allow`.
- The frame's address does not limit what its reader may open. Someone can write another report's id in it, and sees that report
  unless its [`rights`](../concepts/sign-in.md) say otherwise: give `rights` to each report that is not for everyone.

**Whoever has your application's private key can read as anyone in `domains`.** Keep that list short.

## 2. A route on your server

It answers `POST /api/board-token` with a token for the reader **of its own session**, signed with a key that never leaves the
server:

```python
@app.post("/api/board-token")
def board_token(request):
    if request.headers.get("Origin") != "https://portal.example.com":   # another site, with your reader's cookie
        return 403
    user = signed_in_user(request)                                      # your session, never the request's body
    if user is None:
        return 401
    now = int(time.time())
    return {"token": jwt.encode(
        {"alg": "ES256", "typ": "yamlboard-embed+jwt", "kid": KEY_ID},
        {"iss": "https://portal.example.com", "aud": "https://reports.example.com",
         "sub": str(user.id), "email": user.email, "name": user.name,
         "nonce": request.json["nonce"], "iat": now, "exp": now + 300},
        PRIVATE_KEY)}
```

- Every line above matters. Without the check of `Origin`, or with an `Access-Control-Allow-Origin` for other sites, someone
  else's page can have your reader's token.
- `sub` is what tells two people apart: an id that never passes to someone else.
- `ES256` (P-256) or `RS256` (2,048 bits or more). `exp` is 5 minutes after `iat` at most. Your clock may be 30 seconds ahead,
  not more.

The file of `keys` is a JWK Set of public keys, each with its `kid`. With Python's joserfc:

```python
key = ECKey.generate_key("P-256", {"kid": "2026-12"}, private=True)
json.dumps({"keys": [key.as_dict(private=False)]})     # portal-keys.json; the private key goes in your secrets
```

To change it: put the new key beside the old one, sign with the new one, remove the old one after 5 minutes. On several replicas,
let each have the file before you sign with the new key. To shut everyone out, remove the key: open pages empty within 5 minutes.

## 3. A frame in your page

| Address | Shows |
|---|---|
| `https://reports.example.com/embed?report=sales` | The report with the **id** `sales` |
| `https://reports.example.com/embed-dashboard?dashboard=Regions` | The dashboard with that name in the board's list |

Write the address as above, after the board's `--server.baseUrlPath` if it has one: no other may be shown in a frame. A proxy in front of the board must pass the address as the browser sent it, not decoded.

The board sends your page `{type: "yamlboard:token-request", nonce}` when it opens and halfway through each token. Your page
asks its server, and answers `{type: "yamlboard:token", nonce, token}`, or `{type: "yamlboard:end"}` when the reader is signed
out, which empties the frame at once.
[`board-embed.component.ts`](https://github.com/JeanMichelDurand/yamlboard/blob/main/examples/embedding/board-embed.component.ts)
does it in Angular, 40 lines to copy:

```html
<board-embed board="https://reports.example.com" report="sales" style="display: block; height: 80vh" />
```

`portal.py` has the same in plain JavaScript. Check `origin` and `source` of each message, as both do, and never put a token in
an address.

## What the reader sees

The report alone, with its parameters, filters, chart choices and downloads (its `formats`, the
[HTML page](export.md#an-html-file) included). No menu, no *Advanced mode*, no
saved view, no dashboard editor. Nothing of what they choose is kept, on the board, in the browser or in the frame's address:
the frame opens each time as the report's file says. Its address can add filters, periods and parameters, written as in
[a link to a view](share-a-link.md).

[A value linked to another report](link-reports.md) opens it in the same frame, for a reader who may; others see a plain value.
The address the link opens in the frame has the value clicked, so the board's proxy can log it: do not link on a secret.

| Case | The frame shows |
|---|---|
| The page is not in your application, or nobody is signed in there | "This page opens inside its application" |
| A report that does not exist, or that this reader may not see | The same sentence for both |
| Three bad tokens in a row | "The application did not prove who you are"; the log says why |
| The reader signs out, or no new token comes | Empties at the next renewal, at the token's end at the latest |

After a token's end the server refuses every query and every download, whatever the browser does. A file already made stays
at its address, which only its reader was given, until the page empties, or for about two minutes after the tab is closed.

## Put both under one domain

`portal.example.com` and `reports.example.com` are one site for a browser; two unrelated domains are not. On two sites,
a browser does not send the cookie that keeps a reader on one replica (`SameSite=Lax` in our [Kubernetes
example](kubernetes.md)), so on several replicas **some downloads answer 404**, and a reconnection can lose the page: 4
of 12 requests for a file did, on two replicas (2026-12-30). On one site it is sent. If they must stay on two sites,
give that cookie `SameSite=None` and `Secure`: none of 12 failed, in Chromium with its default settings. A browser that
blocks third-party cookies does not send it either.

The board's sign-in cookie then reaches the frame too. It counts for nothing there: only the token does.

## The log

Each accepted token is a line with the application, `sub` and the email; each refused one, the reason. The token is never
written. Queries are logged with their reader, as after a sign-in.

With an [audit trail](audit-trail.md), a frame's readers are on it like the others: their sign-in, what they read and export, and
what they are refused. A bad token is a `sign_in` `refused`, with no name. Leaving your application writes no `sign_out`.
[Metrics](metrics.md) count frames too, and a [theme](theme.md) gives them its colours, without the logo and the title.

Dashboards by email and alerts that readers set need a sign-in on the board itself: someone known by your application alone has
neither.
