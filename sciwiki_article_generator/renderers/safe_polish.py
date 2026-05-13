"""
Safe LLM polish.

The naive approach - feed the entire wiki article to an LLM and ask it
to "rewrite for natural prose" - will frequently corrupt:

    {{Infobox ...}}     wiki templates
    [[Category:...]]    category links
    {{Reflist}}         template invocations
    <ref name="...">    XML-like ref tags
    == Section ==       MediaWiki section syntax

This module instead:

  1. Splits the rendered article into segments by line type:
      - PROTECTED: infobox blocks, ref tags, Reflist, categories,
                   section headers, list items
      - PROSE:     plain paragraphs of natural language
  2. Polishes only the prose segments by sending each through the LLM
     under a strict prompt.
  3. Reassembles the article by concatenating original protected lines
     with polished prose.

This way wiki syntax is byte-for-byte identical between input and
output; only sentences inside paragraphs change.
"""
from __future__ import annotations

import logging
import re

from config import flags

log = logging.getLogger(__name__)


_PROTECTED_PATTERNS = [
    re.compile(r"^\s*\{\|"),
    re.compile(r"^\s*\{\{"),
    re.compile(r"^\s*\}\}"),
    re.compile(r"^\s*\|\}"),
    re.compile(r"^\s*\|"),
    re.compile(r"^\s*!"),
    re.compile(r"^\s*\[\[Category:", re.IGNORECASE),
    re.compile(r"^\s*\[\[వర్గం:"),
    re.compile(r"^\s*\[\[श्रेणी:"),
    re.compile(r"^\s*==.*==\s*$"),
    re.compile(r"^\s*\*"),
    re.compile(r"^\s*#"),
    re.compile(r"^\s*<ref"),
    re.compile(r"^\s*</ref>"),
    re.compile(r"^\s*$"),
]


def _is_protected(line: str) -> bool:
    return any(p.search(line) for p in _PROTECTED_PATTERNS)


def _segment(article: str) -> list[tuple[str, str]]:
    """
    Walk the article line by line and group adjacent prose lines into
    a single PROSE segment. Returns list of (kind, text) where kind is
    'PROSE' or 'PROTECTED'.
    """
    segments: list[tuple[str, str]] = []
    current_kind: str | None = None
    buf: list[str] = []

    for line in article.splitlines(keepends=True):
        kind = "PROTECTED" if _is_protected(line) else "PROSE"
        if current_kind is None:
            current_kind = kind
            buf = [line]
        elif kind == current_kind:
            buf.append(line)
        else:
            segments.append((current_kind, "".join(buf)))
            current_kind = kind
            buf = [line]
    if buf:
        segments.append((current_kind or "PROTECTED", "".join(buf)))
    return segments


def _polish_one_paragraph(
    paragraph: str,
    lang: str,
    client,
    rewrite_prompt: str,
    wiki_context: str | None,
) -> str:
    """Send a single prose paragraph to the LLM under strict constraints."""
    text = paragraph.strip()
    if not text:
        return paragraph


    min_chars = int(getattr(flags, "LLM_POLISH_MIN_CHARS", 30))
    if len(text) < min_chars:
        return paragraph

    prompt = rewrite_prompt.format(lang=lang, draft=text)
    if wiki_context:
        prompt = (
            f"Style/register reference (from existing {lang} Wikipedia, "
            f"DO NOT copy verbatim, only match tone):\n"
            f"---\n{wiki_context[:1500]}\n---\n\n"
            f"{prompt}\n\n"
            f"REMINDER: Output a SINGLE paragraph of plain prose. "
            f"Do not output wiki templates, [[links]], <ref> tags, or "
            f"section headers. Preserve every fact unchanged."
        )
    else:
        prompt = (
            f"{prompt}\n\n"
            f"REMINDER: Output a SINGLE paragraph of plain prose. "
            f"Do not output wiki templates, [[links]], <ref> tags, or "
            f"section headers. Preserve every fact unchanged."
        )

    try:
        polished = client.complete(prompt).strip()
    except Exception as e:
        log.warning("paragraph polish failed (%s); keeping original", e)
        return paragraph


    if any(token in polished for token in ("{{", "[[", "<ref", "==")):
        log.warning("polished output contains wiki syntax; reverting paragraph")
        return paragraph


    suffix_newlines = len(paragraph) - len(paragraph.rstrip("\n"))
    return polished + ("\n" * suffix_newlines)


def polish_prose_only(
    article: str,
    lang: str,
    client,
    rewrite_prompt: str,
    wiki_context: str | None = None,
) -> str:
    """
    Polish only the prose segments of a wiki article. Wiki syntax is
    preserved byte-for-byte.
    """
    segments = _segment(article)
    out: list[str] = []
    for kind, text in segments:
        if kind == "PROTECTED":
            out.append(text)
        else:
            out.append(_polish_one_paragraph(
                text, lang, client, rewrite_prompt, wiki_context,
            ))
    return "".join(out)
