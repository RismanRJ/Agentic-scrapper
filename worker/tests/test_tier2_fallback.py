"""The fallback hinges on correctly recognising a render that produced
nothing. Getting that wrong in either direction is costly: too strict and
every page pays for Chromium, too loose and the model is handed a crashed
SPA's error page and asked to write selectors for markup that isn't there.
"""

import pytest

from scrapers import tier2

REAL_PAGE = """
<html><body>
  <div class="product"><a href="/1"><img src="/a.jpg"></a><h3>Widget</h3><span>£10</span></div>
  <div class="product"><a href="/2"><img src="/b.jpg"></a><h3>Gadget</h3><span>£20</span></div>
  <div class="product"><a href="/3"><img src="/c.jpg"></a><h3>Doohickey</h3><span>£30</span></div>
  <p>A paragraph of real descriptive copy that a visitor would actually read on
     this page, long enough to clear the text threshold comfortably.</p>
</body></html>
"""

# What a crashed client-side app actually returns: plenty of bytes, almost
# no content. Modelled on the observed failure — a production storefront
# that came back as ~65 chars of chrome with no links or images.
CRASHED_SPA = """
<html><head>
  <script>%s</script>
  <style>.a{color:red}</style>
</head><body>
  <div id="root"><h1>Something went wrong!</h1></div>
</body></html>
""" % ("var x=1;" * 4000)


def test_real_page_is_not_empty():
    assert not tier2.looks_empty(REAL_PAGE)


def test_crashed_spa_is_treated_as_empty_despite_being_large():
    """The dangerous case: it looks like a successful fetch to everything
    downstream, because it IS hundreds of KB."""
    assert len(CRASHED_SPA) > 30_000
    assert tier2.looks_empty(CRASHED_SPA)


def test_blank_and_missing_are_empty():
    assert tier2.looks_empty("")
    assert tier2.looks_empty("   ")


def test_text_heavy_page_with_no_links_is_not_empty():
    """An article is legitimately link-poor — it rendered fine."""
    html = "<html><body><p>" + ("word " * 200) + "</p></body></html>"
    assert not tier2.looks_empty(html)


def test_image_gallery_with_almost_no_text_is_not_empty():
    """The case that made OR wrong: a gallery is legitimately text-poor, and
    it's exactly the kind of page this product exists to scrape."""
    imgs = "".join(f'<a href="/{i}"><img src="/{i}.jpg"></a>' for i in range(12))
    assert not tier2.looks_empty(f"<html><body>{imgs}</body></html>")


def test_scripts_do_not_count_as_content():
    """Bytes are not content: a single link behind 12KB of script is still
    an empty render."""
    html = "<html><body><script>%s</script><a href='/x'>one</a></body></html>" % ("y=2;" * 3000)
    assert tier2.looks_empty(html)


# --- engine escalation -----------------------------------------------------

def test_uses_obscura_when_it_renders_real_content(monkeypatch):
    monkeypatch.setattr(tier2.tier2_obscura, "is_available", lambda: True)
    monkeypatch.setattr(tier2.tier2_obscura, "_render", lambda *a, **k: REAL_PAGE)

    def chromium_must_not_run(*a, **k):
        raise AssertionError("chromium must not run when obscura succeeded")

    monkeypatch.setattr(tier2.tier2_playwright, "render", chromium_must_not_run)
    assert tier2.render("https://example.com/") == REAL_PAGE


def test_falls_back_to_chromium_when_obscura_renders_an_error_page(monkeypatch):
    """The snitch.com case: obscura returns 200 and HTML, but it's the
    site's own error state."""
    monkeypatch.setattr(tier2.tier2_obscura, "is_available", lambda: True)
    monkeypatch.setattr(tier2.tier2_obscura, "_render", lambda *a, **k: CRASHED_SPA)
    monkeypatch.setattr(tier2.tier2_playwright, "is_available", lambda: True)
    monkeypatch.setattr(tier2.tier2_playwright, "render", lambda *a, **k: REAL_PAGE)

    assert tier2.render("https://example.com/") == REAL_PAGE


def test_falls_back_to_chromium_when_obscura_throws(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("engine exploded")

    monkeypatch.setattr(tier2.tier2_obscura, "is_available", lambda: True)
    monkeypatch.setattr(tier2.tier2_obscura, "_render", boom)
    monkeypatch.setattr(tier2.tier2_playwright, "is_available", lambda: True)
    monkeypatch.setattr(tier2.tier2_playwright, "render", lambda *a, **k: REAL_PAGE)

    assert tier2.render("https://example.com/") == REAL_PAGE


def test_reports_both_engines_when_neither_works(monkeypatch):
    monkeypatch.setattr(tier2.tier2_obscura, "is_available", lambda: True)
    monkeypatch.setattr(tier2.tier2_obscura, "_render", lambda *a, **k: CRASHED_SPA)
    monkeypatch.setattr(tier2.tier2_playwright, "is_available", lambda: True)

    def boom(*a, **k):
        raise RuntimeError("chromium exploded")

    monkeypatch.setattr(tier2.tier2_playwright, "render", boom)

    with pytest.raises(RuntimeError) as e:
        tier2.render("https://example.com/")
    # The diagnosis must name both attempts, or debugging starts from zero.
    assert "obscura" in str(e.value) and "empty page" in str(e.value)
    assert "chromium exploded" in str(e.value)


def test_stealth_and_proxy_are_passed_to_both_engines(monkeypatch):
    seen = {}
    monkeypatch.setattr(tier2.tier2_obscura, "is_available", lambda: True)
    monkeypatch.setattr(
        tier2.tier2_obscura, "_render",
        lambda url, **k: seen.update(obscura=k) or CRASHED_SPA,
    )
    monkeypatch.setattr(tier2.tier2_playwright, "is_available", lambda: True)
    monkeypatch.setattr(
        tier2.tier2_playwright, "render",
        lambda url, **k: seen.update(chromium=k) or REAL_PAGE,
    )

    tier2.render("https://example.com/", proxy_url="http://p:3128", stealth=True)
    assert seen["obscura"] == {"proxy_url": "http://p:3128", "stealth": True}
    # chromium additionally reports blocked data hosts; proxy and stealth
    # must still reach it unchanged.
    assert seen["chromium"]["proxy_url"] == "http://p:3128"
    assert seen["chromium"]["stealth"] is True


def test_blocked_hosts_are_collected_from_chromium(monkeypatch):
    """The set the connector builder reads to discover a listing's API."""
    sink: set[str] = set()
    monkeypatch.setattr(tier2.tier2_obscura, "is_available", lambda: True)
    monkeypatch.setattr(tier2.tier2_obscura, "_render", lambda *a, **k: CRASHED_SPA)
    monkeypatch.setattr(tier2.tier2_playwright, "is_available", lambda: True)

    def fake_render(url, *, proxy_url=None, stealth=False, blocked_hosts=None,
                    scroll_steps=3, json_payloads=None, load_images=True):
        blocked_hosts.add("api.example.net")
        return REAL_PAGE

    monkeypatch.setattr(tier2.tier2_playwright, "render", fake_render)

    tier2.render("https://example.com/", blocked_hosts=sink)
    assert sink == {"api.example.net"}


def test_json_payloads_are_collected_during_the_render(monkeypatch):
    """§7's better source. A listing API returns category, mrp and stock as
    fields; the markup shows a styled subset. Captured while rendering, so
    it costs no extra request and works with the page's own session."""
    captured: list[dict] = []
    monkeypatch.setattr(tier2.tier2_obscura, "is_available", lambda: False)
    monkeypatch.setattr(tier2.tier2_playwright, "is_available", lambda: True)

    def fake_render(url, *, proxy_url=None, stealth=False, blocked_hosts=None,
                    scroll_steps=3, json_payloads=None, load_images=True):
        json_payloads.append({"url": "https://api.test/plp", "json": {"products": []}})
        return REAL_PAGE

    monkeypatch.setattr(tier2.tier2_playwright, "render", fake_render)

    tier2.render("https://example.com/", json_payloads=captured)
    assert captured and captured[0]["url"].endswith("/plp")


# The real Akamai denial, reproduced at its real length — 235 characters of
# visible text, which is what makes it dangerous.
AKAMAI_WALL = (
    "<HTML><HEAD>\n<TITLE>Access Denied</TITLE>\n</HEAD><BODY>\n"
    "<H1>Access Denied</H1>\n \nYou don't have permission to access "
    "\"http://www.zara.com/in/en/man-shirts-l737.html?\" on this server."
    "<P>\nReference&#32;&#35;18.7fa2dfad.1788697037.61d49399\n<P>\n"
    "https://errors.edgesuite.net/18.7fa2dfad.1788697037.61d49399\n</P>\n"
    "</BODY>\n</HTML>\n"
)


def test_a_bot_wall_is_not_mistaken_for_a_page():
    """The reason emptiness alone is not enough: this wall carries more than
    200 characters of apology, so looks_empty() calls it a real page and the
    scrape reports zero products with no explanation."""
    assert not tier2.looks_empty(AKAMAI_WALL)
    assert tier2.unusable(AKAMAI_WALL) is not None


def test_the_other_engine_is_tried_when_one_is_refused(monkeypatch):
    """Measured, not assumed: chromium is served 317 bytes of Akamai on a
    page obscura renders in full. Preferring either engine unconditionally
    loses one of those cases."""
    monkeypatch.setattr(tier2.tier2_obscura, "is_available", lambda: True)
    monkeypatch.setattr(tier2.tier2_obscura, "_render", lambda *a, **k: AKAMAI_WALL)
    monkeypatch.setattr(tier2.tier2_playwright, "is_available", lambda: True)
    monkeypatch.setattr(tier2.tier2_playwright, "render", lambda *a, **k: REAL_PAGE)

    assert tier2.render("https://example.com/") == REAL_PAGE


def test_a_wall_from_both_engines_is_reported_as_a_wall(monkeypatch):
    monkeypatch.setattr(tier2.tier2_obscura, "is_available", lambda: True)
    monkeypatch.setattr(tier2.tier2_obscura, "_render", lambda *a, **k: AKAMAI_WALL)
    monkeypatch.setattr(tier2.tier2_playwright, "is_available", lambda: True)
    monkeypatch.setattr(tier2.tier2_playwright, "render", lambda *a, **k: AKAMAI_WALL)

    with pytest.raises(RuntimeError) as e:
        tier2.render("https://example.com/")
    assert "Akamai" in str(e.value)
