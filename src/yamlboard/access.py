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
reader:                    # row-level security: a report binds `:reader_regions`, the values of every rule matching
  regions:
    - values: [EMEA]
      domains: [eu.example.com]
    - values: [EMEA, APAC]
      roles: [yamlboard.sales-global]
```

Identity rules, so that a claim the reader controls never grants anything:

- an email counts only when the provider vouches for it: ``email`` with ``email_verified: true`` (Google), else, on
  Microsoft Entra ID (a ``tid`` claim) of a tenant ``tenants`` lists, ``preferred_username``, the sign-in name that
  tenant's admin sets;
- app ``roles`` count only from a tenant ``tenants`` lists: any tenant's admin can assign their own users a role of
  the same name on a multi-tenant app. So an ``access.yml`` naming ``roles`` needs ``tenants`` (``Access``), and so
  does one listing a Microsoft provider (``unbound_microsoft``: the board reads which providers are Microsoft's from
  ``secrets.toml``). Group ids are unique across tenants and count from anywhere;
- a domain is the email's, or Google Workspace's ``hd`` claim;
- reader values (``reader``) match through the same rules; the built-in ``email`` is the trusted email, or none. A
  reader no rule matches has no values, and a report binding them returns no rows (``query``): never all rows;
- an application of ``embed`` vouches for an email of its own ``domains`` and for nothing else (``embed_token``);
- with ``tenants``, a Microsoft sign-in from another tenant is refused before anything else. ``tenants`` binds Entra
  ID only: Google and other providers send no ``tid``, ``allow`` is what restricts them (``warnings``).
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable, Mapping
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from yamlboard import yaml_text
from yamlboard.i18n import mark
from yamlboard.names import ACCESS_FILE, ACCESS_FILES
from yamlboard.said import reasons, under
from yamlboard.store import Profile

if TYPE_CHECKING:
    from yamlboard.schema import Report

BUILTIN_VALUES = ("email",)  # reader values every signed-in reader has, from the identity alone
_VALUE_NAME = re.compile(r"[a-z][a-z0-9_]*")
_WORD = re.compile(r"[!-~]{1,255}")
_ORIGIN = re.compile(r"(?P<scheme>https?)://(?P<host>[a-z0-9]([a-z0-9.-]*[a-z0-9])?)(:[1-9][0-9]{0,4})?")


class AccessError(ValueError):
    """``access.yml`` does not load: the board refuses to start rather than show reports to everyone."""


# Why a reader may not open the board: the audit trail's code, and what the page says.
REFUSALS = {"tenant": mark("your organisation's accounts are not allowed here"),
            "account": mark("your account is not allowed here"),
            "no_identity": mark("your provider did not vouch for an email address")}


def _lower(values: Iterable[Any]) -> tuple[str, ...]:
    return tuple(str(v).strip().lower() for v in values if str(v).strip())


class Who(BaseModel):
    """A set of readers: any one of the lists matching is enough. Emails and domains ignore case."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    emails: tuple[str, ...] = Field((), description="Email addresses the provider vouches for, any case")
    domains: tuple[str, ...] = Field((), description="The email's domain, or Google Workspace's `hd`")
    groups: tuple[str, ...] = Field((), description="Group object ids of the `groups` claim (Entra ID)")
    roles: tuple[str, ...] = Field((), description="Entra ID app roles, counted from the listed `tenants` only")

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


class ReaderRule(Who):
    """One rule of a reader value: the readers it matches get ``values``."""

    values: tuple[str | int | float, ...] = Field(
        min_length=1, description="The values the matching readers get, texts or numbers: the report binds them as "
                                  "`:reader_<name>`")

    @field_validator("values", mode="before")
    @classmethod
    def _scalars(cls, v: Any) -> Any:
        if isinstance(v, (list, tuple)) and any(isinstance(x, (bool, dict, list)) or x is None for x in v):
            raise ValueError("values are texts or numbers")
        return v

    @model_validator(mode="after")
    def _someone(self) -> ReaderRule:
        if not (self.emails or self.domains or self.groups or self.roles):
            raise ValueError("a rule names who it is for: emails, domains, groups or roles")
        return self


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


def reader(claims: Mapping[str, Any], tenants: Iterable[str] = ()) -> Reader:
    """The reader behind an ID token's ``claims`` (``st.user``), keeping only what the provider vouches for. The
    sign-in name and the app roles of an Entra ID token count only when its tenant is one of ``tenants``: another
    tenant's admin sets both for their own users."""
    tenant = str(claims["tid"]) if claims.get("tid") else None
    trusted = tenant is not None and tenant.lower() in _lower(tenants)
    email = None
    if claims.get("email") and claims.get("email_verified") is True:
        email = str(claims["email"])
    elif trusted and "@" in str(claims.get("preferred_username") or ""):
        email = str(claims["preferred_username"])
    email = email.strip().lower() if email else None
    domain = str(claims["hd"]).lower() if claims.get("hd") else email.rpartition("@")[2] if email else None
    roles = _strings(claims.get("roles")) if trusted else frozenset()
    return Reader(email=email, domain=domain, tenant=tenant, groups=_strings(claims.get("groups")), roles=roles,
                  name=str(claims.get("name") or email or ""))


class Embed(BaseModel):
    """An application that shows the board's reports in a frame, and says who the reader is with a token it signs."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    issuer: str = Field(description="The application's name in its tokens, their `iss`, such as `https://portal.example.com`")
    audience: str = Field(description="This board's name in the tokens, their `aud`: a token for another board does not "
                                      "open this one")
    origins: tuple[str, ...] = Field(min_length=1, description=(
        "The sites that may show the board in a frame and hand it a token: `https://portal.example.com`, without a path "
        "or a `*`; `http://` for localhost only"))
    keys: str = Field(min_length=1, description="The file of the application's public keys, a JWK Set, from the reports' folder")
    domains: tuple[str, ...] = Field(min_length=1, description=(
        "The domains of the emails this application may vouch for: whoever has its private key can read as any of them"))

    @field_validator("issuer", "audience")
    @classmethod
    def _one_word(cls, v: str) -> str:
        if not _WORD.fullmatch(v):
            raise ValueError("a text without spaces, 255 characters at most")
        return v

    @field_validator("origins")
    @classmethod
    def _origins(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        for origin in v:
            m = _ORIGIN.fullmatch(origin)
            if not m or (m["scheme"] == "http" and m["host"] not in ("localhost", "127.0.0.1")):
                raise ValueError("each is a site such as https://portal.example.com, in lower case, without a path or a "
                                 "`*` (http:// for localhost only)")
        return v

    @field_validator("domains", mode="before")
    @classmethod
    def _domains(cls, v: Any) -> Any:
        return tuple(d.removeprefix("@") for d in _lower(v)) if isinstance(v, (list, tuple)) else v

    def vouches(self, email: str) -> bool:
        return email.rpartition("@")[2] in self.domains


class Access(BaseModel):
    """``access.yml``: the sign-in providers, who may open the board, and who holds each right."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    providers: dict[str, str] = Field({}, min_length=1, description=(
        "Each `[auth.<name>]` of `secrets.toml`, with its button's label; a list: each name, capitalised. Required "
        "without `embed`"))
    embed: tuple[Embed, ...] = Field((), description=(
        "The applications that show the board's reports in a frame and say who the reader is"))
    tenants: tuple[str, ...] = Field((), description="The Entra ID tenants whose accounts may sign in; required with "
                                                     "an Entra ID provider or any `roles`")
    allow: Who | None = Field(None, description="Who may open the board; none: anyone the providers sign in")
    rights: dict[str, Who] = Field({}, description="Who holds each right a report's `rights` names, by right")
    profiles: dict[Profile, Who] = Field(
        {}, description="Who may do what with the dashboards the board keeps (`yamlboard run --store`): `editor` shares "
                        "their own with everyone, `admin` also changes, stops sharing and deletes the shared ones of "
                        "others. Anyone else is a reader, who keeps personal ones. With `yamlboard run --propose`, both "
                        "read the files of the reports they may open and propose changes to them. A profile shows no report more")
    # access.yml `reader`: not a field named so, which `Access.reader` (the claims' reader) holds already.
    reader_rules: dict[str, tuple[ReaderRule, ...]] = Field(
        {}, validation_alias="reader",
        description="Row-level security: named lists of values a report binds as `:reader_<name>`, each the `values` "
                    "of every rule matching the reader; lower-case names, `email` is built in")

    @field_validator("reader_rules")
    @classmethod
    def _value_names(cls, v: dict[str, tuple[ReaderRule, ...]]) -> dict[str, tuple[ReaderRule, ...]]:
        for name in v:
            if not _VALUE_NAME.fullmatch(name):
                raise ValueError(f"reader value {name!r}: lower-case letters, digits and _, a letter first")
            if name in BUILTIN_VALUES:
                raise ValueError(f"reader value {name!r} is built in: the reader's trusted email")
        return v

    @field_validator("profiles")
    @classmethod
    def _named_profiles(cls, v: dict[Profile, Who]) -> dict[Profile, Who]:
        if Profile.READER in v:
            raise ValueError("`reader` is the profile of anyone who is no editor and no admin: it is not listed")
        return v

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

    @model_validator(mode="after")
    def _someone_says_who(self) -> Access:
        if not self.providers and not self.embed:
            raise ValueError("providers: name at least one, or an application in `embed`")
        if len({e.issuer for e in self.embed}) < len(self.embed):
            raise ValueError("embed: two applications with the same `issuer`")
        return self

    @model_validator(mode="after")
    def _roles_need_tenants(self) -> Access:
        """App roles from any tenant would grant anything: ``roles`` counts only with the tenants to trust."""
        everyone = [("allow", self.allow), *(("rights." + k, w) for k, w in self.rights.items()),
                    *((f"profiles.{p.value}", w) for p, w in self.profiles.items()),
                    *((f"reader.{k}[{i}]", w) for k, rules in self.reader_rules.items() for i, w in enumerate(rules))]
        named = [n for n, who in everyone if who is not None and who.roles]
        if named and not self.tenants:
            raise ValueError(f"{', '.join(named)}: `roles` needs `tenants`, the Entra ID tenants whose app roles "
                             "count (any tenant can assign its own users a role of that name)")
        return self

    def reader(self, claims: Mapping[str, Any]) -> Reader:
        """The reader behind ``claims``, trusting the sign-in name and roles of the listed tenants only."""
        return reader(claims, self.tenants)

    def unbound_microsoft(self, microsoft: Iterable[str]) -> list[str]:
        """The Microsoft Entra ID providers among ``microsoft`` that this file lists without ``tenants``: any
        tenant's accounts would sign in. The caller says which providers are Microsoft's (``secrets.toml``)."""
        return [] if self.tenants else [n for n in self.providers if n in set(microsoft)]

    def warnings(self) -> list[str]:
        """What loads but is likely a mistake."""
        if self.allow is None and len(self.providers) > 1:
            return [(f"no `allow` with {len(self.providers)} providers: any account they sign in may open the "
                     "board. `tenants` binds Microsoft Entra ID only: add `allow` (domains, emails, groups) to "
                     "restrict the others")]
        return []

    def refusal(self, who: Reader) -> str | None:
        """Why this reader may not open the board; None: they may."""
        return REFUSALS.get(self.refusal_code(who) or "")

    def refusal_code(self, who: Reader) -> str | None:
        """The key of ``REFUSALS`` that keeps this reader out; None: they may come in."""
        if self.tenants and who.tenant and who.tenant.lower() not in self.tenants:
            return "tenant"
        if self.allow is not None and not self.allow.matches(who):
            return "account"
        if self.allow is None and not (who.email or who.groups or who.roles):
            return "no_identity"
        return None

    def vouched(self, issuer: str, email: str) -> bool:
        """Whether the application ``issuer`` may still say that ``email`` is its reader."""
        return any(e.issuer == issuer and e.vouches(email) for e in self.embed)

    def rights_of(self, who: Reader) -> frozenset[str]:
        return frozenset(name for name, holders in self.rights.items() if holders.matches(who))

    def profile_of(self, who: Reader) -> Profile:
        return next((p for p in (Profile.ADMIN, Profile.EDITOR) if p in self.profiles and self.profiles[p].matches(who)),
                    Profile.READER)

    def reader_values(self, who: Reader) -> dict[str, tuple[Any, ...]]:
        """Each reader value for this reader: the values of every rule matching them, once each, in file order.
        A value no rule gives is an empty tuple: the reports binding it return no rows."""
        values: dict[str, tuple[Any, ...]] = {"email": (who.email,) if who.email else ()}
        for name, rules in self.reader_rules.items():
            values[name] = tuple(dict.fromkeys(v for r in rules if r.matches(who) for v in r.values))
        return values

    def undefined_values(self, names: Iterable[str]) -> list[str]:
        """The reader values a report binds that this file does not define: the board refuses that report."""
        return sorted(set(names) - set(self.reader_rules) - set(BUILTIN_VALUES))

    def undefined(self, rights: Iterable[str]) -> list[str]:
        """The rights a report names that no entry of ``rights`` defines: nobody would ever see that report."""
        return sorted(set(rights) - set(self.rights))


class Refusal(Enum):
    """What a reader holds whom the board does not let in, or no longer. Not None, which is a board without access control,
    nor an empty set, which is a reader without any right: that one sees the reports that name none."""

    REFUSED = "refused"


REFUSED = Refusal.REFUSED
Held = frozenset[str] | Refusal | None


def can_see(report_rights: Iterable[str], held: Held) -> bool:
    """A report naming no right is for every reader; one naming rights, for holders of any of them. ``held`` None:
    the board has no access control, every report shows. ``REFUSED``: none does."""
    if held is REFUSED:
        return False
    names = set(report_rights)
    return held is None or not names or bool(names & held)


T = TypeVar("T")


def together(folder: str | Path, read: Callable[[], T], load: Callable[[Any], Access | None] | None = None) -> tuple[Access | None, T]:
    """The rules of ``folder`` and what ``read`` reads there, for whoever shows the one by the other: files replaced meanwhile
    are read again. ``load``: in place of this module's."""
    load = load or globals()["load"]
    for _ in range(3):
        rules, found = load(folder), read()
        if load(folder) == rules:
            return rules, found
    raise AccessError(f"{folder}: `{ACCESS_FILE}` changes while it is read")


def problems(rules: Access | None, reports: Iterable[Report]) -> list[tuple[Report, str]]:
    """The reports that these rules make unusable: nobody holds the right they name, or no reader has the value they bind.
    ``rules`` None: the folder has none."""
    out = []
    for report in reports:
        if rules and (undefined := rules.undefined(report.rights)):
            out.append((report, f"report {report.id!r}: rights not defined in {ACCESS_FILE}: {', '.join(undefined)}"))
        if report.reader_values and rules is None:
            msg = (f"report {report.id!r} binds reader values ({', '.join(report.reader_values)}) but there is no "
                   f"{ACCESS_FILE}: nobody signs in, so the board refuses it")
            out.append((report, msg))
        elif rules and (unknown := rules.undefined_values(report.reader_values)):
            out.append((report, f"report {report.id!r}: reader values not defined in {ACCESS_FILE} `reader`: {', '.join(unknown)}"))
    return out


def load(folder: str | Path | None) -> Access | None:
    """``access.yml`` (or ``access.yaml``) of the reports' ``folder``; None when there is none (the board then signs
    nobody in). Both at once is refused: the board would not know which rules hold. So is one that is there and is not a
    file: a folder (Docker makes one for a file to mount that is missing) or a link to nothing would open the board to all."""
    if folder is None:
        return None
    found = [Path(folder) / name for name in ACCESS_FILES if os.path.lexists(Path(folder) / name)]
    if len(found) > 1:
        raise AccessError(f"{folder}: both {ACCESS_FILE} and {ACCESS_FILES[1]}: keep one")
    if not found:
        return None
    path = found[0]
    if not os.path.isfile(path):
        raise AccessError(f"{path}: not a file. Without its rules every report would show: put the file there, or remove it")
    try:
        data = yaml_text.load(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise AccessError(f"{path}: expected a mapping")
        return Access.model_validate(data)
    except yaml_text.BadYaml as e:
        raise AccessError(f"{path}: invalid YAML: {e}") from e
    except (OSError, UnicodeDecodeError) as e:
        raise AccessError(f"{path}: cannot be read: {yaml_text.unread(e)}") from None
    except ValidationError as e:
        why = reasons(e)
    raise AccessError(under(f"{path}: ", why))  # out of the except: pydantic's error holds the values
