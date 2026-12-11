"""
wikicheck.py — ask the wiki which pages actually exist.

The registry knows what THIS pipeline wrote. It does not know what is on the
wiki. Those differ in both directions, and both directions produce bad pages:

  * Another language already created Category:Felidae. The registry for Hindi
    has never heard of it, so the link is rendered as plain text — a blue link
    thrown away.
  * A batch was generated but never imported, or the page was deleted on the
    wiki afterwards. The registry still says the page exists, so the link is
    written and renders RED.

So before a big import, ask the API. This writes known_pages.txt, which
registry.py merges in automatically when present:

    python3 wikicheck.py --from-output output          # check what we plan to link
    python3 wikicheck.py --titles "Category:Felidae" "Elephas maximus"
    python3 wikicheck.py --from-output output --prune  # drop titles that vanished

Read-only: action=query, no login needed, 50 titles per request, which is the
API's limit for anonymous callers. 10,000 titles is 200 requests, about a
minute. The result is cached in known_pages.txt; delete it to force a recheck.

If the wiki is unreachable the pipeline still runs — it simply falls back to
registry-only link decisions, which is what it did before this file existed.
"""
import argparse, csv, glob, json, pathlib, sys, time, urllib.parse, urllib.request

try:
    import yaml
except ImportError:
    yaml = None

BATCH = 50
UA = "IndicWiki-SciWiki-bot/1.0 (link existence check)"


def api_url(cfg_path="config.yaml"):
    site = "sandbox.indicwiki.org"
    script = "/index.php"
    if yaml and pathlib.Path(cfg_path).exists():
        cfg = yaml.safe_load(open(cfg_path, encoding="utf-8")) or {}
        site = (cfg.get("site") or {}).get("dbname_host") or cfg.get("api_host") or site
        script = (cfg.get("site") or {}).get("script_path", script) or script
    base = site if site.startswith("http") else f"https://{site}"
    return base.rstrip("/") + "/api.php" if script.endswith(".php") \
        else base.rstrip("/") + "/api.php"


def query_exists(titles, url, retries=3, pause=0.3):
    """Return the subset of `titles` that exist on the wiki."""
    found = set()
    titles = [t for t in titles if t.strip()]
    for i in range(0, len(titles), BATCH):
        chunk = titles[i:i + BATCH]
        params = {"action": "query", "format": "json", "formatversion": "2",
                  "titles": "|".join(chunk)}
        req = urllib.request.Request(
            url + "?" + urllib.parse.urlencode(params),
            headers={"User-Agent": UA})
        for attempt in range(retries):
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = json.load(r)
                break
            except Exception as e:
                if attempt == retries - 1:
                    print(f"  ! {type(e).__name__}: {e} — giving up on this "
                          f"batch of {len(chunk)}", file=sys.stderr)
                    data = None
                else:
                    time.sleep(2 ** attempt)
        if not data:
            continue
        for pg in data.get("query", {}).get("pages", []):
            # "missing" is how the API says a title has no page.
            if not pg.get("missing") and pg.get("title"):
                found.add(pg["title"])
        print(f"\r  checked {min(i + BATCH, len(titles))}/{len(titles)}",
              end="", flush=True)
        time.sleep(pause)
    print()
    return found


def titles_from_output(root):
    """Every title this pipeline has written, from the manifests."""
    out = set()
    for man in sorted(pathlib.Path(root).rglob("manifest_*.csv")):
        try:
            for row in csv.DictReader(open(man, encoding="utf-8")):
                if row.get("title"):
                    out.add(row["title"])
        except OSError:
            continue
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from-output", metavar="DIR",
                    help="check every title in the manifests under DIR")
    ap.add_argument("--titles", nargs="+", help="check these titles")
    ap.add_argument("--out", default="known_pages.txt")
    ap.add_argument("--api", help="override the API url")
    ap.add_argument("--prune", action="store_true",
                    help="rewrite the file from this check alone, so titles "
                         "that have since been deleted are dropped")
    a = ap.parse_args()

    want = set()
    if a.from_output:
        want |= titles_from_output(a.from_output)
    if a.titles:
        want |= set(a.titles)
    if not want:
        ap.error("give --from-output DIR or --titles ...")

    url = a.api or api_url()
    print(f"API : {url}\nasking about {len(want)} title(s)")
    found = query_exists(sorted(want), url)

    out = pathlib.Path(a.out)
    before = set()
    if out.exists() and not a.prune:
        before = {l.strip() for l in out.read_text(encoding="utf-8").splitlines()
                  if l.strip() and not l.startswith("#")}
    gone = (before | want) - found if a.prune else set()
    merged = sorted(found if a.prune else (before | found))

    out.write_text(
        "# Titles confirmed to exist on the live wiki.\n"
        f"# written by wikicheck.py on {time.strftime('%Y-%m-%d %H:%M')}\n"
        + "\n".join(merged) + "\n", encoding="utf-8")

    print(f"\nexists  : {len(found)}")
    print(f"missing : {len(want - found)}")
    if a.prune and gone:
        print(f"dropped : {len(gone)} title(s) no longer on the wiki")
    print(f"wrote   : {out}  ({len(merged)} titles)")
    print("\nregistry.py picks this up automatically on the next run.")


if __name__ == "__main__":
    main()
