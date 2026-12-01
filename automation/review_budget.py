"""Pure transitions for one private budget pool. Currency unit is one millionth of USD."""

import re

from automation.review import digest, require


def integer(value, *, minimum):
    require(type(value) is int and value >= minimum, "invalid bound or price")
    return value


def maximum_cost(input_bound, output_bound, input_price_per_million, output_price_per_million):
    """Standard input/output only. Fees, caching and optional tools must remain disabled."""
    scaled = (integer(input_bound, minimum=1) * integer(input_price_per_million, minimum=1)
              + integer(output_bound, minimum=1) * integer(output_price_per_million, minimum=1))
    return (scaled + 999_999) // 1_000_000


def validate_entries(entries):
    require(isinstance(entries, dict), "invalid ledger")
    for key, entry in entries.items():
        require(re.fullmatch(r"[a-f0-9]{64}", key) and isinstance(entry, dict),
                "invalid reservation identity")
        require(isinstance(entry.get("price_version"), str) and entry["price_version"],
                "missing price version")
        require(re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", entry["month"]), "invalid month")
        integer(entry["maximum"], minimum=1)
        if entry["actual"] is not None:
            require(integer(entry["actual"], minimum=0) <= entry["maximum"],
                    "booked cost exceeds reservation")


def reserve(entries, fingerprint, *, expected_digest, month, maximum, price_version, cap_usd):
    """Return a new ledger or the original object for a duplicate. Persist via atomic CAS."""
    validate_entries(entries)
    require(digest(entries) == expected_digest, "ledger revision changed")
    require(integer(cap_usd, minimum=1) <= 50, "budget exceeds the project ceiling")
    new = {"month": month, "maximum": maximum, "actual": None, "price_version": price_version}
    validate_entries({fingerprint: new})
    if fingerprint in entries:
        return entries
    require(all(entry["month"] == month or entry["actual"] is not None
                for entry in entries.values()), "unsettled reservation from another month")
    require(all(entry["month"] <= month for entry in entries.values()), "billing month regressed")
    committed = sum(entry["maximum"] if entry["actual"] is None else entry["actual"]
                    for entry in entries.values() if entry["month"] == month)
    require(committed + maximum <= cap_usd * 1_000_000, "shared monthly budget exhausted")
    return {**entries, fingerprint: new}


def settle(entries, fingerprint, *, expected_digest, provider_month, actual):
    """Apply a verified final bill once; absence of a bill never releases a reservation."""
    validate_entries(entries)
    require(digest(entries) == expected_digest, "ledger revision changed")
    entry = entries.get(fingerprint)
    require(entry is not None and provider_month == entry["month"], "billing month unresolved")
    require(integer(actual, minimum=0) <= entry["maximum"], "actual cost exceeds reservation")
    if entry["actual"] is not None:
        require(entry["actual"] == actual, "conflicting settlement")
        return entries
    return {**entries, fingerprint: {**entry, "actual": actual}}
