"""
Jinja2 article renderer with three-layer translation cascade.

Translation cascade for every data-value field:
  Layer 1   - Glossary (hand-curated, deterministic, instant)
  Layer 1.5 - Wikipedia/Wikidata interlanguage lookup (HTTP, expert-curated)
  Layer 2   - Neural backend (IndicTrans2 / Google / LLM)

Fields in KEEP_FIELDS are NEVER localised. These are identifiers,
URLs, formulas, and other machine-readable data that must remain
untouched (translating "10.1038/171737a0" or "https://..." would
corrupt the article).

Lists of strings (authors, symptoms, occupations, etc.) get each
element localised individually, NOT skipped.

Honours flags: USE_TRANSLATION, USE_TRANSLITERATION, USE_WIKI_LOOKUP,
TEMPLATE_MODE, USE_LLM, TARGET_LANG.
"""
from __future__ import annotations

import gettext
import json
import logging
import random
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from jinja2.ext import i18n as i18n_ext

from config import flags
from translators.glossary import Glossary
from translators.translator import translate
from translators.transliterator import transliterate
from translators.wiki_lookup import wiki_translate, get_wiki_lookup
from llm_clients.client import get_llm_client, llm_enabled
from llm_clients.prompts import REWRITE_PROMPT

log = logging.getLogger(__name__)

TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "templates"
LOCALES_DIR  = Path(__file__).resolve().parents[1] / "locales"


KEEP_FIELDS = {

    "item", "image", "url",

    "doi",

    "cas", "pubchem", "inchi", "smiles", "formula",

    "taxonName",

    "meshId", "icd10",

    "iucn_code", "iucn_label_en",

    "molarMass", "meltingPoint", "boilingPoint", "hardness",
    "density", "distance", "apparentMagnitude",
    "citation_count",

    "dob", "dod", "publicationDate",

    "_crossref_status", "_xref_status", "_xref_notes", "_xref_gbif_key",

    "_valid", "_issues",
}


class ArticleRenderer:
    """Renders one article from one record."""

    def __init__(self, domain: str, target_lang: str):
        self.domain = domain
        self.target_lang = target_lang
        self.mode = flags.TEMPLATE_MODE
        self.env = self._build_env()
        self.glossary = Glossary(target_lang) if target_lang != "en" else None
        self.rng = random.Random(flags.RANDOM_SEED)


        self._refs_emitted: set[str] = set()

        self.env.globals["random_choice"]     = self._seeded_choice
        self.env.globals["reflist_template"]  = lambda: "{{Reflist}}"
        self.env.globals["wikidata_ref"]      = self._wikidata_ref
        self.env.globals["gbif_ref"]          = self._gbif_ref
        self.env.globals["pubchem_cas_ref"]   = self._pubchem_cas_ref
        self.env.globals["doi_ref"]           = self._doi_ref
        self.env.globals["mesh_ref"]          = self._mesh_ref
        self.env.globals["crossref_ref"]      = self._crossref_ref
        log.info("Renderer ready: mode=%s lang=%s domain=%s wiki_lookup=%s",
                 self.mode, target_lang, domain, flags.USE_WIKI_LOOKUP)


    def _build_env(self) -> Environment:
        env = Environment(
            loader=FileSystemLoader(str(TEMPLATE_DIR)),
            autoescape=select_autoescape(disabled_extensions=("wiki", "txt", "j2")),
            trim_blocks=True,
            lstrip_blocks=True,
            extensions=[i18n_ext] if self.mode == "i18n" else [],
        )
        if self.mode == "i18n":
            self._install_translations(env)
        return env

    def _install_translations(self, env: Environment) -> None:
        try:
            translations = gettext.translation(
                "messages",
                localedir=str(LOCALES_DIR),
                languages=[self.target_lang],
                fallback=True,
            )
        except Exception as e:
            log.warning("Failed to load gettext catalogue for %s: %s",
                        self.target_lang, e)
            translations = gettext.NullTranslations()
        env.install_gettext_translations(translations, newstyle=False)

    def _seeded_choice(self, options: list[str]) -> str:
        return self.rng.choice(options)


    def _ref_label(self, english: str) -> str:
        """
        Translate a reference-section label ("Wikidata item", "MeSH ID",
        etc.) using the glossary. Works for every supported language,
        not just Telugu. Falls back to English when no translation exists.
        """
        if self.target_lang == "en" or not self.glossary:
            return english
        glossed = self.glossary.translation(english)
        return glossed or english

    def _emit_ref(self, name: str, body: str) -> str:
        """
        Emit a named <ref> tag, collapsing repeat uses to <ref name=".."/>.
        First use produces the full citation; later uses in the same
        article reuse it via the name attribute. This is the same
        mechanism real Wikipedia editors use.
        """
        if name in self._refs_emitted:
            return f'<ref name="{name}" />'
        self._refs_emitted.add(name)
        return f'<ref name="{name}">{body}</ref>'

    def _wikidata_ref(self, rec: dict[str, Any]) -> str:
        item = rec.get("item")
        if not item:
            return ""
        label = rec.get("itemLabel") or rec.get("title") or "source item"
        body = f"{self._ref_label('Wikidata item')}: [{item} {label}]"
        return self._emit_ref("wikidata", body)

    def _gbif_ref(self, rec: dict[str, Any]) -> str:
        key = rec.get("_xref_gbif_key")
        if not key:
            return ""


        body = f"GBIF Backbone Taxonomy: [https://www.gbif.org/species/{key} {key}]"
        return self._emit_ref("gbif", body)

    def _pubchem_cas_ref(self, rec: dict[str, Any]) -> str:
        cas = rec.get("cas")
        if not cas:
            return ""
        body = (
            f"{self._ref_label('PubChem CAS lookup')}: "
            f"[https://pubchem.ncbi.nlm.nih.gov/#query={cas} {cas}]"
        )
        return self._emit_ref("pubchem", body)

    def _doi_ref(self, rec: dict[str, Any]) -> str:
        doi = rec.get("doi")
        if not doi:
            return ""
        body = f"DOI: [https://doi.org/{doi} {doi}]"
        return self._emit_ref("doi", body)

    def _mesh_ref(self, rec: dict[str, Any]) -> str:
        mesh_id = rec.get("meshId")
        if not mesh_id:
            return ""
        body = f"MeSH ID: {mesh_id}"
        return self._emit_ref("mesh", body)

    def _crossref_ref(self, rec: dict[str, Any]) -> str:
        """For scholarly articles: cite Crossref-sourced metadata."""
        doi = rec.get("doi")
        if not doi:
            return ""
        body = f"Crossref: [https://api.crossref.org/works/{doi} {doi}]"
        return self._emit_ref("crossref", body)


    def _localise_string(
        self,
        key: str,
        value: str,
        record: dict[str, Any],
    ) -> str:
        """
        Three-layer cascade for a single string:
          Layer 1   glossary hand-curated mapping (highest priority)
          Layer 1.5 Wikipedia interlanguage link  (expert-curated)
          Layer 2   neural translation/transliteration (fallback)

        KEEP_FIELDS short-circuit at the very top - identifiers and
        URLs are returned unchanged regardless of what's in the glossary.
        """
        if not value or self.target_lang == "en":
            return value or ""


        if key in KEEP_FIELDS:
            return value


        if self.glossary:
            policy = self.glossary.policy(value)
            if policy == "keep":
                return value
            if policy == "translate":
                glossed = self.glossary.translation(value)
                if glossed:
                    return glossed


        if flags.USE_WIKI_LOOKUP:
            qid = record.get("item")
            wiki_value = wiki_translate(value, self.target_lang, qid=qid)
            if wiki_value:
                log.debug("wiki: %r -> %r (%s)", value, wiki_value, self.target_lang)
                return wiki_value


        if self.glossary and self.glossary.policy(value) == "transliterate":
            return transliterate(value, self.target_lang)
        return translate(value, self.target_lang)


    def _localise_value(self, key: str, value: Any, record: dict[str, Any]) -> Any:
        """
        Localise a value of any shape. Strings go through the cascade,
        lists are localised element-by-element, everything else passes
        through unchanged (numbers, bools, dicts).
        """
        if isinstance(value, str):
            return self._localise_string(key, value, record)
        if isinstance(value, list):
            return [
                self._localise_string(key, v, record) if isinstance(v, str) else v
                for v in value
            ]
        return value

    def _localise(self, record: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in record.items():
            if k.startswith("_"):

                out[k] = v
            else:
                out[k] = self._localise_value(k, v, record)
        return out


    def _template_name(self) -> str:
        if self.mode == "i18n":
            return f"i18n/{self.domain}.j2"
        return f"{self.domain}_{self.target_lang}.j2"

    def _fallback_template_name(self) -> str:
        if self.mode == "i18n":
            return f"i18n/{self.domain}.j2"
        return f"{self.domain}_en.j2"


    def _preprocess_record(self, record: dict[str, Any]) -> dict[str, Any]:
        """
        Compute derived fields BEFORE localisation. The original English
        values are still available here, which matters for normalisation
        steps like IUCN code lookup (you can't derive 'LC' from the
        Telugu phrase 'అల్ప ఆందోళన').
        """
        from renderers.iucn import normalize_iucn


        if self.domain == "species":
            raw_status = record.get("conservationStatusLabel")
            code = normalize_iucn(raw_status)
            if code:
                record["iucn_code"] = code


            if code:
                from renderers.iucn import iucn_label
                record["iucn_label_en"] = iucn_label(code)
        return record

    def render(self, record: dict[str, Any]) -> str:


        self._refs_emitted.clear()


        record = self._preprocess_record(dict(record))
        localised = self._localise(record)
        name = self._template_name()
        used_llm_fallback = False
        used_fallback_template = False
        try:
            tpl = self.env.get_template(name)
            article = tpl.render(rec=localised, lang=self.target_lang)
        except Exception:
            log.warning("Template %s not found; falling back.", name)
            try:
                tpl = self.env.get_template(self._fallback_template_name())
                article = tpl.render(rec=localised, lang=self.target_lang)
                used_fallback_template = True
            except Exception:
                if llm_enabled():
                    log.warning(
                        "No templates found for domain=%s lang=%s; using LLM generation.",
                        self.domain,
                        self.target_lang,
                    )
                    article = self._llm_generate_from_record(localised)
                    used_llm_fallback = True
                else:
                    raise

        if used_fallback_template and self.target_lang != "en":
            title = localised.get("itemLabel") or localised.get("taxonName") or "Untitled"
            article = self._translate_generated_wikitext(title, article)

        if llm_enabled() and not used_llm_fallback:
            article = self._llm_polish_safely(article, record)

        return article

    def _llm_generate_from_record(self, record: dict[str, Any]) -> str:
        """
        Generate article text directly from structured data when no
        domain/language templates are available.
        """
        payload = json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True)
        prompt = (
            f"Write a MediaWiki article in {self.target_lang} using ONLY this data.\n\n"
            "STRICT RULES:\n"
            "- Do not invent facts.\n"
            "- If a field is missing, omit it.\n"
            "- Keep scientific names, numbers, units, IDs, URLs unchanged.\n"
            "- Output plain MediaWiki wikitext only (no markdown fences).\n\n"
            f"DATA:\n{payload}\n"
        )
        text = get_llm_client().complete(prompt).strip()
        if text.startswith("```"):
            text = text.strip("`")
        if not text:
            raise RuntimeError("LLM returned empty article for template-less render")
        if self.target_lang != "en":
            title = record.get("itemLabel") or record.get("taxonName") or "Untitled"
            text = self._translate_generated_wikitext(title, text)
        return text

    def _translate_generated_wikitext(self, title: str, article: str) -> str:
        """
        When LLM fallback generation returns English-heavy text for a
        non-English target, run structure-aware translation.
        """
        try:
            from wiki_translate import WikipediaArticleTranslator

            translator = WikipediaArticleTranslator(
                target_lang=self.target_lang,
                source_lang="en",
            )
            _new_title, translated, _cats = translator.translate_article(title, article)
            return translated
        except Exception as e:
            log.warning(
                "LLM fallback post-translation failed (%s); keeping generated text.",
                e,
            )
            return article


    def _llm_polish_safely(self, draft: str, record: dict[str, Any]) -> str:
        """
        Polish only the prose paragraphs. Wikitext structures (infobox,
        ref tags, Reflist, categories, section headers) are passed
        through untouched so the LLM cannot break wiki syntax.

        See FIX 5 in the project review.
        """
        try:
            from renderers.safe_polish import polish_prose_only
            return polish_prose_only(
                draft,
                lang=self.target_lang,
                client=get_llm_client(),
                rewrite_prompt=REWRITE_PROMPT,
                wiki_context=self._maybe_wiki_context(record),
            )
        except Exception as e:
            log.warning("LLM polish failed (%s); returning template draft.", e)
            return draft

    def _maybe_wiki_context(self, record: dict[str, Any]) -> str | None:
        if not flags.USE_WIKI_CONTEXT:
            return None
        qid = record.get("item")
        if not qid:
            return None
        try:
            lookup = get_wiki_lookup()
            target_title = lookup.by_qid(qid, self.target_lang)
            if not target_title:
                return None
            return lookup.fetch_article(target_title, self.target_lang)
        except Exception:
            return None
