"""
polish_check.py — let an LLM polish articles, then prove it added no facts.

The workflow you asked for: template writes, LLM rewords and tightens, nothing new
is introduced. A prompt can ASK for that. This CHECKS it, which is different —
across 15,000 articles a model drifts, and "heavy for its order" quietly becomes
"the second-largest rodent in the world".

    python polish_check.py export --xml output/te/batch1/te_batch_0001.xml
    #   -> polish/te_batch_0001.csv   with the draft and the allowed facts

    # polish the `polished` column with any model, prompt:
    #   Improve the flow. You may add sentences that restate or explain what is
    #   already here. Do NOT add any fact, number, name or place that is not in
    #   the draft. Keep all wiki markup exactly as it is.

    python polish_check.py verify --csv polish/te_batch_0001.csv
    #   flags every number and proper noun that was not in the draft

    python polish_check.py apply --csv polish/te_batch_0001.csv \\
                                 --xml output/te/batch1/te_batch_0001.xml
    #   rebuilds the XML, keeping the ORIGINAL wherever a check failed

What it catches: invented numbers, dates, place names, species names, superlatives.
What it cannot catch: a wrong qualitative claim in the target language with no new
nouns in it. So this is a floor, not a guarantee — but it stops the damage that
actually accumulates.
"""
import argparse, csv, pathlib, re, sys
import xml.etree.ElementTree as ET

NS = {"m": "http://www.mediawiki.org/xml/export-0.11/"}

# Superlatives are the classic drift: a model reaches for "largest", "only",
# "most" because it reads well, and each one is an unsourced claim.
SUPERLATIVE = re.compile(
    r"\b(largest|smallest|biggest|heaviest|lightest|fastest|slowest|longest|"
    r"shortest|rarest|commonest|most|least|only|first|last|best|worst|unique|"
    r"endangered|extinct|famous|well-known|popular)\b", re.I)


def numbers(text):
    """Every number, ignoring wiki markup widths like 250px and 22em."""
    t = re.sub(r"\d+(px|em|%\|)", " ", text)
    return set(re.findall(r"\d+(?:[.,]\d+)?", t))


# Words that are capitalised because they start a sentence, not because they name
# anything. Without this list every reworded opening ("Its" -> "About") looked
# like an invented proper noun, and legitimate polishes were rejected.
SENTENCE_START = {
    "The", "This", "That", "These", "Those", "Its", "It", "They", "Their", "There",
    "About", "Around", "Adults", "Adult", "An", "And", "But", "For", "From", "How",
    "However", "In", "Like", "Most", "Much", "Many", "Nothing", "Other", "Records",
    "Scientists", "Some", "Species", "Such", "Surveys", "Together", "Very", "What",
    "When", "Where", "Which", "While", "With", "Within", "Young", "Because",
    "Before", "Both", "During", "Each", "Even", "Every", "Females", "Males",
    "Groups", "Individuals", "Populations", "Ranges", "Their", "Unlike", "Until",
}


def proper_nouns(text):
    """Capitalised Latin words that actually name something — species, places,
    people. Markup, URLs and sentence-opening words are excluded."""
    t = re.sub(r"\{\|.*?\|\}|<[^>]+>|\[\[[^\]]*\]\]|\{\{[^}]*\}\}|https?://\S+",
               " ", text, flags=re.S)
    t = re.sub(r"^[=*].*$", " ", t, flags=re.M)
    # drop the first word of every sentence AND every line
    t = re.sub(r"(?:(?<=[.!?])|(?<=\n)|^)\s*[A-Z][a-z]+", " ", t)
    return {w for w in re.findall(r"\b[A-Z][a-z]{2,}\b", t)
            if w not in SENTENCE_START}


# Negation markers per language. A polish that inserts or removes one of these
# flips a fact without touching any noun or number — "it eats meat" becomes "it
# does not eat meat" and every surface check passes. This is the single most
# dangerous edit a model can make, so count them and demand the count match.
NEGATION = {
    "en": ["not", "no ", "never", "cannot", "n't", "without", "rarely", "neither"],
    "te": ["లేదు", "కాదు", "లేని", "కాని", "ఎప్పుడూ", "లేకుండా"],
    "hi": ["नहीं", "ना ", "कभी नहीं", "बिना", "न "],
    "ta": ["இல்லை", "அல்ல", "இன்றி"],
    "bn": ["না", "নয়", "ছাড়া"],
    "kn": ["ಇಲ್ಲ", "ಅಲ್ಲ", "ಇಲ್ಲದೆ"],
    "gu": ["નથી", "નહીં", "વિના"],
    "mr": ["नाही", "नसून", "विना"],
}


def check(draft, polished, lang="en"):
    problems = []
    new_nums = numbers(polished) - numbers(draft)
    if new_nums:
        problems.append(f"new numbers: {sorted(new_nums)[:6]}")
    # Deletion matters as much as invention. A polish that quietly drops the
    # weight leaves a shorter, fluent, less informative article — and every
    # "did you add anything" check passes it.
    lost_nums = numbers(draft) - numbers(polished)
    if lost_nums:
        problems.append(f"DELETED numbers: {sorted(lost_nums)[:6]}")
    new_names = proper_nouns(polished) - proper_nouns(draft)
    if new_names:
        problems.append(f"new names: {sorted(new_names)[:6]}")
    lost_names = proper_nouns(draft) - proper_nouns(polished)
    if lost_names:
        problems.append(f"DELETED names: {sorted(lost_names)[:6]}")
    for marker in NEGATION.get(lang, NEGATION["en"]):
        a, b = draft.lower().count(marker), polished.lower().count(marker)
        if a != b:
            problems.append(f"negation changed: {marker!r} appears {a}x -> {b}x "
                            f"(this can reverse a fact)")
    new_sup = set(w.lower() for w in SUPERLATIVE.findall(polished)) - \
              set(w.lower() for w in SUPERLATIVE.findall(draft))
    if new_sup:
        problems.append(f"new superlatives: {sorted(new_sup)[:6]}")
    for tag in ("{{Reflist}}", "== "):
        if draft.count(tag) != polished.count(tag):
            problems.append(f"markup changed: {tag!r} "
                            f"{draft.count(tag)} -> {polished.count(tag)}")
    if len(polished.split()) < len(draft.split()) * 0.6:
        problems.append(f"lost {100 - round(100 * len(polished.split()) / max(1, len(draft.split())))}% "
                        f"of the words — polishing should not gut the article")
    return problems


def cmd_export(a):
    src = pathlib.Path(a.xml)
    root = ET.parse(src).getroot()
    out = pathlib.Path(a.out or f"polish/{src.stem}.csv")
    out.parent.mkdir(parents=True, exist_ok=True)

    n = 0
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["title", "draft", "polished", "verdict", "notes"])
        for p in root.findall("m:page", NS):
            text = p.find("m:revision/m:text", NS).text or ""
            if text.lstrip().upper().startswith("#REDIRECT"):
                continue
            w.writerow([p.find("m:title", NS).text, text, "", "", ""])
            n += 1
    print(f"wrote {n} drafts -> {out}\n")
    print("Fill the `polished` column. Prompt to use:\n")
    print("  Improve the flow and fix any awkward wording. You may add sentences")
    print("  that restate or explain what is already in the draft. Do NOT add any")
    print("  fact, number, name, place or superlative that is not already there.")
    print("  Keep all wiki markup (== headings ==, tables, refs) exactly as it is.\n")
    print(f"Then: python polish_check.py verify --csv {out}")


def cmd_verify(a):
    rows = list(csv.DictReader(open(a.csv, encoding="utf-8")))
    done = [r for r in rows if (r.get("polished") or "").strip()]
    if not done:
        sys.exit("no polished text filled in")

    failed = 0
    for r in rows:
        pol = (r.get("polished") or "").strip()
        if not pol:
            r["verdict"] = "skipped"
            continue
        probs = check(r["draft"], pol, a.lang)
        r["verdict"] = "REJECT" if probs else "ok"
        r["notes"] = " | ".join(probs)
        failed += bool(probs)

    with open(a.csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    print(f"checked {len(done)}   passed {len(done) - failed}   rejected {failed}")
    for r in rows:
        if r.get("verdict") == "REJECT":
            print(f"\n  {r['title']}")
            print(f"    {r['notes']}")
    print(f"\nRejected articles keep their ORIGINAL text when you run `apply`.")
    print("Nothing unverified reaches the wiki.")


def cmd_apply(a):
    rows = {r["title"]: r for r in csv.DictReader(open(a.csv, encoding="utf-8"))}
    src = pathlib.Path(a.xml)
    text = src.read_text(encoding="utf-8")
    head = text[:text.index("  <page>")]
    pages = re.findall(r"  <page>.*?  </page>\n", text, re.S)

    from xml.sax.saxutils import escape
    swapped = kept = 0
    out_pages = []
    for pg in pages:
        title = re.search(r"<title>(.*?)</title>", pg).group(1)
        r = rows.get(title)
        if r and r.get("verdict") == "ok" and (r.get("polished") or "").strip():
            body = r["polished"].strip() + "\n"
            pg = re.sub(r'(<text[^>]*>).*?(</text>)',
                        lambda m: f'<text bytes="{len(body.encode())}" '
                                  f'xml:space="preserve">{escape(body)}</text>',
                        pg, flags=re.S)
            swapped += 1
        else:
            kept += 1
        out_pages.append(pg)

    dest = pathlib.Path(a.out or src.with_name(src.stem + "_polished.xml"))
    dest.write_text(head + "".join(out_pages) + "</mediawiki>\n", encoding="utf-8")
    print(f"{swapped} polished, {kept} kept as generated -> {dest}")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["export", "verify", "apply"])
    ap.add_argument("--lang", default="en",
                    help="target language — picks the negation markers to watch")
    ap.add_argument("--xml")
    ap.add_argument("--csv")
    ap.add_argument("--out")
    a = ap.parse_args()
    if a.cmd == "export" and not a.xml:
        sys.exit("export needs --xml")
    if a.cmd in ("verify", "apply") and not a.csv:
        sys.exit(f"{a.cmd} needs --csv")
    {"export": cmd_export, "verify": cmd_verify, "apply": cmd_apply}[a.cmd](a)


if __name__ == "__main__":
    main()
