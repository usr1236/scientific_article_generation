"""
Upload pages from a MediaWiki XML file one by one through Pywikibot.

This is intentionally separate from XML generation. The normal pipeline can
write import-ready XML first; this module can later read that XML and save each
<page> to a configured MediaWiki account using Pywikibot.

Safe default: dry-run mode is enabled from the command line unless --live is
provided, so inspecting an XML file never requires a login or writes to a wiki.
"""
from __future__ import annotations

import argparse
import logging
from dataclasses import dataclass
from pathlib import Path
import xml.etree.ElementTree as ET

log = logging.getLogger(__name__)


@dataclass
class XmlPage:
    """One page extracted from MediaWiki XML."""

    title: str
    text: str
    namespace: int = 0
    page_id: str = ""


@dataclass
class UploadResult:
    """Result of attempting to upload one XML page."""

    title: str
    status: str
    url: str = ""
    message: str = ""


def _namespace(root: ET.Element) -> dict[str, str]:
    """Return namespace map for MediaWiki XML files with or without XMLNS."""
    if "}" in root.tag:
        uri = root.tag.split("}", 1)[0][1:]
        return {"mw": uri}
    return {"mw": ""}


def _find(parent: ET.Element, path: str, ns: dict[str, str]) -> ET.Element | None:
    """Find helper that works for namespaced and non-namespaced XML."""
    if ns.get("mw"):
        return parent.find(path, ns)

    clean = "/".join(part.split(":", 1)[-1] for part in path.split("/"))
    return parent.find(clean)


def iter_xml_pages(xml_path: str | Path, only_main: bool = True) -> list[XmlPage]:
    """
    Parse a MediaWiki XML file and return pages in document order.

    Parameters
    ----------
    xml_path:
        Path to an import/export XML file produced by this pipeline or by
        Special:Export.
    only_main:
        If True, skip pages whose <ns> is not 0.
    """
    xml_path = Path(xml_path)
    if not xml_path.exists():
        raise FileNotFoundError(f"XML file not found: {xml_path}")

    root = ET.parse(xml_path).getroot()
    ns = _namespace(root)
    page_path = "mw:page" if ns.get("mw") else "page"

    pages: list[XmlPage] = []
    for page in root.findall(page_path, ns if ns.get("mw") else None):
        title_el = _find(page, "mw:title", ns)
        ns_el = _find(page, "mw:ns", ns)
        id_el = _find(page, "mw:id", ns)
        rev_el = _find(page, "mw:revision", ns)
        if title_el is None or rev_el is None:
            continue

        namespace = int(ns_el.text or "0") if ns_el is not None else 0
        if only_main and namespace != 0:
            continue

        text_el = _find(rev_el, "mw:text", ns)
        pages.append(XmlPage(
            title=title_el.text or "",
            text=(text_el.text if text_el is not None and text_el.text else ""),
            namespace=namespace,
            page_id=id_el.text or "" if id_el is not None else "",
        ))
    return pages


def upload_xml_pages(
    xml_path: str | Path,
    *,
    site_family: str = "wikipedia",
    site_code: str = "test",
    summary: str = "Automated XML upload via UnifiedArticlePipeline",
    dry_run: bool = True,
    limit: int | None = None,
    skip_existing: bool = False,
    only_main: bool = True,
    minor: bool = False,
    sleep: float = 0.0,
) -> list[UploadResult]:
    """
    Upload XML pages one by one using Pywikibot.

    In dry_run mode, this only parses the XML and returns planned uploads; it
    does not import pywikibot or connect to a wiki.
    """
    pages = iter_xml_pages(xml_path, only_main=only_main)
    if limit is not None:
        pages = pages[:limit]

    if dry_run:
        return [UploadResult(p.title, "dry-run", message=f"{len(p.text)} bytes")
                for p in pages]

    try:
        import pywikibot
    except ImportError as exc:
        raise RuntimeError(
            "pywikibot is not installed. Run: pip install pywikibot\n"
            "Then configure login with: pwb generate_user_files"
        ) from exc

    import time

    site = pywikibot.Site(site_code, site_family)
    results: list[UploadResult] = []
    for page_rec in pages:
        try:
            page = pywikibot.Page(site, page_rec.title)
            if skip_existing and page.exists():
                results.append(UploadResult(
                    page_rec.title, "skipped", page.full_url(), "page exists"
                ))
                continue

            page.text = page_rec.text
            page.save(summary=summary, minor=minor)
            results.append(UploadResult(page_rec.title, "uploaded", page.full_url()))
            if sleep:
                time.sleep(sleep)
        except Exception as exc:
            log.exception("Pywikibot upload failed for %s", page_rec.title)
            results.append(UploadResult(page_rec.title, "error", message=str(exc)))
    return results


def _build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Upload a MediaWiki XML file page-by-page via Pywikibot.",
    )
    p.add_argument("xml_path", help="Path to import/export XML file")
    p.add_argument("--family", default="wikipedia", help="Pywikibot site family")
    p.add_argument("--code", default="test", help="Pywikibot site code")
    p.add_argument("--summary", default="Automated XML upload via UnifiedArticlePipeline")
    p.add_argument("--limit", type=int, help="Upload/preview only first N pages")
    p.add_argument("--skip-existing", action="store_true", help="Do not overwrite existing pages")
    p.add_argument("--include-non-main", action="store_true", help="Include non-main namespace pages")
    p.add_argument("--minor", action="store_true", help="Mark edits as minor")
    p.add_argument("--sleep", type=float, default=0.0, help="Seconds to sleep between saves")
    p.add_argument("--live", action="store_true", help="Actually upload. Without this, dry-run only.")
    return p


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = _build_arg_parser().parse_args(argv)
    results = upload_xml_pages(
        args.xml_path,
        site_family=args.family,
        site_code=args.code,
        summary=args.summary,
        dry_run=not args.live,
        limit=args.limit,
        skip_existing=args.skip_existing,
        only_main=not args.include_non_main,
        minor=args.minor,
        sleep=args.sleep,
    )

    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
        suffix = f" - {r.message}" if r.message else ""
        print(f"[{r.status}] {r.title}{suffix}")
    print("Summary:", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "no pages")
    return 1 if counts.get("error") else 0


if __name__ == "__main__":
    raise SystemExit(main())
