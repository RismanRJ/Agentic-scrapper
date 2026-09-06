"""Twelve products is healthy for a curated drops page and catastrophic for
a 500-item catalogue, so health is judged against a connector's own history
and never against an absolute number.
"""

from pipeline import health


def test_zero_is_broken_regardless_of_history():
    status, detail = health.assess(0, [])
    assert status == "broken"
    assert "nothing" in detail


def test_a_collapse_against_a_stable_history_is_broken():
    """The failure this exists for: markup changed, selectors match a
    fraction, the job still reports success."""
    status, detail = health.assess(4, [50, 51, 49, 50, 52])
    assert status == "broken"
    assert "50" in detail


def test_a_dip_is_degraded_not_broken():
    status, _ = health.assess(28, [50, 51, 49, 50, 52])
    assert status == "degraded"


def test_a_normal_run_is_ok():
    status, _ = health.assess(48, [50, 51, 49, 50, 52])
    assert status == "ok"


def test_growth_is_not_a_problem():
    status, _ = health.assess(120, [50, 51, 49])
    assert status == "ok"


def test_a_new_connector_is_not_judged_on_no_history():
    """Calling a connector broken on its second run teaches people to
    ignore the alert."""
    status, _ = health.assess(5, [4])
    assert status == "ok"


def test_one_bad_day_does_not_set_the_new_normal():
    """Median, not mean: a single zero-ish run must not drag the baseline
    down far enough to make the next collapse look normal."""
    status, _ = health.assess(10, [50, 50, 1, 50, 50])
    assert status == "broken"
