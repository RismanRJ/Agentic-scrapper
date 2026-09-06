"""A client-rendered listing fetches its records from an API on another
host. Blocked, the page renders its own empty state — indistinguishable
from an empty catalogue — so the probe has to notice, open what the page
asked for, and look again.
"""

import sandboxed_scrape_cli as cli

BASE = "https://shop.example.com/list"


def test_tracker_hosts_are_not_proposed():
    """Opening egress to analytics buys nothing and widens the sandbox."""
    hosts = {
        "api.shop-backend.com",
        "www.googletagmanager.com",
        "connect.facebook.net",
        "in1.clevertap-prod.com",
        "firebaseinstallations.googleapis.com",
    }
    assert cli._content_hosts(hosts, BASE) == ["api.shop-backend.com"]


def test_the_pages_own_host_is_not_proposed():
    """It is already allowed — proposing it would be noise in the review."""
    assert cli._content_hosts({"shop.example.com"}, BASE) == []


def test_candidate_list_is_capped():
    hosts = {f"api{i}.example.net" for i in range(12)}
    assert len(cli._content_hosts(hosts, BASE)) == cli.MAX_CANDIDATE_DOMAINS
