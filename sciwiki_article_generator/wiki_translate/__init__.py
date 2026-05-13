"""Wikipedia XML translation mode (SOURCE_MODE='wikipedia')."""
from wiki_translate.parser import parse, rebuild, Span
from wiki_translate.article_translator import WikipediaArticleTranslator
from wiki_translate.xml_io import Article, read_xml, filter_articles
from wiki_translate.sanitize import (
    sandbox_safe,
    sanitize_templates,
    remove_dangling_plural_suffixes,
)

__all__ = [
    "parse",
    "rebuild",
    "Span",
    "WikipediaArticleTranslator",
    "Article",
    "read_xml",
    "filter_articles",
    "sandbox_safe",
    "sanitize_templates",
    "remove_dangling_plural_suffixes",
]
