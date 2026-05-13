"""Text quality helpers."""
from __future__ import annotations

import logging
import re

from config import flags

_WORD_RE = re.compile(r"\w+", flags=re.UNICODE)
log = logging.getLogger(__name__)


def word_count(text: str) -> int:
    """Return a simple Unicode word count."""
    return len(_WORD_RE.findall(text or ""))


def maybe_expand_to_min_words(article: str, lang: str, title: str = "") -> str:
    """
    If article is below MIN_ARTICLE_WORDS and LLM is enabled, attempt
    prose-safe expansion. Never drops/blocks output.
    """
    min_words = int(getattr(flags, "MIN_ARTICLE_WORDS", 0))
    current_words = word_count(article)
    label = title or "article"

    if min_words <= 0 or current_words >= min_words:
        return article

    if getattr(flags, "USE_LLM", "none") == "none":
        log.info(
            "[KEEP] %s below MIN_ARTICLE_WORDS (%d < %d), LLM disabled",
            label, current_words, min_words,
        )
        return article

    try:
        from llm_clients.client import get_llm_client
        from renderers.safe_polish import polish_prose_only

        client = get_llm_client()
        expand_prompt = (
            "You are an expert science editor.\n\n"
            "Expand the draft paragraph in {lang} using encyclopedic prose.\n"
            "STRICT RULES:\n"
            "- Preserve every existing fact exactly.\n"
            "- Do not add new claims not supported by the draft.\n"
            "- Keep scientific names, numbers, and dates unchanged.\n"
            "- Aim to help the full article reach minimum length.\n\n"
            "Return ONLY the rewritten paragraph, nothing else.\n\n"
            "DRAFT:\n{draft}"
        )

        updated = article
        for _ in range(2):
            if word_count(updated) >= min_words:
                break
            candidate = polish_prose_only(
                updated,
                lang=lang,
                client=client,
                rewrite_prompt=expand_prompt,
                wiki_context=None,
            )
            if candidate == updated:
                break
            updated = candidate

        new_words = word_count(updated)
        log.info(
            "[MIN WORDS] %s words: %d -> %d (target %d)",
            label, current_words, new_words, min_words,
        )
        return updated
    except Exception as e:
        log.warning(
            "min-word LLM expansion failed for %s (%s); keeping original",
            label, e,
        )
        return article

