"""
split_batches.py — cut every batch file in half, into a new folder.

100 pages in one Special:Import can time out on shared hosting. This halves each
file without regenerating anything: te_batch_0001.xml becomes te_batch_0001a.xml
and te_batch_0001b.xml, roughly 50 pages each.

    python3 split_batches.py                       # every batch in this folder
    python3 split_batches.py --parts 4             # quarters instead of halves
    python3 split_batches.py --dir output/te/batch1 --out split

Order is preserved: 0001a, 0001b, 0002a, 0002b ... so importing them in filename
order gives exactly the same result as importing the originals.
"""
import argparse, pathlib, re, sys


def split_file(path, parts, outdir):
    text = path.read_text(encoding="utf-8")
    marker = "  <page>"
    if marker not in text:
        print(f"  skipped {path.name}: no <page> elements")
        return []
    head = text[:text.index(marker)]
    pages = re.findall(r"  <page>.*?  </page>\n", text, re.S)
    if not pages:
        print(f"  skipped {path.name}: could not read any pages")
        return []

    # ceil division, so 100 pages into 2 parts gives 50/50, and 101 gives 51/50
    size = -(-len(pages) // parts)
    letters = "abcdefghijklmnop"
    written = []
    for i in range(parts):
        chunk = pages[i * size:(i + 1) * size]
        if not chunk:
            continue
        name = f"{path.stem}{letters[i]}{path.suffix}"
        dest = outdir / name
        dest.write_text(head + "".join(chunk) + "</mediawiki>\n", encoding="utf-8")
        written.append((name, len(chunk)))
    return written


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default=".", help="folder holding the batch XML files")
    ap.add_argument("--out", default="split", help="folder to write the halves into")
    ap.add_argument("--parts", type=int, default=2, help="2 = halves, 4 = quarters")
    ap.add_argument("--pattern", default="*batch_*.xml")
    a = ap.parse_args()

    src = pathlib.Path(a.dir)
    files = sorted(f for f in src.glob(a.pattern)
                   if not re.search(r"[a-p]\.xml$", f.name))     # don't re-split output
    if not files:
        sys.exit(f"no files matching {a.pattern} in {src.resolve()}\n"
                 f"cd into the folder with the batch files, or pass --dir")

    outdir = src / a.out
    outdir.mkdir(exist_ok=True)

    total_in = total_out = 0
    for f in files:
        print(f"{f.name}")
        for name, n in split_file(f, a.parts, outdir):
            print(f"    -> {name}  ({n} pages)")
            total_out += n
        total_in += len(re.findall(r"  <page>", f.read_text(encoding="utf-8")))

    print(f"\n{total_in} pages in, {total_out} pages out"
          f"{'  — MISMATCH, do not import' if total_in != total_out else '  — nothing lost'}")
    print(f"written to {outdir.resolve()}")
    print("\nImport them in filename order (0001a, 0001b, 0002a ...). Same result as")
    print("importing the originals, just in smaller pieces.")


if __name__ == "__main__":
    main()
