"""Email, over SMTP. An alert is plain text: nothing from the database or the report is read as markup. A dashboard has an
HTML version too, which escapes every text (``dashboard_mail``)."""

from __future__ import annotations

import contextlib
import smtplib
import ssl
from email.message import EmailMessage
from typing import Literal

from pydantic import Field, field_validator, model_validator

from yamlboard.channels import AddressRefused, Channel, Domain, Message, People, address, register
from yamlboard.senders import _common


def _words(said: bytes | str) -> str:
    return " ".join((said.decode("utf-8", "replace") if isinstance(said, bytes) else said).split())[:200]


_PORTS = {"starttls": 587, "ssl": 465, "none": 25}


@register("email")
class Email(Channel):
    host: str
    to: list[str] = Field([])
    domains: list[Domain] = Field([])  # in place of `to`: the people an alert names (`send_to`), of these domains only
    max_people: int = People.model_fields["max_people"].default  # applied by `yamlboard alert`, over a run
    sign_in_days: int = People.model_fields["sign_in_days"].default  # applied where rights are computed (``mailings.rights``)
    sender: str
    reply_to: str = ""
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

    @field_validator("reply_to")
    @classmethod
    def _reply_to(cls, value: str) -> str:
        return address(value) if value else value

    @classmethod
    def key_problems(cls, keys: set[str]) -> list[str]:
        if {"to", "domains"} <= keys:
            return ["`to` and `domains` do not go together: name the recipients, or let an alert's `send_to` do it"]
        if not {"to", "domains"} & keys:
            return ["'to' is missing (or 'domains', for alerts with `send_to`)"]
        return [] if "domains" in keys else [f"`{k}` goes with `domains`" for k in ("max_people", "sign_in_days") if k in keys]

    @model_validator(mode="after")
    def _login(self) -> Email:
        if bool(self.user) != bool(self.password):
            raise ValueError("`user` and `password` go together")
        if self.password and self.security == "none":
            raise ValueError("a password is not sent with `security: none`")
        return self

    def _recipients(self, message: Message) -> list[str]:
        if bool(message.to) != bool(self.domains):
            raise ValueError("a channel with `domains` takes alerts with `send_to`, and only those")
        if not message.to:
            if not self.to:
                raise ValueError("needs `to` or `domains`")
            return self.to
        # A test's address comes from the command line, not from the database.
        return [address(message.to) if message.test_for else
                People(domains=self.domains).allowed(message.to)]

    def send(self, message: Message) -> None:
        recipients = self._recipients(message)
        mail = EmailMessage()
        mail["Subject"] = " ".join(message.subject().split())  # a header holds no line break
        mail["From"] = self.sender
        mail["To"] = ", ".join(recipients)
        if self.reply_to:
            mail["Reply-To"] = self.reply_to
        if message.to:
            mail["Auto-Submitted"] = "auto-generated"  # RFC 3834: no out-of-office answer
        mail.set_content(message.text() + "\n")
        if html := message.html():
            mail.add_alternative(html, subtype="html")
            page = mail.get_payload()[-1]
            for name, (data, kind) in message.images().items():
                page.add_related(data, *kind.split("/"), cid=f"<{name}@yamlboard>", disposition="inline",
                                 filename=f"{name}.{kind.rpartition('/')[2]}")
        # The envelope is given, not left to smtplib, which reads it back from the header.
        envelope = [x.addr_spec for x in mail["To"].addresses]
        if message.to and envelope != recipients:
            raise ValueError("the address does not read the same in the message's header")
        port = self.port or _PORTS[self.security]
        if self.security == "ssl":
            server = smtplib.SMTP_SSL(self.host, port, timeout=_common.TIMEOUT, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(self.host, port, timeout=_common.TIMEOUT)
        try:
            if self.security == "starttls":
                server.starttls(context=ssl.create_default_context())  # raises when the server has none
            if self.user:
                server.login(self.user, self.password)
            try:
                refused = server.send_message(mail, to_addrs=envelope)
            except (smtplib.SMTPDataError, smtplib.SMTPSenderRefused) as e:
                # The message itself, such as one too large: refused with its data, or before when the server says its limit (552).
                its_own = e.smtp_code != 421 and (e.smtp_code == 552 or isinstance(e, smtplib.SMTPDataError))
                if not message.to or not its_own:  # 421: the server is closing
                    raise
                raise AddressRefused(f"the server refused this message: {e.smtp_code} {_words(e.smtp_error)}") from None
            except smtplib.SMTPRecipientsRefused as e:  # everyone it was for
                if not message.to:
                    raise
                raise AddressRefused(f"the server refused {', '.join(sorted(e.recipients))}") from None
        finally:
            # The server has answered for the message: an error while leaving changes nothing, and hides no other.
            with contextlib.suppress(smtplib.SMTPException, OSError):
                server.quit()
            server.close()
        if refused:  # the others have it, but not everyone who should
            raise RuntimeError(f"the server refused {', '.join(sorted(refused))}")
