"""
verify_semantics.py — catch meaning changes that surface checks cannot see.

polish_check.py counts numbers, names and negation markers. That catches invented
facts, deleted facts and flipped negations. It cannot catch a sentence whose
meaning changed with no new tokens at all — "mainly eats fish" becoming "mainly
eats small fish", or a Telugu verb losing its object.

The only mechanical way to see that is to translate the output BACK to English and
compare it with the English the article was built from. Meaning drift shows up as
divergence. You are only asking a model to translate INTO English, which is the
direction every model is strongest.

    python verify_semantics.py export --xml output/te/batch1/te_batch_0001.xml \\
                                      --english output/en/batch1/en_batch_0001.xml
    #   -> semantics/te_batch_0001.csv

    # fill `back_english` by translating `target_text` back to English, with a
    # DIFFERENT system than produced the Telugu. The same one reproduces its own
    # errors and scores them as correct.

    python verify_semantics.py score --csv semantics/te_batch_0001.csv

What it catches: dropped clauses, inverted meaning, a fact that became a different
fact, whole sections left untranslated.
What it cannot catch: a fluent mistranslation that round-trips cleanly, and —
importantly — an invented fact that was ALREADY in the English. Round-tripping
proves the translation is faithful, not that the source was true. Facts are
guaranteed upstream, by the data, or not at all.
"""
import argparse, csv, difflib, pathlib, re, sys
import xml.etree.ElementTree as ET

NS = {"m": "http://www.mediawiki.org/xml/export-0.11/"}
STOP = set("a an the of in on at to and or is are was were be been it its this that "
           "for with as by from has have had not no their they them about around "
           "which while when where there here also more most some such than then"
           .split())


def strip(t):
    t = re.sub(r"\{\|.*?\n\|\}", " ", t, flags=re.S)
    t = re.sub(r"<ref.*?</ref>|<ref[^>]*/>", " ", t, flags=re.S)
    t = re.sub(r"\[\[File:[^\]]*\]\]|\[\[Category:[^\]]*\]\]", " ", t)
    t = re.sub(r"\[https?://\S+[^\]]*\]|\{\{[^}]*\}\}", " ", t)
    t = re.sub(r"^[=*].*$", " ", t, flags=re.M)
    return re.sub(r"\s+", " ", t.replace("'''", "").replace("''", "")).strip()


def sections(xml_path):
    """title -> {section heading: body} so we compare like with like."""
    out = {}
    for p in ET.parse(xml_path).getroot().findall("m:page", NS):
        text = p.find("m:revision/m:text", NS).text or ""
        if text.lstrip().upper().startswith("#REDIRECT"):
            continue
        secs, cur = {}, "lead"
        for line in text.split("\n"):
            m = re.match(r"^==\s*(.+?)\s*==$", line)
            if m:
                cur = m.group(1)
                secs[cur] = []
            else:
                secs.setdefault(cur, []).append(line)
        out[p.find("m:title", NS).text] = {k: strip("\n".join(v))
                                           for k, v in secs.items()}
    return out


def content_words(s):
    return {w for w in re.findall(r"[a-z]+", s.lower())
            if w not in STOP and len(w) > 2}


def similarity(a, b):
    A, B = content_words(a), content_words(b)
    if not A:
        return 1.0 if not B else 0.0
    recall = len(A & B) / len(A)
    seq = difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()
    return round(0.7 * recall + 0.3 * seq, 3)


def cmd_export(a):
    tgt = sections(a.xml)
    eng = sections(a.english) if a.english else {}
    out = pathlib.Path(a.out or f"semantics/{pathlib.Path(a.xml).stem}.csv")
    out.parent.mkdir(parents=True, exist_ok=True)

    # Titles differ between languages (bilingual mode), so match on position.
    eng_list = list(eng.values())
    n = 0
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["title", "section", "english_source", "target_text",
                    "back_english", "score", "verdict"])
        for i, (title, secs) in enumerate(tgt.items()):
            esecs = eng_list[i] if i < len(eng_list) else {}
            ekeys = list(esecs)
            for j, (sec, body) in enumerate(secs.items()):
                if not body or len(body.split()) < 8:
                    continue
                src = esecs.get(ekeys[j]) if j < len(ekeys) else ""
                w.writerow([title, sec, src, body, "", "", ""])
                n += 1
    print(f"wrote {n} section pairs -> {out}\n")
    print("Fill `back_english`: translate each `target_text` back into English.")
    print("Use a DIFFERENT system than the one that produced it.\n")
    print(f"Then: python verify_semantics.py score --csv {out}")


def cmd_score(a):
    rows = list(csv.DictReader(open(a.csv, encoding="utf-8")))
    done = [r for r in rows if (r.get("back_english") or "").strip()
            and (r.get("english_source") or "").strip()]
    if not done:
        sys.exit("fill both english_source and back_english first")

    for r in rows:
        back, src = (r.get("back_english") or "").strip(), (r.get("english_source") or "").strip()
        if not (back and src):
            r["verdict"] = "skipped"
            continue
        s = similarity(src, back)
        r["score"] = s
        r["verdict"] = "REVIEW" if s < a.threshold else "ok"

    with open(a.csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    flagged = [r for r in rows if r.get("verdict") == "REVIEW"]
    scored = [r for r in rows if r.get("score")]
    mean = sum(float(r["score"]) for r in scored) / max(1, len(scored))
    print(f"sections scored : {len(scored)}")
    print(f"mean similarity : {mean:.2f}")
    print(f"below {a.threshold:.2f}      : {len(flagged)}\n")
    for r in sorted(flagged, key=lambda x: float(x["score"]))[:a.show]:
        print(f"  [{r['score']}] {r['title']} / {r['section']}")
        print(f"      was : {r['english_source'][:110]}")
        print(f"      back: {r['back_english'][:110]}")
        missing = sorted(content_words(r["english_source"]) -
                         content_words(r["back_english"]))[:6]
        if missing:
            print(f"      lost: {', '.join(missing)}")
        print()
    print("Low scores are worth a human look. High scores are NOT proof: a fluent")
    print("mistranslation can round-trip cleanly, and a faithful translation of a")
    print("wrong English sentence scores perfectly. This narrows the search.")
    sys.exit(1 if flagged else 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["export", "score"])
    ap.add_argument("--xml", help="the target-language XML")
    ap.add_argument("--english", help="the same articles generated in English")
    ap.add_argument("--csv")
    ap.add_argument("--out")
    ap.add_argument("--threshold", type=float, default=0.55)
    ap.add_argument("--show", type=int, default=10)
    a = ap.parse_args()
    if a.cmd == "export" and not a.xml:
        sys.exit("export needs --xml")
    if a.cmd == "score" and not a.csv:
        sys.exit("score needs --csv")
    {"export": cmd_export, "score": cmd_score}[a.cmd](a)


if __name__ == "__main__":
    main()
