"""Focused tests for SciWiki, LLM, translation safety, Sarvam, and XML upload.

Older domain-specific renderer/registry tests were intentionally removed to keep
the suite focused on the current SciWiki production workflow.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _disable_min_words_for_legacy_tests(monkeypatch):
    from config import flags
    monkeypatch.setattr(flags, "MIN_ARTICLE_WORDS", 0)


def test_safe_polish_protects_wiki_syntax(monkeypatch):
    """FIX 5: Safe polish must not feed wiki structure to the LLM."""
    from renderers.safe_polish import polish_prose_only

    article = (
        "{{Speciesbox\n"
        "| name = Test\n"
        "}}\n"
        "\n"
        "This is a prose paragraph that the LLM should rewrite. "
        "It contains real factual content describing the subject.\n"
        "\n"
        "== Taxonomy ==\n"
        "* Kingdom: Plantae\n"
        "* Family: Testaceae\n"
        "\n"
        "Another prose paragraph here describing classification details "
        "and providing additional context for the reader.\n"
        "\n"
        "{{Reflist}}\n"
        "[[Category:Test]]\n"
    )

    sent_to_llm = []
    class FakeClient:
        def complete(self, prompt, **kw):
            sent_to_llm.append(prompt)

            return "REWRITTEN_PROSE."

    out = polish_prose_only(
        article,
        lang="en",
        client=FakeClient(),
        rewrite_prompt="rewrite: {draft}",
    )

    assert "{{Speciesbox" in out
    assert "{{Reflist}}" in out
    assert "[[Category:Test]]" in out
    assert "== Taxonomy ==" in out
    assert "* Kingdom: Plantae" in out

    for prompt in sent_to_llm:
        assert "{{Speciesbox" not in prompt
        assert "{{Reflist}}" not in prompt
        assert "[[Category:" not in prompt
        assert "== Taxonomy ==" not in prompt

    assert "REWRITTEN_PROSE" in out


def test_safe_polish_protects_wiki_table_lines():
    from renderers.safe_polish import polish_prose_only

    article = (
        "{| class=\"infobox\"\n"
        "|-\n"
        "! Header !! Value\n"
        "|-\n"
        "| Key || Value\n"
        "|}\n"
    )

    prompts = []

    class FakeClient:
        def complete(self, prompt, **kw):
            prompts.append(prompt)
            return "SHOULD_NOT_BE_USED"

    out = polish_prose_only(
        article,
        lang="en",
        client=FakeClient(),
        rewrite_prompt="rewrite: {draft}",
    )

    assert out == article
    assert prompts == []

def test_safe_polish_reverts_if_llm_emits_wiki_syntax():
    """FIX 5 defense-in-depth: if the LLM ignores instructions and
    emits wiki syntax in its response, the original prose is kept."""
    from renderers.safe_polish import polish_prose_only

    article = (
        "Some lengthy prose paragraph that describes a fact in detail "
        "and is long enough to actually be sent to the polish LLM.\n"
    )

    class BadClient:
        def complete(self, prompt, **kw):

            return "{{Infobox malicious}} replaced text"

    out = polish_prose_only(
        article, lang="en", client=BadClient(),
        rewrite_prompt="rewrite: {draft}",
    )

    assert "Some lengthy prose paragraph" in out
    assert "{{Infobox malicious}}" not in out


def test_safe_polish_min_chars_configurable(monkeypatch):
    """LLM polish threshold should be configurable via flags."""
    from config import flags
    from renderers.safe_polish import polish_prose_only

    monkeypatch.setattr(flags, "LLM_POLISH_MIN_CHARS", 5)

    article = "Short text.\n"

    class EchoClient:
        def complete(self, prompt, **kw):
            return "REWRITTEN"

    out = polish_prose_only(
        article,
        lang="en",
        client=EchoClient(),
        rewrite_prompt="rewrite: {draft}",
    )

    assert "REWRITTEN" in out


def test_min_words_llm_expands_when_enabled(monkeypatch):
    from config import flags
    from utils.text_metrics import maybe_expand_to_min_words, word_count
    import llm_clients.client as llm_client_mod
    import renderers.safe_polish as sp

    monkeypatch.setattr(flags, "MIN_ARTICLE_WORDS", 10)
    monkeypatch.setattr(flags, "USE_LLM", "api")

    class FakeClient:
        pass

    monkeypatch.setattr(llm_client_mod, "get_llm_client", lambda: FakeClient())
    monkeypatch.setattr(
        sp,
        "polish_prose_only",
        lambda article, lang, client, rewrite_prompt, wiki_context=None: (
            article + " extra words one two three four five six seven"
        ),
    )

    out = maybe_expand_to_min_words("short text", "en", "Short")
    assert word_count(out) >= 10


def test_min_words_keeps_short_when_llm_disabled(monkeypatch):
    from config import flags
    from utils.text_metrics import maybe_expand_to_min_words

    monkeypatch.setattr(flags, "MIN_ARTICLE_WORDS", 100)
    monkeypatch.setattr(flags, "USE_LLM", "none")

    src = "tiny content"
    assert maybe_expand_to_min_words(src, "en", "Tiny") == src

def test_parser_rebuild_is_byte_exact_when_untouched():
    """If we parse a real Wikipedia article and rebuild without
    translating anything, the output must match the input byte-for-byte.
    This is the critical invariant - if it fails, syntax breaks."""
    from wiki_translate.parser import parse, rebuild
    samples = [

        "This is plain prose with no syntax.",

        "Before {{cite web|url=http://example.org}} after.",

        "{{outer|{{inner|x}}|y}}",

        "See [[Apple|the fruit]] for details.",

        "[[Category:Test articles]]",

        "Statement.<ref>{{cite book|title=X}}</ref>",

        "Visible <!-- hidden --> visible",

        "== Section header ==",

        "Restated.<ref name=\"x\" />",
    ]
    for s in samples:
        spans = parse(s)
        rebuilt = rebuild(spans)
        assert rebuilt == s, f"round-trip mismatch:\n  in:  {s!r}\n  out: {rebuilt!r}"

def test_translator_preserves_syntax(monkeypatch):
    """Translation must change prose only, never syntax."""
    from config import flags
    monkeypatch.setattr(flags, "USE_TRANSLATION", True)
    monkeypatch.setattr(flags, "USE_WIKI_LOOKUP", False)
    monkeypatch.setattr(flags, "TARGET_LANG", "te")


    import wiki_translate.article_translator as wat
    monkeypatch.setattr(wat, "translate",
        lambda text, tgt=None, src=None: f"TR:{text}")

    from wiki_translate.article_translator import WikipediaArticleTranslator
    t = WikipediaArticleTranslator(target_lang="te", source_lang="en")

    text = (
        "The '''topic''' is interesting. <ref>{{cite|x}}</ref>"
        " It relates to [[Other Topic]].\n"
        "\n"
        "== Background ==\n"
        "More info here."
    )
    new_title, new_text, _ = t.translate_article("Some Title", text)


    assert "{{cite|x}}" in new_text
    assert "<ref>" in new_text and "</ref>" in new_text
    assert "[[Other Topic]]" in new_text or "[[Other Topic|" in new_text

    assert "TR:" in new_text

def test_translator_localises_category_prefix(monkeypatch):
    """[[Category:X]] becomes [[<localized prefix>:<translated X>]]."""
    from config import flags
    monkeypatch.setattr(flags, "USE_TRANSLATION", True)
    monkeypatch.setattr(flags, "USE_WIKI_LOOKUP", False)
    monkeypatch.setattr(flags, "TARGET_LANG", "te")

    import wiki_translate.article_translator as wat
    monkeypatch.setattr(wat, "translate",
        lambda text, tgt=None, src=None: f"TR:{text}")

    from wiki_translate.article_translator import WikipediaArticleTranslator
    t = WikipediaArticleTranslator(target_lang="te", source_lang="en")

    text = "Body.\n[[Category:Trees]]\n[[Category:Plants of India]]"
    _, new_text, cats = t.translate_article("Test", text)


    assert "[[వర్గం:" in new_text

    assert "[[Category:" not in new_text
    assert len(cats) == 2


def test_article_translator_uses_instance_source_lang(monkeypatch):
    """Translation must use translator.source_lang, not global flags.SOURCE_LANG."""
    from config import flags
    monkeypatch.setattr(flags, "USE_TRANSLATION", True)
    monkeypatch.setattr(flags, "USE_WIKI_LOOKUP", False)
    monkeypatch.setattr(flags, "SOURCE_LANG", "hi")
    monkeypatch.setattr(flags, "TARGET_LANG", "hi")

    import wiki_translate.article_translator as wat

    calls = []

    def fake_translate(text, tgt=None, src=None):
        calls.append((src, tgt, text))
        return f"{src}->{tgt}:{text}"

    monkeypatch.setattr(wat, "translate", fake_translate)

    from wiki_translate.article_translator import WikipediaArticleTranslator
    t = WikipediaArticleTranslator(target_lang="hi", source_lang="en")

    _, new_text, _ = t.translate_article("Tiger", "Simple prose.")

    assert "en->hi:Simple prose." in new_text
    assert calls and calls[0][0] == "en"
    assert calls[0][1] == "hi"


def test_sciwiki_categories_disabled_by_default():
    """When SCIWIKI_ENABLED=False, no categories are injected."""
    from sciwiki.categories import sciwiki_categories
    from config import flags
    flags_orig = flags.SCIWIKI_ENABLED
    flags.SCIWIKI_ENABLED = False
    try:
        assert sciwiki_categories("te", "species") == []
    finally:
        flags.SCIWIKI_ENABLED = flags_orig

def test_sciwiki_categories_per_language(monkeypatch):
    """SciWiki categories use the correct prefix per language."""
    from config import flags
    monkeypatch.setattr(flags, "SCIWIKI_ENABLED", True)
    from sciwiki.categories import sciwiki_categories

    en = sciwiki_categories("en", "species")
    assert en == [
        "[[Category:SciWiki Articles]]",
        "[[Category:SciWiki English Articles]]",
        "[[Category:SciWiki English Species Articles]]",
    ]

    te = sciwiki_categories("te", "species")
    assert te == [
        "[[వర్గం:SciWiki Articles]]",
        "[[వర్గం:SciWiki Telugu Articles]]",
        "[[వర్గం:SciWiki Telugu Species Articles]]",
    ]

    hi = sciwiki_categories("hi", "chemicals")
    assert hi == [
        "[[श्रेणी:SciWiki Articles]]",
        "[[श्रेणी:SciWiki Hindi Articles]]",
        "[[श्रेणी:SciWiki Hindi Chemical Articles]]",
    ]

def test_sciwiki_inject_idempotent(monkeypatch):
    """inject_sciwiki_categories shouldn't duplicate if called twice."""
    from config import flags
    monkeypatch.setattr(flags, "SCIWIKI_ENABLED", True)
    from sciwiki.categories import inject_sciwiki_categories

    base = "Some article body.\n[[Category:Species]]\n"
    once  = inject_sciwiki_categories(base, "te", "species")
    twice = inject_sciwiki_categories(once,  "te", "species")
    assert once == twice, "injecting SciWiki cats twice should be idempotent"
    assert once.count("[[వర్గం:SciWiki Articles]]") == 1

def test_taxonbar_default_off():
    """Default safe behaviour: no {{Taxonbar}} injected (sandbox-friendly)."""
    from config import flags
    from sciwiki.categories import inject_taxonbar
    flags_orig = flags.TARGET_WIKI_HAS_TAXONBAR
    flags.TARGET_WIKI_HAS_TAXONBAR = False
    try:
        body = "Some article.\n[[Category:Species]]\n"
        assert "{{Taxonbar" not in inject_taxonbar(body, "species")
    finally:
        flags.TARGET_WIKI_HAS_TAXONBAR = flags_orig

def test_taxonbar_when_enabled(monkeypatch):
    """When the flag is on, Taxonbar is inserted before the first cat."""
    from config import flags
    monkeypatch.setattr(flags, "TARGET_WIKI_HAS_TAXONBAR", True)
    from sciwiki.categories import inject_taxonbar

    body = "Article body.\n[[Category:Species]]\n[[Category:Meliaceae]]\n"
    out  = inject_taxonbar(body, "species")
    assert "{{Taxonbar}}" in out

    taxonbar_pos = out.index("{{Taxonbar}}")
    cat_pos      = out.index("[[Category:Species]]")
    assert taxonbar_pos < cat_pos

def test_taxonbar_skipped_for_non_species(monkeypatch):
    from config import flags
    monkeypatch.setattr(flags, "TARGET_WIKI_HAS_TAXONBAR", True)
    from sciwiki.categories import inject_taxonbar
    body = "Article.\n[[Category:Chemicals]]\n"
    assert "{{Taxonbar" not in inject_taxonbar(body, "chemicals")
    assert "{{Taxonbar" not in inject_taxonbar(body, "disease")

def test_translation_backends_registered():
    """All advertised translation backends are wired in."""
    from translators.translator import _BACKENDS
    for name in ("indictrans2", "google", "sarvam", "ai4bharat",
                 "bhashini", "nllb", "llm"):
        assert name in _BACKENDS, f"missing translation backend: {name}"

def test_llm_clients_registered():
    """All advertised LLM API providers are wired in."""
    from llm_clients.client import _API_CLIENTS
    for name in ("anthropic", "openai", "gemini", "sarvam", "ollama"):
        assert name in _API_CLIENTS, f"missing LLM client: {name}"

def test_topic_collector_domain_inference():
    """The topic collector picks the right domain by keyword."""
    from sciwiki.topic_collector import infer_domain
    assert infer_domain("Lists_of_amphibians_by_region") == "species"
    assert infer_domain("Lists_of_birds_by_region")      == "species"
    assert infer_domain("Lists_of_stars")                == "astronomy"
    assert infer_domain("Lists_of_galaxies")             == "astronomy"
    assert infer_domain("Lists_of_diseases")             == "disease"
    assert infer_domain("Lists_of_metalloids")           == "chemicals"
    assert infer_domain("Lists_of_Nobel_economists")     == "biography"

def test_sciwiki_in_sourcemode_dispatch():
    """main.py knows about SOURCE_MODE='sciwiki'."""
    import main as main_mod


    assert callable(main_mod.run)

def test_sciwiki_dispatch_bulk_vs_single(monkeypatch):
    """run_sciwiki_batch picks the right sub-function based on SCIWIKI_MODE."""
    from config import flags
    import sciwiki.batch as batch_mod

    bulk_called = []
    single_called = []

    def fake_bulk(topics_csv=None, max_records=None):
        bulk_called.append((topics_csv, max_records))
        return 0

    def fake_single(titles=None):
        single_called.append(titles)
        return 0

    monkeypatch.setattr(batch_mod, "run_sciwiki_bulk", fake_bulk)
    monkeypatch.setattr(batch_mod, "run_sciwiki_single", fake_single)


    monkeypatch.setattr(flags, "SCIWIKI_MODE", "bulk")
    batch_mod.run_sciwiki_batch(max_records=42)
    assert len(bulk_called) == 1
    assert bulk_called[0][1] == 42
    assert len(single_called) == 0


    monkeypatch.setattr(flags, "SCIWIKI_MODE", "single")
    batch_mod.run_sciwiki_batch(titles=["X", "Y"])
    assert len(single_called) == 1
    assert single_called[0] == ["X", "Y"]

def test_render_one_topic_routes_correctly(monkeypatch):
    """render_one_topic uses wikipedia mode when has_wp_article=True,
    falls back to wikidata stub when WP fails, returns None on total failure.
    Pinned to legacy translate_first routing (new default is source_first)."""
    from config import flags
    import sciwiki.batch as batch_mod

    monkeypatch.setattr(flags, "SCIWIKI_ENABLED", False)
    monkeypatch.setattr(flags, "TARGET_WIKI_HAS_TAXONBAR", False)
    monkeypatch.setattr(flags, "SCIWIKI_ROUTING", "translate_first")


    monkeypatch.setattr(batch_mod, "_translate_english_wikipedia",
        lambda title: ("WP:" + title, f"WP body for {title}"))
    monkeypatch.setattr(batch_mod, "_render_wikidata_stub",
        lambda qid, dom: ("WD:" + qid, f"WD stub for {qid}"))


    out = batch_mod.render_one_topic("Foo", "Q1", "species", True)
    assert out is not None and out[0] == "WP:Foo"


    out = batch_mod.render_one_topic("Bar", "Q2", "species", False)
    assert out is not None and out[0] == "WD:Q2"


    monkeypatch.setattr(batch_mod, "_translate_english_wikipedia",
        lambda title: None)
    out = batch_mod.render_one_topic("Baz", "Q3", "species", True)
    assert out is not None and out[0] == "WD:Q3"


    monkeypatch.setattr(batch_mod, "_render_wikidata_stub",
        lambda qid, dom: None)
    out = batch_mod.render_one_topic("Quux", "Q4", "species", True)
    assert out is None

def test_sciwiki_single_iterates_titles(monkeypatch, tmp_path):
    """SINGLE mode runs the for-loop and emits one wiki file per title."""
    from config import flags
    import sciwiki.batch as batch_mod
    from sciwiki import topic_collector as collector

    monkeypatch.setattr(flags, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(flags, "TARGET_LANG", "en")
    monkeypatch.setattr(flags, "SCIWIKI_ENABLED", False)
    monkeypatch.setattr(flags, "TARGET_WIKI_HAS_TAXONBAR", False)


    monkeypatch.setattr(collector, "resolve_qid",
        lambda t: "Q" + str(abs(hash(t)) % 1000))
    monkeypatch.setattr(collector, "has_wikipedia_article", lambda t: False)
    monkeypatch.setattr(batch_mod, "_render_wikidata_stub",
        lambda qid, dom: (qid, f"==Stub article for {qid}==\nBody.\n"))

    n = batch_mod.run_sciwiki_single(titles=["Alpha", "Beta", "Gamma"])
    assert n == 3

    out_dir = tmp_path / "en" / "sciwiki" / "single"
    written = sorted(p.name for p in out_dir.glob("*.wiki"))
    assert len(written) == 3, f"expected 3 wiki files, got {written}"


def test_render_one_topic_keeps_short_article_when_llm_disabled(monkeypatch):
    from config import flags
    import sciwiki.batch as batch_mod

    monkeypatch.setattr(flags, "SCIWIKI_ROUTING", "translate_first")
    monkeypatch.setattr(flags, "TARGET_LANG", "hi")
    monkeypatch.setattr(flags, "SCIWIKI_ENABLED", False)
    monkeypatch.setattr(flags, "MIN_ARTICLE_WORDS", 303)
    monkeypatch.setattr(flags, "USE_LLM", "none")
    monkeypatch.setattr(batch_mod, "_translate_english_wikipedia",
                        lambda title: (title, "too short"))

    out = batch_mod.render_one_topic("Foo", "Q1", "species", has_wp_article=True)
    assert out is not None and out[1] == "too short"


def test_sciwiki_single_titles_empty():
    """Empty title list returns 0 without crashing."""
    from sciwiki.batch import run_sciwiki_single
    assert run_sciwiki_single(titles=[]) == 0


def test_slugify_preserves_devanagari_combining_marks():
    """Hindi titles should keep matras in output-safe slugs."""
    from output.writer import slugify
    assert slugify("नीम") == "नीम"


def test_sciwiki_bulk_can_write_split_xml(monkeypatch, tmp_path):
    """Bulk mode can write one XML file per article, with optional bulk XML disabled."""
    from config import flags
    import sciwiki.batch as batch_mod

    topics = tmp_path / "topics.csv"
    topics.write_text(
        "title,qid,domain,has_wp_article\n"
        "Alpha,Q1,species,0\n"
        "Beta Test,Q2,disease,0\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(flags, "OUTPUT_DIR", str(tmp_path / "out"))
    monkeypatch.setattr(flags, "TARGET_LANG", "hi")
    monkeypatch.setattr(flags, "SCIWIKI_XML_WRITE_BULK", False)
    monkeypatch.setattr(flags, "SCIWIKI_XML_WRITE_SPLIT", True)
    monkeypatch.setattr(flags, "SCIWIKI_SPLIT_XML_DIR", "split_xml")
    monkeypatch.setattr(flags, "SCIWIKI_ENABLED", False)
    monkeypatch.setattr(flags, "TARGET_WIKI_HAS_TAXONBAR", False)
    monkeypatch.setattr(batch_mod, "render_one_topic",
        lambda title, qid, domain, has_wp: (title, " + title +  body"))
    monkeypatch.setattr(batch_mod.time, "sleep", lambda _seconds: None)

    assert batch_mod.run_sciwiki_bulk(topics_csv=topics, max_records=2) == 2

    out_dir = tmp_path / "out" / "hi" / "sciwiki"
    assert not (out_dir / "sciwiki_import.xml").exists()
    split_files = sorted(p.name for p in (out_dir / "split_xml").glob("*.xml"))
    assert split_files == ["00001_alpha.xml", "00002_beta_test.xml"]
    assert "<title>Alpha</title>" in (out_dir / "split_xml" / split_files[0]).read_text(encoding="utf-8")


def test_sciwiki_bulk_writes_split_xml_incrementally(monkeypatch, tmp_path):
    from config import flags
    import sciwiki.batch as batch_mod

    topics = tmp_path / "topics.csv"
    topics.write_text(
        "title,qid,domain,has_wp_article\n"
        "Alpha,Q1,species,0\n"
        "Beta,Q2,species,0\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(flags, "OUTPUT_DIR", str(tmp_path / "out"))
    monkeypatch.setattr(flags, "TARGET_LANG", "hi")
    monkeypatch.setattr(flags, "SCIWIKI_XML_WRITE_BULK", False)
    monkeypatch.setattr(flags, "SCIWIKI_XML_WRITE_SPLIT", True)
    monkeypatch.setattr(flags, "SCIWIKI_SPLIT_XML_DIR", "split_xml")
    monkeypatch.setattr(flags, "SCIWIKI_ENABLED", False)
    monkeypatch.setattr(batch_mod.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(batch_mod, "render_one_topic", lambda title, *_args: (title, "body"))

    write_calls = []
    original_write = batch_mod.write_mediawiki_xml

    def wrapped_write(articles, out_path, site_lang="en"):
        write_calls.append((len(articles), str(out_path)))
        return original_write(articles, out_path, site_lang=site_lang)

    monkeypatch.setattr(batch_mod, "write_mediawiki_xml", wrapped_write)

    assert batch_mod.run_sciwiki_bulk(topics_csv=topics, max_records=2) == 2
    # Incremental split writes should happen per article.
    assert [c[0] for c in write_calls] == [1, 1]


def test_renderer_uses_llm_when_templates_missing(monkeypatch):
    from config import flags
    import renderers.renderer as rr
    from jinja2 import TemplateNotFound

    monkeypatch.setattr(flags, "USE_LLM", "api")

    class FakeEnv:
        def get_template(self, _name):
            raise TemplateNotFound("missing")

    class FakeClient:
        def complete(self, _prompt, **_kw):
            return "LLM fallback body."

    monkeypatch.setattr(rr, "llm_enabled", lambda: True)
    monkeypatch.setattr(rr, "get_llm_client", lambda: FakeClient())

    r = rr.ArticleRenderer("unknown_domain", "en")
    r.env = FakeEnv()
    out = r.render({"itemLabel": "X"})
    assert "LLM fallback body." in out


def test_renderer_llm_fallback_skips_second_polish(monkeypatch):
    import renderers.renderer as rr
    from config import flags
    from jinja2 import TemplateNotFound

    monkeypatch.setattr(flags, "USE_LLM", "api")

    class FakeEnv:
        def get_template(self, _name):
            raise TemplateNotFound("missing")

    class FakeClient:
        def complete(self, _prompt, **_kw):
            return "LLM fallback body."

    monkeypatch.setattr(rr, "llm_enabled", lambda: True)
    monkeypatch.setattr(rr, "get_llm_client", lambda: FakeClient())
    monkeypatch.setattr(rr.ArticleRenderer, "_llm_polish_safely", lambda self, draft, record: "POLISHED")

    r = rr.ArticleRenderer("unknown_domain", "en")
    r.env = FakeEnv()
    out = r.render({"itemLabel": "X"})
    assert out == "LLM fallback body."


def test_renderer_llm_fallback_translates_for_non_english(monkeypatch):
    import types
    import renderers.renderer as rr
    from config import flags
    from jinja2 import TemplateNotFound

    monkeypatch.setattr(flags, "USE_LLM", "api")

    class FakeEnv:
        def get_template(self, _name):
            raise TemplateNotFound("missing")

    class FakeClient:
        def complete(self, _prompt, **_kw):
            return "English body."

    class FakeTranslator:
        def __init__(self, target_lang, source_lang="en"):
            self.target_lang = target_lang
            self.source_lang = source_lang

        def translate_article(self, title, wikitext, qid=None):
            return title, "हिंदी body", []

    monkeypatch.setattr(rr, "llm_enabled", lambda: True)
    monkeypatch.setattr(rr, "get_llm_client", lambda: FakeClient())
    monkeypatch.setitem(
        sys.modules,
        "wiki_translate",
        types.SimpleNamespace(WikipediaArticleTranslator=FakeTranslator),
    )

    r = rr.ArticleRenderer("unknown_domain", "hi")
    r.env = FakeEnv()
    out = r.render({"itemLabel": "X"})
    assert out == "हिंदी body"


def test_renderer_fallback_template_translates_for_non_english(monkeypatch):
    import types
    import renderers.renderer as rr
    from jinja2 import TemplateNotFound

    class FakeLangMissingEnv:
        def get_template(self, name):
            if name.endswith("_hi.j2"):
                raise TemplateNotFound("missing-hi")
            return types.SimpleNamespace(render=lambda **_kw: "English fallback template body.")

    class FakeTranslator:
        def __init__(self, target_lang, source_lang="en"):
            self.target_lang = target_lang
            self.source_lang = source_lang

        def translate_article(self, title, wikitext, qid=None):
            return title, "हिंदी अनुवादित पाठ", []

    monkeypatch.setitem(
        sys.modules,
        "wiki_translate",
        types.SimpleNamespace(WikipediaArticleTranslator=FakeTranslator),
    )
    monkeypatch.setattr(rr, "llm_enabled", lambda: False)

    r = rr.ArticleRenderer("chemicals", "hi")
    r.env = FakeLangMissingEnv()
    out = r.render({"itemLabel": "Water"})
    assert out == "हिंदी अनुवादित पाठ"


def test_cli_split_xml_overrides(monkeypatch):
    """CLI can enable split XML and disable the combined bulk XML."""
    from config import flags
    import main as main_mod

    captured = {}
    def fake_run_sciwiki_batch(max_records=None, titles=None):
        captured["split"] = flags.SCIWIKI_XML_WRITE_SPLIT
        captured["bulk"] = flags.SCIWIKI_XML_WRITE_BULK
        captured["split_dir"] = flags.SCIWIKI_SPLIT_XML_DIR
        captured["max_records"] = max_records
        return 0

    import sciwiki.batch as batch_mod
    monkeypatch.setattr(batch_mod, "run_sciwiki_batch", fake_run_sciwiki_batch)

    main_mod.run(argv=[
        "--mode", "sciwiki",
        "--split-xml",
        "--no-bulk-xml",
        "--split-xml-dir", "per_article_xml",
        "--max", "3",
    ])

    assert captured == {
        "split": True,
        "bulk": False,
        "split_dir": "per_article_xml",
        "max_records": 3,
    }

def test_cli_overrides(monkeypatch):
    """main.py --mode and --sciwiki-mode flags override flags.py."""
    from config import flags
    import main as main_mod


    captured = {}
    def fake_run_sciwiki_batch(max_records=None, titles=None):
        captured["max_records"] = max_records
        captured["titles"]      = titles
        captured["mode"]        = flags.SOURCE_MODE
        captured["sciwiki_mode"] = flags.SCIWIKI_MODE
        captured["lang"]        = flags.TARGET_LANG
        return 0


    import sciwiki.batch as batch_mod
    monkeypatch.setattr(batch_mod, "run_sciwiki_batch", fake_run_sciwiki_batch)


    main_mod.run(argv=[
        "--mode", "sciwiki",
        "--sciwiki-mode", "single",
        "--titles", "X", "Y",
        "--lang", "hi",
        "--max", "50",
    ])

    assert captured["mode"]         == "sciwiki"
    assert captured["sciwiki_mode"] == "single"
    assert captured["lang"]         == "hi"
    assert captured["max_records"]  == 50
    assert captured["titles"]       == ["X", "Y"]

def test_sciwiki_language_targets_configured():
    from config import flags
    expected = {
        "te": 30000,
        "hi": 30000,
        "ta": 5000,
        "bn": 5000,
        "kn": 5000,
        "gu": 5000,
        "mr": 5000,
    }
    assert flags.SCIWIKI_LANGUAGE_TARGETS == expected

def test_sciwiki_multilang_builds_subset(monkeypatch, tmp_path):
    from config import flags
    from sciwiki import multilang

    calls = []

    def fake_bulk(topics_csv="data/input/topics.csv", max_records=None):
        calls.append((flags.TARGET_LANG, max_records, str(topics_csv)))
        return max_records or 0

    monkeypatch.setattr(multilang, "run_sciwiki_bulk", fake_bulk)
    original_enabled = flags.SCIWIKI_ENABLED
    try:
        result = multilang.run_multilang(
            topics_csv=tmp_path / "topics.csv",
            languages=["hi", "te"],
            max_per_language=7,
        )
        assert result == {"hi": 7, "te": 7}
        assert calls == [
            ("hi", 7, str(tmp_path / "topics.csv")),
            ("te", 7, str(tmp_path / "topics.csv")),
        ]
        assert flags.SCIWIKI_ENABLED is True
        assert flags.SCIWIKI_MODE == "bulk"
    finally:
        flags.SCIWIKI_ENABLED = original_enabled

def test_xml_uploader_parses_pages_and_dry_runs(tmp_path):
    from output.xml_uploader import iter_xml_pages, upload_xml_pages

    xml = tmp_path / "import.xml"
    xml.write_text('''<?xml version="1.0" encoding="UTF-8"?>
<mediawiki xmlns="http://www.mediawiki.org/xml/export-0.11/" version="0.11" xml:lang="hi">
  <page>
    <title>Alpha</title>
    <ns>0</ns>
    <revision><text xml:space="preserve">Alpha body</text></revision>
  </page>
  <page>
    <title>Category:Hidden</title>
    <ns>14</ns>
    <revision><text xml:space="preserve">Category body</text></revision>
  </page>
  <page>
    <title>Beta</title>
    <ns>0</ns>
    <revision><text xml:space="preserve">Beta body</text></revision>
  </page>
</mediawiki>
''', encoding="utf-8")

    pages = iter_xml_pages(xml)
    assert [p.title for p in pages] == ["Alpha", "Beta"]
    assert pages[0].text == "Alpha body"

    results = upload_xml_pages(xml, dry_run=True, limit=1)
    assert len(results) == 1
    assert results[0].title == "Alpha"
    assert results[0].status == "dry-run"

    all_pages = iter_xml_pages(xml, only_main=False)
    assert [p.namespace for p in all_pages] == [0, 14, 0]


def test_write_mediawiki_xml_ids_start_from_config(monkeypatch, tmp_path):
    from config import flags
    from output.writer import write_mediawiki_xml
    from output.xml_uploader import iter_xml_pages

    monkeypatch.setattr(flags, "XML_ARTICLE_ID_START", 60000)
    out = tmp_path / "import.xml"
    write_mediawiki_xml(
        [("Alpha", "Alpha body"), ("Beta", "Beta body")],
        out,
        site_lang="hi",
    )

    pages = iter_xml_pages(out)
    assert [p.page_id for p in pages] == ["60000", "60001"]
    xml_text = out.read_text(encoding="utf-8")
    assert "<revision>" in xml_text and "<id>60002</id>" in xml_text


def test_main_upload_xml_dry_run(tmp_path, capsys):
    import main as main_mod

    xml = tmp_path / "import.xml"
    xml.write_text('''<mediawiki xmlns="http://www.mediawiki.org/xml/export-0.11/">
  <page>
    <title>Dry Run Page</title>
    <ns>0</ns>
    <revision><text xml:space="preserve">Text</text></revision>
  </page>
</mediawiki>
''', encoding="utf-8")

    rc = main_mod.run(argv=["--upload-xml", str(xml), "--upload-limit", "1"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "Pywikibot XML Upload" in out
    assert "DRY_RUN            = True" in out
    assert "[dry-run] Dry Run Page" in out

def test_sarvam_backend_registered():
    from translators.translator import _BACKENDS
    assert "sarvam" in _BACKENDS

def test_sarvam_backend_payload(monkeypatch):
    from config import flags
    from translators.translator import SarvamBackend

    calls = []

    class DummyResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"translated_text": "पानी एक रासायनिक यौगिक है।"}

    def fake_post(url, headers, json, timeout):
        calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return DummyResponse()

    monkeypatch.setattr(flags, "SARVAM_API_KEY", "test-key")
    monkeypatch.setattr(flags, "SARVAM_API_URL", "https://api.sarvam.ai/translate")
    monkeypatch.setattr(flags, "SARVAM_TRANSLATION_MODE", "")

    import requests
    monkeypatch.setattr(requests, "post", fake_post)

    out = SarvamBackend().translate("Water is a chemical compound.", "en", "hi")
    assert out == "पानी एक रासायनिक यौगिक है।"
    assert calls[0]["headers"]["api-subscription-key"] == "test-key"
    assert calls[0]["json"]["source_language_code"] == "en-IN"
    assert calls[0]["json"]["target_language_code"] == "hi-IN"
    assert calls[0]["json"]["input"] == "Water is a chemical compound."

def test_sarvam_backend_no_key_passthrough(monkeypatch):
    from config import flags
    from translators.translator import SarvamBackend

    monkeypatch.setattr(flags, "SARVAM_API_KEY", "")
    assert SarvamBackend().translate("hello", "en", "hi") == "hello"


def test_translate_strips_backend_lang_markers(monkeypatch):
    """Fallback marker strings like '[hi]' must never leak into output."""
    from config import flags
    import translators.translator as tr

    class DummyBackend:
        def translate(self, text, src, tgt):
            return f"[{tgt}] {text} [HI]"

    monkeypatch.setattr(flags, "USE_TRANSLATION", True)
    monkeypatch.setattr(flags, "SOURCE_LANG", "en")
    monkeypatch.setattr(flags, "TARGET_LANG", "hi")
    monkeypatch.setattr(tr, "get_translator", lambda: DummyBackend())

    out = tr.translate("Sample sentence.", "hi", "en")
    assert out == "Sample sentence."


def test_translate_adds_spacing_between_latin_and_indic(monkeypatch):
    """Mixed-script joins should be separated for readability."""
    from config import flags
    import translators.translator as tr

    class DummyBackend:
        def translate(self, text, src, tgt):
            return "invertebrateफ़ाइला echinodermरेतhemichordateएस"

    monkeypatch.setattr(flags, "USE_TRANSLATION", True)
    monkeypatch.setattr(flags, "SOURCE_LANG", "en")
    monkeypatch.setattr(flags, "TARGET_LANG", "hi")
    monkeypatch.setattr(tr, "get_translator", lambda: DummyBackend())

    out = tr.translate("ignored", "hi", "en")
    assert out == "invertebrate फ़ाइला echinoderm रेत hemichordate एस"


def test_keep_fields_not_translated(monkeypatch):
    """FIX 2: Identifiers and URLs must NEVER be localised.
    Test by sabotaging the translator and confirming protected fields
    (DOI, CAS, formula, URLs, Latin names) remain unchanged."""
    from config import flags
    monkeypatch.setattr(flags, "USE_TRANSLATION", True)
    monkeypatch.setattr(flags, "USE_TRANSLITERATION", True)
    monkeypatch.setattr(flags, "USE_LLM", "none")
    monkeypatch.setattr(flags, "USE_WIKI_LOOKUP", False)
    monkeypatch.setattr(flags, "TARGET_LANG", "te")


    import renderers.renderer as rr
    monkeypatch.setattr(rr, "translate",
        lambda text, tgt=None, src=None: f"CORRUPTED({text})")
    monkeypatch.setattr(rr, "transliterate",
        lambda text, tgt=None: f"CORRUPTED({text})")

    from renderers.renderer import ArticleRenderer


    rec_chem = {
        "item":         "http://www.wikidata.org/entity/Q283",
        "itemLabel":    "Water",
        "formula":      "H2O",
        "cas":          "7732-18-5",
        "molarMass":    "18.015",
        "image":        "https://example.org/water.jpg",
    }
    article = ArticleRenderer("chemicals", "te").render(rec_chem)
    assert "H2O" in article, "formula was corrupted!"
    assert "7732-18-5" in article, "CAS was corrupted!"
    assert "Q283" in article, "Wikidata Q-ID was corrupted!"


    rec_sp = {
        "item":             "http://www.wikidata.org/entity/Q156317",
        "itemLabel":        "Azadirachta indica",
        "taxonName":        "Azadirachta indica",
        "parentTaxonLabel": "Azadirachta",
    }
    article = ArticleRenderer("species", "te").render(rec_sp)
    assert "Azadirachta indica" in article, "Latin name was corrupted!"
    assert "Q156317" in article, "Wikidata Q-ID was corrupted!"


    rec_paper = {
        "item":         "http://www.wikidata.org/entity/Q21198",
        "itemLabel":    "Some Paper",
        "title":        "Some Paper",
        "doi":          "10.1038/171737a0",
        "publishedInLabel": "Nature",
    }
    article = ArticleRenderer("scholarly_article", "te").render(rec_paper)
    assert "10.1038/171737a0" in article, "DOI was corrupted!"
    assert "Q21198" in article, "Wikidata Q-ID was corrupted!"

def test_parser_rebuild_real_wikipedia_excerpt():
    """Round-trip a chunk of real Wikipedia syntax."""
    from wiki_translate.parser import parse, rebuild
    text = (
        "{{Short description|Interplay between observation and theory}}\n"
        "{{Use dmy dates|date=August 2021}}\n"
        "\n"
        "The '''scientific method''' is an [[Empirical evidence|empirical]]"
        " method for acquiring [[knowledge]] through careful observation."
        "<ref name=\"principia\">{{Cite book|title=Principia|last=Newton}}</ref>"
        " It has characterized [[science]] since the 17th century.\n"
        "\n"
        "== History ==\n"
        "Ancient roots traced to [[Aristotle]].\n"
        "\n"
        "[[Category:Scientific method]]\n"
        "[[Category:Epistemology]]\n"
    )
    spans = parse(text)
    rebuilt = rebuild(spans)
    assert rebuilt == text

def test_iucn_normalizer_handles_known_forms():
    """All known IUCN forms must round-trip to canonical 2-letter code."""
    from renderers.iucn import normalize_iucn, iucn_label

    pairs = [
        ("Least Concern",     "LC"),
        ("LC",                "LC"),
        ("lc",                "LC"),
        ("Endangered",        "EN"),
        ("endangered",        "EN"),
        ("Critically Endangered", "CR"),
        ("Data Deficient",    "DD"),
        ("Vulnerable",        "VU"),
        ("Near Threatened",   "NT"),
        ("Extinct",           "EX"),
        ("Extinct in the Wild", "EW"),
        ("Not Evaluated",     "NE"),
    ]
    for input_form, expected in pairs:
        assert normalize_iucn(input_form) == expected, (
            f"{input_form!r} -> expected {expected}, got {normalize_iucn(input_form)}"
        )
        assert iucn_label(expected) is not None

def test_iucn_normalizer_rejects_unknown():
    """Translated phrases and garbage return None (not a fake code)."""
    from renderers.iucn import normalize_iucn
    assert normalize_iucn("అల్ప ఆందోళన") is None
    assert normalize_iucn("") is None
    assert normalize_iucn(None) is None
    assert normalize_iucn("not a real status") is None

def test_no_external_template_dependencies():
    """Stub templates must not depend on complex external infobox/citation templates.
    {{Reflist}} is intentionally allowed because generated articles now use
    inline <ref>...</ref> footnotes collected in the References section."""
    from pathlib import Path
    templates_dir = Path(__file__).resolve().parents[1] / "templates"

    self_contained = [
        "species_en.j2", "species_te.j2",
        "chemicals_en.j2", "chemicals_te.j2",
        "biography_en.j2", "biography_te.j2",
        "disease_en.j2", "disease_te.j2",
        "minerals_en.j2", "minerals_te.j2",
        "astronomy_en.j2", "astronomy_te.j2",
        "scholarly_article_en.j2", "scholarly_article_te.j2",
    ]

    forbidden = [
        "{{Speciesbox", "{{Chembox", "{{Taxonbar",
        "{{Infobox person", "{{Infobox medical condition",
        "{{Infobox mineral", "{{Infobox star",
        "{{Infobox journal article",
        "{{cite journal", "{{cite web", "{{cite book",
        "{{Taxonomy/",
    ]

    for tpl_name in self_contained:
        tpl_path = templates_dir / tpl_name
        assert tpl_path.exists(), f"missing template: {tpl_name}"
        content = tpl_path.read_text(encoding="utf-8")

        import re
        content_no_comments = re.sub(r"\{#.*?#\}", "", content, flags=re.DOTALL)
        for bad in forbidden:
            assert bad not in content_no_comments, (
                f"template {tpl_name} contains forbidden external "
                f"dependency: {bad!r}"
            )

def test_inline_refs_use_reflist(monkeypatch):
    """Articles with inline <ref> must also have a {{Reflist}} marker
    so MediaWiki renders the footnotes. Without that pairing, the ref
    tags would just disappear in the rendered page."""
    from config import flags
    monkeypatch.setattr(flags, "USE_TRANSLATION", False)
    monkeypatch.setattr(flags, "USE_TRANSLITERATION", False)
    monkeypatch.setattr(flags, "USE_LLM", "none")
    monkeypatch.setattr(flags, "USE_WIKI_LOOKUP", False)
    monkeypatch.setattr(flags, "TARGET_LANG", "en")
    monkeypatch.setattr(flags, "TEMPLATE_MODE", "per_language")

    from renderers.renderer import ArticleRenderer
    rec = {
        "item": "http://www.wikidata.org/entity/Q156317",
        "itemLabel": "Azadirachta indica",
        "taxonName": "Azadirachta indica",
        "_xref_gbif_key": "3190474",
    }
    article = ArticleRenderer("species", "en").render(rec)
    assert "<ref" in article, "no inline ref tag emitted"
    assert "</ref>" in article, "ref tag not closed"
    assert "{{Reflist}}" in article, (
        "ref tags present but {{Reflist}} missing - footnotes would "
        "disappear in the rendered wiki page"
    )

def test_repeat_refs_use_name_attribute(monkeypatch):
    """The GBIF ref appears twice in the species template (lead + Taxonomy
    section). The SECOND use must collapse to <ref name="gbif" /> so
    MediaWiki shows one footnote with multiple back-references, not two
    separate footnotes pointing at the same source."""
    from config import flags
    monkeypatch.setattr(flags, "USE_TRANSLATION", False)
    monkeypatch.setattr(flags, "USE_TRANSLITERATION", False)
    monkeypatch.setattr(flags, "USE_LLM", "none")
    monkeypatch.setattr(flags, "USE_WIKI_LOOKUP", False)
    monkeypatch.setattr(flags, "TARGET_LANG", "en")
    monkeypatch.setattr(flags, "TEMPLATE_MODE", "per_language")

    from renderers.renderer import ArticleRenderer
    rec = {
        "item": "http://www.wikidata.org/entity/Q156317",
        "itemLabel": "Azadirachta indica",
        "taxonName": "Azadirachta indica",
        "gbif_family": "Meliaceae",
        "_xref_gbif_key": "3190474",
    }
    article = ArticleRenderer("species", "en").render(rec)


    full_count = article.count('<ref name="gbif">')
    assert full_count == 1, (
        f"full GBIF citation should appear once; got {full_count}"
    )


    reuse_count = article.count('<ref name="gbif" />')
    assert reuse_count >= 1, (
        f"reuse <ref name=\"gbif\" /> should appear at least once; "
        f"got {reuse_count}"
    )

def test_refs_dont_leak_across_articles(monkeypatch):
    """Two consecutive render() calls on the same Renderer must each
    emit the FIRST ref as a full <ref name="X">body</ref>, not as a
    reuse tag. Otherwise the second article's refs would point at the
    first article's already-vanished citation."""
    from config import flags
    monkeypatch.setattr(flags, "USE_TRANSLATION", False)
    monkeypatch.setattr(flags, "USE_TRANSLITERATION", False)
    monkeypatch.setattr(flags, "USE_LLM", "none")
    monkeypatch.setattr(flags, "USE_WIKI_LOOKUP", False)
    monkeypatch.setattr(flags, "TARGET_LANG", "en")
    monkeypatch.setattr(flags, "TEMPLATE_MODE", "per_language")

    from renderers.renderer import ArticleRenderer
    renderer = ArticleRenderer("species", "en")

    rec_a = {
        "item": "http://www.wikidata.org/entity/Q156317",
        "itemLabel": "Azadirachta indica",
        "taxonName": "Azadirachta indica",
    }
    rec_b = {
        "item": "http://www.wikidata.org/entity/Q11036",
        "itemLabel": "Ficus religiosa",
        "taxonName": "Ficus religiosa",
    }

    article_a = renderer.render(rec_a)
    article_b = renderer.render(rec_b)


    assert '<ref name="wikidata">' in article_a, (
        "first article missing full wikidata ref"
    )
    assert '<ref name="wikidata">' in article_b, (
        "second article's first wikidata ref was emitted as a reuse tag - "
        "render() must reset _refs_emitted at the start of each call"
    )

    assert "Q156317" in article_a
    assert "Q11036"  in article_b
    assert "Q156317" not in article_b, (
        "second article leaked the first article's Q-ID - this happens "
        "when _refs_emitted state isn't reset between articles"
    )

def test_ref_labels_use_glossary_for_all_languages(monkeypatch):
    """_ref_label() must use the glossary, not a Telugu-only branch.
    Hindi run should produce Hindi labels, not fall back to English."""
    from config import flags
    monkeypatch.setattr(flags, "USE_TRANSLATION", False)
    monkeypatch.setattr(flags, "USE_TRANSLITERATION", False)
    monkeypatch.setattr(flags, "USE_LLM", "none")
    monkeypatch.setattr(flags, "USE_WIKI_LOOKUP", False)
    monkeypatch.setattr(flags, "TEMPLATE_MODE", "per_language")

    from renderers.renderer import ArticleRenderer
    rec = {
        "item": "http://www.wikidata.org/entity/Q156317",
        "itemLabel": "Test",
        "taxonName": "Test species",
    }


    monkeypatch.setattr(flags, "TARGET_LANG", "en")
    article_en = ArticleRenderer("species", "en").render(rec)
    assert "Wikidata item" in article_en


    monkeypatch.setattr(flags, "TARGET_LANG", "te")


    r_te = ArticleRenderer("species", "te")
    out = r_te._wikidata_ref(rec)
    assert "వికీడేటా అంశం" in out, (
        f"Telugu ref label not pulled from glossary; got: {out!r}"
    )


    monkeypatch.setattr(flags, "TARGET_LANG", "hi")
    r_hi = ArticleRenderer("species", "hi")
    out = r_hi._wikidata_ref(rec)
    assert "विकिडेटा वस्तु" in out, (
        f"Hindi ref label not pulled from glossary; got: {out!r}"
    )

def test_reflist_template_global_works(monkeypatch):
    """Templates should be able to use reflist_template() instead of
    the awkward {{ '{{Reflist}}' }} escape."""
    from config import flags
    monkeypatch.setattr(flags, "USE_TRANSLATION", False)
    monkeypatch.setattr(flags, "USE_TRANSLITERATION", False)
    monkeypatch.setattr(flags, "USE_LLM", "none")
    monkeypatch.setattr(flags, "USE_WIKI_LOOKUP", False)
    monkeypatch.setattr(flags, "TARGET_LANG", "en")
    monkeypatch.setattr(flags, "TEMPLATE_MODE", "per_language")

    from pathlib import Path
    templates_dir = Path(__file__).resolve().parents[1] / "templates"


    for tpl_path in templates_dir.glob("*.j2"):
        content = tpl_path.read_text(encoding="utf-8")
        assert "{{ '{{Reflist}}' }}" not in content, (
            f"{tpl_path.name} still uses the old {{{{ '{{{{Reflist}}}}' }}}} "
            f"escape; should use reflist_template() instead"
        )


    for tpl_path in (templates_dir / "i18n").glob("*.j2"):
        content = tpl_path.read_text(encoding="utf-8")
        assert "{{ '{{Reflist}}' }}" not in content, (
            f"i18n/{tpl_path.name} still uses the old escape form"
        )


    from renderers.renderer import ArticleRenderer
    rec = {
        "item": "http://www.wikidata.org/entity/Q156317",
        "itemLabel": "X", "taxonName": "X",
        "_xref_gbif_key": "1",
    }
    article = ArticleRenderer("species", "en").render(rec)
    assert "{{Reflist}}" in article


def test_sanitize_strips_ipac_en():
    """{{IPAc-en|...}} causes Lua errors on bare MediaWiki - must be stripped."""
    from wiki_translate.sanitize import sanitize_templates
    text = "Foo {{IPAc-en|,|a|e|m|b|j}} bar."
    out = sanitize_templates(text)
    assert "IPAc-en" not in out
    assert "Foo" in out and "bar" in out


def test_sanitize_strips_short_description():
    """{{Short description|...}} is harmless visual noise - drop it."""
    from wiki_translate.sanitize import sanitize_templates
    text = "{{Short description|Clade of deuterostomes}}\nReal content here."
    out = sanitize_templates(text)
    assert "Short description" not in out
    assert "Real content here" in out


def test_sanitize_strips_lang_templates():
    """{{Lang}}, {{Lang-en}}, {{Transl}} all need Module:Lang."""
    from wiki_translate.sanitize import sanitize_templates
    text = ("Phrase {{Lang|de|Beispiel}} and {{Lang-en|example}} "
            "and {{Transl|sa|Veda}}.")
    out = sanitize_templates(text)
    assert "Lang|" not in out and "Lang-en" not in out
    assert "Transl|" not in out


def test_sanitize_strips_automatic_taxobox_when_flag_off(monkeypatch):
    """The big offender from the Ambulacraria upload: {{Automatic taxobox}}
    must be replaced with a self-contained wikitable when the target
    wiki does not have the Speciesbox template tree."""
    from config import flags
    from wiki_translate.sanitize import sanitize_templates
    monkeypatch.setattr(flags, "TARGET_WIKI_HAS_SPECIESBOX", False)

    text = (
        "{{Automatic taxobox\n"
        "| name = Ambulacrarians\n"
        "| taxon = Ambulacraria\n"
        "| authority = Metchnikoff, 1881\n"
        "| image = Nerr0878.jpg\n"
        "| fossil_range = {{fossil range|Early Cambrian|Recent}}\n"
        "}}\n"
        "Body text starts here."
    )
    out = sanitize_templates(text)

    assert "{{Automatic taxobox" not in out

    assert 'class="infobox biota"' in out
    assert "Ambulacrarians" in out or "Ambulacraria" in out
    assert "Body text starts here" in out


def test_sanitize_keeps_speciesbox_when_flag_on(monkeypatch):
    """If target wiki has Speciesbox installed, don't strip it."""
    from config import flags
    from wiki_translate.sanitize import sanitize_templates
    monkeypatch.setattr(flags, "TARGET_WIKI_HAS_SPECIESBOX", True)
    text = "{{Speciesbox|genus=Ficus|species=religiosa}}\nBody."
    out = sanitize_templates(text)
    assert "{{Speciesbox" in out


def test_sanitize_strips_taxonbar_by_default():
    """Taxonbar causes Lua errors on sandbox - off by default."""
    from config import flags
    from wiki_translate.sanitize import sanitize_templates
    flags.TARGET_WIKI_HAS_TAXONBAR = False
    text = "Body content.\n{{Taxonbar|from=Q12345}}\n[[Category:X]]"
    out = sanitize_templates(text)
    assert "{{Taxonbar" not in out
    assert "Body content" in out
    assert "[[Category:X]]" in out


def test_sanitize_strips_nested_templates_correctly():
    """A template with a nested template should still be parsed by
    balanced-bracket counting, not greedy regex."""
    from wiki_translate.sanitize import sanitize_templates

    text = "Before {{Lang|de|Beispiel {{cite|x}}}} After"
    out = sanitize_templates(text)
    assert "{{Lang" not in out
    assert "{{cite" not in out
    assert "Before" in out and "After" in out


def test_sanitize_keeps_unknown_templates():
    """We should only strip things on the curated list; arbitrary
    user-defined templates like {{Reflist}} or {{cite journal}} stay."""
    from wiki_translate.sanitize import sanitize_templates
    text = ("Content with {{Reflist}} and "
            "{{cite journal|title=X|year=2020}} and "
            "{{Infobox custom|foo=bar}}.")
    out = sanitize_templates(text)
    assert "{{Reflist}}" in out
    assert "{{cite journal" in out
    assert "{{Infobox custom" in out


def test_strip_english_plural_suffix_in_hindi():
    """The Ambulacraria-on-IndicWiki bug: [[echinoderm]]एस ->
    [[echinoderm]]. The एस (Hindi 's') is left over from prose translation."""
    from wiki_translate.sanitize import remove_dangling_plural_suffixes
    text = "Group of [[echinoderm]]एस and [[hemichordate]]एस and [[sea star]]एस."
    out = remove_dangling_plural_suffixes(text)
    assert "]]एस" not in out
    assert "[[echinoderm]]" in out
    assert "[[hemichordate]]" in out
    assert "[[sea star]]" in out


def test_strip_english_plural_suffix_in_english():
    """[[fish]]es and [[mouse]]s also get stripped when leaked from
    bad translation pre-pass."""
    from wiki_translate.sanitize import remove_dangling_plural_suffixes
    text = "[[fish]]es swim, [[bird]]s fly, [[study|studies]]ies cite."
    out = remove_dangling_plural_suffixes(text)

    assert "[[fish]]" in out and "]]es " not in out
    assert "[[bird]]" in out and "]]s " not in out


def test_strip_doesnt_eat_legitimate_text():
    """Make sure we don't strip 's' or 'es' chars that aren't in the
    ']]<suffix>' pattern - e.g. normal text should remain intact."""
    from wiki_translate.sanitize import remove_dangling_plural_suffixes
    text = "These [[birds]] are nice. The [[fox]] is brown."
    out = remove_dangling_plural_suffixes(text)

    assert "These" in out
    assert "is brown" in out
    assert "are nice" in out


def test_sanitize_removes_prompt_echo_artifacts():
    from wiki_translate.sanitize import remove_prompt_echo_artifacts
    text = (
        "Intro line.\n"
        "Please provide the text you would like to have translated into Hindi.\n"
        "Real article text continues."
    )
    out = remove_prompt_echo_artifacts(text)
    assert "Please provide the text" not in out
    assert "Intro line." in out
    assert "Real article text continues." in out


def test_sanitize_normalizes_wikitext_boundaries():
    from wiki_translate.sanitize import normalize_wikitext_boundaries
    text = (
        "Line one.|-\n"
        "Some prose== Heading ==* Bullet item\n"
        "[[श्रेणी:Test]]"
    )
    out = normalize_wikitext_boundaries(text)
    assert "Line one.\n|-" in out
    assert "\n== Heading ==" in out
    assert "== Heading ==\n" in out
    assert "\n* Bullet item" in out
    assert "\n[[श्रेणी:Test]]" in out


def test_sandbox_safe_combines_all_passes():
    """The convenience entry runs all sanitisation passes in order."""
    from wiki_translate.sanitize import sandbox_safe
    text = (
        "{{Short description|x}}\n"
        "{{Automatic taxobox|name=Foo|taxon=Foo bar}}\n"
        "Group of [[echinoderm]]एस and {{IPAc-en|f|u}} text.\n"
        "{{Taxonbar|from=Q1}}\n"
        "[[Category:Test]]"
    )
    out = sandbox_safe(text)
    assert "Short description" not in out
    assert "IPAc-en"    not in out
    assert "Taxonbar"   not in out
    assert "Automatic taxobox" not in out
    assert 'class="infobox biota"' in out
    assert "]]एस"       not in out
    assert "[[Category:Test]]" in out


def test_article_translator_applies_sanitize(monkeypatch):
    """End-to-end: the wikipedia-mode translator must run sandbox_safe
    so callers don't have to remember to call it."""
    from config import flags
    monkeypatch.setattr(flags, "USE_TRANSLATION", False)
    monkeypatch.setattr(flags, "USE_WIKI_LOOKUP", False)
    monkeypatch.setattr(flags, "TARGET_LANG", "hi")
    monkeypatch.setattr(flags, "TARGET_WIKI_HAS_TAXONBAR", False)
    monkeypatch.setattr(flags, "TARGET_WIKI_HAS_SPECIESBOX", False)

    from wiki_translate.article_translator import WikipediaArticleTranslator
    t = WikipediaArticleTranslator(target_lang="hi", source_lang="en")

    src = (
        "{{Short description|x}}\n"
        "{{Automatic taxobox|name=Test|taxon=Testus}}\n"
        "Body. {{IPAc-en|t|e|s|t}} more body.\n"
        "[[Category:Foo]]"
    )
    _, out, _ = t.translate_article("Test article", src)

    assert "{{IPAc-en"     not in out
    assert "{{Automatic"   not in out
    assert "{{Short description" not in out

    assert 'class="infobox biota"' in out


def test_link_target_translation_preserves_original_as_display(monkeypatch):
    """When a link target is translated, the original English term must
    be preserved as the display text so the reader still sees it.
    [[invertebrate]] -> [[<localised>|invertebrate]]"""
    from config import flags
    monkeypatch.setattr(flags, "USE_WIKI_LOOKUP", True)
    monkeypatch.setattr(flags, "USE_TRANSLATION", False)
    monkeypatch.setattr(flags, "TARGET_LANG", "hi")
    monkeypatch.setattr(flags, "TARGET_WIKI_HAS_SPECIESBOX", True)
    monkeypatch.setattr(flags, "TARGET_WIKI_HAS_TAXONBAR", True)


    import wiki_translate.article_translator as wat
    monkeypatch.setattr(
        wat, "wiki_translate",
        lambda text, tgt=None, qid=None: {
            "invertebrate": "अकशेरुकी",
            "echinoderm":   "इकाइनोडर्म",
        }.get(text),
    )

    from wiki_translate.article_translator import WikipediaArticleTranslator
    t = WikipediaArticleTranslator(target_lang="hi", source_lang="en")
    src = "See [[invertebrate]] and [[echinoderm]] for details."
    _, out, _ = t.translate_article("Test", src)


    assert "[[अकशेरुकी" in out
    assert "[[इकाइनोडर्म" in out


    assert "अकशेरुकी|invertebrate" in out
    assert "इकाइनोडर्म|echinoderm" in out


def test_wp_api_url_uses_source_lang(monkeypatch):
    """topic_collector._wp_api() must produce mr.wikipedia.org URL
    when SOURCE_LANG='mr'."""
    from config import flags
    from sciwiki.topic_collector import _wp_api

    monkeypatch.setattr(flags, "SOURCE_LANG", "mr")
    assert _wp_api() == "https://mr.wikipedia.org/w/api.php"

    monkeypatch.setattr(flags, "SOURCE_LANG", "gu")
    assert _wp_api() == "https://gu.wikipedia.org/w/api.php"

    monkeypatch.setattr(flags, "SOURCE_LANG", "en")
    assert _wp_api() == "https://en.wikipedia.org/w/api.php"


    assert _wp_api("ta") == "https://ta.wikipedia.org/w/api.php"


def test_wp_fetch_source_uses_lang_parameter(monkeypatch):
    """_fetch_wikipedia_source() picks the right WP host for each lang."""
    import sciwiki.batch as b
    from config import flags

    captured = {}
    class FakeResp:
        def raise_for_status(self): pass
        def json(self):
            return {"query": {"pages": [{"revisions": [
                {"slots": {"main": {"content": "stub"}}}
            ]}]}}
    def fake_get(url, params=None, headers=None, timeout=None):
        captured["url"] = url
        return FakeResp()

    import requests
    monkeypatch.setattr(requests, "get", fake_get)


    monkeypatch.setattr(flags, "SOURCE_LANG", "en")
    b._fetch_wikipedia_source("Title", lang="mr")
    assert "mr.wikipedia.org" in captured["url"]


    monkeypatch.setattr(flags, "SOURCE_LANG", "gu")
    b._fetch_wikipedia_source("Title")
    assert "gu.wikipedia.org" in captured["url"]


def test_routing_stub_only(monkeypatch):
    """SCIWIKI_ROUTING='stub_only' skips Wikipedia entirely, returns
    Wikidata-stub or nothing."""
    from config import flags
    import sciwiki.batch as b

    monkeypatch.setattr(flags, "SCIWIKI_ROUTING", "stub_only")
    monkeypatch.setattr(flags, "SCIWIKI_ENABLED", False)
    monkeypatch.setattr(flags, "TARGET_WIKI_HAS_TAXONBAR", False)
    monkeypatch.setattr(flags, "TARGET_LANG", "mr")

    native_calls = []
    en_calls     = []
    stub_calls   = []

    monkeypatch.setattr(b, "_use_target_language_source",
        lambda title: (native_calls.append(title), None)[1])
    monkeypatch.setattr(b, "_translate_english_wikipedia",
        lambda title: (en_calls.append(title), None)[1])
    monkeypatch.setattr(b, "_render_wikidata_stub",
        lambda qid, dom: (stub_calls.append((qid, dom)),
                          (qid, f"Stub for {qid}"))[1])

    out = b.render_one_topic("Tiger", "Q1", "species", has_wp_article=True)
    assert out is not None
    assert native_calls == []
    assert en_calls == []
    assert stub_calls == [("Q1", "species")]


def test_routing_source_first_uses_native_first(monkeypatch):
    """source_first routing must try native-language Wikipedia BEFORE
    Wikidata stub or English translation."""
    from config import flags
    import sciwiki.batch as b

    monkeypatch.setattr(flags, "SCIWIKI_ROUTING", "source_first")
    monkeypatch.setattr(flags, "SCIWIKI_ENABLED", False)
    monkeypatch.setattr(flags, "TARGET_WIKI_HAS_TAXONBAR", False)
    monkeypatch.setattr(flags, "TARGET_LANG", "mr")
    monkeypatch.setattr(flags, "SCIWIKI_FALLBACK_TO_ENGLISH", True)

    native_calls = []
    en_calls     = []
    stub_calls   = []


    monkeypatch.setattr(b, "_use_target_language_source",
        lambda title: (native_calls.append(title),
                       (title, "Native mr article body"))[1])
    monkeypatch.setattr(b, "_translate_english_wikipedia",
        lambda title: (en_calls.append(title), None)[1])
    monkeypatch.setattr(b, "_render_wikidata_stub",
        lambda qid, dom: (stub_calls.append((qid, dom)), None)[1])

    out = b.render_one_topic("Tiger", "Q1", "species", has_wp_article=True)
    assert out is not None
    assert native_calls == ["Tiger"]
    assert stub_calls == []
    assert en_calls   == []
    assert "Native mr article body" in out[1]


def test_routing_source_first_falls_back_to_stub(monkeypatch):
    """When native page is missing, fall to Wikidata stub before
    English translation."""
    from config import flags
    import sciwiki.batch as b

    monkeypatch.setattr(flags, "SCIWIKI_ROUTING", "source_first")
    monkeypatch.setattr(flags, "SCIWIKI_ENABLED", False)
    monkeypatch.setattr(flags, "TARGET_WIKI_HAS_TAXONBAR", False)
    monkeypatch.setattr(flags, "TARGET_LANG", "mr")
    monkeypatch.setattr(flags, "SCIWIKI_FALLBACK_TO_ENGLISH", True)

    en_calls   = []
    stub_calls = []

    monkeypatch.setattr(b, "_use_target_language_source", lambda title: None)
    monkeypatch.setattr(b, "_translate_english_wikipedia",
        lambda title: (en_calls.append(title), None)[1])
    monkeypatch.setattr(b, "_render_wikidata_stub",
        lambda qid, dom: (stub_calls.append((qid, dom)),
                          (qid, "WD stub body"))[1])

    out = b.render_one_topic("Tiger", "Q1", "species", has_wp_article=True)
    assert out is not None
    assert stub_calls == [("Q1", "species")]
    assert en_calls == []
    assert "WD stub body" in out[1]


def test_routing_source_first_final_fallback_to_english(monkeypatch):
    """When native missing AND no QID, source_first falls to English
    translation (if SCIWIKI_FALLBACK_TO_ENGLISH=True)."""
    from config import flags
    import sciwiki.batch as b

    monkeypatch.setattr(flags, "SCIWIKI_ROUTING", "source_first")
    monkeypatch.setattr(flags, "SCIWIKI_ENABLED", False)
    monkeypatch.setattr(flags, "TARGET_WIKI_HAS_TAXONBAR", False)
    monkeypatch.setattr(flags, "TARGET_LANG", "mr")
    monkeypatch.setattr(flags, "SCIWIKI_FALLBACK_TO_ENGLISH", True)

    monkeypatch.setattr(b, "_use_target_language_source", lambda title: None)
    monkeypatch.setattr(b, "_render_wikidata_stub", lambda qid, dom: None)
    monkeypatch.setattr(b, "_translate_english_wikipedia",
        lambda title: (title, f"en->mr translated body for {title}"))

    out = b.render_one_topic("Tiger", "", "species", has_wp_article=True)
    assert out is not None
    assert "en->mr translated body" in out[1]


def test_routing_source_first_no_fallback_skips(monkeypatch):
    """When SCIWIKI_FALLBACK_TO_ENGLISH=False, no English translation
    is attempted - article is skipped if native source and stub both fail."""
    from config import flags
    import sciwiki.batch as b

    monkeypatch.setattr(flags, "SCIWIKI_ROUTING", "source_first")
    monkeypatch.setattr(flags, "TARGET_LANG", "mr")
    monkeypatch.setattr(flags, "SCIWIKI_FALLBACK_TO_ENGLISH", False)

    en_called = []
    monkeypatch.setattr(b, "_use_target_language_source", lambda title: None)
    monkeypatch.setattr(b, "_render_wikidata_stub", lambda qid, dom: None)
    monkeypatch.setattr(b, "_translate_english_wikipedia",
        lambda title: (en_called.append(title),
                       (title, "translated"))[1])

    out = b.render_one_topic("Tiger", "", "species", has_wp_article=True)
    assert out is None
    assert en_called == []


def test_routing_translate_first_legacy_behaviour(monkeypatch):
    """translate_first preserves the original behaviour: WP translation
    when has_wp=True, stub otherwise."""
    from config import flags
    import sciwiki.batch as b

    monkeypatch.setattr(flags, "SCIWIKI_ROUTING", "translate_first")
    monkeypatch.setattr(flags, "SCIWIKI_ENABLED", False)
    monkeypatch.setattr(flags, "TARGET_WIKI_HAS_TAXONBAR", False)
    monkeypatch.setattr(flags, "TARGET_LANG", "mr")

    native_calls = []
    en_calls     = []
    stub_calls   = []

    monkeypatch.setattr(b, "_use_target_language_source",
        lambda title: (native_calls.append(title), None)[1])
    monkeypatch.setattr(b, "_translate_english_wikipedia",
        lambda title: (en_calls.append(title), (title, "translated"))[1])
    monkeypatch.setattr(b, "_render_wikidata_stub",
        lambda qid, dom: (stub_calls.append((qid, dom)),
                          (qid, "stub"))[1])


    out = b.render_one_topic("A", "Q1", "species", has_wp_article=True)
    assert "translated" in out[1]
    assert native_calls == []


    en_calls.clear(); stub_calls.clear()
    out = b.render_one_topic("B", "Q2", "species", has_wp_article=False)
    assert "stub" in out[1]
    assert en_calls == []
