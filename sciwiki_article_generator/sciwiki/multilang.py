"""
Multi-language SciWiki production runner.

Runs the same collected topics.csv once per target language using the
article counts configured in flags.SCIWIKI_LANGUAGE_TARGETS.

Example:
    python3 -m sciwiki.topic_collector
    python3 -m sciwiki.multilang

Or override languages/counts:
    python3 -m sciwiki.multilang --langs hi te --max 100
"""
from __future__ import annotations

import argparse
import logging
from pathlib import Path

from config import flags
from utils import setup_logging
from sciwiki.batch import run_sciwiki_bulk

log = logging.getLogger(__name__)


def run_multilang(
    topics_csv: str | Path = "data/input/topics.csv",
    languages: list[str] | None = None,
    max_per_language: int | None = None,
) -> dict[str, int]:
    """
    Generate one SciWiki XML import per configured language.

    Returns a mapping such as {"te": 30000, "hi": 30000} with the actual
    number of rendered articles for each language. If topics.csv has fewer
    usable rows than the requested target, the actual number will be lower.
    """
    setup_logging(flags.LOG_LEVEL)

    targets = dict(getattr(flags, "SCIWIKI_LANGUAGE_TARGETS", {}))
    if languages:
        targets = {lang: targets.get(lang, max_per_language or flags.MAX_RECORDS or 100)
                   for lang in languages}
    if max_per_language is not None:
        targets = {lang: max_per_language for lang in targets}

    if not targets:
        log.error("No languages configured. Set SCIWIKI_LANGUAGE_TARGETS in config/flags.py")
        return {}


    flags.SOURCE_MODE = "sciwiki"
    flags.SCIWIKI_ENABLED = True
    flags.SCIWIKI_MODE = "bulk"
    flags.OUTPUT_FORMAT = "xml"

    results: dict[str, int] = {}
    original_lang = flags.TARGET_LANG
    original_max = flags.MAX_RECORDS

    try:
        for lang, target_count in targets.items():
            flags.TARGET_LANG = lang
            flags.MAX_RECORDS = int(target_count)
            print("=" * 72)
            print(f"  SciWiki multi-language run: {lang} target={target_count}")
            print("=" * 72)
            results[lang] = run_sciwiki_bulk(
                topics_csv=topics_csv,
                max_records=int(target_count),
            )
    finally:
        flags.TARGET_LANG = original_lang
        flags.MAX_RECORDS = original_max

    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate SciWiki XML imports for multiple languages.",
    )
    parser.add_argument("--topics-csv", default="data/input/topics.csv")
    parser.add_argument("--langs", nargs="+", help="subset of language codes, e.g. hi te ta")
    parser.add_argument("--max", type=int, help="override all configured target counts")
    args = parser.parse_args(argv)

    results = run_multilang(
        topics_csv=args.topics_csv,
        languages=args.langs,
        max_per_language=args.max,
    )
    print("\nSciWiki multi-language results:")
    for lang, count in results.items():
        print(f"  {lang}: {count} articles")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
