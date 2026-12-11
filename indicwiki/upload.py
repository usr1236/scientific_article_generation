"""
upload.py — push generated batches to IndicWiki with pywikibot.

Reads the SAME XML files that run.py produced, so everything qa_language.py and
the render gates approved is exactly what goes on the wiki. Nothing is re-rendered
here, and no article can reach the wiki without having passed through the XML step.

    python upload.py --xml "out/te_batch_*.xml"                 # dry run, prints only
    python upload.py --xml "out/te_batch_*.xml" --live --limit 10
    python upload.py --xml "out/te_batch_*.xml" --live          # the real thing

Dry run is the default on purpose. --live is required to write anything.

Why not just loop over pywikibot.Page like the Vidwan script does: at 85,000 pages
that version calls page.exists() 85,000 times on every restart, has no resume, and
dies completely on the first API hiccup. This keeps a local log so a restart costs
nothing, retries with backoff, and can be stopped and resumed at any point.
"""
import argparse, glob, pathlib, sys, time
import xml.etree.ElementTree as ET

NS = {"m": "http://www.mediawiki.org/xml/export-0.11/"}


def load_pages(pattern):
    files = sorted(glob.glob(pattern))
    if not files:
        sys.exit(f"no files matched {pattern}")
    out = []
    for f in files:
        for p in ET.parse(f).getroot().findall("m:page", NS):
            out.append((p.find("m:title", NS).text,
                        p.find("m:revision/m:text", NS).text or "",
                        p.find("m:revision/m:comment", NS).text or "Bot: generated article"))
    return files, out


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--xml", required=True, help="file or glob of generated batches")
    ap.add_argument("--live", action="store_true", help="actually write (default is dry run)")
    ap.add_argument("--limit", type=int, help="stop after N pages — always use this first")
    ap.add_argument("--delay", type=float, default=1.0,
                    help="seconds between saves (default 1.0; do not set 0 on shared hosting)")
    ap.add_argument("--overwrite", action="store_true",
                    help="replace pages that already exist (default: skip them)")
    ap.add_argument("--state", default="out/uploaded.log",
                    help="local record of what went up, for resume")
    ap.add_argument("--family", default="indicwiki")
    ap.add_argument("--code", default="en")
    ap.add_argument("--summary", help="override the edit summary")
    a = ap.parse_args()

    files, pages = load_pages(a.xml)
    state = pathlib.Path(a.state)
    state.parent.mkdir(parents=True, exist_ok=True)
    done = set(state.read_text(encoding="utf-8").splitlines()) if state.exists() else set()

    todo = [p for p in pages if p[0] not in done]
    if a.limit:
        todo = todo[:a.limit]

    print(f"source     : {len(files)} file(s), {len(pages)} pages")
    print(f"already up : {len(done)} (from {state})")
    print(f"to upload  : {len(todo)}")
    print(f"mode       : {'LIVE' if a.live else 'DRY RUN — nothing will be written'}")
    print(f"delay      : {a.delay}s between saves")
    if todo and a.delay:
        print(f"est. time  : {len(todo) * a.delay / 60:.0f} min at this delay")
    print()

    if not a.live:
        for t, text, _ in todo[:5]:
            print(f"  would create: {t}  ({len(text)} bytes)")
        if len(todo) > 5:
            print(f"  ... and {len(todo) - 5} more")
        print("\nAdd --live to write. Do a --limit 10 run first and look at the pages.")
        return

    import pywikibot
    # Shared hosting will not thank you for put_throttle = 0 across 85,000 saves.
    # We pace with --delay instead so the rate is explicit and tunable.
    pywikibot.config.maxlag = 30
    pywikibot.config.put_throttle = 0
    site = pywikibot.Site(a.code, a.family)
    site.login()
    print(f"logged in as {site.username()} on {site}\n")

    created = skipped = failed = 0
    log = open(state, "a", encoding="utf-8")
    t0 = time.time()

    for i, (title, text, comment) in enumerate(todo, 1):
        try:
            page = pywikibot.Page(site, title)
            if page.exists() and not a.overwrite:
                skipped += 1
                log.write(title + "\n")
                log.flush()
                continue

            page.text = text
            for attempt in range(3):
                try:
                    page.save(summary=a.summary or comment, botflag=True, minor=False)
                    break
                except Exception as e:
                    if attempt == 2:
                        raise
                    wait = 5 * (attempt + 1)
                    print(f"  ! {type(e).__name__} on {title} — retry in {wait}s")
                    time.sleep(wait)

            created += 1
            log.write(title + "\n")
            log.flush()
            if i % 25 == 0 or i == len(todo):
                rate = i / max(1e-9, time.time() - t0)
                left = (len(todo) - i) / rate / 60
                print(f"  {i}/{len(todo)}  created={created} skipped={skipped} "
                      f"failed={failed}  ~{left:.0f} min left")
            time.sleep(a.delay)

        except KeyboardInterrupt:
            print("\ninterrupted — progress saved, rerun the same command to resume")
            break
        except Exception as e:
            failed += 1
            print(f"  FAILED {title}: {type(e).__name__}: {e}")

    log.close()
    print(f"\ncreated {created}, skipped {skipped} (already existed), failed {failed}")
    print(f"resume state in {state} — rerunning skips everything already done")


if __name__ == "__main__":
    main()
