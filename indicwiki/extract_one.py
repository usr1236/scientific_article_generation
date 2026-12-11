"""
extract_one.py — pull single articles out of a batch file, for testing.

Importing 100 pages to check whether one of them looks right is a slow way to
find out. This writes one-page XML files you can import on their own.

    python extract_one.py --xml output/te/batch1/te_batch_0001.xml --first
    python extract_one.py --xml output/te/batch1/te_batch_0001.xml --title "ఏనుగు"
    python extract_one.py --xml output/te/batch1/te_batch_0001.xml --n 3
    python extract_one.py --xml output/te/batch1/te_batch_0001.xml --list
"""
import argparse, pathlib, re, sys


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--xml", required=True)
    ap.add_argument("--title", help="exact page title to pull out")
    ap.add_argument("--first", action="store_true", help="just the first page")
    ap.add_argument("--n", type=int, help="pull the first N pages, one file each")
    ap.add_argument("--list", action="store_true", help="show what is in the file")
    ap.add_argument("--out", default="test_pages")
    a = ap.parse_args()

    src = pathlib.Path(a.xml)
    if not src.exists():
        sys.exit(f"no such file: {src}")
    text = src.read_text(encoding="utf-8")
    head = text[:text.index("  <page>")]
    pages = re.findall(r"  <page>.*?  </page>\n", text, re.S)

    def title_of(pg):
        return re.search(r"<title>(.*?)</title>", pg).group(1)

    if a.list:
        print(f"{len(pages)} pages in {src.name}\n")
        for i, pg in enumerate(pages, 1):
            kind = " (redirect)" if "#REDIRECT" in pg else ""
            print(f"  {i:>3}. {title_of(pg)}{kind}")
        return

    if a.title:
        sel = [p for p in pages if title_of(p) == a.title]
        if not sel:
            print(f"no page titled {a.title!r}. Run with --list to see the titles.")
            close = [title_of(p) for p in pages if a.title.lower() in title_of(p).lower()]
            if close:
                print("did you mean:", ", ".join(close[:5]))
            sys.exit(1)
    elif a.n:
        sel = pages[:a.n]
    else:
        sel = pages[:1]

    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for pg in sel:
        t = title_of(pg)
        f = out / f"{t.replace(' ', '_').replace('/', '-')}.xml"
        f.write_text(head + pg + "</mediawiki>\n", encoding="utf-8")
        words = len(re.sub(r"<[^>]+>", " ", pg).split())
        print(f"wrote {f}   ({words} words)")

    print(f"\nImport one of these at Special:Import to test before doing the whole batch.")


if __name__ == "__main__":
    main()
