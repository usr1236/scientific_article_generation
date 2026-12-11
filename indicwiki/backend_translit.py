"""
backend_translit.py — machine-fill the proper-noun ledger, then freeze it.

Fills the `target` column of ledger/<lang>_terms.csv: taxon family names, place
names, authority surnames, link labels. Uses AI4Bharat's IndicXlit, which is built
for exactly this — romanised word in, Indic script out — rather than a general
translation model, which would try to translate "Muridae" instead of sounding it out.

    pip install ai4bharat-transliteration
    python backend_translit.py --lang te
    python terms_ledger.py check --lang te       # collisions, Latin residue
    # then read the CSV and fix what is wrong

Why this is safe where per-article MT is not: the output is a FROZEN TABLE.
Every article looks a name up; nothing is transliterated at render time. So one
name can only ever have one spelling, which is what stopped "Ambulacraria" from
becoming two pages in the pipeline we looked at. And 300 rows is a size a human
can actually read.

Two things the machine will get wrong, so check them:

  * Taxonomic Latin is not English. IndicXlit sounds out "Muridae" the way an
    English speaker would, not the way a zoologist says it. Reasonable, not
    authoritative.
  * Acronyms come out as letters, not as names. "GBIF" may become the four letter
    sounds rather than the way Telugu speakers actually say it. Those few rows are
    worth doing by hand — they appear on every page.

Honest default: leave a row BLANK and that term stays in Latin. For formal
taxonomy that is often the better answer, and it is what te.wikipedia itself
mostly does. Transliterate the familiar names, leave the obscure ones alone.
"""
import argparse, csv, pathlib, sys

LANG = {"te": "te", "hi": "hi", "ta": "ta", "bn": "bn",
        "kn": "kn", "gu": "gu", "mr": "mr"}


def load_engine(lang):
    try:
        from ai4bharat.transliteration import XlitEngine
    except ImportError:
        sys.exit("pip install ai4bharat-transliteration")
    print(f"loading IndicXlit for {lang} (first run downloads the model)",
          file=sys.stderr)
    return XlitEngine(LANG[lang], beam_width=4, src_script_type="en")


def translit_word(engine, lang, text):
    """Transliterate word by word; IndicXlit takes one token at a time."""
    out = []
    for tok in text.split():
        clean = "".join(c for c in tok if c.isalnum())
        if not clean:
            continue
        try:
            res = engine.translit_word(clean, topk=1)
            cand = res.get(LANG[lang]) if isinstance(res, dict) else res
            out.append(cand[0] if cand else clean)
        except Exception:
            out.append(clean)
    return " ".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lang", required=True, choices=sorted(LANG))
    ap.add_argument("--csv")
    ap.add_argument("--only", help="only this category, e.g. taxon_family, place, authority")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--overwrite", action="store_true",
                    help="redo rows that already have a target (default: skip them, so "
                         "anything a human corrected is left alone)")
    a = ap.parse_args()

    path = pathlib.Path(a.csv or f"ledger/{a.lang}_terms.csv")
    if not path.exists():
        sys.exit(f"no ledger at {path} — run: python terms_ledger.py extract --lang {a.lang}")

    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    todo = [r for r in rows
            if (a.overwrite or not (r.get("target") or "").strip())
            and (not a.only or r.get("category") == a.only)]
    if a.limit:
        todo = todo[:a.limit]
    if not todo:
        sys.exit("nothing to fill — every row already has a target")

    engine = load_engine(a.lang)
    for i, r in enumerate(todo, 1):
        r["target"] = translit_word(engine, a.lang, r["source"])
        r["origin"] = "translit-machine"
        r["note"] = "MACHINE — read and correct before relying on it"
        if i % 25 == 0:
            print(f"  {i}/{len(todo)}", file=sys.stderr)

    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    print(f"\nfilled {len(todo)} rows -> {path}\n")
    for r in todo[:8]:
        print(f"  {r['source']:<24} -> {r['target']}")
    print(f"\nNow:  python terms_ledger.py check --lang {a.lang}")
    print("Then open the CSV and read it. Blank any row that looks wrong — blank")
    print("means the name stays in Latin, which is a perfectly good outcome.")


if __name__ == "__main__":
    main()
