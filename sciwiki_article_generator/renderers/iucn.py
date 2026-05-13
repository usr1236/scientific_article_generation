"""
IUCN Red List status code normalizer.

Wikidata returns conservation status as human-readable English ("Least
Concern", "Endangered"). MediaWiki templates expect 2-letter IUCN codes
("LC", "EN").

This module normalises any reasonable input to the canonical code. If
the input doesn't map cleanly, we return None - the caller should then
omit the field rather than emit something invalid.
"""
from __future__ import annotations


IUCN_CODES = {

    "EX":  ("Extinct",                  ["extinct"]),
    "EW":  ("Extinct in the Wild",      ["extinct in the wild", "extinct wild"]),
    "CR":  ("Critically Endangered",    ["critically endangered", "critical"]),
    "EN":  ("Endangered",               ["endangered"]),
    "VU":  ("Vulnerable",               ["vulnerable"]),
    "NT":  ("Near Threatened",          ["near threatened", "near-threatened"]),
    "LC":  ("Least Concern",            ["least concern", "least-concern"]),
    "DD":  ("Data Deficient",           ["data deficient", "data-deficient"]),
    "NE":  ("Not Evaluated",            ["not evaluated"]),
}


def normalize_iucn(raw: str | None) -> str | None:
    """
    Return the canonical 2-letter IUCN code for any input form.
    Returns None when the input doesn't recognisably map to a code.

    Examples:
      normalize_iucn("Least Concern") -> "LC"
      normalize_iucn("LC")            -> "LC"
      normalize_iucn("lc")            -> "LC"
      normalize_iucn("endangered")    -> "EN"
      normalize_iucn("అల్ప ఆందోళన")    -> None  (Telugu phrase, fall through)
      normalize_iucn("")              -> None
    """
    if not raw:
        return None
    s = raw.strip()


    upper = s.upper()
    if upper in IUCN_CODES:
        return upper


    lower = s.lower()
    for code, (name, aliases) in IUCN_CODES.items():
        if lower == name.lower() or lower in aliases:
            return code

    return None


def iucn_label(code: str | None) -> str | None:
    """Reverse: get the canonical English label for a code."""
    if not code:
        return None
    entry = IUCN_CODES.get(code.upper())
    return entry[0] if entry else None
