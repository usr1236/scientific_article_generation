"""
Single-record Wikidata fetcher.

For publication-style workflows where you process one paper at a time
(supplied via SINGLE_QID), this module fetches all relevant claims for
that one item and returns a record dict matching the same shape used
by the bulk SPARQL extractor.

Also exposes detect_domain_from_qid() for auto-detection when
DOMAIN == "auto".
"""
from __future__ import annotations

import logging
from typing import Any

import requests

from config import flags
from extractors.sparql_queries import P31_TO_DOMAIN

log = logging.getLogger(__name__)

WIKIDATA_API = "https://www.wikidata.org/w/api.php"


def _api_get(qid: str, props: str = "claims|labels|descriptions|aliases") -> dict:
    """Low-level Wikidata API fetch."""
    r = requests.get(
        WIKIDATA_API,
        params={
            "action": "wbgetentities",
            "ids":    qid,
            "props":  props,
            "languages": flags.SOURCE_LANG,
            "format": "json",
        },
        headers={"User-Agent": flags.WIKI_USER_AGENT},
        timeout=flags.HTTP_TIMEOUT,
    )
    r.raise_for_status()
    return r.json().get("entities", {}).get(qid, {})


def detect_domain_from_qid(qid: str) -> str:
    """
    Look up the item's `instance of` (P31) and pick the matching domain.
    Falls back to "biography" for items with no recognised P31.
    """
    try:
        entity = _api_get(qid, props="claims")
    except Exception as e:
        log.warning("auto-detect failed for %s: %s; defaulting to biography", qid, e)
        return "biography"

    p31_claims = entity.get("claims", {}).get("P31", [])
    for claim in p31_claims:
        target = (
            claim.get("mainsnak", {})
                 .get("datavalue", {})
                 .get("value", {})
                 .get("id")
        )
        if not target:
            continue

        if target in P31_TO_DOMAIN:
            return P31_TO_DOMAIN[target]


    for claim in p31_claims:
        target = (
            claim.get("mainsnak", {})
                 .get("datavalue", {})
                 .get("value", {})
                 .get("id")
        )
        if target:
            domain = _walk_subclass(target, depth=4)
            if domain:
                return domain

    return "biography"


def _walk_subclass(qid: str, depth: int) -> str | None:
    """Follow P279 (subclass of) chains looking for a known domain root."""
    if depth <= 0:
        return None
    try:
        entity = _api_get(qid, props="claims")
    except Exception:
        return None
    if qid in P31_TO_DOMAIN:
        return P31_TO_DOMAIN[qid]
    for claim in entity.get("claims", {}).get("P279", []):
        parent = (
            claim.get("mainsnak", {})
                 .get("datavalue", {})
                 .get("value", {})
                 .get("id")
        )
        if parent and parent in P31_TO_DOMAIN:
            return P31_TO_DOMAIN[parent]
        if parent:
            found = _walk_subclass(parent, depth - 1)
            if found:
                return found
    return None


def _label(entity: dict, prop: str, lang: str = None) -> str:
    """Extract first label-like value from a claim list."""
    lang = lang or flags.SOURCE_LANG
    claims = entity.get("claims", {}).get(prop, [])
    for c in claims:
        v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(v, str):
            return v
        if isinstance(v, dict):
            if "id" in v:

                try:
                    sub = _api_get(v["id"], props="labels")
                    return sub.get("labels", {}).get(lang, {}).get("value", v["id"])
                except Exception:
                    return v["id"]
            if "time" in v:
                return v["time"]
            if "amount" in v:
                return v["amount"]
    return ""


def _all_labels(entity: dict, prop: str, lang: str = None) -> list[str]:
    """Extract every value from a claim list (for multi-valued props)."""
    lang = lang or flags.SOURCE_LANG
    out = []
    for c in entity.get("claims", {}).get(prop, []):
        v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, dict):
            if "id" in v:
                try:
                    sub = _api_get(v["id"], props="labels")
                    label = sub.get("labels", {}).get(lang, {}).get("value", v["id"])
                    out.append(label)
                except Exception:
                    out.append(v["id"])
            elif "time" in v:
                out.append(v["time"])
    return out


def fetch_single_record(qid: str, domain: str) -> dict[str, Any]:
    """
    Fetch all relevant fields for a single Q-ID, shaped to match what
    the bulk SPARQL extractor returns for the same domain.
    """
    log.info("fetching single record %s as %s", qid, domain)
    entity = _api_get(qid)

    label = (
        entity.get("labels", {})
              .get(flags.SOURCE_LANG, {})
              .get("value", qid)
    )
    description = (
        entity.get("descriptions", {})
              .get(flags.SOURCE_LANG, {})
              .get("value", "")
    )

    base = {
        "item":      f"http://www.wikidata.org/entity/{qid}",
        "itemLabel": label,
        "description": description,
    }


    if domain == "scholarly_article":
        base.update({
            "title":            _label(entity, "P1476"),
            "authorLabel":      _all_labels(entity, "P50"),
            "publishedInLabel": _label(entity, "P1433"),
            "publicationDate":  _label(entity, "P577"),
            "doi":              _label(entity, "P356"),
            "mainSubjectLabel": _all_labels(entity, "P921"),
            "image":            _label(entity, "P18"),
        })
    elif domain == "biography":
        base.update({
            "dob":              _label(entity, "P569"),
            "dod":              _label(entity, "P570"),
            "birthPlaceLabel":  _label(entity, "P19"),
            "citizenshipLabel": _all_labels(entity, "P27"),
            "occupationLabel":  _all_labels(entity, "P106"),
            "awardLabel":       _all_labels(entity, "P166"),
            "genderLabel":      _label(entity, "P21"),
            "image":            _label(entity, "P18"),
        })
    elif domain == "disease":
        base.update({
            "meshId":         _label(entity, "P486"),
            "icd10":          _label(entity, "P494"),
            "symptomLabel":   _all_labels(entity, "P780"),
            "causeLabel":     _all_labels(entity, "P828"),
            "treatmentLabel": _all_labels(entity, "P2176"),
            "image":          _label(entity, "P18"),
        })
    elif domain == "species":
        base.update({
            "taxonName":               _label(entity, "P225"),
            "parentTaxonLabel":        _label(entity, "P171"),
            "conservationStatusLabel": _label(entity, "P141"),
            "image":                   _label(entity, "P18"),
        })
    elif domain == "chemicals":
        base.update({
            "formula":      _label(entity, "P274"),
            "cas":          _label(entity, "P231"),
            "molarMass":    _label(entity, "P2067"),
            "meltingPoint": _label(entity, "P2101"),
            "boilingPoint": _label(entity, "P2102"),
            "inchi":        _label(entity, "P234"),
            "smiles":       _label(entity, "P233"),
        })

    return base
