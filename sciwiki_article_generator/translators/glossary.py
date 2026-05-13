"""
Domain glossary - controlled vocabulary mapping every recognised term
to a translation policy: TRANSLATE, TRANSLITERATE, or KEEP.

Glossaries live as JSON files under data/glossary/.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Literal

log = logging.getLogger(__name__)

Policy = Literal["translate", "transliterate", "keep"]

GLOSSARY_DIR = Path(__file__).resolve().parents[1] / "data" / "glossary"


class Glossary:
    """Load and query a per-language glossary."""

    def __init__(self, lang: str):
        self.lang = lang
        self.entries: dict[str, dict] = {}
        self._load(lang)

    def _load(self, lang: str) -> None:
        path = GLOSSARY_DIR / f"{lang}.json"
        if not path.exists():
            log.warning("No glossary file for lang=%s at %s", lang, path)
            return
        with path.open(encoding="utf-8") as f:
            self.entries = json.load(f)
        log.info("Loaded %d glossary entries for %s", len(self.entries), lang)

    def policy(self, term: str) -> Policy:
        """Return policy for a term. Defaults to 'transliterate' for
        unknown words (safest for proper nouns and technical loanwords)."""
        entry = self.entries.get(term.lower())
        if not entry:
            return "transliterate"
        return entry.get("policy", "transliterate")

    def translation(self, term: str) -> str | None:
        entry = self.entries.get(term.lower())
        if entry and entry.get("policy") == "translate":
            return entry.get("value")
        return None
