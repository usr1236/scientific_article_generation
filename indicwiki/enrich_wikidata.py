"""
enrich_wikidata.py — add the four things the trait databases lack.

Trait files give taxonomy, diet, breeding and size. They do not give:
  * a photo (P18)
  * IUCN Red List status (P141)
  * the species name in Telugu, Hindi, Tamil, Bengali, Kannada, Gujarati, Marathi
  * which of those Wikipedias already has an article (so you don't duplicate)

    python enrich_wikidata.py enrich --source data/raw/animals.jsonl
    python enrich_wikidata.py glossary --out phrases/

Uses the Action API, not SPARQL: 50 items per call, no query timeouts, no throttling
fights. ~300 calls for 15,000 species. Resumable — a cache file means a restart
costs nothing.

NOT TESTED against the live API: the sandbox I was written in cannot reach
wikidata.org. Expect to fix small things on the first run. The shapes below follow
the documented wbgetentities response format.
"""
import argparse, json, pathlib, sys, time, urllib.parse, urllib.request

API = "https://www.wikidata.org/w/api.php"
# Set a REAL contact address. Wikimedia rate-limits anonymous bulk callers hard.
UA = "IndicWikiBot/1.0 (https://sandbox.indicwiki.org; your-email@iiit.ac.in)"
LANGS = ["en", "te", "hi", "ta", "bn", "kn", "gu", "mr"]

# Ranks and IUCN categories, by Q-ID. We fetch their LABELS rather than hardcoding
# translations — those labels are human-written, which is exactly what you want for
# terms that appear in every single infobox.
RANK_QIDS = {"Q36732": "kingdom", "Q38348": "phylum", "Q37517": "class",
             "Q36602": "order", "Q35409": "family", "Q2455704": "subfamily",
             "Q34740": "genus", "Q7432": "species"}
IUCN_QIDS = {"Q237350": "EX", "Q239509": "EW", "Q219127": "CR", "Q11394": "EN",
             "Q278113": "VU", "Q719675": "NT", "Q211005": "LC", "Q3245245": "DD"}


def call(params, retries=4):
    params = {**params, "format": "json", "formatversion": "2"}
    url = API + "?" + urllib.parse.urlencode(params)
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode())
        except Exception as e:
            wait = 5 * (i + 1)
            print(f"  ! {type(e).__name__} — retry in {wait}s", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError("Wikidata API failed after retries")


def claim_values(entity, prop):
    out = []
    for c in (entity.get("claims") or {}).get(prop, []):
        dv = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if dv is None:
            continue
        out.append(dv["id"] if isinstance(dv, dict) and "id" in dv else dv)
    return out


TAXON_LABEL_Q = """
SELECT ?taxon ?label WHERE {
  VALUES ?taxon { %(names)s }
  ?item wdt:P225 ?taxon ; rdfs:label ?label .
  FILTER(LANG(?label) = "%(lang)s")
}
"""


def cmd_taxonlabels(a):
    """Fill the ledger's taxon names from Wikidata's own labels.

    Better than any transliteration tool, because these were written by people who
    speak the language. A machine sounding out "Cricetidae" is guessing; a label on
    the Wikidata item is what Telugu speakers actually wrote."""
    import csv as _csv, json as _json
    path = pathlib.Path(a.ledger or f"ledger/{a.lang}_terms.csv")
    if not path.exists():
        sys.exit(f"no ledger at {path} — run: python terms_ledger.py extract --lang {a.lang}")

    rows = list(_csv.DictReader(open(path, encoding="utf-8")))
    todo = [r for r in rows if not (r.get("target") or "").strip()]
    names = [r["source"] for r in todo]
    if not names:
        sys.exit("every row already has a target")

    found = {}
    for i in range(0, len(names), 150):
        chunk = names[i:i + 150]
        vals = " ".join('"%s"' % n.replace('"', '') for n in chunk)
        body = urllib.parse.urlencode(
            {"query": TAXON_LABEL_Q % {"names": vals, "lang": a.lang},
             "format": "json"}).encode()
        try:
            req = urllib.request.Request(SPARQL, data=body, headers={
                "User-Agent": UA, "Accept": "application/sparql-results+json",
                "Content-Type": "application/x-www-form-urlencoded"})
            with urllib.request.urlopen(req, timeout=180) as r:
                for row in _json.loads(r.read().decode())["results"]["bindings"]:
                    found[row["taxon"]["value"]] = row["label"]["value"]
        except Exception as e:
            print(f"  ! batch {i//150 + 1}: {type(e).__name__}", file=sys.stderr)
        print(f"  {min(i + 150, len(names))}/{len(names)} -> {len(found)} labelled",
              file=sys.stderr)
        time.sleep(2)

    n = 0
    for r in rows:
        if r["source"] in found:
            r["target"] = found[r["source"]]
            r["origin"] = "wikidata-label"
            r["note"] = "human-written label from Wikidata"
            n += 1
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = _csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    print(f"\nfilled {n} of {len(names)} from Wikidata labels -> {path}")
    for k, v in list(found.items())[:8]:
        print(f"  {k:<22} -> {v}")
    print(f"\n{len(names) - n} have no {a.lang} label on Wikidata. Leave them blank")
    print("(they stay in Latin, which is fine) or machine-fill with:")
    print(f"  python backend_translit.py --lang {a.lang}")


def cmd_glossary(a):
    """Fetch curated rank and IUCN labels in every target language.

    This is what settles arguments like 'is phylum విభాగం or వర్గం' — the answer is
    whatever Telugu speakers wrote on the Wikidata item, not what a model guessed."""
    ids = list(RANK_QIDS) + list(IUCN_QIDS)
    data = call({"action": "wbgetentities", "ids": "|".join(ids),
                 "props": "labels", "languages": "|".join(LANGS)})
    ents = data.get("entities", {})

    out = {lang: {"ranks": {}, "iucn": {}} for lang in LANGS}
    missing = []
    for qid, name in {**RANK_QIDS, **IUCN_QIDS}.items():
        labels = (ents.get(qid) or {}).get("labels") or {}
        for lang in LANGS:
            lab = (labels.get(lang) or {}).get("value")
            if not lab:
                missing.append(f"{name}/{lang}")
                continue
            bucket = "ranks" if qid in RANK_QIDS else "iucn"
            out[lang][bucket][name] = lab

    dest = pathlib.Path(a.out) / "glossary_wikidata.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {dest}")
    for lang in LANGS:
        r = out[lang]["ranks"]
        print(f"  {lang}: {len(r)}/8 ranks, {len(out[lang]['iucn'])}/8 IUCN"
              + (f"   phylum = {r.get('phylum')}" if r.get("phylum") else ""))
    if missing:
        print(f"\n{len(missing)} label(s) absent on Wikidata: {missing[:8]}")
    print("\nCompare these against your phrase banks and copy anything that differs.")
    print("A curated label beats a machine translation for a word in every infobox.")


def search_qids(names):
    """Fallback for species with no English Wikipedia article.

    The main lookup goes via enwiki titles, which covers well-known species but
    misses the long tail entirely. wbsearchentities matches on the Wikidata label
    instead, which for taxa is the scientific name. One call per name, so this is
    the slow path — only names the batch lookup missed come here."""
    found = {}
    for i, name in enumerate(names, 1):
        try:
            d = call({"action": "wbsearchentities", "search": name,
                      "language": "en", "type": "item", "limit": 5})
        except Exception:
            continue
        for hit in d.get("search") or []:
            label = (hit.get("label") or "").strip()
            alias = (hit.get("match") or {}).get("text", "").strip()
            desc = (hit.get("description") or "").lower()
            # The scientific name is often an ALIAS rather than the label, since
            # the label is usually the common name. Accept either, but require a
            # taxon-ish description so "Vulpes vulpes" cannot match a film.
            if (name in (label, alias)) and any(
                    w in desc for w in ("species", "taxon", "genus", "subspecies",
                                        "family", "of ")):
                found[name] = hit["id"]
                break
        if i % 50 == 0:
            print(f"  search {i}/{len(names)}", file=sys.stderr)
        time.sleep(0.15)
    return found


SPARQL = "https://query.wikidata.org/sparql"

BULK_Q = """
SELECT ?item ?taxon ?image ?iucnLabel ?gbif ?iucnid ?col ?inat
       ?te ?hi ?ta ?bn ?kn ?gu ?mr WHERE {
  VALUES ?taxon { %(names)s }
  ?item wdt:P225 ?taxon .
  OPTIONAL { ?item wdt:P18  ?image }
  OPTIONAL { ?item wdt:P141 ?iucn . ?iucn rdfs:label ?iucnLabel
             FILTER(LANG(?iucnLabel) = "en") }
  OPTIONAL { ?item wdt:P846 ?gbif }
  OPTIONAL { ?item wdt:P627 ?iucnid }
  OPTIONAL { ?item wdt:P10585 ?col }
  OPTIONAL { ?item wdt:P3151 ?inat }
  OPTIONAL { ?item rdfs:label ?te . FILTER(LANG(?te) = "te") }
  OPTIONAL { ?item rdfs:label ?hi . FILTER(LANG(?hi) = "hi") }
  OPTIONAL { ?item rdfs:label ?ta . FILTER(LANG(?ta) = "ta") }
  OPTIONAL { ?item rdfs:label ?bn . FILTER(LANG(?bn) = "bn") }
  OPTIONAL { ?item rdfs:label ?kn . FILTER(LANG(?kn) = "kn") }
  OPTIONAL { ?item rdfs:label ?gu . FILTER(LANG(?gu) = "gu") }
  OPTIONAL { ?item rdfs:label ?mr . FILTER(LANG(?mr) = "mr") }
}
"""

LABEL_TO_CODE = {"extinct": "EX", "extinct in the wild": "EW",
                 "critically endangered": "CR", "endangered": "EN",
                 "vulnerable": "VU", "near threatened": "NT",
                 "least concern": "LC", "data deficient": "DD"}


def bulk_lookup(names, batch=150):
    """500 names per query instead of one call per name.

    The Action API path cannot do this: asking it by enwiki title fails because
    Wikidata does not follow Wikipedia's scientific-name REDIRECTS, and most
    species articles are titled with the common name. SPARQL matches on P225
    directly, which is exactly the key we have."""
    import json as _json
    out = {}
    for i in range(0, len(names), batch):
        chunk = names[i:i + batch]
        vals = " ".join('"%s"' % n.replace('"', '') for n in chunk)
        # POST, not GET. 150 names is a ~4 KB query and Wikidata returns 414 for
        # a GET much beyond that — which is what the HTTPError on batch 1 was.
        body = urllib.parse.urlencode(
            {"query": BULK_Q % {"names": vals}, "format": "json"}).encode()
        rows = None
        for attempt in range(3):
            try:
                req = urllib.request.Request(SPARQL, data=body, headers={
                    "User-Agent": UA,
                    "Accept": "application/sparql-results+json",
                    "Content-Type": "application/x-www-form-urlencoded"})
                with urllib.request.urlopen(req, timeout=180) as r:
                    rows = _json.loads(r.read().decode())["results"]["bindings"]
                break
            except Exception as e:
                detail = ""
                if hasattr(e, "code"):
                    detail = f" HTTP {e.code}"
                    try:
                        detail += " " + e.read().decode()[:160]
                    except Exception:
                        pass
                if attempt == 2:
                    print(f"  ! batch {i//batch + 1} failed "
                          f"({type(e).__name__}{detail}) — falling back to search",
                          file=sys.stderr)
                else:
                    time.sleep(5 * (attempt + 1))
        if rows is None:
            continue

        def v(row, k):
            return row[k]["value"] if k in row else None

        for row in rows:
            taxon = v(row, "taxon")
            if not taxon:
                continue
            lab = (v(row, "iucnLabel") or "").lower()
            out[taxon] = {
                "qid": (v(row, "item") or "").rsplit("/", 1)[-1],
                "image": (v(row, "image") or "").rsplit("/", 1)[-1] or None,
                "iucn": LABEL_TO_CODE.get(lab),
                "iucn_qid": None,
                "local_names": {l: v(row, l) for l in
                                ("te", "hi", "ta", "bn", "kn", "gu", "mr") if v(row, l)},
                "has_article": [],
                "ids": {"gbif": v(row, "gbif"), "iucn": v(row, "iucnid"),
                        "col": v(row, "col"), "inaturalist": v(row, "inat")},
            }
        print(f"  bulk {min(i + batch, len(names))}/{len(names)} "
              f"-> {len(out)} matched", file=sys.stderr)
        time.sleep(2)
    return out


def cmd_enrich(a):
    src = pathlib.Path(a.source)
    cache_p = pathlib.Path(a.cache)
    cache = json.loads(cache_p.read_text(encoding="utf-8")) if cache_p.exists() else {}
    print(f"cache: {len(cache)} species already looked up", file=sys.stderr)

    recs = [json.loads(l) for l in open(src, encoding="utf-8") if l.strip()]
    todo = [r["taxon_name"] for r in recs if r["taxon_name"] not in cache]
    if a.limit:
        todo = todo[:a.limit]

    if not a.no_bulk:
        print(f"bulk SPARQL lookup for {len(todo)} names", file=sys.stderr)
        cache.update(bulk_lookup(todo))
        cache_p.parent.mkdir(parents=True, exist_ok=True)
        cache_p.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        todo = [n for n in todo if n not in cache]
        print(f"{len(todo)} still unmatched after bulk", file=sys.stderr)

    for i in range(0, len(todo), 50):
        batch = todo[i:i + 50]
        data = call({"action": "wbgetentities", "sites": "enwiki",
                     "titles": "|".join(batch), "redirects": "yes",
                     "props": "claims|labels|sitelinks",
                     "languages": "|".join(LANGS),
                     "sitefilter": "|".join(f"{l}wiki" for l in LANGS)})
        for qid, ent in (data.get("entities") or {}).items():
            if not qid.startswith("Q"):
                continue
            labels = ent.get("labels") or {}
            sitelinks = ent.get("sitelinks") or {}
            imgs = claim_values(ent, "P18")
            iucn = claim_values(ent, "P141")
            # Join on P225 (taxon name), NOT the English label. Wikidata's
            # English label for an animal is its COMMON name, so keying on it
            # cached "Caluromys philander" under "bare-tailed woolly opossum"
            # and nothing ever matched.
            tn = claim_values(ent, "P225")
            name = tn[0] if tn else (labels.get("en") or {}).get("value") or qid
            cache[name] = {
                "qid": qid,
                "image": imgs[0] if imgs else None,
                "iucn_qid": iucn[0] if iucn else None,
                "iucn": IUCN_QIDS.get(iucn[0]) if iucn else None,
                "local_names": {l: (labels.get(l) or {}).get("value")
                                for l in LANGS if labels.get(l)},
                "has_article": [l for l in LANGS if f"{l}wiki" in sitelinks],
                "ids": {"iucn": (claim_values(ent, "P627") or [None])[0],
                        "gbif": (claim_values(ent, "P846") or [None])[0],
                        "col": (claim_values(ent, "P10585") or [None])[0],
                        "inaturalist": (claim_values(ent, "P3151") or [None])[0]},
            }
        cache_p.parent.mkdir(parents=True, exist_ok=True)
        cache_p.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        print(f"  {min(i + 50, len(todo))}/{len(todo)}", file=sys.stderr)
        time.sleep(1)

    missed = [n for n in todo if n not in cache]
    if missed and not a.no_search:
        print(f"\n{len(missed)} had no English Wikipedia article — searching by name",
              file=sys.stderr)
        extra = search_qids(missed)
        for i in range(0, len(extra), 50):
            ids = list(extra.values())[i:i + 50]
            data = call({"action": "wbgetentities", "ids": "|".join(ids),
                         "props": "claims|labels|sitelinks",
                         "languages": "|".join(LANGS),
                         "sitefilter": "|".join(f"{l}wiki" for l in LANGS)})
            for qid, ent in (data.get("entities") or {}).items():
                labels = ent.get("labels") or {}
                imgs = claim_values(ent, "P18")
                iucn = claim_values(ent, "P141")
                tn = claim_values(ent, "P225")
                name = tn[0] if tn else next((n for n, q in extra.items() if q == qid), None)
                if not name:
                    continue
                cache[name] = {
                    "qid": qid, "image": imgs[0] if imgs else None,
                    "iucn_qid": iucn[0] if iucn else None,
                    "iucn": IUCN_QIDS.get(iucn[0]) if iucn else None,
                    "local_names": {l: (labels.get(l) or {}).get("value")
                                    for l in LANGS if labels.get(l)},
                    "has_article": [l for l in LANGS
                                    if f"{l}wiki" in (ent.get("sitelinks") or {})],
                    "ids": {"iucn": (claim_values(ent, "P627") or [None])[0],
                            "gbif": (claim_values(ent, "P846") or [None])[0],
                            "col": (claim_values(ent, "P10585") or [None])[0],
                            "inaturalist": (claim_values(ent, "P3151") or [None])[0]},
                }
            cache_p.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
            time.sleep(1)

    hit = img = iuc = 0
    out = pathlib.Path(a.out or src)
    with open(out, "w", encoding="utf-8") as fh:
        for r in recs:
            e = cache.get(r["taxon_name"])
            if e:
                hit += 1
                r["qid"] = e["qid"]
                r["image"] = e["image"] or r.get("image")
                r["iucn"] = e["iucn"] or r.get("iucn")
                r["local_names"] = e["local_names"]
                r["has_article"] = e["has_article"]
                r["ids"] = {**(r.get("ids") or {}), **{k: v for k, v in e["ids"].items() if v}}
                img += bool(e["image"])
                iuc += bool(e["iucn"])
            fh.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")

    n = len(recs)
    print(f"\nmatched {hit}/{n} species on Wikidata")
    print(f"  with a photo        : {img} ({img/max(1,n):.0%})")
    print(f"  with IUCN status    : {iuc} ({iuc/max(1,n):.0%})")
    print(f"wrote {out}")
    print("\nSet $wgUseInstantCommons = true in LocalSettings.php or the photos will")
    print("not display — the files live on Commons, not on your wiki.")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["enrich", "glossary", "taxonlabels"])
    ap.add_argument("--ledger")
    ap.add_argument("--source", default="data/raw/animals.jsonl")
    ap.add_argument("--out")
    ap.add_argument("--cache", default="data/wikidata_cache.json")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--no-bulk", action="store_true",
                    help="skip the fast SPARQL path (one query per 400 names)")
    ap.add_argument("--no-search", action="store_true",
                    help="skip the slow per-name fallback for species with no enwiki article")
    a = ap.parse_args()
    if a.cmd == "glossary" and not a.out:
        a.out = "phrases/"
    {"enrich": cmd_enrich, "glossary": cmd_glossary,
     "taxonlabels": cmd_taxonlabels}[a.cmd](a)


if __name__ == "__main__":
    main()
