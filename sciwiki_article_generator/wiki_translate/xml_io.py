"""
MediaWiki XML import/export.

read_xml()  - parse a MediaWiki Special:Export file into Article records
write_xml() - emit a Special:Import-compatible XML (already exists in
              output/writer.py for the wikidata mode; this module reuses it)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

import xml.etree.ElementTree as ET

log = logging.getLogger(__name__)

MW_NS = {"mw": "http://www.mediawiki.org/xml/export-0.11/"}

MW_NS_ALT = {"mw": "http://www.mediawiki.org/xml/export-0.10/"}


@dataclass
class Article:
    """One Wikipedia article extracted from an XML dump."""
    title: str
    namespace: int
    page_id: str
    revision_id: str
    text: str
    timestamp: str = ""
    contributor: str = ""

    def is_main_namespace(self) -> bool:
        return self.namespace == 0

    def is_category(self) -> bool:
        return self.namespace == 14


def _detect_namespace(root: ET.Element) -> dict[str, str]:
    """Figure out which mediawiki XML namespace this dump uses."""
    tag = root.tag
    if "}" in tag:
        ns_uri = tag.split("}", 1)[0][1:]
        return {"mw": ns_uri}
    return MW_NS


def read_xml(path: str | Path) -> list[Article]:
    """Parse a MediaWiki XML dump and return Article records."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Wikipedia XML not found: {path}")

    log.info("parsing wikipedia XML: %s", path)
    tree = ET.parse(path)
    root = tree.getroot()
    ns = _detect_namespace(root)

    articles: list[Article] = []
    for page in root.findall("mw:page", ns):
        title_el = page.find("mw:title", ns)
        ns_el    = page.find("mw:ns", ns)
        id_el    = page.find("mw:id", ns)
        rev_el   = page.find("mw:revision", ns)

        if rev_el is None or title_el is None:
            continue

        text_el      = rev_el.find("mw:text", ns)
        rev_id_el    = rev_el.find("mw:id", ns)
        ts_el        = rev_el.find("mw:timestamp", ns)
        contrib_el   = rev_el.find("mw:contributor/mw:username", ns)

        articles.append(Article(
            title       = title_el.text or "",
            namespace   = int(ns_el.text) if ns_el is not None and ns_el.text else 0,
            page_id     = id_el.text if id_el is not None else "",
            revision_id = rev_id_el.text if rev_id_el is not None else "",
            text        = text_el.text if text_el is not None else "",
            timestamp   = ts_el.text if ts_el is not None else "",
            contributor = contrib_el.text if contrib_el is not None else "",
        ))

    log.info("loaded %d pages from XML", len(articles))
    return articles


def filter_articles(
    articles: list[Article],
    only_main: bool = True,
    skip_redirects: bool = True,
    skip_disambiguation: bool = True,
) -> list[Article]:
    """Drop categories, redirects, disambiguation pages, etc."""
    out = []
    for a in articles:
        if only_main and not a.is_main_namespace():
            continue
        if skip_redirects and a.text.lstrip().lower().startswith("#redirect"):
            continue
        if skip_disambiguation and "{{disambiguation" in a.text.lower():
            continue
        if not a.text.strip():
            continue
        out.append(a)
    return out
