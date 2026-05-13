"""
Syntax-aware wikitext parser.

The fundamental challenge of translating a real Wikipedia article is
that wikitext is a mix of two languages:
  - PROSE (English natural language) - must be translated
  - SYNTAX (templates, refs, links, categories) - must be preserved
    EXACTLY because changing it breaks the article structurally

This module walks an article's wikitext character-by-character and
emits a list of typed spans. Each span is either:
  - "PROSE"     plain text, will be sent to translator
  - "PROTECTED" raw wiki syntax, copied verbatim
  - "LINK"      [[Target|Display]] - target preserved, display text
                 may be translated
  - "REF"       <ref>...citation...</ref> - whole tag preserved (CC-BY-SA
                 attribution requires citations to remain identifiable)
  - "TEMPLATE"  {{Foo|param=value}} - opening preserved, parameter
                 VALUES may be selectively translatable depending on
                 template type
  - "HEADING"   == Section title == - the title text may be translated,
                 the equals signs preserved

The reverse pass (rebuild) takes the (possibly translated) spans and
reassembles wikitext byte-perfectly except where translation occurred.

We use a tokenizer-style state machine. We deliberately do NOT use a
full wikitext parser like mwparserfromhell because:
  1. Adding the dependency for one job is overkill
  2. We need the exact original character offsets for safe reassembly
  3. The transformations we need are limited to known span boundaries
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterator, Literal


SpanKind = Literal["PROSE", "PROTECTED", "LINK", "REF", "TEMPLATE", "HEADING", "COMMENT"]


@dataclass
class Span:
    kind: SpanKind
    raw: str
    translatable: str = ""
    metadata: dict = field(default_factory=dict)


_HEADING_RE  = re.compile(r"^(={1,6})\s*(.+?)\s*\1\s*$", re.MULTILINE)
_COMMENT_OPEN  = "<!--"
_COMMENT_CLOSE = "-->"
_REF_OPEN_RE   = re.compile(r"<ref(?:\s[^>]*?)?(?:/>|>)", re.IGNORECASE)
_REF_CLOSE     = "</ref>"
_REF_SELFCLOSE_RE = re.compile(r"<ref[^>]*?/>", re.IGNORECASE)
_NOWIKI_OPEN_RE  = re.compile(r"<nowiki(?:\s[^>]*?)?>", re.IGNORECASE)
_NOWIKI_CLOSE    = "</nowiki>"


def _find_balanced_close(text: str, start: int, open_tok: str, close_tok: str) -> int:
    """
    Find the matching close for a `{{` or `[[` opening. Handles nesting.
    Returns the index just AFTER the close token, or -1 if unbalanced.
    """
    depth = 0
    i = start
    while i < len(text):
        if text.startswith(open_tok, i):
            depth += 1
            i += len(open_tok)
        elif text.startswith(close_tok, i):
            depth -= 1
            i += len(close_tok)
            if depth == 0:
                return i
        else:
            i += 1
    return -1


def _find_str(text: str, start: int, needle: str) -> int:
    pos = text.find(needle, start)
    return pos if pos >= 0 else -1


def _find_ref_close(text: str, start: int) -> int:
    """
    Find the </ref> closing tag matching a <ref ...> at start. Refs do
    not nest in well-formed wikitext, so plain string search is enough.
    Returns position AFTER </ref>, or -1.
    """
    pos = _find_str(text, start, _REF_CLOSE)
    return pos + len(_REF_CLOSE) if pos >= 0 else -1


def parse(wikitext: str) -> list[Span]:
    """Walk the article and emit a list of spans."""
    spans: list[Span] = []
    i = 0
    n = len(wikitext)
    prose_buf_start = 0

    def flush_prose(end: int) -> None:
        if end > prose_buf_start:
            chunk = wikitext[prose_buf_start:end]
            spans.append(Span("PROSE", chunk, translatable=chunk))

    while i < n:

        if wikitext.startswith(_COMMENT_OPEN, i):
            close = _find_str(wikitext, i + len(_COMMENT_OPEN), _COMMENT_CLOSE)
            if close >= 0:
                flush_prose(i)
                end = close + len(_COMMENT_CLOSE)
                spans.append(Span("COMMENT", wikitext[i:end]))
                i = end
                prose_buf_start = i
                continue


        m = _NOWIKI_OPEN_RE.match(wikitext, i)
        if m:
            close = _find_str(wikitext, m.end(), _NOWIKI_CLOSE)
            if close >= 0:
                flush_prose(i)
                end = close + len(_NOWIKI_CLOSE)
                spans.append(Span("PROTECTED", wikitext[i:end]))
                i = end
                prose_buf_start = i
                continue


        m = _REF_SELFCLOSE_RE.match(wikitext, i)
        if m:
            flush_prose(i)
            spans.append(Span("REF", m.group(0)))
            i = m.end()
            prose_buf_start = i
            continue


        m = _REF_OPEN_RE.match(wikitext, i)
        if m and not m.group(0).endswith("/>"):
            close_end = _find_ref_close(wikitext, m.end())
            if close_end >= 0:
                flush_prose(i)
                spans.append(Span("REF", wikitext[i:close_end]))
                i = close_end
                prose_buf_start = i
                continue


        if wikitext.startswith("{{", i):
            close = _find_balanced_close(wikitext, i, "{{", "}}")
            if close >= 0:
                flush_prose(i)
                spans.append(Span("TEMPLATE", wikitext[i:close]))
                i = close
                prose_buf_start = i
                continue


        if wikitext.startswith("[[", i):
            close = _find_balanced_close(wikitext, i, "[[", "]]")
            if close >= 0:
                flush_prose(i)
                inner = wikitext[i + 2 : close - 2]
                spans.append(_make_link_span(wikitext[i:close], inner))
                i = close
                prose_buf_start = i
                continue


        at_line_start = (i == 0) or (wikitext[i - 1] == "\n")
        if at_line_start and i < n and wikitext[i] == "=":

            line_end = wikitext.find("\n", i)
            if line_end == -1:
                line_end = n
            line = wikitext[i:line_end]
            mh = re.fullmatch(r"(={1,6})(\s*)(.+?)(\s*)\1(\s*)", line)
            if mh:
                flush_prose(i)
                spans.append(Span(
                    "HEADING",
                    line,
                    translatable=mh.group(3),
                    metadata={
                        "level":   len(mh.group(1)),
                        "open":    mh.group(1),
                        "lpad":    mh.group(2),
                        "rpad":    mh.group(4),
                        "trail":   mh.group(5),
                    },
                ))
                i = line_end
                prose_buf_start = i
                continue

        i += 1

    flush_prose(n)
    return spans


def _make_link_span(raw: str, inner: str) -> Span:
    """
    Decompose a [[link]]: returns a LINK span with metadata describing
    target, display text, and which part is translatable.
    Special prefixes (Category:, File:, Image:) handled.

    Original target/display strings are preserved verbatim (including
    any whitespace) so that en->en round-trip is byte-perfect.
    """

    if "|" in inner:
        target_raw, display_raw = inner.split("|", 1)
    else:
        target_raw, display_raw = inner, ""


    target_clean = target_raw.strip()
    is_category = target_clean.lower().startswith("category:")
    is_file     = target_clean.lower().startswith(("file:", "image:"))
    is_interwiki = ":" in target_clean and not (is_category or is_file)

    if is_category or is_file:
        translatable = ""
    elif display_raw:
        translatable = display_raw.strip()
    else:
        translatable = ""

    return Span(
        "LINK",
        raw,
        translatable=translatable,
        metadata={
            "target":      target_raw,
            "display":     display_raw,
            "had_pipe":    "|" in inner,
            "is_category": is_category,
            "is_file":     is_file,
            "is_interwiki": is_interwiki,
        },
    )


def rebuild(spans: list[Span]) -> str:
    """
    Reassemble wikitext from spans. Each span's `raw` is the source-of-
    truth unless its `translatable` substring has been replaced; then
    `raw` is patched accordingly.
    """
    out: list[str] = []
    for span in spans:
        if span.kind == "PROSE":


            out.append(span.translatable if span.translatable else span.raw)
        elif span.kind == "HEADING":
            level = span.metadata.get("open", "==")
            lpad  = span.metadata.get("lpad", " ")
            rpad  = span.metadata.get("rpad", " ")
            trail = span.metadata.get("trail", "")
            title = span.translatable or span.raw
            out.append(f"{level}{lpad}{title}{rpad}{level}{trail}")
            if span.raw.endswith("\n"):
                out.append("\n")
        elif span.kind == "LINK":
            target = span.metadata.get("target", "")
            display_raw = span.metadata.get("display", "")
            had_pipe = span.metadata.get("had_pipe", False)
            target_changed = span.metadata.get("target_changed", False)

            translated_display = span.translatable
            display_changed = (
                translated_display and translated_display != display_raw.strip()
            )

            if not target_changed and not display_changed:

                out.append(span.raw)
            else:

                t = target.strip() if not target_changed else target
                if translated_display:
                    out.append(f"[[{t}|{translated_display}]]")
                elif had_pipe:

                    out.append(f"[[{t}|{display_raw.strip()}]]")
                else:
                    out.append(f"[[{t}]]")
        else:

            out.append(span.raw)
    return "".join(out)
