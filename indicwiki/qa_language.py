"""
qa_language.py — catch the failures that don't need a native speaker to spot.

You cannot verify meaning without someone who reads the language. You CAN verify,
mechanically and with no linguistic knowledge at all:

  1. Script purity  — a Telugu article containing Sinhala or Kannada characters is
     broken, full stop. This is the failure that shipped in the repo we looked at:
     `output/te/` held articles with Cyrillic, Sinhala and Tamil mixed in.
  2. Untranslated English — a Hindi article whose body is 100% Latin script is
     English wearing a Hindi title. Also shipped in that repo.
  3. Glossary drift — the same rank name rendered two different ways across a
     batch, which produces duplicate categories and inconsistent infoboxes.

Run this on generated XML before importing anything:

    python qa_language.py --lang te --xml out/te_batch_0001.xml
    python qa_language.py --lang ta --xml "out/ta_batch_*.xml" --fail-under 0.60

Exit code is non-zero if any gate fails, so it drops straight into CI or a Makefile.
"""
import argparse, glob, re, sys, unicodedata
import xml.etree.ElementTree as ET
from collections import Counter

NS = {"m": "http://www.mediawiki.org/xml/export-0.11/"}

# Unicode block prefix that unicodedata.name() reports for each target script.
SCRIPT = {
    "te": "TELUGU", "hi": "DEVANAGARI", "mr": "DEVANAGARI", "ta": "TAMIL",
    "bn": "BENGALI", "kn": "KANNADA", "gu": "GUJARATI", "en": "LATIN",
}

# Latin is always allowed: scientific names, family names and external URLs are
# Latin by design in every language. Everything else is contamination.
ALWAYS_OK = {"LATIN", "DIGIT", "SPACE", "COMMA", "FULL", "HYPHEN", "LEFT", "RIGHT"}


def strip_markup(t):
    """Remove wiki tables, refs, links and templates so we measure prose, not syntax."""
    t = re.sub(r"\{\|.*?\n\|\}", " ", t, flags=re.S)      # tables (infobox, taxonomy)
    t = re.sub(r"<ref.*?</ref>|<ref[^>]*/>", " ", t, flags=re.S)
    t = re.sub(r"\[\[File:[^\]]*\]\]", " ", t)
    t = re.sub(r"\[https?://\S+[^\]]*\]", " ", t)          # external links
    t = re.sub(r"\{\{[^}]*\}\}", " ", t)                   # template calls
    t = re.sub(r"\[\[Category:[^\]]*\]\]", " ", t)
    t = re.sub(r"^[=*].*$", " ", t, flags=re.M)            # headings, bullet lists
    return t


def script_profile(text):
    c = Counter()
    for ch in text:
        if ch.isalpha():
            c[unicodedata.name(ch, "UNKNOWN").split()[0]] += 1
    return c


def check_page(title, text, lang):
    want = SCRIPT[lang]
    prose = strip_markup(text)
    prof = script_profile(prose)
    total = sum(prof.values())
    if not total:
        return ["empty prose after markup stripping"], 0.0

    problems = []
    native = prof.get(want, 0)
    latin = prof.get("LATIN", 0)
    foreign = {k: v for k, v in prof.items()
               if k not in ALWAYS_OK and k != want and v > 0}

    if foreign:
        top = ", ".join(f"{k.title()}={v}" for k, v in
                        sorted(foreign.items(), key=lambda x: -x[1])[:4])
        problems.append(f"foreign script in body: {top}")

    ratio = native / total if lang != "en" else latin / total
    if lang != "en" and native == 0:
        problems.append(f"body is {latin / total:.0%} Latin with zero {want.title()} "
                        f"— this is English under a {lang} title")
    return problems, ratio


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lang", required=True, choices=sorted(SCRIPT))
    ap.add_argument("--xml", required=True, help="file or glob, e.g. 'out/te_batch_*.xml'")
    ap.add_argument("--fail-under", type=float, default=0.70,
                    help="min share of prose letters in the target script (default 0.70)")
    ap.add_argument("--show", type=int, default=8, help="max failing pages to print")
    a = ap.parse_args()

    files = sorted(glob.glob(a.xml))
    if not files:
        sys.exit(f"no files matched {a.xml}")

    n, failed, ratios, glossary = 0, [], [], Counter()
    redlinks, malformed = [], []
    for f in files:
        for p in ET.parse(f).getroot().findall("m:page", NS):
            title = p.find("m:title", NS).text
            text = p.find("m:revision/m:text", NS).text or ""
            # Redirects are one line of wiki syntax, not prose. Script-checking them
            # flags every single one as "not in the target language".
            if text.lstrip().upper().startswith("#REDIRECT"):
                continue
            # Category description pages are a one-line stub naming a Latin
            # taxon; script-checking them as prose flags every single one.
            if title.startswith("Category:"):
                linked = set(re.findall(r"\[\[:Category:([^|\]]+)", text))
                filed = set(re.findall(r"(?<!:)\[\[Category:([^\]]+)\]\]", text))
                if linked - filed:
                    redlinks.append((title, sorted(linked - filed)[:4]))
                continue
            probs, ratio = check_page(title, text, a.lang)
            n += 1
            ratios.append(ratio)
            if ratio < a.fail_under:
                probs.append(f"only {ratio:.0%} of prose is {SCRIPT[a.lang].title()} "
                             f"(threshold {a.fail_under:.0%})")
            if probs:
                failed.append((title, probs))
            for m in re.finditer(r"^\|\s*(.+?)\s*\|\|", text, re.M):
                glossary[m.group(1)] += 1
            # Every [[:Category:X|...]] link must point at a category the article
            # actually files itself under, or it is a red link on every page.
            linked = set(re.findall(r"\[\[:Category:([^|\]]+)", text))
            filed = set(re.findall(r"(?<!:)\[\[Category:([^\]]+)\]\]", text))
            red = linked - filed
            if red:
                redlinks.append((title, sorted(red)[:4]))
            for u in re.findall(r"\[(https?://\S+?)[\s\]]", text):
                if " " in u or u.endswith(("|", ",")):
                    malformed.append((title, u[:60]))

    avg = sum(ratios) / len(ratios) if ratios else 0
    print(f"pages checked        : {n} across {len(files)} file(s)")
    print(f"target script        : {SCRIPT[a.lang].title()}")
    print(f"mean script purity   : {avg:.0%}")
    print(f"pages failing        : {len(failed)}")
    for title, probs in failed[:a.show]:
        print(f"\n  {title}")
        for p in probs:
            print(f"    - {p}")
    if len(failed) > a.show:
        print(f"\n  ... and {len(failed) - a.show} more")

    if glossary:
        odd = [k for k, v in glossary.items() if v < max(glossary.values()) * 0.1]
        if odd:
            print(f"\nglossary terms appearing rarely (possible drift): {odd[:6]}")

    if redlinks:
        print(f"\nRED LINKS — {len(redlinks)} page(s) link to a category they do "
              f"not create:")
        for t, r_ in redlinks[:5]:
            print(f"    {t}: {r_}")
    if malformed:
        print(f"\nMALFORMED URLS — {len(malformed)}:")
        for t, u in malformed[:5]:
            print(f"    {t}: {u}")

    print()
    if redlinks or malformed:
        failed = failed or [("link check", ["see above"])]
    if failed:
        print("FAIL — do not import. These are mechanical faults, not style opinions.")
        sys.exit(1)
    print("PASS — no script contamination and no untranslated bodies.")
    print("Note: this proves the text is IN the language. It does not prove the text is")
    print("CORRECT. Only a speaker can tell you that.")


if __name__ == "__main__":
    main()
