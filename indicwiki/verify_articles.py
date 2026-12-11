"""
verify_articles.py — LLM check on a covering sample, not on every article.

Checking 30,000 articles is pointless: they are recombinations of ~98 strings, so
you would ask the same questions thousands of times. But phrase-bank review alone
misses a real class of bug that only appears AFTER rendering — two sentences that
are each fine but contradict once combined, prose disagreeing with the infobox, or
agreement errors that surface only for certain data ("a amphibian").

So: build a pairwise covering set. Every pair of sentence variants and every pair
of present/absent data flags appears at least once. For the current phrase bank
that is ~15-40 articles instead of 41,472 — combination bugs live in pairs, so this
catches nearly what exhaustive checking would.

    python verify_articles.py sample --lang te --source data/raw/amphibians.jsonl
    #   -> verify/te_sample.csv  — one row per article, with the check columns blank

    # hand the `article` column to an LLM with the questions in CHECKS below,
    # fill y/n per column, then:
    python verify_articles.py score --lang te

Ask NARROW questions. "Is this good Telugu?" gets you a confident yes. "Does any
sentence contradict any other sentence?" gets you something usable. And note the
model cannot verify facts — it does not know these species either.
"""
import argparse, csv, itertools, json, pathlib, random, sys
import yaml

CHECKS = {
    "self_contradiction": "Does any sentence contradict any other sentence in the article?",
    "infobox_mismatch": "Does the prose state anything that disagrees with the infobox table?",
    "grammar": "Are there grammatical errors — wrong gender, number, or case agreement?",
    "truncated": "Does any sentence read as incomplete or cut off mid-thought?",
    "wrong_language": "Is any sentence in a language other than the target language?",
}
FLAGS = ["common_name", "authority", "described_year", "image", "iucn", "endemic_to"]


def shape(rec):
    return tuple(1 if rec.get(f) else 0 for f in FLAGS)


def observed_profile(rec, ph, lang, cfg):
    """Which variant each slot ACTUALLY got. Variants are chosen by hashing the
    species id, so we cannot pick a combination — we can only render a record and
    see what came out. So: profile the pool, then greedily choose records whose
    profiles between them cover every pair."""
    from render import pick
    q = rec["qid"]
    prof = []
    for key, tag in (("lead", "lead"), ("description", "description"),
                     ("habitat", "habitat"), ("food", "food"),
                     ("reproduction", "reproduction"),
                     ("classification_intro", "cls")):
        prof.append(ph[key].index(pick(ph[key], q, lang, tag)))
    bucket = rec.get("habitat_bucket") or cfg["default_habitat_bucket"]
    pool = ph["conservation"].get(bucket) or ph["conservation"]["general"]
    prof.append(pool.index(pick(pool, q, lang, "conservation")))
    return tuple(prof) + shape(rec)


def covering_sample(records, ph, lang, cfg, cap=300):
    """Greedy all-pairs cover using profiles we actually observed."""
    profiles = [(r, observed_profile(r, ph, lang, cfg)) for r in records]
    n = len(profiles[0][1])
    need = set()
    for _, pr in profiles:
        for i in range(n):
            for j in range(i + 1, n):
                need.add(((i, pr[i]), (j, pr[j])))
    reachable = len(need)

    chosen, used = [], set()
    while need and len(chosen) < cap:
        best, best_new = None, set()
        for r, pr in profiles:
            if r["qid"] in used:
                continue
            new = {((i, pr[i]), (j, pr[j]))
                   for i in range(n) for j in range(i + 1, n)} & need
            if len(new) > len(best_new):
                best, best_new = (r, pr), new
        if not best or not best_new:
            break
        chosen.append(best[0])
        used.add(best[0]["qid"])
        need -= best_new
    return chosen, reachable, len(need)

def cmd_sample(a):
    sys.path.insert(0, str(pathlib.Path(__file__).parent))
    from render import load_phrases, render_article

    cfg = yaml.safe_load(open(a.config))
    ph = load_phrases(a.lang)
    recs = [json.loads(l) for l in open(a.source, encoding="utf-8") if l.strip()]
    chosen, reachable, uncovered = covering_sample(recs, ph, a.lang, cfg)
    out = pathlib.Path(a.out or f"verify/{a.lang}_sample.csv")
    out.parent.mkdir(parents=True, exist_ok=True)

    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["qid", "title", "words", "article", *CHECKS, "notes"])
        for r in chosen:
            text, words = render_article(r, ph, a.lang, cfg)
            w.writerow([r["qid"], r["taxon_name"], words, text, *[""] * len(CHECKS), ""])

    print(f"record set        : {len(recs)} records")
    print(f"variant pairs present here : {reachable}")
    print(f"covering sample   : {len(chosen)} articles "
          f"({len(chosen)/max(1,len(recs)):.1%} of records), "
          f"covering {reachable - uncovered}/{reachable} pairs")
    print(f"wrote             : {out}\n")
    print("Give each `article` to an LLM and ask ONLY these, answering y or n:\n")
    for k, q in CHECKS.items():
        print(f"  {k:20} {q}")
    print("\nDo NOT ask whether the facts are correct — the model does not know these")
    print("species and will guess. Facts are guaranteed by the data, not by review.")
    print(f"\nThen: python verify_articles.py score --lang {a.lang}")


def cmd_score(a):
    src = pathlib.Path(a.csv or f"verify/{a.lang}_sample.csv")
    if not src.exists():
        sys.exit(f"no such file: {src} — run `sample` first")
    rows = [r for r in csv.DictReader(open(src, encoding="utf-8"))
            if any((r.get(c) or "").strip() for c in CHECKS)]
    if not rows:
        sys.exit("no verdicts filled in — nothing to score")

    counts = {c: 0 for c in CHECKS}
    flagged = []
    for r in rows:
        hits = [c for c in CHECKS if (r.get(c) or "").strip().lower().startswith("y")]
        for c in hits:
            counts[c] += 1
        if hits:
            flagged.append((r["title"], hits, (r.get("notes") or "").strip()))

    print(f"articles reviewed : {len(rows)}")
    print(f"articles flagged  : {len(flagged)}\n")
    for c, n in sorted(counts.items(), key=lambda x: -x[1]):
        bar = "#" * min(40, n)
        print(f"  {c:20} {n:>4}  {bar}")
    print()
    for title, hits, note in flagged[:12]:
        print(f"  {title}: {', '.join(hits)}")
        if note:
            print(f"      {note[:150]}")

    print()
    if flagged:
        print("Each flag traces back to a phrase-bank row. Fix the YAML, regenerate,")
        print("re-sample — one edit repairs every article that shares that sentence.")
        sys.exit(1)
    print("PASS — no combination faults found in the covering sample.")
    print("This says the sentences fit together. It does NOT say the language is")
    print("natural or the terminology is right. That still needs a speaker.")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["sample", "score"])
    ap.add_argument("--lang", required=True)
    ap.add_argument("--source", default="fixtures/sample_taxa.jsonl")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--csv")
    ap.add_argument("--out")
    a = ap.parse_args()
    {"sample": cmd_sample, "score": cmd_score}[a.cmd](a)


if __name__ == "__main__":
    main()
