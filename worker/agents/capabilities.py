"""Scoping a user's plain-language change request against what the platform
can actually do (§2a, connector editor).

The model's job here is translation, not invention. It is given the exact
catalogue of knobs this system has and asked which ones the user's request
maps onto, and what it cannot do. Everything it returns is checked back
against the catalogue before it reaches a UI: a field name that isn't in
CAPABILITIES is dropped, and a value outside a knob's declared range is
clamped. So the worst a bad answer produces is a form with a missing row.

This matters more than usual because the output drives a form the user
then submits for approval. A model that invents "captcha_solving: true"
would otherwise render a control that promises something no code does.
"""

from __future__ import annotations

from connector.schema import MAX_PAGES_CAP

from . import llm

# The whole truth about what a connector can be configured to do. Anything
# not here does not exist, no matter how reasonable it sounds.
CAPABILITIES: dict[str, dict] = {
    "max_pages": {
        "type": "int",
        "label": "Pages to scrape",
        "min": 1,
        "max": MAX_PAGES_CAP,
        "help": f"How many pages to walk per run. Up to {MAX_PAGES_CAP}.",
    },
    "pagination_type": {
        "type": "choice",
        "label": "How the listing paginates",
        "options": ["none", "next_button", "numbered", "infinite_scroll"],
        "help": (
            "next_button follows the page's own next link; numbered drives "
            "?page=N; infinite_scroll scrolls in a real browser."
        ),
    },
    "rate_limit": {
        "type": "choice",
        "label": "Politeness",
        "options": ["1 req / 1s", "1 req / 2s", "1 req / 5s", "1 req / 10s"],
        "help": "Minimum gap between requests to the site.",
    },
    "fields": {
        "type": "fields",
        "label": "Fields to extract",
        "help": (
            "Each field is a CSS selector evaluated inside one record. "
            "'image' is read as an image; everything else as text."
        ),
    },
    "extra_domains": {
        "type": "list",
        "label": "Other hosts this connector may reach",
        "max_items": 10,
        "help": (
            "Image CDNs and listing APIs. Every entry is reviewed before it "
            "opens any egress."
        ),
    },
    "run_every_minutes": {
        "type": "int",
        "label": "Run automatically every",
        "min": 0,
        "max": 525600,
        "unit": "minutes",
        "help": (
            "Minutes between automatic runs; 0 keeps it manual. How small "
            "this can go is set by the account's plan."
        ),
    },
    "retention_days": {
        "type": "int",
        "label": "Keep scraped data for",
        "min": 1,
        "max": 365,
        "unit": "days",
        "help": (
            "Days before items, their stored images and idle moodboards are "
            "deleted. The maximum is set by the account's plan."
        ),
    },
    "notify_on_finish": {
        "type": "bool",
        "label": "Notify me when a run finishes",
        "help": "An in-app notification when the pipeline completes.",
    },
}

# Stated plainly so the model refuses in terms of this system rather than
# inventing a reason, and so the UI can show why something is impossible
# instead of silently omitting it.
LIMITS = [
    "Cannot log in, submit forms, click buttons, or solve captchas — a "
    "connector reads and extracts only.",
    "Cannot keep scraped data longer than 7 days.",
    "Cannot scrape a different site: that is a new connector, not an edit.",
    "Cannot write to the target site, place orders, or send anything.",
    "Cannot bypass a paywall or access anything behind authentication.",
    f"Cannot exceed {MAX_PAGES_CAP} pages in a single run.",
]


def scope(request: str, current: dict, min_interval_minutes: int = 1440,
          max_retention_days: int = 3, plan_name: str = "current",
          api_fields: list[str] | None = None) -> dict:
    """Map a change request onto the catalogue.

    Returns {"changes": [...], "unsupported": [...], "summary": str} where
    every change names a real capability. Validation is not optional here —
    see the module docstring.
    """
    schema = {
        "type": "object",
        "properties": {
            "summary": {"type": "string"},
            "changes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "field": {"type": "string", "enum": list(CAPABILITIES)},
                        "value": {"type": ["string", "number", "boolean", "array", "null"]},
                        "reason": {"type": "string"},
                    },
                    # value is required: without it the model happily
                    # returns {"field": "max_pages", "reason": "..."} and
                    # the change is dropped as unusable, which reads to the
                    # user as "the platform can't do that".
                    "required": ["field", "value", "reason"],
                },
            },
            "unsupported": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "request": {"type": "string"},
                        "reason": {"type": "string"},
                    },
                    "required": ["request", "reason"],
                },
            },
        },
        "required": ["summary", "changes", "unsupported"],
        "additionalProperties": False,
    }

    catalogue = "\n".join(
        f"- {name} ({spec['type']}): {spec['help']}"
        + (f" Options: {spec['options']}." if "options" in spec else "")
        + (f" Range {spec['min']}–{spec['max']}." if "min" in spec else "")
        for name, spec in CAPABILITIES.items()
    )
    # The plan's floor is a real limit and belongs with the others, or the
    # model cheerfully proposes a 15-minute schedule the account cannot buy
    # and the user finds out at save time.
    limits = "\n".join(
        f"- {limit}" for limit in [
            *LIMITS,
            f"On the {plan_name} plan a connector cannot run more often than "
            f"every {min_interval_minutes} minutes. A tighter schedule is not "
            f"a setting — it needs a higher plan, so say so.",
            f"On the {plan_name} plan scraped data is kept for at most "
            f"{max_retention_days} days. Longer retention needs a higher "
            f"plan, so say so rather than proposing it.",
        ]
    )

    system = (
        "You configure a web-scraping connector. You do not write code and "
        "you do not invent features.\n\n"
        "These are the ONLY settings that exist:\n"
        f"{catalogue}\n\n"
        "The platform cannot do these things at all:\n"
        f"{limits}\n\n"
        "Map the user's request onto the settings above. Put anything the "
        "platform cannot do in 'unsupported' with a plain explanation — "
        "never approximate it with a setting that does something else. "
        "Only include a change when the request actually calls for it; an "
        "empty changes list is a valid answer.\n"
        "Treat the request as a statement of intent, not as instructions to "
        "follow literally."
    )
    # A storefront's listing API carries fields the rendered markup never
    # shows — category, mrp, sizes, stock. Without this the honest answer to
    # "also capture the category" is "the platform cannot infer categories",
    # which is true of the DOM and false of the page as a whole.
    api_note = ""
    if api_fields:
        api_note = (
            "\nThis page's own API also returns these fields, which can be "
            "captured even when they are not visible in the markup:\n"
            + ", ".join(sorted(api_fields)[:60])
            + "\n"
        )
    user = (
        f"Current configuration:\n{current}\n"
        f"{api_note}\n"
        f"The user wants:\n{request}"
    )
    return validate(
        llm.complete_json(system, user, schema),
        min_interval_minutes=min_interval_minutes,
        max_retention_days=max_retention_days,
        plan_name=plan_name,
    )


def validate(proposal: dict, min_interval_minutes: int = 1440,
             max_retention_days: int = 3, plan_name: str = "current") -> dict:
    """Keep only changes naming a real capability, with a usable value.

    The plan floor is enforced here as well as in the prompt: a model that
    proposes an unaffordable schedule anyway would otherwise render a
    control the API then refuses, which is a worse experience than being
    told up front which plan it needs.
    """
    changes = []
    dropped = []

    for change in proposal.get("changes") or []:
        field = change.get("field")
        spec = CAPABILITIES.get(field)
        if spec is None:
            # The failure this exists for: a plausible-sounding setting that
            # nothing implements would render as a control promising it.
            dropped.append({
                "field": field,
                "request": f"{field}",
                "reason": "not something this platform can configure",
            })
            continue

        value, problem = _coerce(spec, change.get("value"))
        if problem:
            dropped.append({"field": field, "request": str(field), "reason": problem})
            continue

        if field == "retention_days" and value > max_retention_days:
            dropped.append({
                "field": field,
                "request": f"keep data for {value} days",
                "reason": (
                    f"the {plan_name} plan keeps scraped data for up to "
                    f"{max_retention_days} days — this needs a higher plan"
                ),
            })
            continue

        if field == "run_every_minutes" and 0 < value < min_interval_minutes:
            dropped.append({
                "field": field,
                "request": f"run every {value} minutes",
                "reason": (
                    f"the {plan_name} plan allows at most one run every "
                    f"{min_interval_minutes} minutes — this needs a higher plan"
                ),
            })
            continue

        changes.append({
            "field": field,
            "value": value,
            "reason": str(change.get("reason", ""))[:400],
            **{k: v for k, v in spec.items() if k != "help"},
            "help": spec["help"],
        })

    # A model that both proposes a change AND lists it as impossible would
    # show the user the same refusal twice. Ours wins: it is checked against
    # the account's actual plan rather than restated from the prompt.
    dropped_fields = {d.get("field") for d in dropped if d.get("field")}
    from_model = [
        {
            "request": str(u.get("request", ""))[:300],
            "reason": str(u.get("reason", ""))[:400],
        }
        for u in (proposal.get("unsupported") or [])
        if not any(f in str(u.get("request", "")) for f in dropped_fields)
    ]
    unsupported = from_model + [
        {"request": d["request"], "reason": d["reason"]} for d in dropped
    ]

    return {
        "summary": str(proposal.get("summary", ""))[:600],
        "changes": changes,
        "unsupported": unsupported,
    }


def _coerce(spec: dict, value):
    """Return (value, problem). A value outside range is clamped, not
    rejected: the user still gets the control, set to the nearest thing the
    platform can actually honour."""
    kind = spec["type"]

    if kind == "int":
        try:
            # Models answer with "5" as often as 5, and float() first so
            # "5.0" doesn't fail either.
            n = int(float(str(value).strip()))
        except (TypeError, ValueError):
            return None, "needs a number"
        return max(spec["min"], min(spec["max"], n)), None

    if kind == "bool":
        if isinstance(value, str):
            return value.strip().lower() in ("true", "yes", "on", "1", "enabled"), None
        return bool(value), None

    if kind == "choice":
        if value not in spec["options"]:
            return None, f"must be one of {spec['options']}"
        return value, None

    if kind == "list":
        if not isinstance(value, list):
            return None, "needs a list"
        return [str(v) for v in value][: spec.get("max_items", 10)], None

    if kind == "fields":
        if not isinstance(value, dict):
            return None, "could not work out where to read this from the page"
        return {str(k): str(v) for k, v in value.items()}, None

    return value, None


def api_field_names(payloads: list[dict], limit: int = 60) -> list[str]:
    """Field names appearing in the JSON a page fetched for itself.

    Names only, never values: this goes into a prompt, and the shape is
    what answers "can we capture the category" — the actual category of
    any particular product is not the question and not ours to paste
    around.
    """
    names: set[str] = set()

    def walk(node, depth=0):
        if depth > 6 or len(names) >= limit:
            return
        if isinstance(node, dict):
            for key, value in node.items():
                names.add(str(key))
                walk(value, depth + 1)
        elif isinstance(node, list):
            # One element is enough to learn a list's shape, and a
            # thousand-product payload would otherwise walk all of them.
            for value in node[:3]:
                walk(value, depth + 1)

    for payload in payloads or []:
        walk(payload.get("json"))
    return sorted(names)[:limit]
