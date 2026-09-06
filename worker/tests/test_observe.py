"""Change detection is the product, so these tests are mostly about what it
refuses to claim. A false "competitor cut prices 30%" is worse than silence:
it gets acted on.
"""

from pipeline import observe


class FakeCursor:
    """Records inserts and replays a canned previous-observation set."""

    def __init__(self, previous_rows=()):
        self._previous = list(previous_rows)
        self._last = None
        self.observations = []
        self.changes = []

    def execute(self, sql, params=()):
        if "SELECT DISTINCT ON" in sql:
            self._last = "select"
        elif "INSERT INTO observations" in sql:
            self.observations.append(params)
        elif "INSERT INTO changes" in sql:
            self.changes.append(params)

    def fetchall(self):
        return self._previous if self._last == "select" else []


def item(link, title, price, image=None):
    return {
        "fields": {"title": title, "price": price},
        "image_url": image or f"https://cdn.test/{link}.jpg",
        "source_url": "https://shop.test/list",
    }


def run(items, previous_rows=()):
    cur = FakeCursor(previous_rows)
    changes = observe.record(cur, "c1", "o1", "j1", items)
    return cur, changes


def prior(key, title, price, in_stock=None):
    from datetime import datetime
    return (key, title, price, "INR", in_stock, datetime.now())


def key_of(link):
    from pipeline.identity import product_key
    return product_key({}, f"https://cdn.test/{link}.jpg", None)


# --- the thing that was being thrown away -----------------------------------

def test_every_item_is_observed_even_when_nothing_changed():
    """The run that used to report "0 records stored". The observation is
    the point, not the storage."""
    items = [item("a", "Shirt A", "₹1199"), item("b", "Shirt B", "₹1099")]
    cur, changes = run(items, [prior(key_of("a"), "Shirt A", 1199), prior(key_of("b"), "Shirt B", 1099)])
    assert len(cur.observations) == 2
    assert changes == []


def test_a_price_drop_is_detected():
    cur, changes = run([item("a", "Shirt A", "₹999")], [prior(key_of("a"), "Shirt A", 1199)])
    assert len(changes) == 1
    assert changes[0]["kind"] == "price_drop"
    assert changes[0]["old_price"] == 1199 and changes[0]["new_price"] == 999.0


def test_a_price_rise_is_detected():
    _, changes = run([item("a", "Shirt A", "₹1399")], [prior(key_of("a"), "Shirt A", 1199)])
    assert changes[0]["kind"] == "price_rise"


def test_a_product_never_seen_before_is_new():
    _, changes = run([item("z", "New Drop", "₹1499")])
    assert [c["kind"] for c in changes] == ["new"]


# --- what it refuses to claim ------------------------------------------------

def test_rounding_is_not_a_price_change():
    """A site A/B testing its own formatting must not page anyone."""
    _, changes = run([item("a", "Shirt A", "₹1199.40")], [prior(key_of("a"), "Shirt A", 1199)])
    assert changes == []


def test_an_unreadable_price_is_not_a_change():
    """A failed parse means the page changed shape, not that the price did."""
    _, changes = run([item("a", "Shirt A", "Price on request")], [prior(key_of("a"), "Shirt A", 1199)])
    assert changes == []


def test_a_collapsed_run_does_not_report_the_catalogue_as_gone():
    """Selectors break and five products come back instead of fifty.
    Reporting forty-five as gone buries the one alert that matters."""
    previous = [prior(key_of(str(i)), f"Shirt {i}", 1000 + i) for i in range(50)]
    items = [item(str(i), f"Shirt {i}", f"₹{1000 + i}") for i in range(5)]
    _, changes = run(items, previous)
    assert not any(c["kind"] == "gone" for c in changes)


def test_a_healthy_run_does_report_what_disappeared():
    previous = [prior(key_of(str(i)), f"Shirt {i}", 1000 + i) for i in range(10)]
    items = [item(str(i), f"Shirt {i}", f"₹{1000 + i}") for i in range(9)]
    _, changes = run(items, previous)
    gone = [c for c in changes if c["kind"] == "gone"]
    assert len(gone) == 1


def test_an_item_with_no_stable_identity_is_skipped_not_guessed():
    cur, changes = run([{"fields": {"price": "₹99"}, "image_url": None, "source_url": None}])
    assert cur.observations == []
    assert changes == []


def test_back_in_stock_is_detected():
    _, changes = run(
        [item("a", "Shirt A", "₹1199")],
        [prior(key_of("a"), "Shirt A", 1199, in_stock=False)],
    )
    assert changes[0]["kind"] == "back_in_stock"


def test_changes_are_persisted_not_just_returned():
    cur, changes = run([item("a", "Shirt A", "₹999")], [prior(key_of("a"), "Shirt A", 1199)])
    assert len(cur.changes) == len(changes) == 1
