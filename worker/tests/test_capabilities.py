"""The scoping output drives a form the user fills in and submits for
approval, so an invented setting would render as a control promising
something no code does. Everything the model returns is checked back
against the catalogue.
"""

from agents import capabilities as cap


def test_invented_settings_are_rejected_not_rendered():
    """The dangerous answer: plausible, useful-sounding, unimplemented."""
    out = cap.validate({
        "summary": "s",
        "changes": [
            {"field": "captcha_solving", "value": True, "reason": "site has a captcha"},
            {"field": "max_pages", "value": 5, "reason": "more results"},
        ],
        "unsupported": [],
    })
    assert [c["field"] for c in out["changes"]] == ["max_pages"]
    assert any("captcha_solving" in u["request"] for u in out["unsupported"])


def test_out_of_range_is_clamped_to_what_the_platform_honours():
    out = cap.validate({
        "summary": "s",
        "changes": [{"field": "max_pages", "value": 9999, "reason": "everything"}],
        "unsupported": [],
    })
    assert out["changes"][0]["value"] == cap.CAPABILITIES["max_pages"]["max"]


def test_retention_cannot_be_raised_past_the_plan():
    """Retention is sold now, so an over-long window is refused with the
    plan named rather than silently clamped — clamping would leave the user
    believing they got what they asked for."""
    out = cap.validate(
        {
            "summary": "s",
            "changes": [{"field": "retention_days", "value": 90, "reason": "keep history"}],
            "unsupported": [],
        },
        max_retention_days=7,
        plan_name="Hourly",
    )
    assert out["changes"] == []
    assert "Hourly" in out["unsupported"][0]["reason"]


def test_a_bad_choice_value_is_reported_rather_than_silently_accepted():
    out = cap.validate({
        "summary": "s",
        "changes": [{"field": "pagination_type", "value": "telepathy", "reason": "?"}],
        "unsupported": [],
    })
    assert out["changes"] == []
    assert out["unsupported"]


def test_changes_carry_the_spec_the_form_needs():
    out = cap.validate({
        "summary": "s",
        "changes": [{"field": "max_pages", "value": 3, "reason": "three pages"}],
        "unsupported": [],
    })
    change = out["changes"][0]
    assert change["type"] == "int"
    assert change["label"] and change["help"]
    assert change["min"] == 1


def test_model_reported_impossibilities_are_preserved():
    out = cap.validate({
        "summary": "s",
        "changes": [],
        "unsupported": [{"request": "log in as me", "reason": "connectors cannot authenticate"}],
    })
    assert out["unsupported"][0]["request"] == "log in as me"


def test_empty_change_set_is_valid():
    out = cap.validate({"summary": "nothing to do", "changes": [], "unsupported": []})
    assert out["changes"] == [] and out["unsupported"] == []


def test_numeric_strings_are_accepted():
    """Models answer with "5" as readily as 5, and dropping that reads to
    the user as the platform being unable to do it."""
    out = cap.validate({
        "summary": "s",
        "changes": [{"field": "max_pages", "value": "5", "reason": "five pages"}],
        "unsupported": [],
    })
    assert out["changes"][0]["value"] == 5


def test_boolean_strings_are_accepted():
    out = cap.validate({
        "summary": "s",
        "changes": [{"field": "notify_on_finish", "value": "true", "reason": "tell me"}],
        "unsupported": [],
    })
    assert out["changes"][0]["value"] is True


def test_a_missing_value_is_still_reported_not_silently_applied():
    out = cap.validate({
        "summary": "s",
        "changes": [{"field": "max_pages", "reason": "more pages"}],
        "unsupported": [],
    })
    assert out["changes"] == []
    assert out["unsupported"]


# --- plan limits ------------------------------------------------------------

def test_a_schedule_the_plan_cannot_buy_is_refused_with_the_reason():
    """Rendering a control the API then rejects is worse than saying up
    front which plan it needs — this is the moment someone decides to
    upgrade."""
    out = cap.validate(
        {
            "summary": "s",
            "changes": [{"field": "run_every_minutes", "value": 15, "reason": "fresh data"}],
            "unsupported": [],
        },
        min_interval_minutes=1440,
        plan_name="Free",
    )
    assert out["changes"] == []
    reason = out["unsupported"][0]["reason"]
    assert "Free" in reason and "1440" in reason


def test_a_schedule_within_the_plan_is_allowed():
    out = cap.validate(
        {
            "summary": "s",
            "changes": [{"field": "run_every_minutes", "value": 60, "reason": "hourly"}],
            "unsupported": [],
        },
        min_interval_minutes=60,
        plan_name="Hourly",
    )
    assert out["changes"][0]["value"] == 60


def test_manual_is_never_gated_by_plan():
    out = cap.validate(
        {
            "summary": "s",
            "changes": [{"field": "run_every_minutes", "value": 0, "reason": "manual"}],
            "unsupported": [],
        },
        min_interval_minutes=1440,
        plan_name="Free",
    )
    assert out["changes"][0]["value"] == 0


def test_a_refusal_is_not_shown_twice():
    """The model often both proposes a change and lists it as impossible.
    Ours is the one checked against the real plan, so it is the one kept."""
    out = cap.validate(
        {
            "summary": "s",
            "changes": [{"field": "run_every_minutes", "value": 15, "reason": "fresh"}],
            "unsupported": [
                {"request": "run_every_minutes: 15", "reason": "needs a higher tier"}
            ],
        },
        min_interval_minutes=1440,
        plan_name="Free",
    )
    assert len(out["unsupported"]) == 1
    assert "Free" in out["unsupported"][0]["reason"]


def test_retention_beyond_the_plan_is_refused_with_the_reason():
    out = cap.validate(
        {
            "summary": "s",
            "changes": [{"field": "retention_days", "value": 7, "reason": "keep a week"}],
            "unsupported": [],
        },
        max_retention_days=3,
        plan_name="Free",
    )
    assert out["changes"] == []
    assert "Free" in out["unsupported"][0]["reason"]


def test_retention_within_the_plan_is_allowed():
    out = cap.validate(
        {
            "summary": "s",
            "changes": [{"field": "retention_days", "value": 3, "reason": "three days"}],
            "unsupported": [],
        },
        max_retention_days=3,
        plan_name="Free",
    )
    assert out["changes"][0]["value"] == 3


# --- fields the markup never shows -----------------------------------------

def test_api_field_names_finds_nested_keys():
    """A listing API returns category, mrp and stock as fields; the rendered
    markup shows a styled subset. Knowing the API's shape is what turns
    "not possible" into "yes, from the API"."""
    payloads = [{
        "url": "https://api.test/plp",
        "json": {"products": [{"name": "Shirt", "mrp": 1999, "meta": {"category": "Shirts"}}]},
    }]
    names = cap.api_field_names(payloads)
    assert {"products", "name", "mrp", "meta", "category"} <= set(names)


def test_api_field_names_returns_names_not_values():
    """This goes into a prompt. The shape answers the question; the actual
    category of one product is not ours to paste around."""
    payloads = [{"json": {"customer_email": "someone@example.com"}}]
    names = cap.api_field_names(payloads)
    assert names == ["customer_email"]


def test_api_field_names_does_not_walk_a_thousand_products():
    payloads = [{"json": {"items": [{"f%d" % i: i} for i in range(1000)]}}]
    names = cap.api_field_names(payloads)
    assert len(names) < 10


def test_api_field_names_handles_no_payloads():
    assert cap.api_field_names([]) == []
