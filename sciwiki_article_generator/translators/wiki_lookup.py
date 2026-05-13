"""
Wikipedia / MediaWiki / Wikidata runtime translation lookup.

For any English term, query Wikipedia's interlanguage-link API to find
the canonical title in the target language. Translations come from
human Wikipedia editors -- the highest-quality source for Indic
scientific terminology, with no neural model required.

Three lookup paths in priority order:
  1. By Wikidata Q-ID (most reliable - already disambiguated)
  2. By English Wikipedia title (langlinks API)
  3. By Wikidata search (last resort, may be ambiguous)

Persistent JSON cache at flags.WIKI_CACHE_PATH avoids repeat lookups.
"""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

import requests

from config import flags

log = logging.getLogger(__name__)

WIKI_API_TEMPLATE      = "https://{lang}.wikipedia.org/w/api.php"
WIKIDATA_API           = "https://www.wikidata.org/w/api.php"
WIKIDATA_ENTITY_PREFIX = "http://www.wikidata.org/entity/"


class WikiLookup:
    """
    Wikipedia/Wikidata translation lookup with persistent JSON cache.
    Singleton-friendly: one instance per process is plenty.
    """

    def __init__(
        self,
        cache_path: str | Path = None,
        user_agent: str = None,
        timeout: int = 10,
    ):
        self.cache_path = Path(cache_path or flags.WIKI_CACHE_PATH)
        self.user_agent = user_agent or flags.WIKI_USER_AGENT
        self.timeout = timeout
        self._lock = threading.Lock()
        self._cache = self._load_cache()
        self._dirty = False


    def _load_cache(self) -> dict[str, dict[str, str]]:
        if self.cache_path.exists():
            try:
                return json.loads(self.cache_path.read_text(encoding="utf-8"))
            except Exception as e:
                log.warning("wiki cache unreadable (%s); starting empty", e)
        return {}

    def save(self) -> None:
        if not self._dirty:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            self.cache_path.write_text(
                json.dumps(self._cache, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            self._dirty = False
        log.info("wiki cache flushed: %s entries", len(self._cache))

    def _cache_get(self, term: str, lang: str) -> str | None:
        entry = self._cache.get(term.lower())
        if not entry:
            return None
        return entry.get(lang)

    def _cache_put(self, term: str, lang: str, value: str | None) -> None:
        with self._lock:
            entry = self._cache.setdefault(term.lower(), {})
            entry[lang] = value or ""
            self._dirty = True


    def by_qid(self, qid: str, target_lang: str) -> str | None:
        """
        Most reliable path: given a Wikidata Q-ID, return the title of
        the Wikipedia article in `target_lang`, if any.
        """
        if not qid:
            return None

        if qid.startswith(WIKIDATA_ENTITY_PREFIX):
            qid = qid[len(WIKIDATA_ENTITY_PREFIX):]
        cache_key = f"qid:{qid}"
        cached = self._cache_get(cache_key, target_lang)
        if cached is not None:
            return cached or None
        try:
            r = requests.get(
                WIKIDATA_API,
                params={
                    "action":  "wbgetentities",
                    "ids":     qid,
                    "props":   "sitelinks",
                    "sitefilter": f"{target_lang}wiki",
                    "format":  "json",
                },
                headers={"User-Agent": self.user_agent},
                timeout=self.timeout,
            )
            r.raise_for_status()
            data = r.json()
            sitelinks = (
                data.get("entities", {})
                    .get(qid, {})
                    .get("sitelinks", {})
            )
            entry = sitelinks.get(f"{target_lang}wiki")
            title = entry.get("title") if entry else None
        except Exception as e:
            log.warning("wikidata qid lookup failed for %s: %s", qid, e)
            title = None
        self._cache_put(cache_key, target_lang, title)
        return title

    def by_title(self, english_title: str, target_lang: str) -> str | None:
        """
        Look up by English Wikipedia article title via the langlinks API.
        Returns the equivalent title in `target_lang`, or None.
        """
        if not english_title:
            return None
        cache_key = english_title.strip()
        cached = self._cache_get(cache_key, target_lang)
        if cached is not None:
            return cached or None
        try:
            r = requests.get(
                WIKI_API_TEMPLATE.format(lang="en"),
                params={
                    "action":   "query",
                    "titles":   english_title,
                    "prop":     "langlinks",
                    "lllang":   target_lang,
                    "lllimit":  1,
                    "redirects": 1,
                    "format":   "json",
                },
                headers={"User-Agent": self.user_agent},
                timeout=self.timeout,
            )
            r.raise_for_status()
            pages = r.json().get("query", {}).get("pages", {})
            title = None
            for page in pages.values():
                for link in page.get("langlinks") or []:
                    title = link.get("*") or link.get("title")
                    break
                if title:
                    break
        except Exception as e:
            log.warning("langlinks lookup failed for %r: %s",
                        english_title, e)
            title = None
        self._cache_put(cache_key, target_lang, title)
        return title

    def all_sitelinks(self, qid: str) -> dict[str, str]:
        """
        Bulk fetch: return every Wikipedia title for a given Q-ID.
        Useful when generating articles in multiple languages from
        the same record.
        """
        if not qid:
            return {}
        if qid.startswith(WIKIDATA_ENTITY_PREFIX):
            qid = qid[len(WIKIDATA_ENTITY_PREFIX):]
        try:
            r = requests.get(
                WIKIDATA_API,
                params={
                    "action": "wbgetentities",
                    "ids":    qid,
                    "props":  "sitelinks",
                    "format": "json",
                },
                headers={"User-Agent": self.user_agent},
                timeout=self.timeout,
            )
            r.raise_for_status()
            sitelinks = (
                r.json()
                .get("entities", {})
                .get(qid, {})
                .get("sitelinks", {})
            )
            out: dict[str, str] = {}
            for site_key, entry in sitelinks.items():

                if site_key.endswith("wiki"):
                    lang = site_key[:-4]
                    out[lang] = entry.get("title", "")
            return out
        except Exception as e:
            log.warning("all_sitelinks failed for %s: %s", qid, e)
            return {}


    def fetch_article(self, title: str, lang: str) -> str | None:
        """
        Fetch the plain-text intro of a Wikipedia article in `lang`.
        Used when USE_WIKI_CONTEXT is True so the LLM polish step can
        match style with existing Wikipedia content.
        """
        if not title:
            return None
        try:
            r = requests.get(
                WIKI_API_TEMPLATE.format(lang=lang),
                params={
                    "action":      "query",
                    "titles":      title,
                    "prop":        "extracts",
                    "exintro":     1,
                    "explaintext": 1,
                    "redirects":   1,
                    "format":      "json",
                },
                headers={"User-Agent": self.user_agent},
                timeout=self.timeout,
            )
            r.raise_for_status()
            pages = r.json().get("query", {}).get("pages", {})
            for page in pages.values():
                extract = page.get("extract")
                if extract:
                    return extract
        except Exception as e:
            log.warning("article fetch failed for %r/%s: %s", title, lang, e)
        return None


_singleton: WikiLookup | None = None


def get_wiki_lookup() -> WikiLookup:
    global _singleton
    if _singleton is None:
        _singleton = WikiLookup()
    return _singleton


def wiki_translate(
    term: str,
    target_lang: str,
    qid: str | None = None,
) -> str | None:
    """
    Convenience wrapper. Tries QID lookup first if available, then
    falls back to English-title langlinks lookup. Returns None when
    Wikipedia has no translation. Honours USE_WIKI_LOOKUP flag.
    """
    if not flags.USE_WIKI_LOOKUP:
        return None
    if target_lang == "en":
        return term
    lookup = get_wiki_lookup()
    if qid:
        result = lookup.by_qid(qid, target_lang)
        if result:
            return result
    return lookup.by_title(term, target_lang)
