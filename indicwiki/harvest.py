"""
harvest.py — pull taxa from Wikidata into JSONL, one record per species.

Two-stage, because asking for the full P171* ancestor ladder and every optional
property in one query will time out the public endpoint at any useful scale:

  stage 1  page through the species list, grabbing scalar properties
  stage 2  batch-resolve the ancestor ladder with VALUES (250 QIDs per request)

Resumable: re-running appends only QIDs not already in the output file.

    python harvest.py --domain amphibians --country Q668 --limit 30000
    python harvest.py --domain birds --limit 5000 --out data/raw/birds.jsonl
"""
import argparse, json, os, sys, time, pathlib
import urllib.parse, urllib.request
import yaml

ENDPOINT = "https://query.wikidata.org/sparql"
UA = "IndicWikiBot/1.0 (https://sandbox.indicwiki.org; contact: your-email@iiit.ac.in) python-urllib"

SPECIES_Q = """
SELECT ?item ?taxonName ?common ?authority ?iucn ?image ?year
       ?label_te ?label_hi ?label_ta ?label_bn ?label_kn ?label_gu ?label_mr
       (GROUP_CONCAT(DISTINCT ?placeLabel; separator="|") AS ?places)
       (GROUP_CONCAT(DISTINCT ?countryLabel; separator="|") AS ?countries)
       ?gbif ?iucnid ?eol ?inat ?col
WHERE {
  ?item wdt:P31 wd:Q16521 ; wdt:P105 wd:%(rank)s ; wdt:P171* wd:%(root)s ; wdt:P225 ?taxonName .
  %(country_filter)s
  OPTIONAL { ?item wdt:P1843 ?common . FILTER(LANG(?common) = "en") }
  # Curated labels in the target languages. These are human-written, so they are
  # far better than machine-transliterating the English common name.
  OPTIONAL { ?item rdfs:label ?label_te . FILTER(LANG(?label_te) = "te") }
  OPTIONAL { ?item rdfs:label ?label_hi . FILTER(LANG(?label_hi) = "hi") }
  OPTIONAL { ?item rdfs:label ?label_ta . FILTER(LANG(?label_ta) = "ta") }
  OPTIONAL { ?item rdfs:label ?label_bn . FILTER(LANG(?label_bn) = "bn") }
  OPTIONAL { ?item rdfs:label ?label_kn . FILTER(LANG(?label_kn) = "kn") }
  OPTIONAL { ?item rdfs:label ?label_gu . FILTER(LANG(?label_gu) = "gu") }
  OPTIONAL { ?item rdfs:label ?label_mr . FILTER(LANG(?label_mr) = "mr") }
  OPTIONAL { ?item wdt:P225 ?tn . ?item p:P225/pq:P405 ?auth . ?auth rdfs:label ?authority
             FILTER(LANG(?authority) = "en") }
  OPTIONAL { ?item wdt:P141 ?iucnItem . ?iucnItem rdfs:label ?iucn FILTER(LANG(?iucn) = "en") }
  OPTIONAL { ?item wdt:P18 ?image }
  OPTIONAL { ?item p:P225/pq:P574 ?described . BIND(YEAR(?described) AS ?year) }
  OPTIONAL { ?item wdt:P183 ?place . ?place rdfs:label ?placeLabel FILTER(LANG(?placeLabel) = "en") }
  OPTIONAL { ?item wdt:P17  ?country . ?country rdfs:label ?countryLabel FILTER(LANG(?countryLabel) = "en") }
  OPTIONAL { ?item wdt:P846  ?gbif }
  OPTIONAL { ?item wdt:P627  ?iucnid }
  OPTIONAL { ?item wdt:P830  ?eol }
  OPTIONAL { ?item wdt:P3151 ?inat }
  OPTIONAL { ?item wdt:P10585 ?col }
}
GROUP BY ?item ?taxonName ?common ?authority ?iucn ?image ?year ?gbif ?iucnid ?eol ?inat ?col
         ?label_te ?label_hi ?label_ta ?label_bn ?label_kn ?label_gu ?label_mr
ORDER BY ?item
LIMIT %(limit)d OFFSET %(offset)d
"""

ANCESTOR_Q = """
SELECT ?item ?ancRank ?ancName WHERE {
  VALUES ?item { %(values)s }
  ?item wdt:P171* ?anc .
  ?anc wdt:P105 ?ancRank ; wdt:P225 ?ancName .
}
"""


def sparql(query, retries=4):
    url = ENDPOINT + "?" + urllib.parse.urlencode({"query": query, "format": "json"})
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/sparql-results+json"})
            with urllib.request.urlopen(req, timeout=180) as r:
                return json.loads(r.read().decode())["results"]["bindings"]
        except Exception as e:
            wait = 5 * (attempt + 1)
            print(f"  ! {type(e).__name__}: {e} — retry in {wait}s", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError("SPARQL failed after retries; lower --page or try off-peak")


def v(row, key, default=None):
    return row[key]["value"] if key in row else default


def qid(uri):
    return uri.rsplit("/", 1)[-1]


def bucket_habitat(places, cfg):
    blob = " ".join(places or [])
    for rule in cfg["habitat_rules"]:
        if any(m.lower() in blob.lower() for m in rule["match"]):
            return rule["bucket"]
    return cfg["default_habitat_bucket"]


def fetch_ancestors(qids, rank_map, batch=250):
    out = {}
    for i in range(0, len(qids), batch):
        chunk = qids[i:i + batch]
        vals = " ".join(f"wd:{q}" for q in chunk)
        for row in sparql(ANCESTOR_Q % {"values": vals}):
            q = qid(v(row, "item"))
            rank = rank_map.get(qid(v(row, "ancRank")))
            if rank:
                out.setdefault(q, {}).setdefault(rank, v(row, "ancName"))
        print(f"  ladder {min(i + batch, len(qids))}/{len(qids)}", file=sys.stderr)
        time.sleep(1)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--domain", required=True)
    ap.add_argument("--country", help="restrict by P17, e.g. Q668 for India")
    ap.add_argument("--limit", type=int, default=1000)
    ap.add_argument("--page", type=int, default=500, help="rows per SPARQL request")
    ap.add_argument("--out")
    ap.add_argument("--config", default="config.yaml")
    a = ap.parse_args()

    cfg = yaml.safe_load(open(a.config))
    dom = cfg["domains"][a.domain]
    rank_map = {k: v for k, v in cfg["rank_qids"].items()}
    out_path = pathlib.Path(a.out or f"data/raw/{a.domain}.jsonl")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    seen = set()
    if out_path.exists():
        for line in open(out_path, encoding="utf-8"):
            seen.add(json.loads(line)["qid"])
        print(f"resuming: {len(seen)} already harvested", file=sys.stderr)

    cf = f"?item wdt:P17 wd:{a.country} ." if a.country else ""
    records, offset = [], 0
    while len(records) + len(seen) < a.limit:
        page = min(a.page, a.limit - len(records) - len(seen))
        rows = sparql(SPECIES_Q % {"root": dom["root"], "rank": dom["rank"],
                                   "country_filter": cf, "limit": page, "offset": offset})
        if not rows:
            break
        for row in rows:
            q = qid(v(row, "item"))
            if q in seen:
                continue
            seen.add(q)
            places = [p for p in (v(row, "places", "") or "").split("|") if p]
            records.append({
                "qid": q,
                "taxon_name": v(row, "taxonName"),
                "common_name": v(row, "common"),
                "authority": v(row, "authority"),
                "described_year": v(row, "year"),
                "iucn": v(row, "iucn"),
                "image": v(row, "image", "").rsplit("/", 1)[-1] or None,
                "endemic_to": places,
                "countries": [c for c in (v(row, "countries", "") or "").split("|") if c],
                "habitat_bucket": bucket_habitat(places, cfg),
                "local_names": {L: v(row, f"label_{L}") for L in
                                ("te", "hi", "ta", "bn", "kn", "gu", "mr")
                                if v(row, f"label_{L}")},
                "domain": a.domain,
                "group_label": dom["label"],
                "ids": {"gbif": v(row, "gbif"), "iucn": v(row, "iucnid"),
                        "eol": v(row, "eol"), "inaturalist": v(row, "inat"), "col": v(row, "col")},
                "classification": {},
            })
        offset += page
        print(f"species {len(records)} (offset {offset})", file=sys.stderr)
        time.sleep(1)

    ladders = fetch_ancestors([r["qid"] for r in records], rank_map)
    with open(out_path, "a", encoding="utf-8") as fh:
        for r in records:
            r["classification"] = ladders.get(r["qid"], {})
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"wrote {len(records)} records -> {out_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
