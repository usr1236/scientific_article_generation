"""
terms_ledger.py — one frozen spelling per proper noun, per language.

The failure this prevents, taken from a real pipeline: "Ambulacraria" was
transliterated twice and came back as एम्बुलैकरिया and एम्बुलैक्रेरिया — two
spellings, two pages, same index. And "Azadirachta indica" became
"अज़ादिर achta इंडिका", a Latin fragment stranded mid-word.

Both happened because transliteration ran at article time, per article. Here it
runs ONCE into a reviewed CSV, and render.py only ever does a dictionary lookup.
Same input always gives the same output, forever.

    python terms_ledger.py extract --lang te --source data/raw/amphibians.jsonl
    #   -> ledger/te_terms.csv   — fill the `target` column
    python terms_ledger.py check --lang te

WHAT GETS TRANSLITERATED, and what must not:

  places      YES  Kerala -> కేరళ, Sikkim -> సిక్కిం
  countries   YES  India -> భారతదేశం
  authority   YES  Jerdon -> జెర్డన్   (person names)
  ------------------------------------------------------------------
  taxon_name  NO   Rhacophorus malabaricus stays Latin
  family      NO   Rhacophoridae stays Latin
  genus/order NO   Anura stays Latin

Latin binomials have no settled Indic spelling. Transliterating 30,000 of them
produces inconsistent forms and unsearchable titles, so scientific names are
never entered in this ledger and render.py never looks them up.

Prefer a curated Wikidata label over transliteration wherever one exists — a human
wrote it, and it will match what readers actually search for.
"""
import argparse, csv, json, pathlib, sys
from collections import Counter

CATEGORIES = ("place", "country", "authority")


def harvest_terms(source):
    """Collect distinct proper nouns by category, with frequency."""
    found = {c: Counter() for c in CATEGORIES}
    for line in open(source, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        r = json.loads(line)
        for p in r.get("endemic_to") or []:
            found["place"][p] += 1
        for c in r.get("countries") or []:
            found["country"][c] += 1
        if r.get("authority"):
            # "Biju & Bossuyt, 2003" -> the surnames only; the year is a number
            names = r["authority"].split(",")[0]
            for n in names.replace("&", " ").split():
                if len(n) > 2 and n[0].isupper():
                    found["authority"][n] += 1
    return found


def ledger_path(lang, d="ledger"):
    return pathlib.Path(d) / f"{lang}_terms.csv"


def load_ledger(lang, d="ledger"):
    """Used by render.py. Missing file or blank target -> term stays Latin."""
    p = ledger_path(lang, d)
    if not p.exists():
        return {}
    out = {}
    for row in csv.DictReader(open(p, encoding="utf-8")):
        t = (row.get("target") or "").strip()
        if t:
            out[row["source"].strip()] = t
    return out


def cmd_extract(a):
    found = harvest_terms(a.source)
    existing = load_ledger(a.lang, a.dir)
    out = ledger_path(a.lang, a.dir)
    out.parent.mkdir(parents=True, exist_ok=True)

    n = 0
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["source", "category", "count", "target", "origin", "note"])
        for cat in CATEGORIES:
            for term, cnt in found[cat].most_common():
                w.writerow([term, cat, cnt, existing.get(term, ""), "", ""])
                n += 1

    print(f"wrote {n} terms -> {out}")
    print(f"  places {len(found['place'])}, countries {len(found['country'])}, "
          f"authorities {len(found['authority'])}")
    print(f"  already filled: {sum(1 for c in found.values() for t in c if t in existing)}")
    print()
    print("Fill `target`, highest `count` first — those appear in the most articles.")
    print("Set `origin` to: wikidata (copied from a curated label — best),")
    print("                 translit (sounded out), or manual.")
    print("Leave a row blank and that term simply stays in Latin. That is a safe")
    print("default, not a failure — a partly filled ledger is fine to ship.")
    print()
    print("Do NOT add scientific names, families, genera or orders here.")


def cmd_check(a):
    p = ledger_path(a.lang, a.dir)
    if not p.exists():
        sys.exit(f"no ledger at {p} — run `extract` first")
    rows = list(csv.DictReader(open(p, encoding="utf-8")))
    filled = [r for r in rows if (r.get("target") or "").strip()]

    problems = []
    seen_target = {}
    for r in filled:
        src, tgt = r["source"].strip(), r["target"].strip()
        # two sources mapping to one spelling is usually a copy-paste slip
        if tgt in seen_target and seen_target[tgt] != src:
            problems.append(f"'{tgt}' used for both '{seen_target[tgt]}' and '{src}'")
        seen_target[tgt] = src
        if tgt == src:
            problems.append(f"'{src}' target is identical to source — leave blank instead")
        if any(ch.isascii() and ch.isalpha() for ch in tgt):
            problems.append(f"'{src}' -> '{tgt}' still contains Latin letters "
                            f"(this is the 'अज़ादिर achta इंडिका' failure)")

    # Suffix consistency. Every taxonomic family ends in -idae, every subfamily in
    # -inae. Whatever Telugu ending you choose, it has to be the SAME one in all
    # 300 rows. An LLM asked name-by-name will drift, and nobody reading 300 lines
    # spots it. This does.
    import collections
    for suf in ("idae", "inae", "aceae", "formes"):
        endings = collections.Counter()
        for r in filled:
            if r["source"].lower().endswith(suf):
                t = r["target"].strip()
                endings[t[-2:]] += 1          # just the ending, not the consonant before it
        if len(endings) > 1:
            common, n = endings.most_common(1)[0]
            odd = [e for e, c in endings.items() if e != common]
            problems.append(
                f"-{suf} names end {len(endings)} different ways in {a.lang}: "
                f"most are '{common}' ({n}x), but also {odd[:4]} — pick one")

    covered = sum(int(r["count"]) for r in filled)
    total = sum(int(r["count"]) for r in rows)
    import collections as _c
    by_origin = _c.Counter(r.get("origin") or "unset" for r in filled)
    print(f"terms in ledger : {len(rows)}")
    if by_origin:
        print(f"sources         : {dict(by_origin)}")
    print(f"filled          : {len(filled)} ({len(filled)/max(1,len(rows)):.0%})")
    print(f"article coverage: {covered}/{total} mentions ({covered/max(1,total):.0%})")
    print(f"problems        : {len(problems)}")
    for x in problems[:12]:
        print(f"    - {x}")
    print()
    if problems:
        print("FAIL — fix these before generating. Each one ships to every article.")
        sys.exit(1)
    print("PASS — every filled term has one spelling and no Latin residue.")
    print("Unfilled terms stay in Latin, which is safe.")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["extract", "check"])
    ap.add_argument("--lang", required=True)
    ap.add_argument("--source", default="fixtures/sample_taxa.jsonl")
    ap.add_argument("--dir", default="ledger")
    a = ap.parse_args()
    {"extract": cmd_extract, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    main()
