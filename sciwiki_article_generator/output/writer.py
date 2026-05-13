"""
Output writers. Four publication routes:
  wiki      - one .wiki file per article
  html      - one .html file per article (browser preview)
  xml       - one bulk Special:Import file (Document 1 Route 2)
  pywikibot - upload directly to a live MediaWiki (Document 1 Route 1)
"""
from __future__ import annotations

import logging
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

from config import flags

log = logging.getLogger(__name__)


def slugify(name: str) -> str:
    # Keep letters in non-Latin scripts along with combining marks
    # (e.g. Devanagari matras), while removing punctuation.
    s = "".join(
        ch for ch in name
        if ch.isalnum() or ch in " _-" or unicodedata.category(ch).startswith("M")
    ).strip().lower()
    return re.sub(r"[\s-]+", "_", s) or "article"


def write_wiki(article: str, title: str, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{slugify(title)}.wiki"
    path.write_text(article, encoding="utf-8")
    return path


def write_html(article: str, title: str, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    html = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<title>{escape(title)}</title></head><body>"
        f"<h1>{escape(title)}</h1><pre>{escape(article)}</pre>"
        "</body></html>"
    )
    path = out_dir / f"{slugify(title)}.html"
    path.write_text(html, encoding="utf-8")
    return path


def write_mediawiki_xml(
    articles: list[tuple[str, str]],
    out_path: Path,
    site_lang: str = "en",
) -> Path:
    """
    Build a single Special:Import-compatible XML containing every article.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    start_id = int(
        getattr(
            flags,
            "XML_ARTICLE_ID_START",
            getattr(flags, "SCIWIKI_ARTICLE_ID_START", 60000),
        )
    )
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<mediawiki xmlns="http://www.mediawiki.org/xml/export-0.11/" '
        f'version="0.11" xml:lang="{site_lang}">',
        '  <siteinfo>',
        '    <sitename>UnifiedArticlePipeline</sitename>',
        '    <generator>UnifiedArticlePipeline 1.0</generator>',
        '    <case>first-letter</case>',
        '  </siteinfo>',
    ]
    for idx, (title, body) in enumerate(articles):
        page_id = start_id + idx
        rev_id = start_id + len(articles) + idx
        parts.append("  <page>")
        parts.append(f"    <title>{escape(title)}</title>")
        parts.append("    <ns>0</ns>")
        parts.append(f"    <id>{page_id}</id>")
        parts.append("    <revision>")
        parts.append(f"      <id>{rev_id}</id>")
        parts.append(f"      <timestamp>{now}</timestamp>")
        parts.append('      <contributor>'
                     '<username>UnifiedArticlePipeline</username>'
                     '<id>0</id></contributor>')
        parts.append('      <comment>Automated article creation</comment>')
        parts.append('      <model>wikitext</model>')
        parts.append('      <format>text/x-wiki</format>')
        parts.append(
            f'      <text xml:space="preserve">{escape(body)}</text>'
        )
        parts.append("    </revision>")
        parts.append("  </page>")
    parts.append("</mediawiki>")
    out_path.write_text("\n".join(parts), encoding="utf-8")
    return out_path


def publish_pywikibot(
    article: str,
    title: str,
    summary: str,
    site_family: str,
    site_code: str,
) -> str:
    """
    Direct upload to a live MediaWiki via Pywikibot. Requires a configured
    user-config.py (see Pywikibot docs).
    """
    try:
        import pywikibot
    except ImportError:
        raise RuntimeError(
            "pywikibot not installed. "
            "pip install pywikibot, then run `pwb generate_user_files`."
        )
    site = pywikibot.Site(site_code, site_family)
    page = pywikibot.Page(site, title)
    page.text = article
    page.save(summary=summary)
    return page.full_url()
