# Prototype: the board in an Angular application

Backs [the embedding design](../../embedding.md). Not a feature: it patches `yamlboard.board` from outside and is not
shipped, nor run by CI. Its readers and its host are invented, and its keys are made at each start in the work folder.

| File | What it is |
|---|---|
| `embed_token.py` | The token check, no Streamlit |
| `serve.py` | The board with its `gate` replaced, and the `frame-ancestors` header |
| `host.py` | The application's server: its sign-in (a link) and the route that signs a token |
| `angular/` | The Angular component and the page using it |
| `start.py` | Starts both |
| `test_embed_token.py`, `check_browser.py` | The checks the design page reports |

```bash
P=docs/design/prototypes/embedding
uv run python $P/start.py /some/work/folder    # needs npm; then http://portal.localhost:4200/login?as=ana (or bob)
uv run pytest $P
uv run --with playwright python $P/check_browser.py /some/work/folder build
uv run --with playwright python $P/check_browser.py /some/work/folder access   # then life, hostile, unframed
```
