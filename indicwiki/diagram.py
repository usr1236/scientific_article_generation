"""
diagram.py — guarantee every article has at least one visual.

Wikidata's image field (P18) covers maybe a third of species. Commons has nothing
for the rest. So a photo cannot be promised for all 85,000 articles.

What CAN be promised is a diagram, because it is drawn from the data the article
already contains: the classification ladder, the conservation status, and the diet
breakdown where trait data exists. Pure SVG, no dependencies, no licensing
question — you generated it, so you own it.

Three ways to get it onto the page, cheapest first:

  inline   embed the SVG markup directly in the wikitext. Zero uploads. Needs
           $wgAllowImageTag or an SVG-permitting extension — check your sandbox.
  table    render the same information as a styled wikitable. Always works on any
           MediaWiki, no config, no upload. This is the safe default.
  upload   write real .svg files and upload them with pywikibot alongside the
           article. Best looking, but it doubles your upload count — 85,000 pages
           becomes 170,000 operations. Only worth it if the wiki is public-facing.

    python diagram.py --demo            # write a sample SVG to inspect
"""
import argparse, html, pathlib

LADDER = ["kingdom", "phylum", "class", "order", "family", "subfamily", "genus"]

IUCN_COLOR = {
    "EX": "#000000", "EW": "#542344", "CR": "#d81e05", "EN": "#fc7f3f",
    "VU": "#f9e814", "NT": "#cce226", "LC": "#60c659", "DD": "#d1d1c6", "NE": "#ffffff",
}
IUCN_ORDER = ["EX", "EW", "CR", "EN", "VU", "NT", "LC", "DD", "NE"]


def classification_svg(ctx, width=300):
    """Vertical ladder: each rank a box, narrowing toward the species."""
    rows = [(r, ctx.get(r)) for r in LADDER if ctx.get(r)]
    rows.append(("species", ctx.get("sci")))
    h = 34 * len(rows) + 20
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{h}" '
           f'viewBox="0 0 {width} {h}" role="img">']
    for i, (rank, name) in enumerate(rows):
        inset = i * 8
        y = 10 + i * 34
        w = width - 20 - inset * 2
        shade = 92 - i * 6
        out.append(
            f'<rect x="{10 + inset}" y="{y}" width="{w}" height="26" rx="4" '
            f'fill="hsl(150,35%,{shade}%)" stroke="#7a8c7a" stroke-width="1"/>'
            f'<text x="{16 + inset}" y="{y + 18}" font-family="sans-serif" '
            f'font-size="11" fill="#33413a">{html.escape(str(rank))}</text>'
            f'<text x="{width - 16}" y="{y + 18}" text-anchor="end" '
            f'font-family="sans-serif" font-size="12" font-style="italic" '
            f'fill="#1d2b24">{html.escape(str(name))}</text>')
    out.append("</svg>")
    return "".join(out)


def status_svg(code, width=300):
    """The standard IUCN status bar, with the species' category marked."""
    if code not in IUCN_COLOR:
        return ""
    cell = (width - 20) / len(IUCN_ORDER)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="52" '
           f'viewBox="0 0 {width} 52" role="img">']
    for i, c in enumerate(IUCN_ORDER):
        x = 10 + i * cell
        on = c == code
        out.append(
            f'<rect x="{x:.1f}" y="14" width="{cell - 2:.1f}" height="{22 if on else 14}" '
            f'fill="{IUCN_COLOR[c]}" stroke="{"#111" if on else "#999"}" '
            f'stroke-width="{2 if on else 0.5}"/>'
            f'<text x="{x + cell / 2 - 1:.1f}" y="{48 if on else 44}" text-anchor="middle" '
            f'font-family="sans-serif" font-size="{10 if on else 8}" '
            f'font-weight="{"bold" if on else "normal"}" fill="#333">{c}</text>')
    out.append("</svg>")
    return "".join(out)


def diet_svg(diet, width=300):
    """Horizontal bar of the diet breakdown. Only drawn when we have percentages."""
    if not diet:
        return ""
    parts = [(diet["top"], diet["top_pct"])] + [(n, round(p)) for n, p in diet["others"]]
    total = sum(p for _, p in parts)
    if total <= 0:
        return ""
    colors = ["#5b8c5a", "#a3b565", "#d9c47a", "#c98f5a"]
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="60" '
           f'viewBox="0 0 {width} 60" role="img">']
    x = 10.0
    span = width - 20
    for i, (name, pct) in enumerate(parts[:4]):
        w = span * pct / max(total, 100)
        out.append(f'<rect x="{x:.1f}" y="10" width="{max(w,1):.1f}" height="20" '
                   f'fill="{colors[i % len(colors)]}"/>')
        if w > 34:
            out.append(f'<text x="{x + w/2:.1f}" y="24" text-anchor="middle" '
                       f'font-family="sans-serif" font-size="10" fill="#fff">{pct}%</text>')
        out.append(f'<text x="{x:.1f}" y="46" font-family="sans-serif" font-size="9" '
                   f'fill="#444">{html.escape(name[:14])}</text>')
        x += w
    out.append("</svg>")
    return "".join(out)


def diet_table(diet, ph=None):
    """Just the diet breakdown, shown inside the Food section where it belongs.
    Headers come from the phrase bank — they were hardcoded English before, which
    put 'Food / Share' in the middle of a Telugu article."""
    T = ((ph or {}).get("terms", {}).get("table") or {})
    parts = [(diet["top"], diet["top_pct"])] + [(n, round(p)) for n, p in diet["others"]]
    rows = ['{| class="wikitable" style="font-size:90%; border:1px solid #a2a9b1;"',
            f'! {T.get("food", "Food")} !! {T.get("share", "Share")}']
    for name, pct in parts[:4]:
        bar = "&#9608;" * max(1, round(pct / 10))
        rows.append(f"|-\n| {name} || {bar} {pct}%")
    rows.append("|}")
    return "\n".join(rows)


def as_wikitable(ctx, diet=None):
    """Fallback that works on ANY MediaWiki with no configuration and no upload."""
    rows = ['{| class="wikitable" style="float:right; clear:right; margin:0 0 1em 1em; '
            'font-size:90%; width:20em;"',
            '! colspan="2" | Classification']
    for r in LADDER:
        if ctx.get(r):
            rows.append(f"|-\n| {r.title()} || {ctx[r]}")
    rows.append(f"|-\n| Species || ''{ctx.get('sci')}''")
    if ctx.get("iucn_code"):
        c = ctx["iucn_code"]
        rows.append(f'|-\n! colspan="2" style="background:{IUCN_COLOR[c]};" | '
                    f'IUCN: {ctx.get("iucn_label") or c} ({c})')
    if diet:
        parts = [(diet["top"], diet["top_pct"])] + [(n, round(p)) for n, p in diet["others"]]
        rows.append('|-\n! colspan="2" | Diet')
        for name, pct in parts[:4]:
            bar = "&#9608;" * max(1, round(pct / 10))
            rows.append(f"|-\n| {name} || {bar} {pct}%")
    rows.append("|}")
    return "\n".join(rows)


def build(ctx, diet=None, mode="table", filename=None):
    """Return (wikitext_to_insert, svg_bytes_or_None)."""
    if mode == "table":
        return as_wikitable(ctx, diet), None
    svg = ("<div style=\"float:right; clear:right; margin:0 0 1em 1em;\">"
           + classification_svg(ctx)
           + status_svg(ctx.get("iucn_code") or "")
           + diet_svg(diet) + "</div>")
    if mode == "inline":
        return svg, None
    return (f"[[File:{filename}|thumb|right|300px|Classification of "
            f"{ctx.get('sci')}]]"), svg.encode("utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--out", default="out/diagram_demo.svg")
    a = ap.parse_args()
    if a.demo:
        ctx = {"kingdom": "Animalia", "phylum": "Chordata", "class": "Aves",
               "order": "Accipitriformes", "family": "Pandionidae",
               "genus": "Pandion", "sci": "Pandion haliaetus", "iucn_code": "LC",
               "iucn_label": "of least concern"}
        diet = {"top": "fish", "top_pct": 100, "others": [], "specialist": True,
                "generalist": False}
        p = pathlib.Path(a.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="300" height="380">'
                     '<g>' + classification_svg(ctx) + '</g>'
                     '<g transform="translate(0,290)">' + status_svg("LC") + '</g>'
                     '</svg>', encoding="utf-8")
        print(f"wrote {p}")
        print("\nwikitable fallback:\n")
        print(as_wikitable(ctx, diet))


if __name__ == "__main__":
    main()
