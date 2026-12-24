"""Email, over SMTP, in plain text: nothing from the database or the report is read as markup."""

from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from typing import Literal

from pydantic import field_validator, model_validator

from yamlboard.channels import Channel, Message, register
from yamlboard.senders import _common

_PORTS = {"starttls": 587, "ssl": 465, "none": 25}


@register("email")
class Email(Channel):
    host: str
    to: list[str]
    sender: str
    port: int | None = None  # the usual one of `security`
    security: Literal["starttls", "ssl", "none"] = "starttls"
    user: str = ""
    password: str = ""

    @field_validator("to", mode="before")
    @classmethod
    def _addresses(cls, value: object) -> object:
        """A list, or one text of addresses separated by commas, as an environment variable holds them."""
        if isinstance(value, str):
            value = [x.strip() for x in value.split(",") if x.strip()]
        if value == []:
            raise ValueError("needs at least one address")
        return value

    @model_validator(mode="after")
    def _login(self) -> Email:
        if bool(self.user) != bool(self.password):
            raise ValueError("`user` and `password` go together")
        if self.password and self.security == "none":
            raise ValueError("a password is not sent with `security: none`")
        return self

    def send(self, message: Message) -> None:
        mail = EmailMessage()
        mail["Subject"] = " ".join(message.subject().split())  # a header holds no line break
        mail["From"] = self.sender
        mail["To"] = ", ".join(self.to)
        mail.set_content(message.text() + "\n")
        port = self.port or _PORTS[self.security]
        if self.security == "ssl":
            server = smtplib.SMTP_SSL(self.host, port, timeout=_common.TIMEOUT, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(self.host, port, timeout=_common.TIMEOUT)
        with server:
            if self.security == "starttls":
                server.starttls(context=ssl.create_default_context())  # raises when the server has none
            if self.user:
                server.login(self.user, self.password)
            refused = server.send_message(mail)
        if refused:  # the others have it, but not everyone who should
            raise RuntimeError(f"the server refused {', '.join(sorted(refused))}")
