# The examples on Streamlit Community Cloud

A public demo of yamlboard on made-up data, on [Streamlit Community Cloud](https://streamlit.io/cloud), which runs Streamlit apps
from a GitHub repository for free. **We tried it on our own machine only**, in the way Streamlit's documentation describes. It has not been
deployed there yet.

| File | What it is |
|---|---|
| `streamlit_app.py` | The entry file: does what `yamlboard run` does before it starts the board |
| `requirements.txt` | yamlboard, pinned. It must stay beside the entry file: the `uv.lock` at the root of the repository is read otherwise |
| `.streamlit/config.toml` | The colours and options that `yamlboard run` sets |
| `reports/` | Four of the [examples](../reports/), copied as they were in the version pinned, and a dashboard. **The pin and these files move together** at each release: `tests/test_streamlit_cloud.py` compares them |

## Deploy it

You need admin rights on the repository, or your own fork of it.

1. On [share.streamlit.io](https://share.streamlit.io), *Create app*, then *Yup, I have an app*.
2. Repository: yours. Branch: `main`. Main file path: `examples/streamlit-cloud/streamlit_app.py`.
3. In *Advanced settings*, choose Python 3.13, then *Deploy*.

To serve your own reports, copy this folder into your repository and put them in `reports/`. Add your database's extra to
`requirements.txt`, as in `yamlboard[postgres]`. The passwords go in *Advanced settings*, *Secrets*, on lines before any
`[section]`: `datasources.yml` reads them as `${VAR}`.

## What does not work there

- **Everyone can read it.** These reports name no rights, and there is no `access.yml`. For your own data, set your [sign-in](../../docs/concepts/sign-in.md) first.
- **Nothing is kept.** The disk is lost when the app restarts, and the app sleeps after 12 hours without a visit. The run log is on that disk.
- **No command on a schedule**: no alerts, no dashboards by email. No `--edit`, no `--metrics`, no `access.yml` with `embed`.
- **Streamlit collects usage statistics.** `yamlboard run` turns that off; Community Cloud turns it on, and we cannot change it.
- The apps run in the United States. A database must accept connections from Streamlit's addresses.
- Memory is limited: Streamlit's documentation says 690 MB at least, 2.7 GB at most. The board on `examples/reports` took 389 MB after
  nine visits (Linux, Python 3.13, Streamlit 1.69, 2026-12-30).

For a board that your company relies on, use [Docker](../../docs/how-to/docker.md) or [Kubernetes](../../docs/how-to/kubernetes.md).
