"""
Sandbox-safe template cleanup pass.

Wikipedia mode preserves source wikitext byte-perfect. That is correct
for translation, but wrong for the IndicWiki sandbox which lacks the
Lua / template infrastructure that English Wikipedia depends on.

This module post-processes a translated article and either removes or
replaces templates that would cause Lua errors on a bare MediaWiki
install. The replacements use the same self-contained-wikitable style
as the wikidata-mode stub templates.

Run order: parse → translate → rebuild → THIS PASS → sciwiki cats.

When TARGET_WIKI_HAS_TAXONBAR / TARGET_WIKI_HAS_SPECIESBOX flags are
ON, the corresponding templates are left intact (the target wiki can
render them).
"""
from __future__ import annotations

import logging
import re

from config import flags

log = logging.getLogger(__name__)


_STRIP_TEMPLATES = {

    "IPAc-en", "IPA-en", "IPA-all", "IPA-de", "IPA-fr", "IPA-es",
    "IPA", "IPAblink", "IPAslink", "IPAlink",
    "Pronunciation",

    "Lang", "Lang-en", "Lang-de", "Lang-fr", "Lang-la", "Lang-grc",
    "Transliteration", "Transl",

    "Short description",

    "Use dmy dates", "Use mdy dates", "Use British English",
    "Use American English",

    "Multiple issues", "More citations needed", "Citation needed",
    "Refimprove", "Cleanup", "Unreferenced",

    "Sfn", "Sfnp", "Harvnb", "Harv",

    "Convert", "Cvt",
    "Wikidata", "Wikidata image",
}


_TAXONOMY_TEMPLATES = {
    "Automatic taxobox", "Speciesbox", "Taxobox", "Subspeciesbox",
    "Hybridbox", "Infraspeciesbox", "Virusbox", "Paraphyletic group",
    "Italic title", "Taxonomy",
}


_TAXONBAR_TEMPLATES = {"Taxonbar"}


_CHEMBOX_TEMPLATES = {"Chembox", "Drugbox"}


def _find_balanced_template(text: str, start: int) -> int:
    """Find the closing }} that matches the {{ at start. Handles nesting.
    Returns position AFTER the }} or -1."""
    if not text.startswith("{{", start):
        return -1
    depth = 0
    i = start
    n = len(text)
    while i < n:
        if text.startswith("{{", i):
            depth += 1
            i += 2
        elif text.startswith("}}", i):
            depth -= 1
            i += 2
            if depth == 0:
                return i
        else:
            i += 1
    return -1


def _template_name(text: str, open_pos: int) -> str:
    """Extract the template name from a {{Name|...}} starting at open_pos."""

    i = open_pos + 2
    n = len(text)
    name_chars = []
    while i < n:
        ch = text[i]
        if ch in "|}\n":
            break
        name_chars.append(ch)
        i += 1
    return "".join(name_chars).strip()


def _build_strip_set() -> set[str]:
    """Compose the active strip set based on target-wiki flags."""
    s = set(_STRIP_TEMPLATES)
    if not flags.TARGET_WIKI_HAS_SPECIESBOX:
        s |= _TAXONOMY_TEMPLATES
    if not flags.TARGET_WIKI_HAS_TAXONBAR:
        s |= _TAXONBAR_TEMPLATES
    if not flags.TARGET_WIKI_HAS_CHEMBOX:
        s |= _CHEMBOX_TEMPLATES
    return s


def _build_taxobox_replacement(template_body: str) -> str:
    """
    Build a self-contained wikitable infobox from an {{Automatic taxobox}}
    or {{Speciesbox}} template body. Extracts |name=, |taxon=, |authority=,
    |image=, |image_caption=, |subdivision=, |fossil_range= and emits the
    same green-headed wikitable that the wikidata-mode species template uses.

    Returns empty string if nothing useful could be extracted.
    """
    params: dict[str, str] = {}

    body = template_body[2:-2] if template_body.startswith("{{") else template_body

    parts: list[str] = []
    depth = 0
    cur = []
    for ch in body:
        if ch == "|" and depth == 0:
            parts.append("".join(cur)); cur = []
        else:
            if ch == "{": depth += 1
            elif ch == "}": depth -= 1
            cur.append(ch)
    parts.append("".join(cur))

    for part in parts[1:]:
        if "=" not in part:
            continue
        k, _, v = part.partition("=")
        params[k.strip().lower()] = v.strip()

    name        = params.get("name", "")
    taxon       = params.get("taxon", "")
    image       = params.get("image", "")
    caption     = params.get("image_caption", "")
    authority   = params.get("authority", "")
    fossil      = params.get("fossil_range", "")
    subdivision = params.get("subdivision", "")
    sub_ranks   = params.get("subdivision_ranks", "")

    if not name and not taxon:
        return ""

    rows = []
    rows.append('{| class="infobox biota" style="width:22em;text-align:left;font-size:88%"')
    rows.append("|-")
    rows.append(f'! colspan="2" style="text-align:center;font-size:125%;'
                f'background:#90EE90" | {name or taxon}')
    if fossil:
        rows.append("|-")
        rows.append(f'| colspan="2" style="text-align:center" | '
                    f"'''Temporal range:''' {fossil}")
    if image:
        rows.append("|-")
        rows.append(f'| colspan="2" style="text-align:center" | '
                    f"[[File:{image}|240px]]")
        if caption:
            rows.append("|-")
            rows.append(f'| colspan="2" style="text-align:center;font-size:90%" | '
                        f"{caption}")
    rows.append("|-")
    rows.append('! colspan="2" style="text-align:center;background:#cee0f2" | '
                'Scientific classification')
    if taxon:
        rows.append("|-")
        rows.append(f"| **Taxon:** || ''{taxon}''")
    if authority:
        rows.append("|-")
        rows.append(f"| **Authority:** || {authority}")
    if subdivision:
        rows.append("|-")
        label = (sub_ranks or "Subdivision").rstrip("s") + ":"
        rows.append(f'! colspan="2" style="background:#cee0f2" | {sub_ranks or "Subdivision"}')
        rows.append("|-")
        rows.append(f'| colspan="2" | {subdivision}')
    rows.append("|}")
    return "\n".join(rows) + "\n"


def sanitize_templates(article: str) -> str:
    """
    Walk the article, find every {{...}} block, decide what to do:
      - Taxonomy template -> rebuild as self-contained wikitable
      - Other Lua-heavy template in strip set -> drop entirely
      - Anything else -> leave intact

    Result: an article that renders cleanly on a bare MediaWiki install
    without imported Lua modules or template trees.
    """
    strip_set = _build_strip_set()
    rebuild_set = _TAXONOMY_TEMPLATES if not flags.TARGET_WIKI_HAS_SPECIESBOX else set()

    out: list[str] = []
    i = 0
    n = len(article)

    while i < n:
        if not article.startswith("{{", i):
            out.append(article[i])
            i += 1
            continue

        end = _find_balanced_template(article, i)
        if end < 0:
            out.append(article[i])
            i += 1
            continue

        name = _template_name(article, i)
        body = article[i:end]

        if name in rebuild_set:
            replacement = _build_taxobox_replacement(body)
            if replacement:
                log.debug("Replaced {{%s}} with wikitable infobox", name)
                out.append(replacement)
            else:
                log.debug("Dropped {{%s}} (no usable params)", name)
        elif name in strip_set:
            log.debug("Stripped {{%s}}", name)

            if i + len(body) < n and article[i + len(body)] == "\n":
                end += 1
        else:

            out.append(body)

        i = end

    return "".join(out)


def remove_dangling_plural_suffixes(article: str) -> str:
    """
    Fix #3: prose translation often leaves English plural suffixes
    dangling after wikilinks because the link target wasn't translated.
    Real examples:
        [[echinoderm]]एस   ("echinoderm-s" with Hindi 's')
        [[sea star]]एस      same problem
        [[fish]]es          English plural left
        [[mouse]]i / mice   plural variants

    Strategy: detect `]]<suffix>` where suffix is one of the common
    English plural endings ('s', 'es', 'ies') OR transliterations
    thereof in Indic scripts. Strip the suffix entirely - cleaner than
    trying to translate it.
    """


    suffixes = [

        r"s\b", r"es\b", r"ies\b",

        "एस", "ज़",

        "స్",

        "ஸ்",

        "স",

    ]
    pattern = r"\]\](" + "|".join(suffixes) + r")"
    return re.sub(pattern, "]]", article)


_PROMPT_ECHO_PATTERNS = [
    re.compile(
        r"Please provide the text you would like to have translated into [A-Za-z]+\.?",
        re.IGNORECASE,
    ),
    re.compile(
        r"कृपया वह पाठ प्रदान करें जिसे आप .*? में अनुवादित करना चाहते हैं\.?",
        re.IGNORECASE,
    ),
]


def remove_prompt_echo_artifacts(article: str) -> str:
    """
    Strip common LLM/translator prompt-echo artifacts that sometimes leak
    into content as plain sentences.
    """
    out = article
    for pat in _PROMPT_ECHO_PATTERNS:
        out = pat.sub("", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out


def normalize_wikitext_boundaries(article: str) -> str:
    """
    Repair common boundary-collapses where translated text swallows wiki
    structure delimiters into prose.
    """
    out = article

    # Table boundaries and row separators should start on their own lines.
    out = re.sub(r"(?<!\n)(\{\|)", r"\n\1", out)
    out = re.sub(r"(?<!\n)(\|\-)", r"\n\1", out)
    out = re.sub(r"(?<!\n)(\|\})", r"\n\1", out)
    out = re.sub(r"(?<!\n)(\!\s)", r"\n\1", out)
    out = re.sub(r"(?<!\n)(\|\s'''[^|]+'''\s\|\|)", r"\n\1", out)

    # Headings and bullet lists need line boundaries.
    out = re.sub(r"(?<!\n)(==\s*[^=\n]+?\s*==)", r"\n\1", out)
    out = re.sub(r"(==\s*[^=\n]+?\s*==)(?!\n)", r"\1\n", out)
    out = re.sub(r"(?<!\n)(\*\s)", r"\n\1", out)

    # Category links should start at line boundaries.
    out = re.sub(
        r"(?<!\n)(\[\[(?:Category|वर्ग|श्रेणी):)",
        r"\n\1",
        out,
        flags=re.IGNORECASE,
    )

    out = re.sub(r"\n{3,}", "\n\n", out)
    return out


def sandbox_safe(article: str) -> str:
    """
    Convenience entry: run all sanitisation passes in the right order.
    """
    article = sanitize_templates(article)
    article = remove_dangling_plural_suffixes(article)
    article = remove_prompt_echo_artifacts(article)
    article = normalize_wikitext_boundaries(article)
    return article
