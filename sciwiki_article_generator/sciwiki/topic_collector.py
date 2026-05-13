"""
List-of-lists topic collector.

Given Wikipedia "List of X" URLs (one per line in a text file), walks
each list page and any one level of sub-list pages it links to, extracts
main-namespace topic links, resolves them to Wikidata QIDs, and writes
the result to data/input/topics.csv.

Inputs:
    data/input/list_pages.txt   - one Wikipedia URL per line
Output:
    data/input/topics.csv       - columns: title,qid,domain,has_wp_article

Domain assignment is keyword-based on the source URL ("amphibian" ->
species, "star" -> astronomy, "disease" -> disease, etc).
"""
from __future__ import annotations

import csv
import logging
import re
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

import requests

from config import flags

log = logging.getLogger(__name__)

def _wp_api(lang: str = None) -> str:
    """Return the Wikipedia API URL for a given language code."""
    lang = lang or flags.SOURCE_LANG or "en"
    return f"https://{lang}.wikipedia.org/w/api.php"


WIKIPEDIA_API_BASE = _wp_api()


_SKIP_PREFIXES = (
    "File:", "Image:", "Category:", "Template:", "Help:",
    "Wikipedia:", "Special:", "Portal:", "Talk:", "User:",
    "Draft:", "Module:", "MediaWiki:", "Book:", "TimedText:",
    "Help_talk:", "Wikipedia_talk:", "Category_talk:",
    "Template_talk:", "File_talk:", "User_talk:",
)


_SKIP_TITLE_PATTERNS = [
    re.compile(r"^Lists?_of_", re.IGNORECASE),
    re.compile(r"_\(disambiguation\)$", re.IGNORECASE),
    re.compile(r"^Main_Page$"),
]


_DOMAIN_KEYWORDS = [
    (re.compile(r"animal|amphibian|reptile|bird|mammal|insect|fish|"
                r"snake|elephant|dog|cat|horse|moth|sponge|breed|"
                r"plant|tree|fungi|cultivar|species|taxa|virus|"
                r"organism|fauna|aquarium|lepidoptera|dinosaur|pig",
                re.IGNORECASE), "species"),
    (re.compile(r"star|exoplanet|galax|nebul|comet|planet|astronom|"
                r"solar|constellation|eclipse", re.IGNORECASE), "astronomy"),
    (re.compile(r"disease|epidemic|infection|cancer|syndrome",
                re.IGNORECASE), "disease"),
    (re.compile(r"mineral|gemstone|crystal", re.IGNORECASE), "minerals"),
    (re.compile(r"chemical|compound|element|metalloid", re.IGNORECASE), "chemicals"),
    (re.compile(r"scientist|biologist|author|economist|nobel",
                re.IGNORECASE), "biography"),
    (re.compile(r"article|publication|journal|paper", re.IGNORECASE), "scholarly_article"),
]


def infer_domain(source_url: str, title: str = "") -> str:
    """Pick a domain by keyword on URL + title. Default 'species'."""
    haystack = f"{source_url} {title}".lower()
    for pattern, domain in _DOMAIN_KEYWORDS:
        if pattern.search(haystack):
            return domain
    return "species"


def _is_skippable(title: str) -> bool:
    if title.startswith(_SKIP_PREFIXES):
        return True
    for pat in _SKIP_TITLE_PATTERNS:
        if pat.search(title):
            return True
    return False


def _url_to_title(url: str) -> str | None:
    """Convert https://en.wikipedia.org/wiki/Foo_bar -> 'Foo bar'."""
    if "/wiki/" not in url:
        return None
    raw = url.split("/wiki/", 1)[1]
    raw = raw.split("#", 1)[0].split("?", 1)[0]
    if not raw:
        return None
    return unquote(raw).replace("_", " ")


def fetch_page_links(title: str) -> list[str]:
    """
    Fetch all <a href> links from a Wikipedia article body via the API.
    Returns a list of titles, deduplicated, namespace-filtered.
    """
    seen: set[str] = set()
    plcontinue: str | None = None
    while True:
        params = {
            "action":     "query",
            "titles":     title,
            "prop":       "links",
            "pllimit":    "max",
            "plnamespace": "0",
            "format":     "json",
            "formatversion": "2",
        }
        if plcontinue:
            params["plcontinue"] = plcontinue
        try:
            r = requests.get(
                _wp_api(), params=params,
                headers={"User-Agent": flags.WIKI_USER_AGENT},
                timeout=flags.HTTP_TIMEOUT,
            )
            r.raise_for_status()
            data = r.json()
        except Exception as e:
            log.warning("links fetch failed for %s: %s", title, e)
            break

        pages = data.get("query", {}).get("pages", [])
        for page in pages:
            for link in page.get("links", []):
                t = link.get("title", "")
                if not t or _is_skippable(t.replace(" ", "_")):
                    continue
                seen.add(t)

        cont = data.get("continue", {}).get("plcontinue")
        if not cont:
            break
        plcontinue = cont
        time.sleep(0.1)
    return sorted(seen)


def resolve_qid(title: str) -> str | None:
    """Resolve a Wikipedia title to its Wikidata QID via wbgetentities."""
    try:
        r = requests.get(
            "https://www.wikidata.org/w/api.php",
            params={
                "action":  "wbgetentities",
                "sites":   f"{flags.SOURCE_LANG or 'en'}wiki",
                "titles":  title,
                "props":   "info",
                "format":  "json",
            },
            headers={"User-Agent": flags.WIKI_USER_AGENT},
            timeout=flags.HTTP_TIMEOUT,
        )
        r.raise_for_status()
        ents = r.json().get("entities", {})
        for qid, ent in ents.items():
            if qid.startswith("Q") and "missing" not in ent:
                return qid
    except Exception as e:
        log.warning("QID resolve failed for %s: %s", title, e)
    return None


def has_wikipedia_article(title: str) -> bool:
    """Check whether a Wikipedia article exists for this title."""
    try:
        r = requests.get(
            _wp_api(),
            params={
                "action":  "query",
                "titles":  title,
                "format":  "json",
                "formatversion": "2",
            },
            headers={"User-Agent": flags.WIKI_USER_AGENT},
            timeout=flags.HTTP_TIMEOUT,
        )
        r.raise_for_status()
        pages = r.json().get("query", {}).get("pages", [])
        return any(not p.get("missing") for p in pages)
    except Exception:
        return False


def collect_topics(
    list_urls_file: str | Path,
    out_csv: str | Path,
    follow_sublists: bool = True,
    max_topics: int | None = None,
    resolve_qids: bool = True,
    check_wp_articles: bool = True,
) -> int:
    """
    Walk list pages and write topics.csv.

    Args:
        list_urls_file: path to a text file with one Wikipedia URL per line
        out_csv: where to write the topics CSV
        follow_sublists: if True, also walk linked "Lists of ..." pages
                         one level deep (otherwise only the first level)
        max_topics: cap total topics (for budget runs); None = no cap
        resolve_qids: look up QIDs (slower but useful)
        check_wp_articles: check whether each topic has a real WP article
                           (this is the deciding flag for translate vs.
                           synthesize routing later)

    Returns:
        number of topics written.
    """
    list_urls_file = Path(list_urls_file)
    out_csv        = Path(out_csv)
    out_csv.parent.mkdir(parents=True, exist_ok=True)

    urls = [
        line.strip() for line in list_urls_file.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    log.info("collecting topics from %d list URLs", len(urls))

    seen_topics: set[str] = set()
    rows: list[dict] = []
    pages_visited: set[str] = set()

    def visit(title: str, source_url: str, allow_sublists: bool) -> None:
        if title in pages_visited:
            return
        pages_visited.add(title)
        log.info("  visiting %s", title)
        for linked_title in fetch_page_links(title):
            if linked_title in seen_topics:
                continue


            if allow_sublists and linked_title.lower().startswith("lists of"):
                visit(linked_title, source_url, allow_sublists=False)
                continue
            seen_topics.add(linked_title)
            rows.append({
                "title":  linked_title,
                "domain": infer_domain(source_url, linked_title),
            })
            if max_topics and len(rows) >= max_topics:
                return

    for url in urls:
        if max_topics and len(rows) >= max_topics:
            break
        title = _url_to_title(url)
        if not title:
            log.warning("can't parse URL: %s", url)
            continue
        visit(title, url, allow_sublists=follow_sublists)

    log.info("found %d candidate topics", len(rows))


    if resolve_qids or check_wp_articles:
        for i, row in enumerate(rows):
            if resolve_qids:
                row["qid"] = resolve_qid(row["title"]) or ""
            if check_wp_articles:
                row["has_wp_article"] = "1" if has_wikipedia_article(row["title"]) else "0"
            if (i + 1) % 50 == 0:
                log.info("  resolved %d/%d", i + 1, len(rows))
            time.sleep(0.05)
    else:
        for row in rows:
            row["qid"] = ""
            row["has_wp_article"] = ""


    with out_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["title", "qid", "domain", "has_wp_article"],
        )
        writer.writeheader()
        for r in rows:
            writer.writerow(r)
    log.info("wrote %d topics to %s", len(rows), out_csv)
    return len(rows)


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    collect_topics(
        list_urls_file="data/input/list_pages.txt",
        out_csv="data/input/topics.csv",
        follow_sublists=True,
        max_topics=flags.MAX_RECORDS,
        resolve_qids=False,
        check_wp_articles=True,
    )
