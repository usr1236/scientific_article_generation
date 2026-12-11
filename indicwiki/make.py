"""
make.py — one command, start to finish.

    python make.py --lang te --count 500

Does all of this, skipping any step whose output already exists:

    1. download the trait databases            (once, ~40 MB)
    2. build species records                   -> data/raw/animals.jsonl
    3. add Wikidata photos + IUCN status       -> optional, needs network
    4. pick the richest N records              (most trait data = best articles)
    5. render articles + redirects             -> output/<lang>/*.xml
    6. check script purity and word counts
    7. split into import-sized chunks
    8. write link lists and a manifest

Other things you will want:

    python make.py --lang te --count 500 --enrich     # fetch photos + IUCN first
    python make.py --lang hi --count 2000             # a different language
    python make.py --lang te --count 500 --chunk 25   # if 100 times out on import
    python make.py --list                             # what languages are ready
"""
import argparse, csv, json, pathlib, subprocess, sys, urllib.parse

HERE = pathlib.Path(__file__).parent
BASE_URL = "https://sandbox.indicwiki.org/index.php/"
TRAIT_KEYS = ("Diet.Inv", "Diet.Fruit", "Diet.Seed", "Diet.PlantO", "Diet.Vend",
              "BodyMass.Value", "AdultBodyMass_g", "ForStrat.ground", "ForStrat.canopy",
              "ForStrat.midhigh", "LitterSize", "GestationLen_d", "WeaningAge_d",
              "MaxLongevity_m", "HomeRange_km2", "HabitatBreadth", "GR_MinLat_dd",
              "PopulationDensity_n.km2", "LittersPerYear")


def run(cmd, label):
    print(f"\n>>> {label}")
    r = subprocess.run([sys.executable] + cmd, cwd=HERE)
    if r.returncode:
        sys.exit(f"failed: {label}")


def data_score(rec):
    """How many trait columns this species actually has. More = longer, more
    specific article, because the Food and Reproduction sections run on numbers."""
    t = rec.get("traits") or {}
    n = 0
    for k in TRAIT_KEYS:
        v = t.get(k)
        try:
            if v is not None and float(v) == float(v):
                n += 1
        except (TypeError, ValueError):
            pass
    return n


def pick_records(src, count, balance=True, offset=0, done=frozenset()):
    recs = [json.loads(l) for l in open(src, encoding="utf-8") if l.strip()]
    # Anything an earlier run already turned into an article is dropped here, so
    # repeating the same command produces the NEXT batch rather than nothing.
    if done:
        recs = [r for r in recs
                if (r.get("qid") or r.get("taxon_name") or r.get("id")) not in done]
    if not balance:
        return sorted(recs, key=data_score, reverse=True)[offset:offset + count]
    # Without a quota the result is ~100% mammals: PanTHERIA gives them far more
    # columns than EltonTraits gives birds, so they win every ranking.
    by = {}
    for r in recs:
        by.setdefault((r.get("classification") or {}).get("class") or "other", []).append(r)
    out, groups = [], [g for g in ("Mammalia", "Aves", "Reptilia", "Amphibia") if g in by]
    if not groups:
        return sorted(recs, key=data_score, reverse=True)[:count]
    # Offset applies WITHIN each class, so batch 2 keeps the same mix as batch 1
    # instead of silently drifting toward whichever class has more records.
    per_off = offset // len(groups)
    per = count // len(groups)
    for g in groups:
        out += sorted(by[g], key=data_score, reverse=True)[per_off:per_off + per]
    if len(out) < count:                      # top up from whatever is left
        have = {r["taxon_name"] for r in out}
        out += [r for r in sorted(recs, key=data_score, reverse=True)
                if r["taxon_name"] not in have][offset:offset + count - len(out)]
    return out[:count]


def write_links(manifest, outdir, lang):
    rows = list(csv.DictReader(open(manifest, encoding="utf-8")))
    arts = [r for r in rows if r["words"] != "0"]
    cats = [r for r in rows if r["title"].startswith("Category:")]
    reds = [r for r in rows if r["words"] == "0"
            and not r["title"].startswith("Category:")]

    (outdir / f"{lang}_links.txt").write_text(
        "\n".join(BASE_URL + r["title"].replace(" ", "_") for r in rows) + "\n",
        encoding="utf-8")
    (outdir / f"{lang}_links_encoded.txt").write_text(
        "\n".join(BASE_URL + urllib.parse.quote(r["title"].replace(" ", "_"), safe="_()")
                  for r in rows) + "\n", encoding="utf-8")
    (outdir / f"{lang}_wikilist.txt").write_text(
        "\n".join(f"* [[{r['title']}]]" for r in arts) + "\n", encoding="utf-8")
    return len(rows), len(arts), len(cats), len(reds)




def block_for(lang, domain, here):
    """The id range this language and domain owns, from config.yaml."""
    import yaml as _y
    from run import blocks
    cfg = _y.safe_load(open(here / "config.yaml"))
    domains = _y.safe_load(open(here / "domains.yaml"))
    b = blocks(cfg, domains)
    return b.get((lang, domain)) or b.get(lang) or (0, 0)


def progress_for(lang, domain, here):
    """Progress for this language and domain, rebuilt from manifests if the
    file is missing, empty or unusable.

    The block has to be passed in: manifests are named manifest_<lang>.csv with
    no domain in the path, so without it an older manifest's rows cannot be
    told apart and galaxies pages get counted as species ones."""
    from registry import Registry
    out_root = (here / "output" / lang if domain == "species"
                else here / "output" / domain / lang)
    lo, hi = block_for(lang, domain, here)
    return Registry.load_or_rebuild(lang, domain, lo, out_root,
                                  progress_root=str(here / "progress"),
                                  quiet=True, block=(lo, hi))


def cmd_status(lang, here):
    from registry import Registry
    import yaml as _y
    cfg = _y.safe_load(open(here / "config.yaml"))
    domains = _y.safe_load(open(here / "domains.yaml"))
    print(f"{'domain':<12}{'done':>7}{'pages':>7}{'next id':>10}"
          f"{'id block':>16}{'left':>8}  progress file")
    live = 0
    for dom in domains:
        c = progress_for(lang, dom, here)
        st = c.status()
        live = max(live, st["wiki_known"])
        lo, hi = st["block"] or (0, 0)
        mark = "" if st["exists"] else "  (not written yet)"
        if st["next_id"] > hi:
            mark = "  FULL" + mark
        print(f"{dom:<12}{st['generated']:>7}{st['pages']:>7}"
              f"{st['next_id']:>10}{f'{lo}-{hi}':>16}"
              f"{max(0, hi - st['next_id'] + 1):>8}  {st['file']}{mark}")
    print()
    if live:
        print(f"{live} page(s) confirmed on the live wiki (known_pages.txt)")
    else:
        print("No live-wiki check yet — links are predicted from these files "
              "alone.\n  python3 wikicheck.py --from-output output")
    print("\nRun the same command again to continue. No --offset needed.")


def cmd_reset(lang, here, domain=None):
    from registry import progress_path
    root = here / "progress"
    gone = []
    for f in sorted(root.glob(f"{lang}_*_progress.txt")):
        if domain and f.name != f"{lang}_{domain}_progress.txt":
            continue
        f.unlink()
        gone.append(f.name)
    if not gone:
        print(f"no progress files for {lang}")
        return
    print("deleted:", ", ".join(gone))
    print("\nNote: this only forgets the PROGRESS. The manifests under output/")
    print("still exist, so the next run will rebuild from them and still skip")
    print("what was already generated. To truly start over, delete output/ too.")


def next_batch_dir(root, lang):
    """Each run gets its own folder.

    Runs used to share batch1 and wipe it on entry, which destroyed the manifests
    that recovery reads when the state file is lost — so a lost state file meant
    regenerating from id 0 and duplicating everything."""
    root = pathlib.Path(root)
    n = 1
    while (root / f"batch{n}" / f"manifest_{lang}.csv").exists():
        n += 1
    return root / f"batch{n}"


def cmd_list():
    import yaml
    from render import load_phrases, coverage
    cfg = yaml.safe_load(open(HERE / "config.yaml"))
    print(f"{'lang':<6}{'name':<16}{'status':<28}{'localised':<11}block")
    for code, meta in cfg["languages"].items():
        try:
            ph = load_phrases(code)
            st, cov = ph.get("status", "OK"), coverage(code)
        except Exception:
            st, cov = "MISSING", 0.0
        print(f"{code:<6}{meta['name']:<16}{st:<28}{cov:>6.0%}     {meta['count']:,}")
    print("\nSTUB_NOT_TRANSLATED means articles come out in English. Fill the phrase")
    print("bank first:  python seed_phrases.py export --lang <code>")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lang")
    ap.add_argument("--domain", default="species",
                    help="species | galaxies | cyclones | exoplanets")
    ap.add_argument("--count", type=int, default=500)
    ap.add_argument("--offset", type=int, default=0,
                    help="skip this many records — use it to generate the NEXT batch, "
                         "e.g. --offset 500 --count 500 gives articles 501-1000")
    ap.add_argument("--chunk", type=int, help="pages per XML file (default from config)")
    ap.add_argument("--enrich", action="store_true",
                    help="fetch Wikidata photos + IUCN status first (needs network)")
    ap.add_argument("--title-mode", default="bilingual",
                    choices=["sci", "local", "common", "bilingual"])
    ap.add_argument("--no-balance", action="store_true",
                    help="do not quota by class; ranking alone will give you all mammals")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--status", action="store_true",
                    help="show how far each domain has got for this language")
    ap.add_argument("--reset", action="store_true",
                    help="forget the progress file (output/ is left alone)")
    ap.add_argument("--start-id", type=int,
                    help="force the first page id for this run")
    ap.add_argument("--allow-qa-fail", action="store_true",
                    help="export even when the language check fails (default: stop)")
    ap.add_argument("--no-lock", action="store_true",
                    help="allow a second run of the same language+domain at "
                         "the same time. Different languages or domains never "
                         "needed the lock — they use separate id blocks")
    a = ap.parse_args()

    if a.list:
        return cmd_list()
    if not a.lang:
        sys.exit("pass --lang <code>, or --list to see what is ready")
    if a.status:
        return cmd_status(a.lang, HERE)
    if a.reset:
        return cmd_reset(a.lang, HERE, a.domain if a.domain != "species" else None)

    import yaml
    cfg = yaml.safe_load(open(HERE / "config.yaml"))
    if a.chunk:
        cfg["chunk_size"] = a.chunk
        (HERE / "config.yaml").write_text(
            yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")

    # Critical terminology — rank names, IUCN categories, units — appears in every
    # article. An unresolved one means a machine guess or an English word on 85,000
    # pages, so it blocks the run rather than shipping quietly.
    try:
        from resolve import Resolver
        _r = Resolver(a.lang, phrase_dir=str(HERE / "phrases"),
                      ledger_dir=str(HERE / "ledger"))
        _bad = _r.unresolved(critical_only=True)
        _r.close()
        if _bad and not a.allow_qa_fail:
            print(f"\nBLOCKED — {len(_bad)} critical term(s) unresolved in {a.lang}:")
            for t, c in _bad[:10]:
                print(f"    {c:<14} {t}")
            print(f"\nFill them in ledger/{a.lang}_terms.csv, or check:")
            print(f"    python resolve.py report --lang {a.lang}")
            sys.exit(1)
    except ImportError:
        pass

    domains = yaml.safe_load(open(HERE / "domains.yaml"))
    if a.domain not in domains:
        sys.exit(f"unknown domain. choices: {', '.join(domains)}")
    if not domains[a.domain].get("tested", False):
        print(f"\n!! domain '{a.domain}' has never been run against its live data source.")
        print("   Expect to debug its loader. species and galaxies are tested.\n")

    if a.domain != "species":
        src = HERE / f"data/raw/{a.domain}.jsonl"
        if not src.exists():
            run(["-m", f"sources.{domains[a.domain]['source']}", "--out", str(src)],
                f"1/8  building {a.domain} records")
        else:
            print(f">>> 1/8  {a.domain} records already built "
                  f"({sum(1 for _ in open(src))} items)")
        print(">>> 2/8  n/a    >>> 3/8  n/a")
        done = progress_for(a.lang, a.domain, HERE).sources
        if done:
            print(f"      {len(done)} already generated — continuing from there")
        allrecs = [json.loads(l) for l in open(src, encoding="utf-8") if l.strip()]
        allrecs = [r for r in allrecs
                   if (r.get("id") or r.get("name")) not in done]
        sel = allrecs[a.offset:a.offset + a.count]
        print(f">>> 4/8  taking the first {len(sel)} (sorted brightest/strongest first)")
        subset = HERE / f"data/raw/{a.domain}_{a.lang}_{a.offset}_{a.count}.jsonl"
        subset.write_text("\n".join(json.dumps(r, ensure_ascii=False, default=str)
                                     for r in sel) + "\n", encoding="utf-8")
        outdir = next_batch_dir(HERE / "output" / a.domain / a.lang, a.lang)
        run(["run.py", "--lang", a.lang, "--domain", a.domain, "--source", str(subset),
             "--out", str(outdir), "--id-offset", str(a.offset)]
            + (["--start-id", str(a.start_id)] if a.start_id else [])
            + (["--no-lock"] if a.no_lock else []), f"5/8  rendering {len(sel)} {a.domain} articles in {a.lang}")
        qa = subprocess.run([sys.executable, "qa_language.py", "--lang", a.lang,
                             "--xml", str(outdir / f"{a.lang}_batch_*.xml")], cwd=HERE)
        if qa.returncode != 0 and not a.allow_qa_fail:
            sys.exit("\nSTOPPING: output failed the language check. "
                     "Pass --allow-qa-fail to export it anyway.")
        files = sorted(outdir.glob(f"{a.lang}_batch_*.xml"))
        total, arts, cats, reds = write_links(outdir / f"manifest_{a.lang}.csv",
                                          outdir, a.lang)
        print(f"\n{'='*62}\n  {arts} articles in {outdir}\n{'='*62}")
        for f in files:
            print(f"    {f.name}")
        return

    traits = HERE / "data/traitdata"
    animals = HERE / "data/raw/animals.jsonl"

    if not traits.exists() or not any(traits.glob("*.rda")):
        run(["traitsource.py", "fetch"], "1/8  downloading trait databases")
    else:
        print(">>> 1/8  trait databases already present")

    if not animals.exists():
        run(["traitsource.py", "build", "--out", str(animals)], "2/8  building species records")
    else:
        print(f">>> 2/8  species records already built ({sum(1 for _ in open(animals))} species)")

    if a.enrich:
        run(["enrich_wikidata.py", "enrich", "--source", str(animals)],
            "3/8  fetching Wikidata photos and IUCN status")
    else:
        print(">>> 3/8  skipping Wikidata enrichment (pass --enrich to include photos)")

    print(f"\n>>> 4/8  selecting the {a.count} species with the most trait data")
    # Recover here as well as inside run.py: otherwise this run would re-pick
    # records that are already done and waste a whole pass before the recovery
    # inside run.py takes effect.
    done = progress_for(a.lang, "species", HERE).sources
    if done:
        print(f"      {len(done)} already generated — continuing from there")
    sel = pick_records(animals, a.count, balance=not a.no_balance,
                       offset=a.offset, done=done)
    subset = HERE / f"data/raw/{a.lang}_{a.offset}_{a.count}.jsonl"
    subset.write_text("\n".join(json.dumps(r, ensure_ascii=False, default=str)
                                for r in sel) + "\n", encoding="utf-8")
    from collections import Counter
    print("     ", dict(Counter((r.get("classification") or {}).get("class") for r in sel)))
    print("      with a photo:", sum(1 for r in sel if r.get("image")))

    outdir = next_batch_dir(HERE / "output" / a.lang, a.lang)
    run(["run.py", "--lang", a.lang, "--source", str(subset),
         "--title-mode", a.title_mode, "--out", str(outdir),
         "--id-offset", str(a.offset)]
        + (["--start-id", str(a.start_id)] if a.start_id else [])
        + (["--no-lock"] if a.no_lock else []),
        f"5/8  rendering {a.count} articles in {a.lang}")

    print()
    r = subprocess.run([sys.executable, "qa_language.py", "--lang", a.lang,
                        "--xml", str(outdir / f"{a.lang}_batch_*.xml")], cwd=HERE)
    if r.returncode != 0:
        print(">>> 6/8  language check FAILED")
        if not a.allow_qa_fail:
            print(f"\n{'='*62}")
            print("  STOPPING. The XML is in", outdir)
            print("  but it did NOT pass the language check, so it is not ready")
            print("  to import. Read the failures above.")
            print()
            print("  Usual cause: the phrase bank for this language is not filled")
            print("  in, so articles fall back to English. Check with:")
            print(f"      python make.py --list")
            print()
            print("  To export anyway (you accept the output is wrong):")
            print("      ... --allow-qa-fail")
            print(f"{'='*62}")
            sys.exit(1)
        print("    --allow-qa-fail set: continuing with output that FAILED the check")
    else:
        print(">>> 6/8  language check PASSED")

    files = sorted(outdir.glob(f"{a.lang}_batch_*.xml"))
    print(f"\n>>> 7/8  {len(files)} import file(s) of up to {cfg['chunk_size']} pages")

    total, arts, cats, reds = write_links(outdir / f"manifest_{a.lang}.csv",
                                          outdir, a.lang)
    print(f">>> 8/8  link lists written\n")
    print("=" * 62)
    bits = [f"{arts} articles"]
    if cats: bits.append(f"{cats} category pages")
    if reds: bits.append(f"{reds} redirects")
    print(f"  {' + '.join(bits)} = {total} pages")
    print(f"  in {outdir}")
    print("=" * 62)
    print("\nImport each file at Special:Import, in order, Interwiki prefix BLANK:")
    for f in files:
        print(f"    {f.name}")
    print(f"\nOr with pywikibot:")
    print(f"    python upload.py --xml \"{outdir}/{a.lang}_batch_*.xml\" --live")
    print(f"\nLinks:    {outdir}/{a.lang}_links.txt")
    print(f"Manifest: {outdir}/manifest_{a.lang}.csv")


if __name__ == "__main__":
    main()
