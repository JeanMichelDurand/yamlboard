"""One module per channel type (email, Slack, Teams), each registering a ``channels.Channel``: import it here."""

from yamlboard.senders import mail, slack, teams  # noqa: F401 — each registers its type
