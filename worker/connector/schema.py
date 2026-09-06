"""Pydantic models mirroring the skill.md frontmatter (design doc §2).

Validation here is defense-in-depth, not the primary control — the egress
proxy (sandbox/egress/squid.conf, §6) is what actually blocks a job from
reaching a private/internal address at scrape time, since base_url may
contain unresolved {placeholders} until a job fills them in. This layer
rejects what it can see at parse/save time so bad connectors never even
reach approval.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from enum import Enum
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator, model_validator

MAX_PAGES_CAP = 50


class AuthMode(str, Enum):
    NONE = "none"
    COOKIE = "cookie"
    API_KEY = "api_key"


class PaginationType(str, Enum):
    NONE = "none"
    NUMBERED = "numbered"
    NEXT_BUTTON = "next_button"
    INFINITE_SCROLL = "infinite_scroll"


class Action(str, Enum):
    READ = "read"
    EXTRACT = "extract"
    FORM_SUBMIT = "form_submit"
    JS_EVAL = "js_eval"
    NAVIGATE = "navigate"  # navigation outside base_url


class Pagination(BaseModel):
    type: PaginationType
    max_pages: int = Field(gt=0, le=MAX_PAGES_CAP)


class Source(str, Enum):
    """Where a record's fields come from.

    DOM is selectors against rendered markup. STRUCTURED reads the
    schema.org JSON-LD a page publishes about itself — better where it
    exists, because it describes what the page means rather than how it
    currently looks, and it carries products a lazy-loaded grid has not
    rendered yet.
    """

    DOM = "dom"
    STRUCTURED = "structured"


class ConnectorConfig(BaseModel):
    name: str
    base_url: str
    auth: AuthMode = AuthMode.NONE
    rate_limit: str
    pagination: Pagination
    source: Source = Source.DOM
    # Not required for a structured-data connector: schema.org names the
    # fields, so there is nothing to select.
    selectors: dict[str, str] = Field(default_factory=dict)
    output_schema: list[str] = Field(min_length=1)
    allowed_actions: list[Action] = Field(min_length=1)
    # Hosts besides base_url's that a record needs — an image CDN, or the
    # API a client-rendered listing fetches from. Without these a real site
    # scrapes to records with no pictures, because its assets never live on
    # the domain its pages do. Each one still passes the same host checks as
    # base_url, and an admin sees the list at approval (§6b).
    extra_domains: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("extra_domains")
    @classmethod
    def _extra_domains_are_plain_safe_hosts(cls, v: list[str]) -> list[str]:
        for host in v:
            # A hostname, not a URL and not a wildcard: this list becomes
            # squid dstdomain entries, where a stray scheme or path silently
            # matches nothing and "*" would match far too much.
            if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?", host):
                raise ValueError(f"extra_domains entries must be bare hostnames, got {host!r}")
            _reject_if_disallowed_host(host)
        return v

    @field_validator("base_url")
    @classmethod
    def _base_url_scheme_and_target(cls, v: str) -> str:
        parsed = urlparse(v)
        if parsed.scheme not in ("http", "https"):
            raise ValueError(f"base_url scheme must be http or https, got {parsed.scheme!r}")
        if not parsed.hostname:
            raise ValueError("base_url must have a hostname")
        _reject_if_disallowed_host(parsed.hostname)
        return v

    @model_validator(mode="after")
    def _dom_connectors_need_selectors(self) -> "ConnectorConfig":
        if self.source == Source.DOM and not self.selectors:
            raise ValueError("selectors are required unless source is 'structured'")
        return self

    @model_validator(mode="after")
    def _extract_must_be_allowed(self) -> "ConnectorConfig":
        # extract is the whole point of a connector; read/extract are the
        # only actions permitted without admin sign-off (§6b), so require
        # extract explicitly rather than letting an empty-ish list slip by.
        if Action.EXTRACT not in self.allowed_actions:
            raise ValueError("allowed_actions must include 'extract'")
        return self


def _reject_if_disallowed_host(hostname: str) -> None:
    """Reject literal private/loopback/link-local/metadata addresses, and
    (best-effort) domains that currently resolve to one. A hostname containing
    an unresolved {placeholder} will fail DNS resolution — that's expected and
    not an error at this layer; the egress proxy enforces the real check once
    the job fills in a concrete host.
    """
    candidates: set[str] = {hostname}
    try:
        candidates.update(
            info[4][0] for info in socket.getaddrinfo(hostname, None)
        )
    except (socket.gaierror, UnicodeError):
        pass  # templated or unresolvable host — nothing more to check here

    for candidate in candidates:
        try:
            ip = ipaddress.ip_address(candidate)
        except ValueError:
            continue  # not a literal IP (e.g. the hostname itself)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local  # covers 169.254.169.254 cloud metadata
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise ValueError(f"base_url resolves to a disallowed address: {candidate}")
