"""
SciWiki batch orchestrator.

Reads topics.csv produced by topic_collector. For each row:

    has_wp_article=1  -> route through the wikipedia mode (translate
                         the existing English Wikipedia article)
    has_wp_article=0  -> route through the wikidata mode (synthesize a
                         stub from structured Wikidata fields)

Both routes produce wikitext. SciWiki categories are appended to every
output. Optionally Taxonbar is added (gated by TARGET_WIKI_HAS_TAXONBAR).

Output: one bulk MediaWiki XML per language and, if enabled, one XML file per article.
"""
from __future__ import annotations

import csv
import logging
import time
from pathlib import Path
from typing import Iterator

import requests

from config import flags
from output import write_mediawiki_xml, slugify
from sciwiki.categories import inject_sciwiki_categories, inject_taxonbar
from utils.text_metrics import maybe_expand_to_min_words

log = logging.getLogger(__name__)


def _read_topics(csv_path: Path) -> Iterator[dict]:
    with csv_path.open(encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            yield row


def _fetch_wikipedia_source(title: str, lang: str = None) -> str | None:
    """
    Fetch raw wikitext for a Wikipedia article in the given language
    (defaults to SOURCE_LANG). Returns None if the article doesn't
    exist or fetch failed.
    """
    lang = lang or flags.SOURCE_LANG or "en"
    try:
        r = requests.get(
            f"https://{lang}.wikipedia.org/w/api.php",
            params={
                "action":   "query",
                "titles":   title,
                "prop":     "revisions",
                "rvprop":   "content",
                "rvslots":  "main",
                "format":   "json",
                "formatversion": "2",
            },
            headers={"User-Agent": flags.WIKI_USER_AGENT},
            timeout=flags.HTTP_TIMEOUT,
        )
        r.raise_for_status()
        pages = r.json().get("query", {}).get("pages", [])
        for p in pages:
            if p.get("missing"):
                return None
            revs = p.get("revisions", [])
            if revs:
                return revs[0].get("slots", {}).get("main", {}).get("content")
    except Exception as e:
        log.warning("WP %s fetch failed for %s: %s", lang, title, e)
    return None


def _render_wikidata_stub(qid: str, domain: str) -> tuple[str, str] | None:
    """
    Run the wikidata-mode synthesis path: fetch Q-ID, validate, render.
    Returns (title, article_wikitext) or None on failure.

    For non-English SciWiki runs, optional English-first fallback translation
    can be enabled with SCIWIKI_TRANSLATE_WIKIDATA_FALLBACK=True. This keeps
    the reusable English/Jinja template as the canonical source and then uses
    the structure-aware Wikipedia translator to translate headings/prose while
    preserving wiki syntax. It prevents languages without dedicated Jinja
    templates from getting English headings in fallback stubs.
    """
    from extractors import fetch_single_record
    from renderers import ArticleRenderer
    from verifiers import validate_batch

    try:
        record = fetch_single_record(qid, domain)
    except Exception as e:
        log.warning("Wikidata fetch failed for %s: %s", qid, e)
        return None
    if not record:
        return None
    [validated] = validate_batch([record], domain)
    if not validated.get("_valid"):
        return None

    title = (record.get("itemLabel")
             or record.get("taxonName")
             or qid)

    render_lang = (
        "en" if getattr(flags, "SCIWIKI_TRANSLATE_WIKIDATA_FALLBACK", False)
        and flags.TARGET_LANG != "en"
        else flags.TARGET_LANG
    )

    try:
        renderer = ArticleRenderer(domain, render_lang)
        article  = renderer.render(validated)
    except Exception as e:
        log.warning("Render failed for %s: %s", qid, e)
        return None

    if render_lang == "en" and flags.TARGET_LANG != "en":
        try:
            from wiki_translate import WikipediaArticleTranslator
            translator = WikipediaArticleTranslator(
                target_lang=flags.TARGET_LANG,
                source_lang="en",
            )
            new_title, article, _cats = translator.translate_article(
                title, article, qid=qid,
            )
            title = new_title
        except Exception as e:
            log.warning("Fallback stub translation failed for %s: %s", qid, e)
            return None

    return title, article


def _use_target_language_source(title: str) -> tuple[str, str] | None:
    """
    Step 1 of source-first routing: try to fetch the article from the
    TARGET-LANGUAGE Wikipedia directly. If it exists, return it AS-IS
    (no translation needed - native grammar, native categories).
    """
    src = _fetch_wikipedia_source(title, lang=flags.TARGET_LANG)
    if not src:
        return None


    from wiki_translate import WikipediaArticleTranslator, sandbox_safe

    translator = WikipediaArticleTranslator(
        target_lang=flags.TARGET_LANG,
        source_lang=flags.TARGET_LANG,
    )
    try:
        new_title, new_text, _ = translator.translate_article(title, src)
    except Exception as e:
        log.warning("native %s page sanitise failed for %s: %s",
                    flags.TARGET_LANG, title, e)
        return None
    return new_title, new_text


def _translate_english_wikipedia(title: str) -> tuple[str, str] | None:
    """
    Step 3 of source-first routing: fetch English Wikipedia, translate
    to TARGET_LANG. Returns (new_title, body) or None.

    Also the default behaviour of the old _translate_wikipedia()
    function under "translate_first" routing.
    """
    from wiki_translate import WikipediaArticleTranslator

    src = _fetch_wikipedia_source(title, lang="en")
    if not src:
        return None
    translator = WikipediaArticleTranslator(
        target_lang=flags.TARGET_LANG,
        source_lang="en",
    )
    try:
        new_title, new_text, _cats = translator.translate_article(title, src)
    except Exception as e:
        log.warning("WP en->%s translate failed for %s: %s",
                    flags.TARGET_LANG, title, e)
        return None
    return new_title, new_text


def _translate_wikipedia(title: str) -> tuple[str, str] | None:
    """Legacy name. Old behaviour: translate from English Wikipedia."""
    return _translate_english_wikipedia(title)


def render_one_topic(
    title: str,
    qid: str = "",
    domain: str = "species",
    has_wp_article: bool = False,
) -> tuple[str, str] | None:
    """
    Render a single SciWiki topic. Returns (title, article_wikitext)
    or None on failure.

    Routing dispatched on flags.SCIWIKI_ROUTING:

      "source_first" (default - recommended for production):
         1. Try native-language Wikipedia (e.g. mr.wiki for mr target)
         2. Try Wikidata stub in target language
         3. (if SCIWIKI_FALLBACK_TO_ENGLISH) Translate en.wiki article
         4. Skip

      "translate_first":
         1. If has_wp_article -> translate from English
         2. Else Wikidata stub

      "stub_only":
         1. Wikidata stub (or skip if no QID)
    """
    routing = flags.SCIWIKI_ROUTING
    result: tuple[str, str] | None = None

    if routing == "stub_only":
        if qid:
            log.info("[WD stub-only] %s (%s)", title, qid)
            result = _render_wikidata_stub(qid, domain)

    elif routing == "source_first":
        log.info("[native:%s] %s", flags.TARGET_LANG, title)
        result = _use_target_language_source(title)


        if result is None and qid:
            log.info("[WD stub] %s (%s) in %s",
                     title, qid, flags.TARGET_LANG)
            result = _render_wikidata_stub(qid, domain)


        if (result is None
                and has_wp_article
                and flags.SCIWIKI_FALLBACK_TO_ENGLISH):
            log.info("[en->%s translate] %s", flags.TARGET_LANG, title)
            result = _translate_english_wikipedia(title)

    else:
        if has_wp_article:
            log.info("[WP en->%s] %s", flags.TARGET_LANG, title)
            result = _translate_english_wikipedia(title)
        if result is None and qid:
            log.info("[WD stub] %s (%s)", title, qid)
            result = _render_wikidata_stub(qid, domain)

    if result is None:
        return None

    new_title, article = result

    article = inject_sciwiki_categories(article, flags.TARGET_LANG, domain)

    article = inject_taxonbar(article, domain)

    article = maybe_expand_to_min_words(article, flags.TARGET_LANG, new_title)

    return new_title, article


def run_sciwiki_bulk(
    topics_csv: str | Path = "data/input/topics.csv",
    max_records: int | None = None,
) -> int:
    """
    BULK mode. Reads topics CSV, routes each to the appropriate mode,
    emits one big import.xml ready for Special:Import.
    """
    topics_csv = Path(topics_csv)
    if not topics_csv.exists():
        log.error("topics CSV missing: %s (run sciwiki.topic_collector first)",
                  topics_csv)
        return 0

    rendered: list[tuple[str, str]] = []
    skipped, count = 0, 0

    print("=" * 72)
    print("  SciWiki BULK Mode")
    print(f"  TOPICS_CSV           = {topics_csv}")
    print(f"  TARGET_LANG          = {flags.TARGET_LANG}")
    print(f"  SCIWIKI_ENABLED      = {flags.SCIWIKI_ENABLED}")
    print(f"  TARGET_WIKI_HAS_TAXONBAR = {flags.TARGET_WIKI_HAS_TAXONBAR}")
    print(f"  TRANSLATION_BACKEND  = {flags.TRANSLATION_BACKEND}")
    print(f"  MAX_RECORDS          = {max_records}")
    print("=" * 72)

    out_dir = Path(flags.OUTPUT_DIR) / flags.TARGET_LANG / "sciwiki"
    out_dir.mkdir(parents=True, exist_ok=True)
    split_dir: Path | None = None
    split_written = 0
    if getattr(flags, "SCIWIKI_XML_WRITE_SPLIT", False):
        split_dir_name = getattr(flags, "SCIWIKI_SPLIT_XML_DIR", "split_xml")
        split_dir = out_dir / split_dir_name
        split_dir.mkdir(parents=True, exist_ok=True)

    for row in _read_topics(topics_csv):
        if max_records and count >= max_records:
            break
        count += 1

        title  = row.get("title", "").strip()
        qid    = row.get("qid", "").strip()
        domain = row.get("domain", "species").strip() or "species"
        has_wp = row.get("has_wp_article", "").strip() == "1"

        if not title:
            skipped += 1
            continue

        result = render_one_topic(title, qid, domain, has_wp)
        if result is None:
            log.info("[SKIP] %s", title)
            skipped += 1
            continue

        rendered.append(result)
        if split_dir is not None:
            split_written += 1
            item_title, _body = result
            file_name = f"{split_written:05d}_{slugify(item_title)}.xml"
            split_xml_path = split_dir / file_name
            write_mediawiki_xml(
                [result],
                split_xml_path,
                site_lang=flags.TARGET_LANG,
            )
        time.sleep(0.05)

    log.info("rendered %d articles, skipped %d", len(rendered), skipped)

    if not rendered:
        return 0

    if getattr(flags, "SCIWIKI_XML_WRITE_BULK", True):
        bulk_xml_path = out_dir / "sciwiki_import.xml"
        write_mediawiki_xml(rendered, bulk_xml_path, site_lang=flags.TARGET_LANG)
        log.info("wrote bulk SciWiki XML at %s", bulk_xml_path)

    if split_dir is not None:
        log.info("wrote %d separate XML files in %s", split_written, split_dir)

    if not getattr(flags, "SCIWIKI_XML_WRITE_BULK", True) and not getattr(flags, "SCIWIKI_XML_WRITE_SPLIT", False):
        log.warning("no SciWiki XML output written: both bulk and split XML outputs are disabled")

    return len(rendered)


def run_sciwiki_single(
    titles: list[str] | None = None,
) -> int:
    """
    SINGLE mode. For each title in the list, resolve QID + domain on the
    fly, render one article, write it as an individual .wiki file.

    Useful for debugging, ad-hoc generation, or running on a curated
    list of important pages that don't justify a CSV.
    """
    from sciwiki.topic_collector import (
        infer_domain,
        resolve_qid,
        has_wikipedia_article,
    )
    from output import write_wiki

    if titles is None:
        titles = flags.SCIWIKI_SINGLE_TITLES
    if not titles:
        log.error("SCIWIKI_SINGLE_TITLES is empty - nothing to do")
        return 0

    print("=" * 72)
    print("  SciWiki SINGLE Mode")
    print(f"  TITLES               = {len(titles)} title(s)")
    print(f"  TARGET_LANG          = {flags.TARGET_LANG}")
    print(f"  SCIWIKI_ENABLED      = {flags.SCIWIKI_ENABLED}")
    print(f"  TRANSLATION_BACKEND  = {flags.TRANSLATION_BACKEND}")
    print("=" * 72)

    out_dir = Path(flags.OUTPUT_DIR) / flags.TARGET_LANG / "sciwiki" / "single"
    out_dir.mkdir(parents=True, exist_ok=True)

    rendered = 0
    skipped  = 0


    for i, title in enumerate(titles, 1):
        log.info("[%d/%d] resolving %r", i, len(titles), title)


        qid    = resolve_qid(title) or ""
        domain = infer_domain(title, title)
        has_wp = has_wikipedia_article(title)

        log.info("    qid=%s domain=%s has_wp=%s", qid, domain, has_wp)

        result = render_one_topic(title, qid, domain, has_wp)
        if result is None:
            log.warning("[SKIP] %r (no WP article and no QID)", title)
            skipped += 1
            continue

        new_title, article = result
        path = write_wiki(article, new_title, out_dir)
        log.info("    wrote %s", path)
        rendered += 1
        time.sleep(0.1)

    log.info("single mode: %d rendered, %d skipped", rendered, skipped)
    return rendered


def run_sciwiki_batch(
    topics_csv: str | Path = "data/input/topics.csv",
    max_records: int | None = None,
    titles: list[str] | None = None,
) -> int:
    """
    Dispatch entry. Picks bulk vs single based on SCIWIKI_MODE flag.
    Kept under the original name for backwards compatibility with main.py.
    """
    if flags.SCIWIKI_MODE == "single":
        return run_sciwiki_single(titles=titles)
    return run_sciwiki_bulk(topics_csv=topics_csv, max_records=max_records)


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    run_sciwiki_batch(max_records=10)
