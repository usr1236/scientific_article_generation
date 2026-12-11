"""
resolve.py — one term, one language, one answer. Cached forever.

The resolution order, highest confidence first:

    1. terminology ledger      a human checked this
    2. Wikidata label          a speaker of the language wrote this
    3. Wikipedia article title what that wiki actually calls it
    4. translation             only where the term has a real equivalent
    5. transliteration         only for proper names
    6. unresolved              keep the original, and say so

Every answer is cached in SQLite with the method that produced it, so a term is
resolved once per language and then reused across all 85,000 articles. Cheap,
reproducible, and auditable — you can always ask where a word came from.

The CATEGORY decides which steps are even allowed. That is the part that matters:

    scientific_name   preserve only. Never translated, never transliterated.
                      This is what produced "अज़ादिर achta इंडिका" elsewhere.
    sci_term          ledger or Wikidata only. CRITICAL — a machine guess at
                      "carnivore" or "endangered" is not acceptable on 85,000
                      pages, so these block publication if unresolved.
    common_name       ledger -> wikidata -> wikipedia -> translate
    place / person    ledger -> wikidata -> wikipedia -> transliterate
    link_label        ledger -> translate
    taxon_family      ledger -> wikidata, else keep Latin (the honest default)

Usage:

    python resolve.py fetch --lang te                 # fill cache from Wikidata
    python resolve.py fetch --lang te --wikipedia     # also try te.wikipedia
    python resolve.py report --lang te                # coverage by category
    python resolve.py gate --lang te                  # fail if critical unresolved
    python resolve.py get --lang te --term Muridae

In code:  from resolve import Resolver;  Resolver("te").get("Muridae", "taxon_family")
"""
import argparse, csv, json, pathlib, sqlite3, sys, time
import urllib.parse, urllib.request

DB = "data/terms.sqlite"
UA = "IndicWikiBot/1.0 (https://sandbox.indicwiki.org; your-email@iiit.ac.in)"
WD_SPARQL = "https://query.wikidata.org/sparql"
WD_API = "https://www.wikidata.org/w/api.php"

# method -> how much to trust it. Anything below `min_confidence` for a category
# counts as unresolved.
CONFIDENCE = {"ledger": 1.0, "wikidata": 0.9, "wikipedia": 0.85,
              "translate": 0.5, "translit": 0.4, "preserved": 1.0}

# What each kind of value is allowed to go through, and whether an unresolved one
# should stop the batch.
POLICY = {
    "scientific_name": {"methods": [], "critical": False, "keep_original": True},
    "taxon_family":    {"methods": ["ledger", "wikidata"], "critical": False,
                        "keep_original": True},
    "sci_term":        {"methods": ["ledger", "wikidata"], "critical": True,
                        "keep_original": False},
    "common_name":     {"methods": ["ledger", "wikidata", "wikipedia", "translate"],
                        "critical": False, "keep_original": True},
    "place":           {"methods": ["ledger", "wikidata", "wikipedia", "translit"],
                        "critical": False, "keep_original": True},
    "country":         {"methods": ["ledger", "wikidata", "wikipedia", "translit"],
                        "critical": False, "keep_original": True},
    "person":          {"methods": ["ledger", "translit"], "critical": False,
                        "keep_original": True},
    "authority":       {"methods": ["ledger", "translit"], "critical": False,
                        "keep_original": True},
    "link_label":      {"methods": ["ledger", "translate"], "critical": False,
                        "keep_original": True},
    "unit":            {"methods": ["ledger"], "critical": True,
                        "keep_original": False},
}
DEFAULT_POLICY = {"methods": ["ledger", "wikidata"], "critical": False,
                  "keep_original": True}

SCHEMA = """
CREATE TABLE IF NOT EXISTS terms (
  term      TEXT NOT NULL,
  lang      TEXT NOT NULL,
  category  TEXT NOT NULL,
  value     TEXT,
  method    TEXT,
  confidence REAL,
  resolved_at TEXT,
  PRIMARY KEY (term, lang, category)
);
CREATE INDEX IF NOT EXISTS idx_lang_cat ON terms(lang, category);
"""


class Resolver:
    """Cache-first term resolution. Open once, reuse for a whole batch."""

    def __init__(self, lang, db=DB, ledger_dir="ledger", allow_network=False,
                 phrase_dir="phrases", domain="species"):
        self.lang = lang
        self.allow_network = allow_network
        pathlib.Path(db).parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(db)
        self.con.executescript(SCHEMA)
        self.ledger = {}
        self._load_phrase_terms(phrase_dir, domain)
        self._load_ledger(ledger_dir)
        self._mem = {}

    def _load_phrase_terms(self, phrase_dir, domain):
        """The phrase bank's terms.* ARE the verified scientific terminology —
        rank names, IUCN categories, diet words, units. They were written and
        reviewed per language, so they are ledger entries, not a separate store.
        Reading them here avoids maintaining the same words in two places."""
        try:
            import yaml
            p = pathlib.Path(phrase_dir) / domain / f"{self.lang}.yaml"
            if not p.exists():
                return
            terms = (yaml.safe_load(open(p, encoding="utf-8")) or {}).get("terms", {})
        except Exception:
            return
        for group, mapping in terms.items():
            if not isinstance(mapping, dict):
                continue
            cat = "unit" if group == "units" else \
                  "link_label" if group == "links" else "sci_term"
            for key, value in mapping.items():
                if isinstance(value, str) and value.strip():
                    self.ledger[(str(key), cat)] = value
                    self.ledger.setdefault((str(key), ""), value)

    def _load_ledger(self, ledger_dir):
        """A human-checked CSV always wins, so it is pulled into the cache first."""
        p = pathlib.Path(ledger_dir) / f"{self.lang}_terms.csv"
        if not p.exists():
            return
        for row in csv.DictReader(open(p, encoding="utf-8")):
            t = (row.get("target") or "").strip()
            if t:
                self.ledger[(row["source"].strip(), row.get("category") or "")] = t
                self.ledger[(row["source"].strip(), "")] = t

    def _cached(self, term, category):
        r = self.con.execute(
            "SELECT value, method, confidence FROM terms "
            "WHERE term=? AND lang=? AND category=?",
            (term, self.lang, category)).fetchone()
        return r

    def _store(self, term, category, value, method, conf):
        self.con.execute(
            "INSERT OR REPLACE INTO terms "
            "(term,lang,category,value,method,confidence,resolved_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (term, self.lang, category, value, method, conf,
             time.strftime("%Y-%m-%d")))
        self.con.commit()

    def get(self, term, category="", default=None):
        """Returns (value, method). value is None when unresolved."""
        if not term:
            return (None, None)
        term = term.strip()
        key = (term, category)
        if key in self._mem:
            return self._mem[key]

        pol = POLICY.get(category, DEFAULT_POLICY)
        if category == "scientific_name" or not pol["methods"]:
            out = (term, "preserved")
            self._mem[key] = out
            return out

        hit = self._cached(term, category)
        if hit and hit[0]:
            out = (hit[0], hit[1])
            self._mem[key] = out
            return out

        if "ledger" in pol["methods"]:
            v = self.ledger.get(key) or self.ledger.get((term, ""))
            if v:
                self._store(term, category, v, "ledger", 1.0)
                out = (v, "ledger")
                self._mem[key] = out
                return out

        if hit:                      # cached as a miss; don't re-ask the network
            self._mem[key] = (None, None)
            return (None, None)

        self._mem[key] = (None, None)
        return (None, None)

    def label(self, term, category=""):
        """Resolved value, or the original where policy says to keep it."""
        v, _ = self.get(term, category)
        if v:
            return v
        pol = POLICY.get(category, DEFAULT_POLICY)
        return term if pol["keep_original"] else None

    def required_terms(self, phrase_dir="phrases", domain="species", ref="en"):
        """Every term the ENGLISH bank defines — that is the reference set.
        A target language missing one of these would print an English word, or
        nothing, on every article. Checking the cache alone would miss them,
        because a term never looked up is never recorded as missing."""
        try:
            import yaml
            p = pathlib.Path(phrase_dir) / domain / f"{ref}.yaml"
            terms = (yaml.safe_load(open(p, encoding="utf-8")) or {}).get("terms", {})
        except Exception:
            return []
        out = []
        for group, mapping in terms.items():
            if not isinstance(mapping, dict):
                continue
            cat = "unit" if group == "units" else \
                  "link_label" if group == "links" else "sci_term"
            for key, value in mapping.items():
                if isinstance(value, str):
                    out.append((str(key), cat, group))
        return out

    def unresolved(self, critical_only=True, phrase_dir="phrases",
                   domain="species"):
        """Critical terms with no verified value in this language."""
        missing = []
        for key, cat, group in self.required_terms(phrase_dir, domain):
            pol = POLICY.get(cat, DEFAULT_POLICY)
            if critical_only and not pol["critical"]:
                continue
            if not self.ledger.get((key, cat)) and not self.ledger.get((key, "")):
                missing.append((f"{group}.{key}", cat))
        if not critical_only:
            rows = self.con.execute(
                "SELECT term, category FROM terms WHERE lang=? AND "
                "(value IS NULL OR value='')", (self.lang,)).fetchall()
            missing += [tuple(r) for r in rows]
        return missing

    def close(self):
        self.con.close()


# ---------------------------------------------------------------- network fill

def _sparql(query, retries=3):
    body = urllib.parse.urlencode({"query": query, "format": "json"}).encode()
    for i in range(retries):
        try:
            req = urllib.request.Request(WD_SPARQL, data=body, headers={
                "User-Agent": UA, "Accept": "application/sparql-results+json",
                "Content-Type": "application/x-www-form-urlencoded"})
            with urllib.request.urlopen(req, timeout=180) as r:
                return json.loads(r.read().decode())["results"]["bindings"]
        except Exception as e:
            if i == retries - 1:
                print(f"  ! SPARQL failed: {type(e).__name__}", file=sys.stderr)
                return []
            time.sleep(5 * (i + 1))
    return []


TAXON_Q = """
SELECT ?t ?label WHERE {
  VALUES ?t { %(vals)s }
  ?item wdt:P225 ?t ; rdfs:label ?label .
  FILTER(LANG(?label) = "%(lang)s")
}
"""
ENTITY_Q = """
SELECT ?name ?label WHERE {
  VALUES ?name { %(vals)s }
  ?item rdfs:label ?name ; rdfs:label ?label .
  FILTER(LANG(?name) = "en")
  FILTER(LANG(?label) = "%(lang)s")
}
"""


def _wikipedia_titles(names, lang):
    """What the target-language Wikipedia actually calls these, via langlinks."""
    out = {}
    for i in range(0, len(names), 40):
        chunk = names[i:i + 40]
        url = ("https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode({
            "action": "query", "prop": "langlinks", "lllang": lang,
            "titles": "|".join(chunk), "redirects": "1",
            "format": "json", "formatversion": "2"}))
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.loads(r.read().decode())
        except Exception as e:
            print(f"  ! wikipedia batch failed: {type(e).__name__}", file=sys.stderr)
            continue
        norm = {n["from"]: n["to"] for n in
                (data.get("query", {}).get("normalized") or [])}
        for page in data.get("query", {}).get("pages", []):
            ll = page.get("langlinks") or []
            if ll:
                title = page.get("title")
                src = next((k for k, v in norm.items() if v == title), title)
                out[src] = ll[0]["title"]
        time.sleep(0.5)
    return out


def cmd_fetch(a):
    r = Resolver(a.lang, a.db, a.ledger_dir)
    rows = []
    p = pathlib.Path(a.ledger_dir) / f"{a.lang}_terms.csv"
    if p.exists():
        rows = list(csv.DictReader(open(p, encoding="utf-8")))
    todo = [(x["source"].strip(), x.get("category") or "") for x in rows
            if not (x.get("target") or "").strip()]
    todo = [t for t in todo
            if "wikidata" in POLICY.get(t[1], DEFAULT_POLICY)["methods"]]
    if a.limit:
        todo = todo[:a.limit]
    if not todo:
        sys.exit("nothing to fetch — every ledger row is filled, or none allows "
                 "a Wikidata lookup under its category policy")

    taxa = [t for t, c in todo if c.startswith("taxon")]
    other = [t for t, c in todo if not c.startswith("taxon")]
    found = {}

    for group, query in ((taxa, TAXON_Q), (other, ENTITY_Q)):
        for i in range(0, len(group), 150):
            chunk = group[i:i + 150]
            vals = " ".join('"%s"' % n.replace('"', '') for n in chunk)
            key = "t" if query is TAXON_Q else "name"
            for row in _sparql(query % {"vals": vals, "lang": a.lang}):
                found[row[key]["value"]] = row["label"]["value"]
            print(f"  wikidata {min(i + 150, len(group))}/{len(group)} "
                  f"-> {len(found)} found", file=sys.stderr)
            time.sleep(2)

    n_wd = 0
    for term, cat in todo:
        if term in found:
            r._store(term, cat, found[term], "wikidata", CONFIDENCE["wikidata"])
            n_wd += 1

    n_wp = 0
    if a.wikipedia:
        missing = [t for t, c in todo if t not in found
                   and "wikipedia" in POLICY.get(c, DEFAULT_POLICY)["methods"]]
        if missing:
            print(f"\n  trying {a.lang}.wikipedia for {len(missing)} terms",
                  file=sys.stderr)
            titles = _wikipedia_titles(missing, a.lang)
            for term, cat in todo:
                if term in titles:
                    r._store(term, cat, titles[term], "wikipedia",
                             CONFIDENCE["wikipedia"])
                    n_wp += 1

    # record the misses too, so a later run does not re-ask the network
    for term, cat in todo:
        if term not in found and not r._cached(term, cat):
            r._store(term, cat, None, None, 0.0)

    print(f"\nwikidata {n_wd}, wikipedia {n_wp}, "
          f"still unresolved {len(todo) - n_wd - n_wp}")
    print(f"cached in {a.db}")
    print(f"\nNext: python resolve.py report --lang {a.lang}")
    r.close()


def cmd_pending(a):
    """Export the terms that survived ledger/Wikidata/Wikipedia.

    These are cascade steps 4 and 5 — translate, or sound out. Deliberately a
    CSV round trip rather than a model call inside the resolver: a term must get
    ONE spelling, decided once and frozen. Transliterating at render time is what
    produced two spellings of "Ambulacraria", and two pages, elsewhere.

    Fill `target` with anything — IndicTrans2, IndicXlit, an LLM, or a person —
    then `ingest`. Leaving a row blank is a valid answer: the original is kept,
    which for scientific Latin is usually what the target Wikipedia does anyway.
    """
    r = Resolver(a.lang, a.db, a.ledger_dir)
    rows = []
    p = pathlib.Path(a.ledger_dir) / f"{a.lang}_terms.csv"
    if p.exists():
        rows = list(csv.DictReader(open(p, encoding="utf-8")))

    out_rows = []
    for x in rows:
        term, cat = x["source"].strip(), (x.get("category") or "")
        if (x.get("target") or "").strip():
            continue
        pol = POLICY.get(cat, DEFAULT_POLICY)
        step = ("translate" if "translate" in pol["methods"]
                else "transliterate" if "translit" in pol["methods"] else None)
        if not step:
            continue                      # policy forbids guessing for this kind
        hit = r._cached(term, cat)
        if hit and hit[0]:
            continue                      # Wikidata or Wikipedia already answered
        out_rows.append({
            "source": term, "category": cat, "count": x.get("count", 0),
            "method": step, "target": "", "origin": "",
            "note": ("translate the meaning" if step == "translate"
                     else "sound it out, do not translate"),
        })
    r.close()

    if not out_rows:
        print(f"nothing pending for {a.lang} — every term is either resolved or "
              f"its category forbids guessing")
        return
    dest = pathlib.Path(a.out or f"pending/{a.lang}_pending.csv")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out_rows[0].keys()))
        w.writeheader()
        w.writerows(out_rows)

    import collections
    by = collections.Counter(x["method"] for x in out_rows)
    print(f"{len(out_rows)} pending -> {dest}")
    print(f"  {dict(by)}\n")
    print("Fill the `target` column. Two different jobs in one file:")
    print("  translate      -> give the meaning in the target language")
    print("  transliterate  -> write the SOUND in the target script, do not translate")
    print("\nLeave a row blank to keep the original. That is a real answer, not a")
    print("failure — target Wikipedias usually keep scientific Latin as-is.")
    print(f"\nThen: python resolve.py ingest --lang {a.lang}")


def cmd_ingest(a):
    """Read a filled pending file back into the ledger and the cache."""
    src = pathlib.Path(a.csv or f"pending/{a.lang}_pending.csv")
    if not src.exists():
        sys.exit(f"no such file: {src} — run `pending` first")
    rows = list(csv.DictReader(open(src, encoding="utf-8")))
    filled = [x for x in rows if (x.get("target") or "").strip()]
    if not filled:
        sys.exit("no targets filled in")

    problems = []
    for x in filled:
        t = x["target"].strip()
        if any(c.isascii() and c.isalpha() for c in t) and a.lang != "en":
            problems.append(f"{x['source']} -> {t}  (still has Latin letters)")
        if t == x["source"]:
            problems.append(f"{x['source']} -> unchanged; leave it blank instead")
    if problems and not a.force:
        print(f"REFUSING — {len(problems)} row(s) look wrong:\n")
        for p_ in problems[:12]:
            print(f"    {p_}")
        print("\nFix them, or pass --force if they are deliberate.")
        sys.exit(1)

    # write back into the ledger so the value is human-visible and editable,
    # and into the cache so it is used immediately
    lp = pathlib.Path(a.ledger_dir) / f"{a.lang}_terms.csv"
    ledger = list(csv.DictReader(open(lp, encoding="utf-8"))) if lp.exists() else []
    index = {(x["source"], x.get("category") or ""): x for x in ledger}
    r = Resolver(a.lang, a.db, a.ledger_dir)
    n = 0
    for x in filled:
        key = (x["source"], x.get("category") or "")
        method = "translate" if x.get("method") == "translate" else "translit"
        if key in index:
            index[key]["target"] = x["target"].strip()
            index[key]["origin"] = method
            index[key]["note"] = "machine-filled — read before relying on it"
        r._store(x["source"], key[1], x["target"].strip(), method,
                 CONFIDENCE[method])
        n += 1
    if ledger:
        with open(lp, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(ledger[0].keys()))
            w.writeheader()
            w.writerows(ledger)
    r.close()
    print(f"ingested {n} term(s) into {lp} and the cache")
    print(f"\nCheck them: python resolve.py report --lang {a.lang}")


def cmd_report(a):
    r = Resolver(a.lang, a.db, a.ledger_dir)
    rows = r.con.execute(
        "SELECT category, method, COUNT(*) FROM terms WHERE lang=? "
        "GROUP BY category, method ORDER BY category", (a.lang,)).fetchall()
    if not rows:
        sys.exit(f"nothing cached for {a.lang} yet — run `fetch` first")

    by_cat = {}
    for cat, method, n in rows:
        by_cat.setdefault(cat, {})[method or "UNRESOLVED"] = n

    print(f"{'category':<18}{'total':>7}{'resolved':>10}  methods")
    crit_bad = 0
    for cat, methods in sorted(by_cat.items()):
        total = sum(methods.values())
        unres = methods.get("UNRESOLVED", 0)
        pol = POLICY.get(cat, DEFAULT_POLICY)
        mark = ""
        if pol["critical"] and unres:
            mark = f"  <-- CRITICAL, {unres} unresolved"
            crit_bad += unres
        detail = ", ".join(f"{k}:{v}" for k, v in sorted(methods.items())
                           if k != "UNRESOLVED")
        print(f"{cat:<18}{total:>7}{total - unres:>10}  {detail}{mark}")

    print()
    if crit_bad:
        print(f"{crit_bad} CRITICAL term(s) unresolved. `resolve.py gate` will fail,")
        print("and make.py will refuse to export. Fill them in the ledger.")
    else:
        print("No critical terms unresolved.")
    r.close()


def cmd_gate(a):
    r = Resolver(a.lang, a.db, a.ledger_dir)
    bad = r.unresolved(critical_only=True)
    r.close()
    if bad:
        print(f"BLOCKED — {len(bad)} critical term(s) have no verified value in "
              f"{a.lang}:")
        for term, cat in bad[:15]:
            print(f"    {cat:<16} {term}")
        print("\nThese appear in every article. A machine guess is not acceptable")
        print(f"here — add them to ledger/{a.lang}_terms.csv and re-run.")
        sys.exit(1)
    print(f"PASS — every critical term is resolved for {a.lang}.")


def cmd_get(a):
    r = Resolver(a.lang, a.db, a.ledger_dir)
    v, m = r.get(a.term, a.category)
    pol = POLICY.get(a.category, DEFAULT_POLICY)
    print(f"term      : {a.term}")
    print(f"category  : {a.category or '(none)'}")
    print(f"allowed   : {' -> '.join(pol['methods']) or 'preserve only'}")
    print(f"value     : {v if v else '(unresolved)'}")
    print(f"method    : {m or '-'}")
    print(f"in article: {r.label(a.term, a.category)}")
    r.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["fetch", "pending", "ingest", "report",
                                    "gate", "get"])
    ap.add_argument("--csv")
    ap.add_argument("--out")
    ap.add_argument("--force", action="store_true",
                    help="accept ingest rows that look wrong")
    ap.add_argument("--lang", required=True)
    ap.add_argument("--term")
    ap.add_argument("--category", default="")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--ledger-dir", default="ledger")
    ap.add_argument("--wikipedia", action="store_true",
                    help="also try the target-language Wikipedia title")
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    if a.cmd == "get" and not a.term:
        sys.exit("get needs --term")
    {"fetch": cmd_fetch, "pending": cmd_pending, "ingest": cmd_ingest,
     "report": cmd_report, "gate": cmd_gate, "get": cmd_get}[a.cmd](a)


if __name__ == "__main__":
    main()
