"""
Unified pipeline orchestrator.

Two pipelines, selected by SOURCE_MODE:

  SOURCE_MODE = "wikidata"
    Synthesize articles from Wikidata structured records.
    Bulk SPARQL or single Q-ID input. Stub-quality output.

  SOURCE_MODE = "wikipedia"
    Translate existing Wikipedia articles. MediaWiki XML input.
    Wiki-quality output (as good as the source articles).

All behaviour controlled by flags in config/flags.py.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from config import flags
from utils import setup_logging
from utils.text_metrics import maybe_expand_to_min_words

log = logging.getLogger(__name__)


def banner_common() -> None:
    print("=" * 72)
    print("  Unified Article Generation Pipeline")
    print("=" * 72)
    print(f"  SOURCE_MODE         = {flags.SOURCE_MODE!r}")
    print(f"  TARGET_LANG         = {flags.TARGET_LANG}")
    print(f"  USE_LLM             = {flags.USE_LLM!r}")
    print(f"  USE_TRANSLATION     = {flags.USE_TRANSLATION}  ({flags.TRANSLATION_BACKEND})")
    print(f"  USE_TRANSLITERATION = {flags.USE_TRANSLITERATION}  ({flags.TRANSLITERATION_BACKEND})")
    print(f"  USE_WIKI_LOOKUP     = {flags.USE_WIKI_LOOKUP}")
    print(f"  OUTPUT_FORMAT       = {flags.OUTPUT_FORMAT}")
    print(f"  USE_REGISTRY        = {flags.USE_REGISTRY}  ({flags.UPDATE_MODE})")


def run_wikidata_mode() -> int:
    """The original synthesis pipeline."""
    from extractors import (
        WikidataExtractor, fetch_single_record, detect_domain_from_qid,
    )
    from verifiers import validate_batch, cross_reference_batch
    from renderers import ArticleRenderer
    from output import (
        write_wiki, write_html, write_mediawiki_xml, publish_pywikibot,
        load_registry, save_registry, should_publish, update_registry,
    )


    if flags.DOMAIN == "auto":
        if flags.INPUT_MODE != "single":
            log.warning("DOMAIN='auto' only supported in single mode; using species")
            domain = "species"
        else:
            domain = detect_domain_from_qid(flags.SINGLE_QID)
    else:
        domain = flags.DOMAIN

    print(f"  DOMAIN              = {domain}")
    print(f"  INPUT_MODE          = {flags.INPUT_MODE}")
    if flags.INPUT_MODE == "single":
        print(f"    SINGLE_QID        = {flags.SINGLE_QID}")
    print(f"  USE_EXTERNAL_VERIFICATION = {flags.USE_EXTERNAL_VERIFICATION}")
    print("=" * 72)


    if flags.INPUT_MODE == "single":
        try:
            records = [fetch_single_record(flags.SINGLE_QID, domain)]
        except Exception as e:
            log.error("single fetch failed (%s); using sample", e)
            sample = (Path(__file__).parent / "data" / "samples" /
                      f"{domain}_sample.json")
            records = json.loads(sample.read_text(encoding="utf-8"))[:1] if sample.exists() else []
    else:
        records = WikidataExtractor().extract(domain, flags.MAX_RECORDS or 100)
        if not records:
            sample = (Path(__file__).parent / "data" / "samples" /
                      f"{domain}_sample.json")
            if sample.exists():
                records = json.loads(sample.read_text(encoding="utf-8"))

    log.info("loaded %d records.", len(records))

    records = validate_batch(records, domain)
    valid = [r for r in records if r.get("_valid")]
    if flags.USE_EXTERNAL_VERIFICATION:
        valid = cross_reference_batch(valid, domain)

    renderer = ArticleRenderer(domain, flags.TARGET_LANG)
    out_dir = Path(flags.OUTPUT_DIR) / flags.TARGET_LANG / domain
    registry_path = Path(flags.REGISTRY_PATH)
    registry = load_registry(registry_path) if flags.USE_REGISTRY else {}
    rendered: list[tuple[str, str]] = []
    skipped = 0

    for rec in valid:
        title = rec.get("itemLabel") or rec.get("taxonName") or "untitled"
        try:
            article = renderer.render(rec)
        except Exception as e:
            log.exception("render failed for %s: %s", title, e)
            continue

        article = maybe_expand_to_min_words(article, flags.TARGET_LANG, title)

        qid = (rec.get("item", "")).rsplit("/entity/", 1)[-1] or title
        if flags.USE_REGISTRY and not should_publish(qid, article, registry, flags.UPDATE_MODE):
            log.info("[SKIP] no change for %s", title)
            skipped += 1
            continue

        rendered.append((title, article))
        if flags.DRY_RUN:
            continue

        if flags.OUTPUT_FORMAT == "wiki":
            write_wiki(article, title, out_dir)
        elif flags.OUTPUT_FORMAT == "html":
            write_html(article, title, out_dir)
        elif flags.OUTPUT_FORMAT == "pywikibot":
            try:
                publish_pywikibot(article, title, flags.PYWIKIBOT_SUMMARY,
                                  flags.PYWIKIBOT_SITE_FAMILY,
                                  flags.PYWIKIBOT_SITE_CODE)
            except Exception as e:
                log.error("publish failed for %s: %s", title, e)

        if flags.USE_REGISTRY:
            update_registry(qid, title, domain, article, registry)

    if flags.OUTPUT_FORMAT == "xml" and not flags.DRY_RUN and rendered:
        xml_path = out_dir / "import.xml"
        write_mediawiki_xml(rendered, xml_path, site_lang=flags.TARGET_LANG)
        if flags.USE_REGISTRY:
            for title, article in rendered:
                for rec in valid:
                    if (rec.get("itemLabel") or rec.get("taxonName")) == title:
                        qid = (rec.get("item", "")).rsplit("/entity/", 1)[-1] or title
                        update_registry(qid, title, domain, article, registry)
                        break

    if flags.USE_REGISTRY:
        save_registry(registry_path, registry)
    if flags.USE_WIKI_LOOKUP:
        try:
            from translators.wiki_lookup import get_wiki_lookup
            get_wiki_lookup().save()
        except Exception as e:
            log.warning("could not save wiki cache: %s", e)

    print(f"\nDone. {len(rendered)} articles generated, {skipped} skipped.")
    return 0


def run_wikipedia_mode() -> int:
    """The new translation pipeline."""
    from wiki_translate import (
        WikipediaArticleTranslator, read_xml, filter_articles,
    )
    from output import (
        write_wiki, write_mediawiki_xml,
        load_registry, save_registry, should_publish, update_registry,
    )

    print(f"  WIKIPEDIA_XML_INPUT = {flags.WIKIPEDIA_XML_INPUT}")
    print("=" * 72)

    xml_path = Path(flags.WIKIPEDIA_XML_INPUT)
    if not xml_path.exists():
        log.error("Wikipedia XML input not found: %s", xml_path)
        log.error("Either provide a real export or use SOURCE_MODE='wikidata'.")
        return 1

    articles = read_xml(xml_path)
    articles = filter_articles(articles)
    log.info("after filtering: %d main-namespace articles", len(articles))

    if flags.MAX_RECORDS:
        articles = articles[: flags.MAX_RECORDS]

    translator = WikipediaArticleTranslator(
        target_lang=flags.TARGET_LANG,
        source_lang=flags.SOURCE_LANG,
    )

    out_dir = Path(flags.OUTPUT_DIR) / flags.TARGET_LANG / "wikipedia"
    registry_path = Path(flags.REGISTRY_PATH)
    registry = load_registry(registry_path) if flags.USE_REGISTRY else {}
    rendered: list[tuple[str, str]] = []
    skipped = 0

    for article in articles:
        try:
            new_title, new_text, new_cats = translator.translate_article(
                article.title, article.text,
            )
        except Exception as e:
            log.exception("translate failed for %s: %s", article.title, e)
            continue

        new_text = maybe_expand_to_min_words(new_text, flags.TARGET_LANG, article.title)


        key = f"wp:{article.page_id}" if article.page_id else f"wp:{article.title}"
        if flags.USE_REGISTRY and not should_publish(key, new_text, registry, flags.UPDATE_MODE):
            log.info("[SKIP] no change for %s", article.title)
            skipped += 1
            continue

        rendered.append((new_title, new_text))
        if flags.DRY_RUN:
            continue

        if flags.OUTPUT_FORMAT == "wiki":
            write_wiki(new_text, new_title, out_dir)
        elif flags.OUTPUT_FORMAT == "html":
            from output.writer import write_html
            write_html(new_text, new_title, out_dir)

        if flags.USE_REGISTRY:
            update_registry(key, new_title, "wikipedia", new_text, registry)

    if flags.OUTPUT_FORMAT == "xml" and not flags.DRY_RUN and rendered:
        xml_out = out_dir / "import.xml"
        write_mediawiki_xml(rendered, xml_out, site_lang=flags.TARGET_LANG)
        log.info("wrote bulk MediaWiki XML at %s", xml_out)

    if flags.USE_REGISTRY:
        save_registry(registry_path, registry)
    if flags.USE_WIKI_LOOKUP:
        try:
            from translators.wiki_lookup import get_wiki_lookup
            get_wiki_lookup().save()
        except Exception as e:
            log.warning("could not save wiki cache: %s", e)

    print(f"\nDone. {len(rendered)} articles translated, {skipped} skipped.")
    return 0


def run(argv: list[str] | None = None) -> int:
    setup_logging(flags.LOG_LEVEL)


    import argparse
    p = argparse.ArgumentParser(
        description="Unified article-generation pipeline.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python main.py                       # use flags as configured\n"
            "  python main.py --mode sciwiki        # override SOURCE_MODE\n"
            "  python main.py --sciwiki-mode single \\\n"
            "       --titles 'Azadirachta indica' 'Ficus religiosa'\n"
            "  python main.py --lang te --max 100   # quick budget run\n"
            "  python main.py --upload-xml output/hi/sciwiki/sciwiki_import.xml  # dry run\n"
            "  python main.py --upload-xml output/hi/sciwiki/sciwiki_import.xml --upload-live\n"
        ),
    )
    p.add_argument("--mode", choices=["wikidata", "wikipedia", "sciwiki"],
                   help="override SOURCE_MODE")
    p.add_argument("--sciwiki-mode", choices=["bulk", "single"],
                   help="override SCIWIKI_MODE")
    p.add_argument("--lang",         help="override TARGET_LANG")
    p.add_argument("--max",  type=int, dest="max_records",
                   help="override MAX_RECORDS")
    p.add_argument("--titles", nargs="+",
                   help="titles to render in SciWiki single mode (overrides "
                        "SCIWIKI_SINGLE_TITLES)")
    p.add_argument("--split-xml", action="store_true",
                   help="in SciWiki bulk mode, also write one XML file per article under split_xml/")
    p.add_argument("--no-bulk-xml", action="store_true",
                   help="in SciWiki bulk mode, do not write the combined sciwiki_import.xml file")
    p.add_argument("--split-xml-dir",
                   help="directory name under output/<lang>/sciwiki/ for separate XML files")
    p.add_argument("--upload-xml",
                   help="upload/preview a generated MediaWiki XML file one page at a time via Pywikibot")
    p.add_argument("--upload-live", action="store_true",
                   help="actually save pages when used with --upload-xml; default is dry-run")
    p.add_argument("--upload-limit", type=int,
                   help="upload/preview only the first N XML pages")
    p.add_argument("--upload-skip-existing", action="store_true",
                   help="skip pages that already exist on the target wiki")
    args = p.parse_args(argv)

    if args.upload_xml:
        from output.xml_uploader import upload_xml_pages
        print("=" * 72)
        print("  Pywikibot XML Upload")
        print("=" * 72)
        print(f"  XML_INPUT          = {args.upload_xml}")
        print(f"  SITE               = {flags.PYWIKIBOT_SITE_FAMILY}:{flags.PYWIKIBOT_SITE_CODE}")
        print(f"  DRY_RUN            = {not args.upload_live}")
        print(f"  LIMIT              = {args.upload_limit if args.upload_limit is not None else flags.PYWIKIBOT_XML_LIMIT}")
        print("=" * 72)
        results = upload_xml_pages(
            args.upload_xml,
            site_family=flags.PYWIKIBOT_SITE_FAMILY,
            site_code=flags.PYWIKIBOT_SITE_CODE,
            summary=flags.PYWIKIBOT_SUMMARY,
            dry_run=not args.upload_live,
            limit=args.upload_limit if args.upload_limit is not None else flags.PYWIKIBOT_XML_LIMIT,
            skip_existing=args.upload_skip_existing or flags.PYWIKIBOT_XML_SKIP_EXISTING,
            only_main=flags.PYWIKIBOT_XML_ONLY_MAIN,
            minor=flags.PYWIKIBOT_XML_MINOR_EDIT,
            sleep=flags.PYWIKIBOT_XML_SLEEP_SECONDS,
        )
        counts = {}
        for r in results:
            counts[r.status] = counts.get(r.status, 0) + 1
            msg = f" - {r.message}" if r.message else ""
            print(f"[{r.status}] {r.title}{msg}")
        print("Summary:", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "no pages")
        return 1 if counts.get("error") else 0

    if args.mode:         flags.SOURCE_MODE  = args.mode
    if args.sciwiki_mode: flags.SCIWIKI_MODE = args.sciwiki_mode
    if args.lang:         flags.TARGET_LANG  = args.lang
    if args.max_records:  flags.MAX_RECORDS  = args.max_records
    if args.split_xml:    flags.SCIWIKI_XML_WRITE_SPLIT = True
    if args.no_bulk_xml:  flags.SCIWIKI_XML_WRITE_BULK = False
    if args.split_xml_dir: flags.SCIWIKI_SPLIT_XML_DIR = args.split_xml_dir

    banner_common()
    if flags.SOURCE_MODE == "wikidata":
        return run_wikidata_mode()
    if flags.SOURCE_MODE == "wikipedia":
        return run_wikipedia_mode()
    if flags.SOURCE_MODE == "sciwiki":
        from sciwiki.batch import run_sciwiki_batch
        n = run_sciwiki_batch(
            max_records=flags.MAX_RECORDS,
            titles=args.titles,
        )
        print(f"\nSciWiki: produced {n} articles.")
        return 0
    log.error("unknown SOURCE_MODE=%r", flags.SOURCE_MODE)
    return 2


if __name__ == "__main__":
    raise SystemExit(run())
