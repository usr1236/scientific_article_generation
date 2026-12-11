"""
review_phrases.py — back-translation review of a phrase bank, without a native speaker.

Do NOT ask a model "is this good Tamil?" — judging a low-resource language is the
direction models are weakest, and you get confident approval of wrong text. Ask it to
translate the Tamil back INTO English, which is the direction they are strongest, then
compare against the English you started from. Meaning drift shows up as divergence.

This catches: dropped clauses, inverted meaning, a translated term that came back as
something else entirely, and whole rows that were silently left in English.
This does NOT catch: fluent-but-unidiomatic phrasing, or a wrong technical term that
happens to round-trip cleanly. Those still need a speaker.

    # 1. export the target-language strings for back-translation
    python review_phrases.py export --lang ta
    #    -> review/ta_backtrans.csv

    # 2. fill `back_english` using ANY system other than the one that made the
    #    translation — a different model, a different API, a different provider.
    #    Using the same one just reproduces its own errors and scores them as fine.

    # 3. score the round trip
    python review_phrases.py score --lang ta

Backend-agnostic on purpose: it verifies the result structurally instead of trusting
whatever produced it.
"""
import argparse, csv, difflib, pathlib, re, sys
import yaml

MASK = re.compile(r"\{\{.*?\}\}|\{%.*?%\}")
SKIP_KEYS = ("lang", "lang_name", "status", "inherit")
STOP = set("a an the of in on at to and or is are was were be been it its this that "
           "for with as by from has have had not no its their they them".split())


def leaves(node, prefix=""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from leaves(v, f"{prefix}.{k}" if prefix else k)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from leaves(v, f"{prefix}[{i}]")
    elif isinstance(node, str):
        yield prefix, node


def strip_jinja(s):
    return MASK.sub(" ", s)


def content_words(s):
    return {w for w in re.findall(r"[a-z]+", s.lower()) if w not in STOP and len(w) > 2}


def similarity(a, b):
    """Blend token recall with sequence ratio. Neither alone is reliable here."""
    A, B = content_words(a), content_words(b)
    recall = len(A & B) / len(A) if A else 0.0
    seq = difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()
    return 0.7 * recall + 0.3 * seq


def cmd_export(a):
    en = dict(leaves(yaml.safe_load(open(f"{a.phrase_dir}/en.yaml", encoding="utf-8"))))
    tgt = dict(leaves(yaml.safe_load(open(f"{a.phrase_dir}/{a.lang}.yaml", encoding="utf-8"))))
    out = pathlib.Path(a.out or f"review/{a.lang}_backtrans.csv")
    out.parent.mkdir(parents=True, exist_ok=True)

    n = 0
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["key", "original_english", "target_text", "back_english", "note"])
        for key, text in tgt.items():
            if key.split(".")[0] in SKIP_KEYS or key not in en:
                continue
            w.writerow([key, strip_jinja(en[key]).strip(), text, "", ""])
            n += 1

    print(f"wrote {n} rows -> {out}\n")
    print("Fill `back_english` by translating `target_text` back into English.")
    print("Use a DIFFERENT system than the one that produced the translation —")
    print("the same one will reproduce its own errors and score them as correct.")
    print(f"\nThen: python review_phrases.py score --lang {a.lang}")


def cmd_score(a):
    src = pathlib.Path(a.csv or f"review/{a.lang}_backtrans.csv")
    if not src.exists():
        sys.exit(f"no such file: {src} — run `export` first")

    rows, blank = [], 0
    for r in csv.DictReader(open(src, encoding="utf-8")):
        back = (r["back_english"] or "").strip()
        if not back:
            blank += 1
            continue
        rows.append((r["key"], r["original_english"], r["target_text"], back,
                     similarity(r["original_english"], back)))
    if not rows:
        sys.exit("no back_english filled in — nothing to score")

    rows.sort(key=lambda x: x[4])
    bad = [r for r in rows if r[4] < a.threshold]
    mean = sum(r[4] for r in rows) / len(rows)

    print(f"rows scored     : {len(rows)}" + (f"  ({blank} blank, skipped)" if blank else ""))
    print(f"mean similarity : {mean:.2f}")
    print(f"below {a.threshold:.2f}      : {len(bad)}\n")

    for key, orig, tgt, back, s in rows[:a.show]:
        flag = "FLAG" if s < a.threshold else "ok  "
        print(f"[{flag}] {s:.2f}  {key}")
        print(f"        was : {orig[:100]}")
        print(f"        back: {back[:100]}")
        if s < a.threshold:
            missing = sorted(content_words(orig) - content_words(back))[:6]
            if missing:
                print(f"        lost: {', '.join(missing)}")
        print()

    print("Scores are a ranking, not a verdict. Low scores are worth a human look;")
    print("high scores are not proof of correctness — a fluent mistranslation can")
    print("round-trip cleanly. This narrows what a speaker has to read, it does not")
    print("replace one.")
    sys.exit(1 if bad else 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["export", "score"])
    ap.add_argument("--lang", required=True)
    ap.add_argument("--csv")
    ap.add_argument("--out")
    ap.add_argument("--phrase-dir", default="phrases")
    ap.add_argument("--threshold", type=float, default=0.55)
    ap.add_argument("--show", type=int, default=10)
    a = ap.parse_args()
    {"export": cmd_export, "score": cmd_score}[a.cmd](a)


if __name__ == "__main__":
    main()
