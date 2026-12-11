"""
seed_phrases.py — fill a stub language without shredding the Jinja placeholders.

The problem: phrases/en.yaml holds 98 strings containing 106 Jinja expressions
({{ family }}, {% if iucn_label %} ...). Hand any of that to a translator or an MT
model as-is and the braces come back mangled, reordered into the middle of words,
or silently dropped — and a dropped {% endif %} takes the whole language down at
render time, not at translation time.

So: mask every Jinja expression to __N__ before translation, restore after, and
refuse to write the file if a single token went missing.

    # 1. export the work
    python seed_phrases.py export --lang ta
    #    -> drafts/ta_strings.csv   (masked text; give this to anyone or anything)

    # 2. fill the `translation` column, then bring it back
    python seed_phrases.py import --lang ta

    # 3. prove it renders before you trust it
    python seed_phrases.py check --lang ta

Backends for step 2 are your choice — a native speaker typing into the CSV,
IndicTrans2, Sarvam, whatever. This tool does not care, because it verifies the
result structurally instead of trusting the source.
"""
import argparse, csv, pathlib, re, sys, tempfile, os
import yaml

MASK = re.compile(r"\{\{.*?\}\}|\{%.*?%\}")
TOKEN = re.compile(r"__(\d+)__")

# Strings that should NOT be machine-translated: they are technical terms with
# established equivalents on the target-language Wikipedia. See the note in
# `export` about pulling these from Wikidata labels instead.
GLOSSARY_KEYS = ("terms.", "section_titles.")

SKIP_KEYS = ("lang", "lang_name", "status", "inherit")


def leaves(node, prefix=""):
    """Flatten nested YAML to (dotted.key[i], string) pairs."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield from leaves(v, f"{prefix}.{k}" if prefix else k)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from leaves(v, f"{prefix}[{i}]")
    elif isinstance(node, str):
        yield prefix, node


def set_leaf(root, dotted, value):
    """Write back into nested dict/list using the dotted[i] key form."""
    parts = re.findall(r"[^.\[\]]+|\[\d+\]", dotted)
    cur = root
    for i, p in enumerate(parts):
        last = i == len(parts) - 1
        if p.startswith("["):
            idx = int(p[1:-1])
            while len(cur) <= idx:
                cur.append("")
            if last:
                cur[idx] = value
            else:
                cur = cur[idx]
        else:
            nxt = parts[i + 1] if not last else None
            if last:
                cur[p] = value
            else:
                if p not in cur or not isinstance(cur[p], (dict, list)):
                    cur[p] = [] if (nxt and nxt.startswith("[")) else {}
                cur = cur[p]


def mask(text):
    """Replace each Jinja expression with __0__, __1__ ... Returns (masked, originals)."""
    originals = []

    def sub(m):
        originals.append(m.group(0))
        return f"__{len(originals) - 1}__"
    return MASK.sub(sub, text), originals


def unmask(masked, originals):
    """Restore. Raises if any token was lost, duplicated, or invented."""
    found = [int(n) for n in TOKEN.findall(masked)]
    expected = list(range(len(originals)))
    if sorted(found) != expected:
        missing = set(expected) - set(found)
        extra = [f for f in found if f not in expected]
        dup = [n for n in set(found) if found.count(n) > 1]
        raise ValueError(
            f"placeholder damage — missing {sorted(missing) or '-'}, "
            f"unknown {sorted(set(extra)) or '-'}, duplicated {sorted(dup) or '-'}")
    return TOKEN.sub(lambda m: originals[int(m.group(1))], masked)


def cmd_export(a):
    en = yaml.safe_load(open(f"{a.phrase_dir}/en.yaml", encoding="utf-8"))
    out = pathlib.Path(a.out or f"drafts/{a.lang}_strings.csv")
    out.parent.mkdir(parents=True, exist_ok=True)

    existing = {}
    p = pathlib.Path(f"{a.phrase_dir}/{a.lang}.yaml")
    if p.exists():
        cur = yaml.safe_load(open(p, encoding="utf-8")) or {}
        existing = {k: v for k, v in leaves(cur) if k.split(".")[0] not in SKIP_KEYS}

    n = 0
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["key", "kind", "english_masked", "translation", "placeholders", "note"])
        for key, text in leaves(en):
            if key.split(".")[0] in SKIP_KEYS:
                continue
            masked, orig = mask(text)
            kind = "GLOSSARY" if key.startswith(GLOSSARY_KEYS) else "prose"
            note = ("established term — copy from the target-language Wikipedia, "
                    "do not invent") if kind == "GLOSSARY" else ""
            w.writerow([key, kind, masked, existing.get(key, ""), " | ".join(orig), note])
            n += 1

    print(f"wrote {n} rows -> {out}")
    print()
    print("Rules for whoever fills the `translation` column:")
    print("  * Leave existing translations unchanged unless you intend to replace them.")
    print("  * For new or edited translations, every __0__, __1__ token must appear exactly once.")
    print("  * You MAY move them anywhere — Indic word order differs, that is expected.")
    print("  * Do not translate the tokens themselves, and do not add new ones.")
    print("  * ''double-quotes'' and '''triple''' are wiki italic/bold markup. Keep them.")
    print("  * GLOSSARY rows are technical terms. Look them up on the target-language")
    print("    Wikipedia rather than translating word by word.")
    print()
    print(f"Then: python seed_phrases.py import --lang {a.lang}")


def cmd_import(a):
    src = pathlib.Path(a.csv or f"drafts/{a.lang}_strings.csv")
    if not src.exists():
        sys.exit(f"no such file: {src} — run `export` first")

    dest = pathlib.Path(f"{a.phrase_dir}/{a.lang}.yaml")
    en = yaml.safe_load(pathlib.Path(f"{a.phrase_dir}/en.yaml").read_text(encoding="utf-8"))
    en_map = {k: v for k, v in leaves(en) if k.split(".")[0] not in SKIP_KEYS}
    tree = yaml.safe_load(dest.read_text(encoding="utf-8")) if dest.exists() else {}
    tree = tree or {}
    existing = dict(leaves(tree))
    bad, seen = [], set()
    changed = preserved = 0
    with src.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            key = row["key"]
            t = (row["translation"] or "").strip()
            if key not in en_map or key in seen:
                bad.append((key, "unknown or duplicate key"))
                continue
            seen.add(key)
            masked, originals = mask(en_map[key])
            if row["english_masked"] != masked or row["placeholders"] != " | ".join(originals):
                bad.append((key, "source phrase changed; export a fresh CSV"))
                continue
            old = existing.get(key, "")
            # Exported existing translations are raw Jinja, not masked MT input.
            # Keep them as-is, including intentional language-specific variants.
            # Blank cells must never erase an existing translation.
            if not t or (old.strip() and t == old.strip()):
                if old.strip():
                    preserved += 1
                continue
            try:
                if MASK.search(t):
                    raise ValueError("new or edited translation contains raw Jinja; use __N__ tokens")
                value = unmask(t, originals)
                if value != old:
                    set_leaf(tree, key, value)
                    changed += 1
                else:
                    preserved += 1
            except ValueError as e:
                bad.append((key, str(e)))

    if bad:
        print(f"REFUSING to write — {len(bad)} row(s) failed validation:\n")
        for k, e in bad[:15]:
            print(f"  {k}\n    {e}")
        print("\nFix those rows in the CSV and re-run import. Nothing was written.")
        sys.exit(1)

    final = dict(leaves(tree))
    blank = sum(not final.get(k, "").strip() for k in en_map)
    done = len(en_map) - blank
    tree["lang"] = a.lang
    tree["lang_name"] = a.lang_name or tree.get("lang_name") or a.lang
    if blank:
        tree["inherit"] = "en"
    elif tree.get("inherit") == "en":
        tree.pop("inherit")
    if blank or a.machine:
        tree["status"] = "MACHINE_DRAFT_NEEDS_REVIEW"
    else:
        tree.setdefault("status", "OK")

    # Write atomically so a failed write cannot truncate the existing bank.
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=dest.parent,
                                         prefix=dest.name + ".", delete=False) as fh:
            tmp = pathlib.Path(fh.name)
            yaml.safe_dump(tree, fh, allow_unicode=True, sort_keys=False, width=10**6)
        if dest.exists():
            os.chmod(tmp, dest.stat().st_mode & 0o777)
        os.replace(tmp, dest)
    finally:
        if tmp is not None and tmp.exists():
            tmp.unlink()
    print(f"wrote {dest} — {done}/{len(en_map)} strings localised")
    print(f"  {changed} new/updated, {preserved} existing rows preserved, {blank} missing")
    if blank:
        print("  Missing entries retain English inheritance; check rendering before generation.")
    print(f"\nNow verify: python seed_phrases.py check --lang {a.lang}")


def cmd_check(a):
    """Structural validation + a real render, so failures surface here not at scale."""
    sys.path.insert(0, str(pathlib.Path(__file__).parent))
    from render import load_phrases, render_article
    import json

    phrase_path = pathlib.Path(a.phrase_dir)
    ph = load_phrases(a.lang, domain=phrase_path.name, phrase_dir=str(phrase_path.parent))
    cfg = yaml.safe_load(open(a.config))
    problems = []

    en = yaml.safe_load(open(f"{a.phrase_dir}/en.yaml", encoding="utf-8"))
    en_map = dict(leaves(en))
    for key, text in leaves(ph):
        if key.split(".")[0] in SKIP_KEYS or key not in en_map:
            continue
        want = sorted(MASK.findall(en_map[key]))
        got = sorted(MASK.findall(text))
        if want != got:
            problems.append(f"{key}: expected {want}, got {got}")

    recs = [json.loads(l) for l in open(a.fixture, encoding="utf-8") if l.strip()]
    rendered, failed = 0, []
    for rec in recs:
        try:
            text, words = render_article(rec, ph, a.lang, cfg)
            rendered += 1
            if words < cfg.get("min_words", {}).get(a.lang, 200):
                failed.append(f"{rec['taxon_name']}: only {words} words")
        except Exception as e:
            failed.append(f"{rec['taxon_name']}: {type(e).__name__}: {e}")

    print(f"placeholder integrity : {'OK' if not problems else str(len(problems)) + ' MISMATCH'}")
    for p in problems[:10]:
        print(f"    {p}")
    print(f"render                : {rendered}/{len(recs)} articles built")
    for f in failed[:10]:
        print(f"    {f}")
    print(f"status                : {ph.get('status', 'OK')}")
    if not problems and not failed:
        print("\nSafe to generate. Have a native speaker read the rendered output "
              "before you import a full batch.")
    sys.exit(1 if (problems or failed) else 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["export", "import", "check"])
    ap.add_argument("--lang", required=True)
    ap.add_argument("--lang-name")
    ap.add_argument("--csv")
    ap.add_argument("--out")
    # Phrase banks live per domain (phrases/species/te.yaml). The old flat
    # default `phrases` stopped resolving when the galaxies bank was added, so
    # `export` died with FileNotFoundError on phrases/en.yaml.
    ap.add_argument("--domain", default="species",
                    help="which phrase bank: species, galaxies, ...")
    ap.add_argument("--phrase-dir",
                    help="default phrases/<domain>")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--fixture", default="fixtures/sample_taxa.jsonl")
    ap.add_argument("--machine", action="store_true",
                    help="mark the result as a machine draft even if 100%% filled")
    a = ap.parse_args()
    if not a.phrase_dir:
        a.phrase_dir = f"phrases/{a.domain}"
    {"export": cmd_export, "import": cmd_import, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    main()
