"""
Transliteration engine - dispatches to the configured backend.
Honours USE_TRANSLITERATION flag.
"""
from __future__ import annotations

import logging
from typing import Protocol

from config import flags

log = logging.getLogger(__name__)


class TransliterationBackend(Protocol):
    def transliterate(self, text: str, tgt: str) -> str: ...


class IndicXlitBackend:
    """AI4Bharat's IndicXlit transliteration model."""

    def __init__(self):
        self.engine = None

    def _lazy_load(self):
        if self.engine is not None:
            return
        try:
            from ai4bharat.transliteration import XlitEngine
            self.engine = XlitEngine(beam_width=4, src_script_type="en")
            log.info("Loaded IndicXlit engine")
        except Exception as e:
            log.warning("IndicXlit not available: %s", e)
            self.engine = "STUB"

    def transliterate(self, text: str, tgt: str) -> str:
        self._lazy_load()
        if self.engine == "STUB" or self.engine is None:
            return text
        try:
            res = self.engine.translit_word(text, lang_code=tgt, topk=1)
            if isinstance(res, dict):
                values = res.get(tgt) or list(res.values())[0]
                return values[0] if values else text
            return text
        except Exception as e:
            log.warning("Transliteration error for %r: %s", text, e)
            return text


class DeepTranslitBackend:
    def transliterate(self, text: str, tgt: str) -> str:
        try:
            from deeptranslit import DeepTranslit
            dt = DeepTranslit(tgt)
            res = dt.transliterate(text)
            return res[0]["transliteration"] if res else text
        except Exception as e:
            log.warning("DeepTranslit failed: %s", e)
            return text


class LLMTransliterationBackend:
    def transliterate(self, text: str, tgt: str) -> str:
        from llm_clients.client import get_llm_client
        client = get_llm_client()
        prompt = (
            f"Transliterate this English term phonetically into the script "
            f"of language code '{tgt}'. Return only the transliterated form, "
            f"nothing else.\n\nTerm: {text}"
        )
        return client.complete(prompt).strip()


_BACKENDS: dict[str, type] = {
    "indicxlit":     IndicXlitBackend,
    "deeptranslit":  DeepTranslitBackend,
    "llm":           LLMTransliterationBackend,
}


def get_transliterator() -> TransliterationBackend:
    cls = _BACKENDS.get(flags.TRANSLITERATION_BACKEND, IndicXlitBackend)
    return cls()


def transliterate(text: str, tgt: str | None = None) -> str:
    """Top-level helper. Honours USE_TRANSLITERATION flag."""
    if not flags.USE_TRANSLITERATION:
        return text
    tgt = tgt or flags.TARGET_LANG
    if tgt == "en":
        return text
    return get_transliterator().transliterate(text, tgt)
