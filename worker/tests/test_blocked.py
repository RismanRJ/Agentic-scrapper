"""A bot wall and an unreadable page fail identically — no products, no
selectors — and telling the user the wrong one sends them off rewriting a
description that was never the problem.
"""

from scrapers import blocked

# The real thing, from the page Zara's edge returned: 317 bytes.
AKAMAI = (
    '<HTML><HEAD>\n<TITLE>Access Denied</TITLE>\n</HEAD><BODY>\n'
    '<H1>Access Denied</H1>\n \nYou don\'t have permission to access '
    '"http://www.zara.com/in/en/man-shirts-l737.html?" on this server.'
    '<P>\nReference&#32;&#35;18.7fa2dfad.1788697037.61d49399\n<P>'
    'https://errors.edgesuite.net/18.7fa2dfad.1788697037.61d49399</P>\n'
    '</BODY>\n</HTML>\n'
)

CLOUDFLARE = (
    "<html><head><title>Attention Required! | Cloudflare</title></head><body>"
    "<h1>Attention Required!</h1><p>Checking your browser before accessing "
    "the site. Ray ID: 8f2a1</p></body></html>"
)


def test_akamai_block_is_recognised_and_named():
    reason = blocked.detect(AKAMAI)
    assert reason and "Akamai" in reason


def test_cloudflare_block_is_recognised_and_named():
    reason = blocked.detect(CLOUDFLARE)
    assert reason and "Cloudflare" in reason


def test_a_real_page_is_not_a_wall():
    cards = "".join(
        f'<div class="card"><img src="/p{i}.jpg"><h3>Shirt {i}</h3>'
        f'<span>Rs. {1000 + i}</span></div>' for i in range(40)
    )
    assert blocked.detect(f"<html><body><div class='grid'>{cards}</div></body></html>") is None


def test_a_long_page_mentioning_the_phrase_is_not_a_wall():
    """A support article about "403 Forbidden", or a product page whose copy
    says "request blocked", is a page. Claiming a customer's own site
    blocks us is its own dead end."""
    copy = "Our returns policy explains what to do if you see 403 Forbidden. " * 60
    html = f"<html><body><article>{copy}</article></body></html>"
    assert blocked.detect(html) is None


def test_empty_input_is_not_a_wall():
    assert blocked.detect("") is None
    assert blocked.detect(None) is None
