---
title: "Pull production logs over SSH with yamlboard fetch"
description: "yamlboard fetch pulls the whole logs of a time window from VMs over SSH, once, keeps them 24 hours, and opens them in the dev app for analysis."
---

# Pull production logs

For a production bug, when the log platform samples or drops the INFO lines: pull the whole logs of a time window from
the VMs, once, and analyse them with the [dev app](../concepts/dev-app.md).

```bash
pip install "yamlboard[ssh]"   # paramiko
yamlboard fetch vm1 vm2 --path /var/log/myapp --pattern 'app.log*' \
    --from '2026-10-08 13:00' --to '2026-10-08 15:00' --dry-run     # what would be read: nothing pulled
yamlboard fetch vm1 vm2 --path /var/log/myapp --pattern 'app.log*' --from '2026-10-08 13:00' --to '2026-10-08 15:00'
yamlboard dev --file '~/yamlboard-cases/20261009-1012-vm1/*/*.log.gz'   # the command fetch prints
```

- **On the VM** nothing is installed and nothing is written: the VM's own `python3` (3.10 or later, standard library
  only) runs a script sent on stdin, under `nice -n 19` and `ionice -c3` where allowed. It opens only the files whose
  period overlaps the window and sends the entries in it back gzip-compressed.
- **Rotated logs**: the live `.log`, `.log.1`, `.log.2.gz`, `dateext` names, `delaycompress`, `copytruncate`: a file is
  known by its first bytes, whatever its name and compression.
- **Entries**: a line that starts with a timestamp, and the lines after it that do not (a stack trace), kept or left
  out whole. Timestamps recognised: ISO 8601, the access log's `[08/Oct/2026:14:02:11 +0200]`, JSON lines and
  syslog's; else give `--time-format` (strptime). A time without an offset is the VM's local time.
- **Window**: `--from` and `--to`, or `--last 2h` on the VM's clock, or `--all` (every file: on purpose only).
  `--grep REGEX` keeps the entries whose first line matches.
- **Login**: `[user@]host[:port]` or a `~/.ssh/config` alias; a key (`--key`, the agent, `~/.ssh`'s keys) or
  `--password`, typed at the prompt, never stored. The host must already be in `~/.ssh/known_hosts`: an unknown host
  is refused, never trusted on first use.
- **Limits**: `--max-bytes 2GB` for the whole case, `--timeout 30m` per pull. `--follow 60s` keeps pulling what is
  added until Ctrl+C; on the board, *Auto-refresh* shows it.
- **Cases** land in `~/yamlboard-cases/<name>/` (or `$YAMLBOARD_CASES`) with a `manifest.json`. A case is kept **24
  hours at most** (`--ttl` shortens it): production logs can hold personal data. Every `yamlboard` command deletes the
  expired cases first; `yamlboard cases` lists them, `--delete NAME` removes one.
