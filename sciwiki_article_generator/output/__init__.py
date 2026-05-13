"""Output writers and registry/diff tracking."""
from output.writer import (
    write_wiki,
    write_html,
    write_mediawiki_xml,
    publish_pywikibot,
    slugify,
)
from output.xml_uploader import (
    iter_xml_pages,
    upload_xml_pages,
    XmlPage,
    UploadResult,
)
from output.registry import (
    load_registry,
    save_registry,
    should_publish,
    update_registry,
    sha256_text,
)

__all__ = [
    "write_wiki",
    "write_html",
    "write_mediawiki_xml",
    "publish_pywikibot",
    "slugify",
    "iter_xml_pages",
    "upload_xml_pages",
    "XmlPage",
    "UploadResult",
    "load_registry",
    "save_registry",
    "should_publish",
    "update_registry",
    "sha256_text",
]
