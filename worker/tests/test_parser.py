import pytest
from pydantic import ValidationError

from connector.parser import parse_connector

VALID_SKILL_MD = """---
name: pinterest_board_list
base_url: "https://pinterest.com/{username}/{board}"
auth: none
rate_limit: "1 req / 2s"
pagination:
  type: infinite_scroll
  max_pages: 10
selectors:
  item: ".pin-card"
  image: ".pin-card img[src]"
  title: ".pin-card .title"
output_schema:
  - image_url
  - title
  - source_url
allowed_actions: [read, extract]
---

## Fallback instructions
If `.pin-card` returns no results, look for the largest `<img>` inside
each card-like container. Do not attempt to log in or interact with any modal.
"""


def test_valid_connector_parses():
    config, body = parse_connector(VALID_SKILL_MD)
    assert config.name == "pinterest_board_list"
    assert config.pagination.max_pages == 10
    assert "extract" in config.allowed_actions
    assert "Fallback instructions" in body


def _swap(raw: str, old: str, new: str) -> str:
    assert old in raw
    return raw.replace(old, new)


def test_rejects_loopback_base_url():
    raw = _swap(VALID_SKILL_MD, "https://pinterest.com/{username}/{board}", "http://127.0.0.1:8080/api")
    with pytest.raises(ValidationError, match="disallowed address"):
        parse_connector(raw)


def test_rejects_cloud_metadata_base_url():
    raw = _swap(VALID_SKILL_MD, "https://pinterest.com/{username}/{board}", "http://169.254.169.254/latest/meta-data/")
    with pytest.raises(ValidationError, match="disallowed address"):
        parse_connector(raw)


def test_rejects_private_range_base_url():
    raw = _swap(VALID_SKILL_MD, "https://pinterest.com/{username}/{board}", "http://10.0.5.3/internal")
    with pytest.raises(ValidationError, match="disallowed address"):
        parse_connector(raw)


def test_rejects_non_http_scheme():
    raw = _swap(VALID_SKILL_MD, "https://pinterest.com/{username}/{board}", "file:///etc/passwd")
    with pytest.raises(ValidationError, match="scheme"):
        parse_connector(raw)


def test_rejects_unknown_allowed_action():
    raw = _swap(VALID_SKILL_MD, "allowed_actions: [read, extract]", "allowed_actions: [read, extract, delete_everything]")
    with pytest.raises(ValidationError):
        parse_connector(raw)


def test_rejects_missing_extract_action():
    raw = _swap(VALID_SKILL_MD, "allowed_actions: [read, extract]", "allowed_actions: [read]")
    with pytest.raises(ValidationError, match="extract"):
        parse_connector(raw)


def test_rejects_oversized_max_pages():
    raw = _swap(VALID_SKILL_MD, "max_pages: 10", "max_pages: 500")
    with pytest.raises(ValidationError):
        parse_connector(raw)


def test_templated_hostname_is_not_falsely_rejected():
    # A domain component itself is never templated in practice (only path
    # segments are, per §2's example) — but confirm a plain, resolvable
    # public-looking domain with a templated path parses fine.
    raw = _swap(VALID_SKILL_MD, "https://pinterest.com/{username}/{board}", "https://example.com/{username}/{board}")
    config, _ = parse_connector(raw)
    assert config.base_url.startswith("https://example.com/")


# --- extra_domains: the CDN a record's images actually live on -------------

def _skill(extra: str) -> str:
    return f"""---
name: shop
base_url: "https://shop.example.com/"
auth: none
rate_limit: "1 req / 2s"
pagination:
  type: none
  max_pages: 1
selectors:
  item: ".card"
  image: "img"
output_schema: [image]
allowed_actions: [read, extract]
{extra}---
"""


def test_extra_domains_are_parsed():
    config, _ = parse_connector(_skill("extra_domains:\n  - cdn.shopify.com\n"))
    assert config.extra_domains == ["cdn.shopify.com"]


def test_extra_domains_default_to_empty():
    config, _ = parse_connector(_skill(""))
    assert config.extra_domains == []


def test_extra_domains_reject_urls_not_hostnames():
    """These become squid dstdomain entries, where a scheme or path silently
    matches nothing — a connector that looks allowed and never is."""
    with pytest.raises(Exception):
        parse_connector(_skill("extra_domains:\n  - https://cdn.example.com/path\n"))


def test_extra_domains_reject_loopback():
    with pytest.raises(Exception):
        parse_connector(_skill("extra_domains:\n  - localhost\n"))
