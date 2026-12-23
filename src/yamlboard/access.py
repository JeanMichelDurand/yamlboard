"""Who may open the board, and which reports each signed-in reader sees: ``access.yml`` in the reports' folder.

Pure: no Streamlit here. The board signs readers in with Streamlit's OpenID Connect login (``st.login``, the
``[auth.<provider>]`` sections of ``.streamlit/secrets.toml``), then passes the claims of the reader's ID token to
``Access.allows`` and ``Access.rights_of``. A report naming ``rights`` is shown only to a reader holding one of them;
a report naming none is shown to every reader the board lets in.

Without ``access.yml`` the board signs nobody in and shows every report (yamlboard 1.2 and before).

```yaml
providers:                 # [auth.<name>] of secrets.toml -> the sign-in button's label
  microsoft: Microsoft
  google: Google
tenants: [00000000-0000-0000-0000-000000000000]   # Microsoft Entra ID: the tenants whose accounts may sign in
allow:                     # who may open the board; left out, anyone the providers sign in
  domains: [example.com]
rights:                    # a report's `rights: [dba]` -> who holds `dba`
  dba:
    roles: [yamlboard.dba] # Entra ID app roles (the `roles` claim)
    groups: [9a1c...]      # Entra ID group object ids (the `groups` claim)
    emails: [ana@example.com]
    domains: [ops.example.com]
```

Identity rules, so that a claim the reader controls never grants anything:

- an email counts only when the provider vouches for it: ``email`` with ``email_verified: true`` (Google), else, on
  Microsoft Entra ID (a ``tid`` claim), ``preferred_username``, the sign-in name the tenant's admin sets;
- a domain is the email's, or Google Workspace's ``hd`` claim;
- with ``tenants``, a Microsoft sign-in from another tenant is refused before anything else.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from yamlboard.schema import ACCESS_FILE


class AccessError(ValueError):
    """``access.yml`` does not load: the board refuses to start rather than show reports to everyone."""


def _lower(values: Iterable[Any]) -> tuple[str, ...]:
    return tuple(str(v).strip().lower() for v in values if str(v).strip())


class Who(BaseModel):
    """A set of readers: any one of the lists matching is enough. Emails and domains ignore case."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    emails: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()
    roles: tuple[str, ...] = ()

    @field_validator("emails", "domains", mode="before")
    @classmethod
    def _case(cls, v: Any) -> Any:
        return _lower(v) if isinstance(v, (list, tuple)) else v

    @field_validator("domains")
    @classmethod
    def _bare_domain(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(d.removeprefix("@") for d in v)

    def matches(self, reader: Reader) -> bool:
        return bool(
            (reader.email and reader.email in self.emails)
            or (reader.domain and reader.domain in self.domains)
            or set(self.groups) & reader.groups
            or set(self.roles) & reader.roles
        )


class Reader(BaseModel):
    """What the board trusts of a signed-in reader, read from the ID token's claims (``reader``)."""

    model_config = ConfigDict(frozen=True)

    email: str | None = None
    domain: str | None = None
    tenant: str | None = None
    groups: frozenset[str] = frozenset()
    roles: frozenset[str] = frozenset()
    name: str = ""


def _strings(value: Any) -> frozenset[str]:
    if isinstance(value, str):
        return frozenset({value})
    if isinstance(value, (list, tuple, set, frozenset)):
        return frozenset(str(v) for v in value)
    return frozenset()


def reader(claims: Mapping[str, Any]) -> Reader:
    """The reader behind an ID token's ``claims`` (``st.user``), keeping only what the provider vouches for."""
    tenant = str(claims["tid"]) if claims.get("tid") else None
    email = None
    if claims.get("email") and claims.get("email_verified") is True:
        email = str(claims["email"])
    elif tenant and "@" in str(claims.get("preferred_username") or ""):
        email = str(claims["preferred_username"])
    email = email.strip().lower() if email else None
    domain = str(claims["hd"]).lower() if claims.get("hd") else email.rpartition("@")[2] if email else None
    return Reader(email=email, domain=domain, tenant=tenant, groups=_strings(claims.get("groups")),
                  roles=_strings(claims.get("roles")), name=str(claims.get("name") or email or ""))


class Access(BaseModel):
    """``access.yml``: the sign-in providers, who may open the board, and who holds each right."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    providers: dict[str, str] = Field(min_length=1)
    tenants: tuple[str, ...] = ()
    allow: Who | None = None
    rights: dict[str, Who] = {}

    @field_validator("providers", mode="before")
    @classmethod
    def _provider_list(cls, v: Any) -> Any:
        """``[microsoft, google]`` is short for each name labelled with itself, capitalised."""
        if isinstance(v, (list, tuple)):
            return {str(name): str(name).capitalize() for name in v}
        return v

    @field_validator("tenants", mode="before")
    @classmethod
    def _tenant_case(cls, v: Any) -> Any:
        return _lower(v) if isinstance(v, (list, tuple)) else v

    def refusal(self, who: Reader) -> str | None:
        """Why this reader may not open the board; None: they may."""
        if self.tenants and who.tenant and who.tenant.lower() not in self.tenants:
            return "your organisation's accounts are not allowed here"
        if self.allow is not None and not self.allow.matches(who):
            return "your account is not allowed here"
        if self.allow is None and not (who.email or who.groups or who.roles):
            return "your provider did not vouch for an email address"
        return None

    def rights_of(self, who: Reader) -> frozenset[str]:
        return frozenset(name for name, holders in self.rights.items() if holders.matches(who))

    def undefined(self, rights: Iterable[str]) -> list[str]:
        """The rights a report names that no entry of ``rights`` defines: nobody would ever see that report."""
        return sorted(set(rights) - set(self.rights))


def can_see(report_rights: Iterable[str], held: frozenset[str] | None) -> bool:
    """A report naming no right is for every reader; one naming rights, for holders of any of them. ``held`` None:
    the board has no access control, every report shows."""
    names = set(report_rights)
    return held is None or not names or bool(names & held)


def load(folder: str | Path | None) -> Access | None:
    """``access.yml`` of the reports' ``folder``; None when there is none (the board then signs nobody in)."""
    if folder is None:
        return None
    path = Path(folder) / ACCESS_FILE
    if not path.is_file():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise AccessError(f"{path}: expected a mapping")
        return Access.model_validate(data)
    except (yaml.YAMLError, ValidationError) as e:
        raise AccessError(f"{path}: {e}") from e
