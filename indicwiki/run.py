"""
run.py — orchestrator. Reads harvested JSONL, renders, writes chunked XML.

    python run.py --lang te --source fixtures/sample_taxa.jsonl --limit 5
    python run.py --lang te --source data/raw/amphibians.jsonl --limit 30000
    python run.py --all --source data/raw/amphibians.jsonl     # every language, correct block each

ID blocks are computed from config.yaml so two languages can never collide.
Anything that fails a QA gate is written to out/rejected_<lang>.csv and left OUT
of the XML, rather than silently shipped.
"""
import argparse, csv, json, pathlib, re, sys, datetime
import yaml
from registry import Registry, category_pages, LockBusy
from render import (load_phrases, render_article, page_title,
                    redirect_titles, disambiguate, coverage)
from xmlexport import ChunkedWriter

MIN_WORDS = 300


def blocks(cfg, domains=None):
    """Each language gets a contiguous range; each DOMAIN gets a slice of it, in
    the order listed in domains.yaml. So a page_id tells you both the language
    and the domain, and nothing can ever collide."""
    start, out = cfg["start_index"], {}
    for code, meta in cfg["languages"].items():
        lo, hi = start, start + meta["count"] - 1
        out[code] = (lo, hi)
        if domains:
            # Shares are PROPORTIONS, not absolute counts. Telugu has 30,000 and
            # Tamil 5,000, so the same domain gets a 15,000 slice in one and a
            # 2,500 slice in the other. Using absolute shares overflowed the
            # smaller languages and produced blocks that ran backwards.
            total_share = sum(d.get("share", 0) for d in domains.values()) or 1
            cur = lo
            for dname, dmeta in domains.items():
                n = max(1, round(meta["count"] * dmeta.get("share", 0) / total_share))
                out[(code, dname)] = (cur, min(cur + n - 1, hi))
                cur = min(cur + n, hi + 1)
        start += meta["count"]
    return out


def load_records(path, limit):
    recs = []
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        r = json.loads(line)
        if not (r.get("taxon_name") or r.get("name") or r.get("id")):
            continue
        recs.append(r)
        if limit and len(recs) >= limit:
            break
    return recs


def run_lang(lang, recs, cfg, outdir, title_mode, min_words, dry, domain='species',
             domains=None, id_offset=0, start_id=None, use_lock=True):
    b = blocks(cfg, domains)
    lo, hi = b.get((lang, domain)) or b[lang]
    ph = load_phrases(lang, domain)
    cov = coverage(lang, domain)
    status = ph.get("status", "OK")
    if status != "OK":
        print(f"  ! phrases/{lang}.yaml status={status}  localised≈{cov:.0%} "
              f"— untranslated keys fall back to English", file=sys.stderr)

    ts = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    w = ChunkedWriter(outdir, lang, cfg["site"], cfg["chunk_size"], ts,
                      cfg["contributor"], cfg["rev_id_offset"], domain=domain)
    rejects = open(pathlib.Path(outdir) / f"rejected_{lang}.csv", "w", newline="", encoding="utf-8")
    rw = csv.writer(rejects)
    rw.writerow(["qid", "title", "reason", "detail"])

    # Redirects consume ids too, so "skip N records" and "skip N ids" are not the
    # same number — 15 records produced 22 pages, and a second batch told to skip
    # 15 overlapped the first by 7. The next free id is therefore recorded on disk
    # and used in preference to any offset derived from the record count.
    # One registry per language+domain, holding every title and category ever
    # written and the next free id. This is what lets batch 7 link to batch 2,
    # and what makes --offset unnecessary.
    root = pathlib.Path(outdir).parent
    registry = Registry.load_or_rebuild(lang, domain, lo, root, block=(lo, hi))
    # One writer at a time per language+domain. Two concurrent runs load the
    # same next_id, hand out the same page ids, and the one that finishes last
    # overwrites the other's progress — so nothing looks wrong until import.
    #
    # Optional, because one-at-a-time is the normal way this is run and a lock
    # left behind by a hard kill would otherwise be one more thing to clear.
    # Off means the ids are yours to keep apart: run different LANGUAGES or
    # DOMAINS at once (separate blocks, separate progress files, safe) rather
    # than two runs of the same one.
    if use_lock:
        registry.lock()
    else:
        print(f"  (lock off: do not run another {lang}/{domain} at the same "
              f"time — both would hand out the same ids)")
    if start_id:
        # A start id outside this language+domain block silently produced nothing:
        # every page tripped the block limit and the run reported success with
        # zero articles. Refuse instead, and say what the valid range is.
        if not (lo <= start_id <= hi):
            raise SystemExit(
                f"--start-id {start_id} is outside the {lang}/{domain} block "
                f"({lo}-{hi}).\nChange start_index or the domain shares in "
                f"config.yaml / domains.yaml if you need a different range.")
        registry.next_id = start_id
    else:
        registry.next_id = max(registry.next_id, lo + id_offset)
    seen_titles, pid, ok, short, dup = set(), registry.next_id, 0, 0, 0
    for rec in recs:
        if pid > hi:
            print(f"  ! block exhausted at {hi}; {len(recs) - ok} records not written", file=sys.stderr)
            break
        if domain != "species":
            title = rec.get("name") or rec.get("id")
        else:
            title = page_title(rec, title_mode, lang)
        title = disambiguate(title, rec, lang, cfg.get("title_policy", "suffix"))
        key = title.strip().lower()
        # Skip anything an earlier run already produced, so reruns are safe and
        # no title or source record is ever duplicated across batches.
        src_key = rec.get("qid") or rec.get("taxon_name") or rec.get("id") or ""
        if registry.has_title(title) or (src_key and registry.done(src_key)):
            rw.writerow([rec.get("qid") or rec.get("id") or "", title,
                         "already_generated", "in an earlier batch"])
            dup += 1
            continue
        if key in seen_titles:
            rw.writerow([rec.get("qid") or rec.get("id") or "", title, "duplicate_title", ""])
            dup += 1
            continue
        try:
            if domain == "species":
                text, words = render_article(rec, ph, lang, cfg,
                                             known=registry.linkable_categories())
            else:
                from render import render_generic
                text, words = render_generic(rec, ph, lang, cfg,
                                             (domains or {}).get(domain, {}).get("sections", []))
        except Exception as e:
            rw.writerow([rec.get("qid") or rec.get("id") or "", title, "render_error", f"{type(e).__name__}: {e}"])
            continue
        if words < min_words:
            rw.writerow([rec.get("qid") or rec.get("id") or "", title, "under_min_words", words])
            short += 1
            continue
        seen_titles.add(key)
        used_cats = re.findall(r"(?<!:)\[\[Category:([^\]]+)\]\]", text)
        if not dry:
            w.add(title, pid, text, src_key, words)
        registry.add(title, src_key, used_cats)
        pid += 1
        ok += 1

        # A redirect from the other name, so either one finds the article.
        if domain == "species":
            alts = redirect_titles(rec, title_mode, lang)
            if lang != "en":
                # On a shared wiki the bare scientific name can only point at ONE
                # article, so it belongs to the English one. Other languages keep
                # only redirects a reader of that language would actually type.
                alts = [x for x in alts
                        if x not in (rec.get("taxon_name"), rec.get("common_name"))]
            for alt in alts:
                if alt.strip().lower() in seen_titles or pid > hi:
                    continue
                seen_titles.add(alt.strip().lower())
                if not dry:
                    w.add(alt, pid, f"#REDIRECT [[{title}]]\n",
                          rec.get("qid") or rec.get("id") or "", 0)
                pid += 1

    # Category description pages. Without these every [[:Category:X]] link is
    # red: filing an article under a category populates its member list but does
    # not create the page itself.
    # A category page the live wiki already has must not be written again —
    # re-importing it overwrites another language's description page.
    new_cats = [c for c in registry.categories
                if f"Category:{c}" not in registry.titles
                and f"Category:{c}" not in registry.wiki_titles]
    n_cat = 0
    if new_cats and not dry:
        for cat_title, cat_text in category_pages(new_cats, lang, ph):
            if pid > hi:
                break
            w.add(cat_title, pid, cat_text, "", 0)
            registry.titles.add(cat_title)
            pid += 1
            n_cat += 1

    files = w.close()
    rejects.close()
    registry.next_id = pid
    registry.save()
    registry.unlock()
    if ok or n_cat:
        print(f"  {lang}: {ok} articles + {n_cat} category pages, "
              f"ids {registry.next_id - ok - n_cat}-{pid - 1}, {len(files)} xml "
              f"file(s); rejected {short} short + {dup} duplicate/already-done")
    else:
        print(f"  {lang}: nothing written "
              f"({dup} already done, {short} too short, "
              f"{len(recs) - dup - short} other)")
        if pid > hi:
            print(f"    the {lang}/{domain} id block ({lo}-{hi}) is full")
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--source", required=True)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--out", default="out")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--title-mode", default="sci", choices=["sci", "common", "local", "bilingual"],
                    help="sci = Latin binomial (unique by construction; recommended)")
    ap.add_argument("--min-words", type=int, help="override the per-language floor in config.yaml")
    ap.add_argument("--dry-run", action="store_true", help="run QA gates, write no XML")
    ap.add_argument("--domain", default="species")
    ap.add_argument("--start-id", type=int,
                    help="force the first page id, ignoring saved progress")
    ap.add_argument("--id-offset", type=int, default=0,
                    help="start page ids this far into the block (for later batches)")
    ap.add_argument("--no-lock", action="store_true",
                    help="allow a second run of the same language+domain. "
                         "Only safe if you are keeping their ids apart yourself")
    a = ap.parse_args()

    cfg = yaml.safe_load(open(a.config))
    langs = list(cfg["languages"]) if a.all else [a.lang]
    if not langs or langs == [None]:
        sys.exit("pass --lang <code> or --all")

    domains = yaml.safe_load(open("domains.yaml")) if pathlib.Path("domains.yaml").exists() else None
    b = blocks(cfg, domains)
    print(f"ID blocks for domain '{a.domain}'")
    for c in cfg["languages"]:
        lo, hi = b.get((c, a.domain)) or b[c]
        mark = " <--" if c in langs else ""
        print(f"  {c:<3} {cfg['languages'][c]['name']:<15} {lo:>7}-{hi:<7}{mark}")
    print()

    recs = load_records(a.source, a.limit)
    print(f"loaded {len(recs)} records from {a.source}\n")
    try:
        total = sum(run_lang(l, recs, cfg, a.out, a.title_mode,
                             a.min_words
                             or cfg.get('min_words', {}).get(l, MIN_WORDS),
                             a.dry_run, a.domain, domains, a.id_offset,
                             a.start_id,
                             use_lock=cfg.get('lock_runs', True)
                             and not a.no_lock)
                     for l in langs)
    except LockBusy as e:
        # A clean message, not a traceback: being locked out is a normal thing
        # to happen, not a crash.
        sys.exit(f"\n{e}\n\nOr pass --no-lock if you are keeping the ids "
                 f"apart yourself.")
    print(f"\ntotal {total} pages -> {a.out}/")


if __name__ == "__main__":
    main()
