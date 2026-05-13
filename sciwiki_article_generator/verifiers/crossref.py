"""
Crossref DOI enrichment for scholarly_article domain.

Given a DOI from a Wikidata record, fetch authoritative metadata from
Crossref: title, authors, journal, abstract, citation count, etc.
Pure rule-based merge - no LLM.
"""
from __future__ import annotations

import logging
from typing import Any

import requests

from config import flags

log = logging.getLogger(__name__)

CROSSREF_WORKS = "https://api.crossref.org/works/"


def fetch_crossref(doi: str) -> dict[str, Any]:
    """Fetch a Crossref work record by DOI."""
    if not doi:
        return {}
    headers = {"User-Agent": flags.WIKI_USER_AGENT}
    if flags.CROSSREF_MAILTO:
        headers["Mailto"] = flags.CROSSREF_MAILTO
    try:
        r = requests.get(
            CROSSREF_WORKS + doi,
            headers=headers,
            timeout=flags.CROSSREF_TIMEOUT,
        )
        r.raise_for_status()
        return r.json().get("message", {})
    except Exception as e:
        log.warning("crossref fetch failed for %s: %s", doi, e)
        return {}


def enrich_with_crossref(record: dict[str, Any]) -> dict[str, Any]:
    """
    Annotate a scholarly_article record with Crossref data.
    Wikidata wins on conflict; Crossref fills gaps and adds extras.
    """
    doi = record.get("doi")
    if not doi:
        record["_crossref_status"] = "no_doi"
        return record
    work = fetch_crossref(doi)
    if not work:
        record["_crossref_status"] = "fetch_failed"
        return record


    if not record.get("title"):
        titles = work.get("title", [])
        if titles:
            record["title"] = titles[0]


    if not record.get("authorLabel"):
        authors = []
        for a in work.get("author", []):
            given = a.get("given", "")
            family = a.get("family", "")
            full = f"{given} {family}".strip()
            if full:
                authors.append(full)
        if authors:
            record["authorLabel"] = authors


    if not record.get("publishedInLabel"):
        container = work.get("container-title", [])
        if container:
            record["publishedInLabel"] = container[0]


    if not record.get("publicationDate"):
        date_parts = (
            work.get("issued", {}).get("date-parts", [[None]])
        )
        if date_parts and date_parts[0] and date_parts[0][0]:
            parts = date_parts[0]
            record["publicationDate"] = "-".join(str(p) for p in parts)


    if work.get("abstract"):
        record["abstract"] = work["abstract"]


    if "is-referenced-by-count" in work:
        record["citation_count"] = work["is-referenced-by-count"]


    if work.get("publisher"):
        record["publisher"] = work["publisher"]

    record["_crossref_status"] = "ok"
    return record
