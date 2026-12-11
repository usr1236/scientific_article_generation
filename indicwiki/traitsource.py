"""
traitsource.py — build species records from published trait databases.

Replaces the trait half of harvest.py. Wikidata carries almost no diet or breeding
data; these databases do, as actual columns. Everything here is CC-BY — credit the
source, no ShareAlike, no licence matching with your wiki.

    python traitsource.py fetch                      # ~40 MB, once
    python traitsource.py build --out data/raw/animals.jsonl --limit 30000

Datasets, all bundled in RS-eco/traitdata:
  taxonomyStd    50,657 species — kingdom/phylum/class/order/family ladder
  elton_birds    10,009 birds   — diet %, foraging stratum, body mass
  elton_mammals   5,494 mammals — diet %, activity, body mass
  amphibio        ~6,700 amphibians — diet, clutch size, offspring size, maturity
  pantheria       5,510 mammals — home range, habitat breadth, latitude

CITE THESE. Every generated article carries a References section listing whichever
sources fed it; see cite_block() below.
"""
import argparse, json, pathlib, subprocess, sys, tarfile, urllib.request

REPO = "https://codeload.github.com/RS-eco/traitdata/tar.gz/main"
DATA = pathlib.Path("data/traitdata")

CITATIONS = {
    "elton": ("Wilman, H. et al. (2014). EltonTraits 1.0: Species-level foraging "
              "attributes of the world's birds and mammals. Ecology 95:2027.",
              "https://doi.org/10.1890/13-1917.1"),
    "amphibio": ("Oliveira, B.F. et al. (2017). AmphiBIO, a global database for "
                 "amphibian ecological traits. Scientific Data 4:170123.",
                 "https://doi.org/10.1038/sdata.2017.123"),
    "pantheria": ("Jones, K.E. et al. (2009). PanTHERIA: a species-level database of "
                  "life history, ecology, and geography of extant mammals. Ecology 90:2648.",
                  "https://doi.org/10.1890/08-1494.1"),
    "taxonomy": ("RS-eco (2023). traitdata: An R package compiling animal trait "
                 "datasets.", "https://github.com/RS-eco/traitdata"),
}


def cite_block(sources):
    """Wikitext References entries for whichever datasets fed this article."""
    out = []
    for s in sorted(set(sources)):
        if s in CITATIONS:
            text, url = CITATIONS[s]
            out.append(f"* {text} [{url}]")
    return out


def cmd_fetch(a):
    DATA.mkdir(parents=True, exist_ok=True)
    tgz = DATA / "traitdata.tar.gz"
    if not tgz.exists() or a.force:
        print(f"downloading {REPO} ...", file=sys.stderr)
        urllib.request.urlretrieve(REPO, tgz)
    with tarfile.open(tgz) as tf:
        members = [m for m in tf.getmembers() if m.name.endswith(".rda")]
        for m in members:
            m.name = pathlib.Path(m.name).name
        tf.extractall(DATA, members=members)
    print(f"extracted {len(members)} datasets -> {DATA}")
    print("next: python traitsource.py build --out data/raw/animals.jsonl")


def _read(name):
    import pyreadr
    p = DATA / f"{name}.rda"
    if not p.exists():
        return None
    try:
        r = pyreadr.read_r(str(p))
        return r[list(r)[0]]
    except Exception as e:
        print(f"  ! {name}: {type(e).__name__} — skipped", file=sys.stderr)
        return None


def _clean(v):
    """NaN / NA / empty -> None, so downstream conditionals just work."""
    if v is None:
        return None
    if isinstance(v, float) and v != v:
        return None
    s = str(v).strip()
    return None if s in ("", "nan", "NA", "None", "-999") else v


HABITAT_HINTS = [
    (("Western Ghats", "Kerala", "Karnataka", "Nilgiri"), "western_ghats"),
    (("Himalaya", "Sikkim", "Nepal", "Arunachal"), "himalayan"),
    (("Andaman", "Nicobar", "island", "Sri Lanka"), "island"),
    (("Deccan", "Eastern Ghats", "Satpura"), "peninsular"),
]

GROUP_BY_CLASS = {
    "Aves": "bird", "Mammalia": "mammal", "Amphibia": "amphibian",
    "Reptilia": "reptile", "Actinopterygii": "fish", "Chondrichthyes": "fish",
    "Insecta": "insect", "Arachnida": "spider",
}


def cmd_build(a):
    import pandas as pd
    tax = _read("taxonomyStd")
    if tax is None:
        sys.exit("no taxonomyStd — run `python traitsource.py fetch` first")

    namecol = "scientificNameStd"
    tax = tax.dropna(subset=[namecol]).drop_duplicates(subset=[namecol])
    ladder = {str(r[namecol]): r for _, r in tax.iterrows()}
    print(f"taxonomy ladder: {len(ladder)} species", file=sys.stderr)

    traits, srcs = {}, {}
    for key, ds in (("elton", "elton_birds"), ("elton", "elton_mammals"),
                    ("amphibio", "amphibio"), ("pantheria", "pantheria")):
        df = _read(ds)
        if df is None or namecol not in df.columns:
            continue
        n = 0
        for _, row in df.iterrows():
            nm = _clean(row.get(namecol))
            if not nm:
                continue
            nm = str(nm)
            rec = traits.setdefault(nm, {})
            for c, v in row.items():
                v = _clean(v)
                if v is not None and c not in rec:
                    rec[c] = v.item() if hasattr(v, "item") else v
            srcs.setdefault(nm, set()).add(key)
            n += 1
        print(f"  {ds}: {n} rows", file=sys.stderr)

    out = pathlib.Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    written = skipped = 0
    with open(out, "w", encoding="utf-8") as fh:
        for name, t in traits.items():
            lad = ladder.get(name)
            if lad is None:
                skipped += 1
                continue
            cls = _clean(lad.get("class")) or ""
            classification = {k: _clean(lad.get(k)) for k in
                              ("kingdom", "phylum", "class", "order", "family")}
            classification["genus"] = _clean(lad.get("Genus"))
            classification = {k: (str(v) if v is not None else None)
                              for k, v in classification.items()}

            rec = {
                "qid": None,                       # filled later from Wikidata by name
                "taxon_name": name,
                "common_name": _clean(t.get("English")),
                "authority": None,
                "described_year": None,
                "iucn": None,
                "image": None,
                "endemic_to": [],
                "countries": [],
                "habitat_bucket": "general",
                "domain": "species",
                "group_label": GROUP_BY_CLASS.get(str(cls), "animal"),
                "classification": classification,
                "sources": sorted(srcs.get(name, [])) + ["taxonomy"],
                "ids": {},
                "traits": t,                       # raw columns; facts.py reads these
            }
            fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
            written += 1
            if a.limit and written >= a.limit:
                break

    print(f"\nwrote {written} records -> {out}")
    print(f"  {skipped} trait rows had no taxonomy match and were dropped")
    print("\nNext, add the fields only Wikidata has (IUCN status, image, Indic labels):")
    print(f"  python enrich_wikidata.py --source {out}")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["fetch", "build"])
    ap.add_argument("--out", default="data/raw/animals.jsonl")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    {"fetch": cmd_fetch, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
