"""
SciWiki category injection + Taxonbar handling.

When SCIWIKI_ENABLED=True, every article gets 3 extra categories appended:
    SciWiki Articles
    SciWiki <Language> Articles
    SciWiki <Language> <Domain> Articles

The "Category:" prefix is auto-localised based on target language using
the same CATEGORY_PREFIX dict as wiki_translate.

When TARGET_WIKI_HAS_TAXONBAR=True, a {{Taxonbar}} marker is appended to
species articles. When False (default), nothing is added - the wikitable
infobox already conveys all the taxonomy info, and {{Taxonbar}} would
fail with Lua errors on sandboxes that lack the template tree.
"""
from __future__ import annotations

import logging
import re

from config import flags

log = logging.getLogger(__name__)


CATEGORY_PREFIX = {
    "en": "Category",
    "te": "వర్గం",
    "hi": "श्रेणी",
    "ta": "பகுப்பு",
    "kn": "ವರ್ಗ",
    "ml": "വർഗ്ഗം",
    "bn": "বিষয়শ্রেণী",
    "mr": "वर्ग",
    "gu": "શ્રેણી",
}


def sciwiki_categories(target_lang: str, domain: str) -> list[str]:
    """
    Build the 3 SciWiki category links for a given language and domain.
    Returns the actual wikitext lines, ready to append to an article.

    Each output line looks like '[[Category:SciWiki Articles]]' in
    English, '[[వర్గం:SciWiki Articles]]' in Telugu, etc.
    """
    if not flags.SCIWIKI_ENABLED:
        return []

    prefix    = CATEGORY_PREFIX.get(target_lang, "Category")
    proj      = flags.SCIWIKI_PROJECT_NAME
    lang_name = flags.SCIWIKI_LANGUAGE_NAMES.get(target_lang, target_lang)
    dom_name  = flags.SCIWIKI_DOMAIN_NAMES.get(domain, domain.capitalize())

    return [
        f"[[{prefix}:{proj} Articles]]",
        f"[[{prefix}:{proj} {lang_name} Articles]]",
        f"[[{prefix}:{proj} {lang_name} {dom_name} Articles]]",
    ]


def inject_sciwiki_categories(
    article: str,
    target_lang: str,
    domain: str,
) -> str:
    """
    Append SciWiki categories to a rendered article. Idempotent: if the
    SciWiki categories are already present, doesn't duplicate them.
    """
    cats = sciwiki_categories(target_lang, domain)
    if not cats:
        return article

    new_lines = []
    for line in cats:
        if line in article:
            continue
        new_lines.append(line)

    if not new_lines:
        return article


    if not article.endswith("\n"):
        article += "\n"
    return article + "\n".join(new_lines) + "\n"


def inject_taxonbar(article: str, domain: str) -> str:
    """
    Append {{Taxonbar}} to species articles only when the target wiki
    has the Taxonbar/Module:Taxonbar chain installed.

    Default OFF on sandboxes - the wikitable infobox already shows the
    taxonomy, and Taxonbar would raise Lua errors if its dependencies
    aren't available.
    """
    if not flags.TARGET_WIKI_HAS_TAXONBAR:
        return article
    if domain != "species":
        return article
    if "{{Taxonbar" in article:
        return article

    m = re.search(r"^\[\[(?:Category|వర్గం|श्रेणी|பகுப்பு|ವರ್ಗ|വർഗ്ഗം|বিষয়শ্রেণী|वर्ग|શ્રેણી):",
                  article, flags=re.MULTILINE)
    insert = "{{Taxonbar}}\n\n"
    if m:
        return article[:m.start()] + insert + article[m.start():]
    return article.rstrip() + "\n\n" + insert
