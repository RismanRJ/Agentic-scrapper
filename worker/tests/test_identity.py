"""Identity and price both guess at someone else's markup, and both invent
price changes when they guess wrong — between two different products, or
between two readings of the same one. A false "competitor dropped 30%" is
worse than a missing number, so both are tested for what they refuse.
"""

from pipeline import identity


# --- product identity -------------------------------------------------------

def test_product_url_wins_because_the_site_owns_it():
    key = identity.product_key(
        {"link": "https://shop.test/p/oxford-shirt-4mss1813", "title": "Oxford Shirt"},
        "https://cdn.test/a.jpg",
        None,
    )
    assert key.startswith("u:")


def test_the_same_product_keys_the_same_across_runs():
    a = identity.product_key({"link": "/p/oxford-4mss1813"}, None, None)
    b = identity.product_key({"link": "/p/oxford-4mss1813"}, None, None)
    assert a == b


def test_image_query_parameters_do_not_change_identity():
    """Storefronts append ?v=<deploy timestamp> and ?w=<size>. Treating
    those as a new product would report the entire catalogue as new on
    every run."""
    a = identity.product_key({}, "https://cdn.test/files/4MSS1813-01.jpg?v=1682190399&quality=80", None)
    b = identity.product_key({}, "https://cdn.test/files/4MSS1813-01.jpg?v=1799999999&width=400", None)
    assert a == b


def test_different_products_key_differently():
    a = identity.product_key({}, "https://cdn.test/files/4MSS1813-01.jpg", None)
    b = identity.product_key({}, "https://cdn.test/files/4MSS1813-08.jpg", None)
    assert a != b


def test_title_is_the_last_resort_not_the_first():
    """Two colourways share a title far more often than they share a URL."""
    key = identity.product_key({"title": "Double Cuff White Shirt"}, None, None)
    assert key.startswith("t:")


def test_nothing_stable_means_no_key():
    """Better to record an observation with no comparison than to compare
    it against the wrong product."""
    assert identity.product_key({"price": "₹1199"}, None, None) is None


# --- price ------------------------------------------------------------------

def test_rupee_price():
    assert identity.parse_price("₹1199") == (1199.0, "INR")


def test_thousands_separator():
    assert identity.parse_price("Rs. 1,299.00") == (1299.0, "INR")


def test_pound_and_dollar():
    assert identity.parse_price("£10.50") == (10.5, "GBP")
    assert identity.parse_price("$24") == (24.0, "USD")


def test_sale_price_is_taken_over_the_struck_through_original():
    """Cards show "₹1199 ₹1999" — today's price is the one being asked."""
    amount, _ = identity.parse_price("₹1199 ₹1999")
    assert amount == 1199.0


def test_unparseable_price_returns_none_rather_than_a_guess():
    for raw in ("", None, "Price on request", "Sold out"):
        assert identity.parse_price(raw)[0] is None


def test_a_percentage_is_not_a_price():
    """A discount badge sits on the same card as the price. Reading "20%
    OFF" as ₹20 would report a 98% price drop on a ₹1199 shirt."""
    assert identity.parse_price("20% OFF")[0] is None


def test_a_price_next_to_a_discount_badge_still_reads():
    amount, currency = identity.parse_price("20% OFF ₹1199")
    assert (amount, currency) == (1199.0, "INR")


# --- stock ------------------------------------------------------------------

def test_sold_out_is_detected():
    assert identity.in_stock({"badge": "SOLD OUT"}) is False


def test_silence_is_not_evidence_of_stock():
    assert identity.in_stock({"title": "Oxford Shirt", "price": "₹1199"}) is None
