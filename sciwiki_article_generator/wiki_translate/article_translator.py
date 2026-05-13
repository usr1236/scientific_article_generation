"""
Translate a single Wikipedia article (wikitext + title + categories)
into the target language. Wiki syntax is preserved byte-for-byte;
prose, link display text, and section headers are translated through
the same three-layer cascade as the wikidata-mode renderer.

Categories get special treatment: their names are looked up via
Wikipedia interlanguage links to find the canonical target-language
equivalent (e.g. en:Category:Trees -> te:వర్గం:వృక్షాలు).
"""
from __future__ import annotations

import logging
from typing import Any

from config import flags
from translators.glossary import Glossary
from translators.translator import translate
from translators.transliterator import transliterate
from translators.wiki_lookup import wiki_translate, get_wiki_lookup
from wiki_translate.parser import parse, rebuild, Span

log = logging.getLogger(__name__)


_MAX_TRANSLATE_CHARS = 1500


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


class WikipediaArticleTranslator:
    """Translate one article. Reusable across multiple articles."""

    def __init__(self, target_lang: str, source_lang: str = "en"):
        self.target_lang = target_lang
        self.source_lang = source_lang
        self.glossary = Glossary(target_lang) if target_lang != source_lang else None


    def translate_article(
        self,
        title: str,
        wikitext: str,
        qid: str | None = None,
    ) -> tuple[str, str, list[str]]:
        """
        Translate title + body. Returns (new_title, new_wikitext, new_categories).
        """
        log.info("translating article: %s (%s -> %s)",
                 title, self.source_lang, self.target_lang)


        new_title = self._translate_title(title, qid)


        spans = parse(wikitext)
        log.info("parsed %d spans (%d prose, %d templates, %d refs, "
                 "%d links, %d headings)",
                 len(spans),
                 sum(1 for s in spans if s.kind == "PROSE"),
                 sum(1 for s in spans if s.kind == "TEMPLATE"),
                 sum(1 for s in spans if s.kind == "REF"),
                 sum(1 for s in spans if s.kind == "LINK"),
                 sum(1 for s in spans if s.kind == "HEADING"))


        new_categories: list[str] = []
        for span in spans:
            if span.kind == "PROSE":
                if span.translatable.strip():
                    span.translatable = self._translate_prose(span.translatable)
            elif span.kind == "HEADING":
                if span.translatable:
                    span.translatable = self._translate_short(span.translatable)
            elif span.kind == "LINK":
                if span.metadata.get("is_category"):
                    new_cat = self._translate_category(span.metadata["target"])
                    if new_cat:
                        new_categories.append(new_cat)
                        prefix = CATEGORY_PREFIX.get(self.target_lang, "Category")


                        original_target = span.metadata["target"].strip()


                        new_full = f"{prefix}:{new_cat}"
                        if new_full != original_target:
                            span.metadata["target"] = new_full
                            span.metadata["target_changed"] = True
                    span.translatable = ""
                elif span.metadata.get("is_file"):
                    if span.translatable:
                        span.translatable = self._translate_short(span.translatable)
                else:
                    target = span.metadata.get("target", "").strip()
                    new_target = self._translate_link_target(target)
                    display_was_autoinjected = False
                    if new_target and new_target != target:
                        span.metadata["target"] = new_target
                        span.metadata["target_changed"] = True


                        if not span.translatable and not span.metadata.get("had_pipe"):
                            span.translatable = target
                            display_was_autoinjected = True


                    if span.translatable and not display_was_autoinjected:
                        span.translatable = self._translate_short(span.translatable)


        new_wikitext = rebuild(spans)


        from wiki_translate.sanitize import sandbox_safe
        new_wikitext = sandbox_safe(new_wikitext)

        return new_title, new_wikitext, new_categories


    def _translate_title(self, title: str, qid: str | None) -> str:
        if self.target_lang == self.source_lang:
            return title

        if flags.USE_WIKI_LOOKUP:
            wiki_value = wiki_translate(title, self.target_lang, qid=qid)
            if wiki_value:
                return wiki_value

        return translate(title, tgt=self.target_lang, src=self.source_lang)

    def _translate_short(self, text: str) -> str:
        """Translate a short piece (heading, display text, caption)."""
        if not text or self.target_lang == self.source_lang:
            return text

        if self.glossary:
            policy = self.glossary.policy(text)
            if policy == "keep":
                return text
            if policy == "translate":
                glossed = self.glossary.translation(text)
                if glossed:
                    return glossed

        if flags.USE_WIKI_LOOKUP:
            wiki_value = wiki_translate(text, self.target_lang)
            if wiki_value:
                return wiki_value

        return translate(text, tgt=self.target_lang, src=self.source_lang)

    def _translate_prose(self, text: str) -> str:
        """Translate a prose paragraph chunk, splitting if too long."""
        if self.target_lang == self.source_lang:
            return text
        if len(text) <= _MAX_TRANSLATE_CHARS:
            return translate(text, tgt=self.target_lang, src=self.source_lang)

        parts = text.split("\n\n")
        return "\n\n".join(
            translate(p, tgt=self.target_lang, src=self.source_lang)
            for p in parts
        )

    def _translate_link_target(self, target: str) -> str | None:
        """Use Wikipedia interlanguage links to find the target-language
        article title for an English link target."""
        if not target or not flags.USE_WIKI_LOOKUP:
            return None
        return wiki_translate(target, self.target_lang)

    def _translate_category(self, target: str) -> str | None:
        """
        Translate a category. The target string is like "Category:Trees".
        Return the bare category name in the target language, e.g. "వృక్షాలు".
        """

        if ":" in target:
            _, name = target.split(":", 1)
        else:
            name = target


        if flags.USE_WIKI_LOOKUP:
            translated = wiki_translate(target, self.target_lang)
            if translated and ":" in translated:

                return translated.split(":", 1)[1]
            elif translated:
                return translated

        return self._translate_short(name)
