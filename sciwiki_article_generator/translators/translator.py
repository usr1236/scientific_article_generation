"""
Translation engine - dispatches to the configured backend.
Honours USE_TRANSLATION flag.
"""
from __future__ import annotations

import logging
import re
from typing import Protocol

from config import flags

log = logging.getLogger(__name__)


_INDIC_BLOCK = r"\u0900-\u0D7F"
_LANG_MARKER_RE = re.compile(
    r"\[[a-z]{2,3}(?:-[a-z]{2,4})?\]",
    flags=re.IGNORECASE,
)


def _postprocess_translation(text: str) -> str:
    """
    Clean low-quality fallback artifacts from backend output:
      - strip synthetic language markers like '[hi]'
      - insert spaces at Latin<->Indic script boundaries
    """
    if not text:
        return text

    text = re.sub(r"^\[[a-z]{2,3}(?:-[a-z]{2,4})?\]\s*", "", text, flags=re.IGNORECASE)
    text = _LANG_MARKER_RE.sub("", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"[ \t]+(\n|$)", r"\1", text)

    text = re.sub(rf"([A-Za-z])([{_INDIC_BLOCK}])", r"\1 \2", text)
    text = re.sub(rf"([{_INDIC_BLOCK}])([A-Za-z])", r"\1 \2", text)

    text = re.sub(rf"(\]\])([{_INDIC_BLOCK}])", r"\1 \2", text)
    text = re.sub(r"(\}\})([" + _INDIC_BLOCK + "])", r"\1 \2", text)

    return text


class TranslationBackend(Protocol):
    def translate(self, text: str, src: str, tgt: str) -> str: ...


class IndicTrans2Backend:
    """Wrapper around AI4Bharat's IndicTrans2 model from Hugging Face."""

    def __init__(self):
        self.model = None
        self.tokenizer = None

    def _lazy_load(self):
        if self.model is not None:
            return
        try:
            from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
            name = "ai4bharat/indictrans2-en-indic-1B"
            self.tokenizer = AutoTokenizer.from_pretrained(name, trust_remote_code=True)
            self.model = AutoModelForSeq2SeqLM.from_pretrained(name, trust_remote_code=True)
            log.info("Loaded IndicTrans2 model")
        except Exception as e:
            log.error("Failed to load IndicTrans2: %s", e)
            self.model = "STUB"

    def translate(self, text: str, src: str, tgt: str) -> str:
        self._lazy_load()
        if self.model == "STUB" or self.model is None:
            return text


        inputs = self.tokenizer(text, return_tensors="pt", truncation=True)
        out = self.model.generate(**inputs, max_length=256)
        return self.tokenizer.decode(out[0], skip_special_tokens=True)


class GoogleBackend:
    def translate(self, text: str, src: str, tgt: str) -> str:
        try:
            from deep_translator import GoogleTranslator
            return GoogleTranslator(source=src, target=tgt).translate(text)
        except Exception as e:
            log.warning("Google translate failed: %s", e)
            return text


class SarvamBackend:
    """Sarvam AI Translation API backend.

    Uses the REST endpoint configured by ``flags.SARVAM_API_URL`` and reads
    the API subscription key from ``flags.SARVAM_API_KEY``. The default
    endpoint is https://api.sarvam.ai/translate.
    """

    LANGUAGE_CODES = {
        "en": "en-IN",
        "hi": "hi-IN",
        "te": "te-IN",
        "ta": "ta-IN",
        "bn": "bn-IN",
        "kn": "kn-IN",
        "gu": "gu-IN",
        "mr": "mr-IN",
        "ml": "ml-IN",
        "od": "od-IN",
        "or": "od-IN",
        "pa": "pa-IN",
    }

    def _code(self, lang: str) -> str:
        return self.LANGUAGE_CODES.get(lang, lang)

    def translate(self, text: str, src: str, tgt: str) -> str:
        import requests

        if not text.strip():
            return text
        if not flags.SARVAM_API_KEY:
            log.warning("SARVAM_API_KEY not set; returning untranslated text")
            return text

        payload = {
            "input": text,
            "source_language_code": self._code(src),
            "target_language_code": self._code(tgt),
        }


        mode = getattr(flags, "SARVAM_TRANSLATION_MODE", "").strip()
        if mode:
            payload["mode"] = mode

        try:
            r = requests.post(
                flags.SARVAM_API_URL,
                headers={
                    "api-subscription-key": flags.SARVAM_API_KEY,
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=flags.HTTP_TIMEOUT,
            )
            r.raise_for_status()
            data = r.json()
            return data.get("translated_text") or data.get("translation") or text
        except Exception as e:
            log.warning("Sarvam translate failed: %s", e)
            return text


class AI4BharatBackend:
    """AI4Bharat IndicTrans2 hosted endpoint."""

    def translate(self, text: str, src: str, tgt: str) -> str:
        import requests
        try:
            r = requests.post(
                flags.AI4BHARAT_API_URL,
                headers={"Authorization": f"Bearer {flags.AI4BHARAT_API_KEY}"}
                        if flags.AI4BHARAT_API_KEY else {},
                json={
                    "source_language": src,
                    "target_language": tgt,
                    "text": text,
                },
                timeout=flags.HTTP_TIMEOUT,
            )
            r.raise_for_status()
            return r.json().get("translation", text)
        except Exception as e:
            log.warning("AI4Bharat translate failed: %s", e)
            return text


class BhashiniBackend:
    """Bhashini (Government of India) translation API."""

    def translate(self, text: str, src: str, tgt: str) -> str:
        import requests
        if not flags.BHASHINI_API_KEY:
            log.warning("BHASHINI_API_KEY not set; passthrough")
            return text
        try:
            r = requests.post(
                flags.BHASHINI_API_URL,
                headers={"Authorization": flags.BHASHINI_API_KEY,
                         "Content-Type": "application/json"},
                json={
                    "task": "translation",
                    "config": {
                        "language": {"sourceLanguage": src, "targetLanguage": tgt},
                    },
                    "input": [{"source": text}],
                },
                timeout=flags.HTTP_TIMEOUT,
            )
            r.raise_for_status()
            data = r.json()
            return (data.get("output", [{}])[0]
                        .get("target", text))
        except Exception as e:
            log.warning("Bhashini translate failed: %s", e)
            return text


class NLLBBackend:
    """Local NLLB-200 model (Meta). Free, runs on GPU or CPU."""

    def __init__(self):
        self.model = None
        self.tokenizer = None

    def _lazy_load(self):
        if self.model is not None:
            return
        try:
            from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
            name = "facebook/nllb-200-distilled-600M"
            self.tokenizer = AutoTokenizer.from_pretrained(name)
            self.model = AutoModelForSeq2SeqLM.from_pretrained(name)
            log.info("Loaded NLLB-200 model")
        except Exception as e:
            log.error("Failed to load NLLB: %s", e)
            self.model = "STUB"

    def translate(self, text: str, src: str, tgt: str) -> str:
        self._lazy_load()
        if self.model == "STUB" or self.model is None:
            return text

        nllb = {"en": "eng_Latn", "hi": "hin_Deva", "te": "tel_Telu",
                "ta": "tam_Taml", "kn": "kan_Knda", "ml": "mal_Mlym",
                "bn": "ben_Beng", "mr": "mar_Deva", "gu": "guj_Gujr"}
        self.tokenizer.src_lang = nllb.get(src, "eng_Latn")
        inputs = self.tokenizer(text, return_tensors="pt", truncation=True)
        out = self.model.generate(
            **inputs,
            forced_bos_token_id=self.tokenizer.convert_tokens_to_ids(nllb.get(tgt, "eng_Latn")),
            max_length=512,
        )
        return self.tokenizer.decode(out[0], skip_special_tokens=True)


class LLMBackend:
    """Use an LLM (api or local) to translate."""

    def translate(self, text: str, src: str, tgt: str) -> str:
        from llm_clients.client import get_llm_client
        client = get_llm_client()
        prompt = (
            f"Translate the following {src} text into {tgt}. "
            f"Preserve scientific Latin names, numbers and units verbatim. "
            f"Return only the translation, nothing else.\n\n{text}"
        )
        return client.complete(prompt)


_BACKENDS: dict[str, type] = {
    "indictrans2": IndicTrans2Backend,
    "google":      GoogleBackend,
    "sarvam":      SarvamBackend,
    "ai4bharat":   AI4BharatBackend,
    "bhashini":    BhashiniBackend,
    "nllb":        NLLBBackend,
    "llm":         LLMBackend,
}


def get_translator() -> TranslationBackend:
    cls = _BACKENDS.get(flags.TRANSLATION_BACKEND, IndicTrans2Backend)
    return cls()


def translate(text: str, tgt: str | None = None, src: str | None = None) -> str:
    """Top-level translate helper. Honours USE_TRANSLATION flag."""
    if not flags.USE_TRANSLATION:
        return text
    src = src or flags.SOURCE_LANG
    tgt = tgt or flags.TARGET_LANG
    if src == tgt:
        return text
    translated = get_translator().translate(text, src, tgt)
    return _postprocess_translation(translated)
