"""
Rule-based validator. Catches missing critical fields, impossible values
and obvious inconsistencies. Does not use any LLM.
"""
from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)


REQUIRED_FIELDS = {
    "species":           ["itemLabel", "taxonName"],
    "chemicals":         ["itemLabel"],
    "minerals":          ["itemLabel"],
    "astronomy":         ["itemLabel"],
    "biography":         ["itemLabel"],
    "disease":           ["itemLabel"],
    "scholarly_article": ["itemLabel"],
}


def validate(record: dict[str, Any], domain: str) -> tuple[bool, list[str]]:
    """Return (is_valid, list_of_issues) for a single record."""
    issues: list[str] = []

    for field in REQUIRED_FIELDS.get(domain, ["itemLabel"]):
        if not record.get(field):
            issues.append(f"missing required field: {field}")


    if domain == "chemicals":
        try:
            mw = float(record.get("molarMass") or 0)
            if mw and not (0 < mw < 1e6):
                issues.append(f"implausible molar mass: {mw}")
        except (ValueError, TypeError):
            issues.append("molar mass not numeric")

    if domain == "astronomy":
        try:
            mag = record.get("apparentMagnitude")
            if mag and not (-30 < float(mag) < 30):
                issues.append(f"implausible magnitude: {mag}")
        except (ValueError, TypeError):
            pass

    return (len(issues) == 0, issues)


def validate_batch(
    records: list[dict[str, Any]], domain: str
) -> list[dict[str, Any]]:
    """Validate every record; annotate with `_valid` and `_issues`."""
    out = []
    for r in records:
        ok, issues = validate(r, domain)
        r["_valid"] = ok
        r["_issues"] = issues
        if not ok:
            log.warning("record %s has issues: %s", r.get("itemLabel"), issues)
        out.append(r)
    return out
