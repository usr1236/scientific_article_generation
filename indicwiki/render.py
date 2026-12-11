"""
render.py — one harvested record + one phrase bank -> one wikitext article.

Design notes that matter:

* Variant choice is seeded on (qid, lang, section), so re-running the pipeline
  produces byte-identical output. That makes diffs meaningful and re-imports safe.
* Nothing here invents a species-specific fact. Food and reproduction come from
  taxon-level statements in the phrase bank, keyed by class. Wikidata carries no
  diet or breeding data for the overwhelming majority of taxa, so the alternative
  would be fabrication at 85,000x scale.
* Page titles default to the Latin binomial in every language. It is unique by
  construction, which is what stops a bulk import from colliding on title.
"""
import hashlib, random, re, unicodedata
import facts as factmod
import diagram as diagmod
import yaml
from jinja2 import Environment, StrictUndefined

ENV = Environment(undefined=StrictUndefined, autoescape=False)


def _indef(word):
    """a/an, for the English build only. Indic phrase banks have no articles."""
    if not word:
        return "a"
    return ("an " if word[0].lower() in "aeiou" else "a ") + word


def _cap(s):
    """Capitalise the first letter without lower-casing the rest (keeps 'IUCN')."""
    return (s[0].upper() + s[1:]) if s else s


ENV.filters["indef"] = _indef
ENV.filters["cap"] = _cap

IUCN_CODES = {
    "extinct": "EX", "extinct in the wild": "EW", "critically endangered": "CR",
    "endangered": "EN", "endangered species": "EN", "vulnerable": "VU",
    "vulnerable species": "VU", "near threatened": "NT", "least concern": "LC",
    "data deficient": "DD", "not evaluated": "NE",
}
LADDER = ["kingdom", "phylum", "class", "order", "family", "subfamily", "genus"]


def deep_merge(base, over):
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        elif v not in (None, {}, []):
            out[k] = v
    return out


def load_phrases(lang, domain="species", phrase_dir="phrases"):
    """Phrase banks live at phrases/<domain>/<lang>.yaml so each domain has its
    own sections and vocabulary without touching any code."""
    p = yaml.safe_load(open(f"{phrase_dir}/{domain}/{lang}.yaml", encoding="utf-8"))
    if p.get("inherit"):
        p = deep_merge(load_phrases(p["inherit"], domain, phrase_dir), p)
    return p


def coverage(lang, domain="species", phrase_dir="phrases"):
    """Rough share of leaf strings actually localised, for the run report."""
    own = yaml.safe_load(open(f"{phrase_dir}/{domain}/{lang}.yaml", encoding="utf-8"))
    if not own.get("inherit"):
        return 1.0
    base = load_phrases(own["inherit"], domain, phrase_dir)

    def leaves(d):
        n = 0
        for v in (d or {}).values():
            n += leaves(v) if isinstance(v, dict) else (len(v) if isinstance(v, list) else 1)
        return n
    return min(1.0, leaves({k: v for k, v in own.items() if k not in ("lang", "lang_name", "inherit", "status")}) / max(1, leaves(base)))


def pick(options, qid, lang, section):
    seed = int(hashlib.sha1(f"{qid}|{lang}|{section}".encode()).hexdigest()[:12], 16)
    return random.Random(seed).choice(options)


def r(tpl, **ctx):
    return ENV.from_string(tpl).render(**ctx).strip()


_LEDGER_CACHE = {}


def _resolver(lang):
    """One cached Resolver per language, holding the whole lookup cascade:
    ledger -> Wikidata -> Wikipedia -> translate/transliterate -> unresolved.
    Falls back to the flat CSV if resolve.py is unavailable."""
    if lang not in _LEDGER_CACHE:
        try:
            from resolve import Resolver
            _LEDGER_CACHE[lang] = Resolver(lang)
        except Exception:
            _LEDGER_CACHE[lang] = None
    return _LEDGER_CACHE[lang]


def _ledger(lang):
    """Back-compat flat dict view, for callers that just want term -> value."""
    r = _resolver(lang)
    return r.ledger if r is not None else {}


def localise(term, lang, category="place"):
    """Resolve ONE value through the cascade. Never transliterates on the fly —
    that is what produced two spellings of 'Ambulacraria' and two pages in the
    pipeline we looked at. Scientific names never pass through here."""
    if not term or lang == "en":
        return term
    r = _resolver(lang)
    if r is None:
        return term
    return r.label(term, category)


def build_context(rec, ph, lang):
    cls = rec.get("classification") or {}
    sci = rec["taxon_name"]
    iucn_raw = (rec.get("iucn") or "").strip()
    # Accept BOTH a two-letter code ("EN") and a full label ("endangered").
    # Previously only labels matched, so enriched records silently lost their status.
    code = (iucn_raw.upper() if iucn_raw.upper() in IUCN_CODES.values()
            else IUCN_CODES.get(iucn_raw.lower()))
    group_en = rec.get("group_label", "animal")
    places = [localise(p, lang) for p in (rec.get("endemic_to") or [])]
    countries = [localise(c, lang, "country") for c in (rec.get("countries") or [])]
    # Family first, then class, then default. A family-level paragraph is shared
    # by a few hundred species instead of several thousand, which is the single
    # cheapest way to cut the identical-text share.
    traits = None
    for key in (cls.get("family"), cls.get("order"), cls.get("class"), cls.get("phylum")):
        if key and key in ph["traits"]:
            traits = ph["traits"][key]
            break
    traits = traits or ph["traits"]["default"]

    # Name policy. In English, the common name reads better. In every other
    # language we use the CURATED Wikidata label if one exists, and otherwise the
    # Latin binomial. We deliberately do not transliterate the English common
    # name: "purple frog" -> "పర్పుల్ ఫ్రాగ్" is not Telugu, it is English in
    # Telugu script, and at 30,000 articles that is a permanent quality problem.
    local = (rec.get("local_names") or {}).get(lang)
    display = (rec.get("common_name") or sci) if lang == "en" else (local or sci)

    return {
        "name": display,
        "has_local_name": bool(local) if lang != "en" else True,
        "sci": sci,
        "common": rec.get("common_name"),
        "group": ph["terms"].get("groups", {}).get(group_en, group_en),
        "group_en": group_en,
        "group_plural": ph["terms"].get("groups_plural", {}).get(group_en, group_en + "s"),
        "authority": _authority(rec.get("authority"), lang),
        "year": rec.get("described_year"),
        "iucn_code": code,
        "iucn_label": ph["terms"]["iucn"].get(code) if code else None,
        "places": places,
        "places_str": "، ".join(places) if lang == "ur" else ", ".join(places),
        "countries_str": ", ".join(countries),
        "f": _facts(rec),
        "trait_body": traits["body"],
        "trait_food": traits["food"],
        "trait_reproduction": traits["reproduction"],
        **{k: cls.get(k) for k in LADDER},
    }


def _authority(auth, lang):
    """Localise surnames inside 'Biju & Bossuyt, 2003', leaving the year alone."""
    if not auth or lang == "en":
        return auth
    out = auth
    for tok in re.findall(r"[A-Z][a-zA-Z\u00C0-\u024F.\'-]+", auth):
        loc = localise(tok, lang, "authority")
        if loc != tok:
            out = out.replace(tok, loc)
    return out


def _facts(rec):
    try:
        from facts import collect
        return collect(rec)
    except Exception:
        return {}


def taxon_link(name, lang, display=None, exists=None):
    """A clickable taxon link that can never be red.

    Points at the CATEGORY page, not a family article: category pages come into
    existence the moment an article is filed under them, so every one of these
    resolves. A link to [[Elephantidae]] would be red on all 15,000 pages,
    because no family articles are generated.

    Target stays Latin so it matches the category the articles are filed under;
    only the display text follows the language."""
    if not name:
        return name
    shown = display or sci_label(name, lang)
    # A category page exists only once some article is filed under it. Linking a
    # rank the registry never files under — Animalia, Chordata, the genus — would
    # put four red links on every one of 15,000 pages. Plain text instead.
    if exists is not None and name not in exists:
        return shown
    target = exists[name] if isinstance(exists, dict) else name
    return f"[[:Category:{target}|{shown}]]"


def sci_label(name, lang):
    """A Latin taxon name, optionally shown with its Telugu form.

    Only the ledger can supply that form — never generated at runtime, which is
    what produced two spellings of one name in the pipeline we looked at. With no
    ledger entry the name simply stays Latin, which is correct and safe."""
    if not name or lang == "en":
        return name
    r = _resolver(lang)
    loc = None
    if r is not None:
        loc, method = r.get(name.strip(), "taxon_family")
    return f"{name} ({loc})" if loc else name


def infobox(ctx, ph, rec, lang='en', exists=None):
    t = ph["terms"]
    rows = [f'{{| class="infobox biota" style="width:22em; float:right; clear:right; '
            f'margin:0 0 1em 1em; border:1px solid #a2a9b1; background:#f8f9fa; '
            f'padding:0; border-spacing:3px; font-size:90%; line-height:1.5;"',
            f'! colspan="2" style="text-align:center; font-size:125%; '
            f'background:#e3e9e3; border-bottom:1px solid #a2a9b1; padding:0.4em;" '
            f'| {ctx["name"]}']
    if rec.get("image"):
        rows.append(f'|-\n| colspan="2" style="text-align:center;" | [[File:{rec["image"]}|250px]]')
    if ctx["iucn_label"]:
        rows.append(f'|-\n! {t["conservation_status"]}\n| {ctx["iucn_label"]} ({ctx["iucn_code"]})')
    # Deliberately NOT the full ladder — that lives in the Classification section.
    # Repeating it here, in the diagram box and in the table gave three copies.
    for rank in ("family", "genus"):
        if ctx.get(rank):
            rows.append(f'|-\n! {t["ranks"][rank]}\n| '
                        f'{taxon_link(ctx[rank], lang, exists=exists)}')
    rows.append(f'|-\n! {t["binomial"]}\n| \'\'{ctx["sci"]}\'\'')
    if ctx["authority"]:
        rows.append(f'|-\n! {t["authority"]}\n| {ctx["authority"]}')
    rows.append("|}")
    return "\n".join(rows)


def filed_categories(ctx, rec, ph):
    """Exactly the taxon categories this article files itself under. Only these
    can be linked without creating a red link."""
    out = {}
    for tpl in ph.get("categories", []):
        for rank in LADDER:
            if "{{ " + rank + " }}" in tpl and ctx.get(rank):
                out[ctx[rank]] = ctx[rank]
        # the class is filed under its localised plural, e.g. "క్షీరదాలు"
        if "group_plural" in tpl and ctx.get("class") and ctx.get("group_plural"):
            out[ctx["class"]] = ctx["group_plural"]
    return out


def classification_table(ctx, ph, lang='en', exists=None):
    t = ph["terms"]
    rows = [f'{{| class="wikitable"', f'! {t["rank_header"]} !! {t["name_header"]}']
    for rank in LADDER:
        if ctx.get(rank):
            rows.append(f'|-\n| {t["ranks"][rank]} || '
                        f'{taxon_link(ctx[rank], lang, exists=exists)}')
    rows.append(f'|-\n| {t["ranks"]["species"]} || \'\'{ctx["sci"]}\'\'')
    rows.append("|}")
    return "\n".join(rows)


def dataset_refs(rec):
    """<ref> tags citing the trait datasets. These are the CC-BY attribution AND
    what gives {{Reflist}} something to print."""
    try:
        from traitsource import CITATIONS
    except Exception:
        return {}
    out = {}
    for key in (rec.get("sources") or []):
        if key in CITATIONS:
            text, url = CITATIONS[key]
            out[key] = f'<ref name="{key}">{text} [{url}]</ref>'
    return out


def source_list(rec):
    """Plain bullet references, for wikis with no Cite extension and no templates."""
    out = []
    try:
        from traitsource import cite_block
        out += cite_block(rec.get("sources") or [])
    except Exception:
        pass
    ids = rec.get("ids") or {}
    if ids.get("col"):
        out.append(f"* Catalogue of Life [https://www.catalogueoflife.org/data/taxon/{ids['col']}]")
    if ids.get("iucn"):
        out.append(f"* IUCN Red List [https://www.iucnredlist.org/species/{ids['iucn']}/0]")
    return out or ["* Data compiled from published trait databases; see Other websites."]


def external_links(rec, ph=None):
    """Labels from terms.links so they can be transliterated per language.
    URLs never change — that is where the pages actually live."""
    L = ((ph or {}).get("terms", {}).get("links") or {})

    def lab(key, default):
        return L.get(key, default)

    ids, out = rec.get("ids") or {}, []
    if ids.get("iucn"):
        out.append(f'* [https://www.iucnredlist.org/species/{ids["iucn"]}/0 {lab("iucn", "IUCN Red List")}]')
    if ids.get("gbif"):
        out.append(f'* [https://www.gbif.org/species/{ids["gbif"]} {lab("gbif", "GBIF")}]')
    if ids.get("col"):
        out.append(f'* [https://www.catalogueoflife.org/data/taxon/{ids["col"]} {lab("col", "Catalogue of Life")}]')
    if ids.get("inaturalist"):
        out.append(f'* [https://www.inaturalist.org/taxa/{ids["inaturalist"]} {lab("inaturalist", "iNaturalist")}]')
    if ids.get("eol"):
        out.append(f'* [https://eol.org/pages/{ids["eol"]} {lab("eol", "Encyclopedia of Life")}]')
    if (rec.get("domain") == "amphibians"):
        out.append(f'* [https://amphibiaweb.org/cgi/amphib_query?where-scientific_name={rec["taxon_name"].replace(" ", "+")} {lab("amphibiaweb", "AmphibiaWeb")}]')
    return out


def inline_refs(rec):
    ids, refs = rec.get("ids") or {}, []
    if ids.get("col"):
        refs.append(f'<ref name="col">[https://www.catalogueoflife.org/data/taxon/{ids["col"]} Catalogue of Life]</ref>')
    if ids.get("iucn"):
        refs.append(f'<ref name="iucn">[https://www.iucnredlist.org/species/{ids["iucn"]}/0 IUCN Red List]</ref>')
    if ids.get("gbif"):
        refs.append(f'<ref name="gbif">[https://www.gbif.org/species/{ids["gbif"]} GBIF]</ref>')
    return refs


def word_count(text):
    body = re.sub(r"\{\|.*?\n\|\}", " ", text, flags=re.S)
    body = re.sub(r"<ref.*?</ref>|\[\[File:[^\]]*\]\]|\{\{[^}]*\}\}|[=*'\[\]|]", " ", body)
    return len([w for w in body.split() if any(unicodedata.category(c)[0] == "L" for c in w)])


def fact_sentences(rec, ph, lang):
    """Sentences built from this species' own numbers, grouped by section.
    Returns {} when the record has no trait columns, so the generic text stands."""
    out = {"description": [], "food": [], "habitat": [], "reproduction": [],
           "_sources": {}}
    if "facts" not in ph:
        return out
    F = factmod.collect(rec.get("traits") or {})
    if not F:
        return out
    out["_sources"] = F.pop("_sources", {})
    T = ph.get("terms", {})

    def word(group, key, fallback=None):
        return (T.get(group) or {}).get(key, fallback or key)

    if F.get("diet"):
        d = F["diet"]
        d["top"] = word("diet", d["top"])
        d["others"] = [(word("diet", n), p) for n, p in d["others"]]
        out["_diet"] = d
    if F.get("foraging"):
        F["foraging"]["where"] = word("strata", F["foraging"]["where"])
    for grp, keys in (("size", [("mass_n", "mass_u", "mass")]),
                      ("breeding", [("gestation_n", "gestation_u", "gestation"),
                                    ("weaning_n", "weaning_u", "weaning"),
                                    ("longevity_n", "longevity_u", "longevity")])):
        blk = F.get(grp) or {}
        for n, u, dest in keys:
            if blk.get(n):
                blk[dest] = f"{blk[n]} {word('units', blk[u])}"
    if F.get("range", {}).get("habitat_word"):
        F["range"]["habitat_word"] = word("habitat_breadth", F["range"]["habitat_word"])
    if F.get("activity"):
        w = F["activity"]["when"]
        F["activity"]["when"] = (" ".join(word("activity", k) for k in w.split("+"))
                                 if "+" in w else word("activity", w))
    q, FB = rec.get("qid") or rec["taxon_name"], ph["facts"]

    def add(sec, key):
        if key in FB:
            out[sec].append(r(pick(FB[key], q, lang, key), f=F))

    d = F.get("diet")
    if d:
        add("food", "diet_type")
        if d["dtype"] == "omnivore":
            add("food", "diet_split")
        add("food", "diet_specialist" if d["specialist"]
            else "diet_generalist" if d["generalist"] else "diet_main")
        if d["others"]:
            add("food", "diet_others")
    if F.get("foraging"):
        add("food", "foraging")
    if F.get("activity"):
        add("food", "activity")

    sz = F.get("size") or {}
    if sz.get("mass_g"):
        add("description", "mass")
    if sz.get("length_mm"):
        add("description", "length")

    rg = F.get("range") or {}
    if rg.get("habitat_word"):
        add("habitat", "habitat_breadth")
    if rg.get("lat_span"):
        add("habitat", "latitude")
    if rg.get("home_km2"):
        add("habitat", "home_range")
    if rg.get("density"):
        add("habitat", "density")

    b = F.get("breeding") or {}
    # Mammals bear live young; only egg-layers get "eggs". Getting this wrong
    # produced "the tiger lays 2.6 eggs", which is how you lose reader trust.
    cls = (rec.get("classification") or {}).get("class") or ""
    live = cls in ("Mammalia",)
    if b.get("clutch_min") and b.get("clutch_max"):
        add("reproduction", "litter_range" if live else "clutch_range")
    elif b.get("clutch_one"):
        add("reproduction", "litter_one" if live else "clutch_one")
    if b.get("per_year") and live:
        add("reproduction", "per_year_live")
    for k, key in ((None if live else "per_year", "per_year"), ("offspring_mm", "offspring"),
                   ("maturity_y", "maturity"), ("gestation_d", "gestation"),
                   ("weaning_d", "weaning"), ("longevity_m", "longevity")):
        if k and b.get(k):
            add("reproduction", key)
    return out



def render_generic(rec, ph, lang, cfg, sections):
    """Render any non-species domain. Sections, and the facts that feed them, are
    driven entirely by the phrase bank — so a new domain needs no code here."""
    st = ph["section_titles"]
    q = rec.get("id") or rec.get("name")
    ctx = {k: v for k, v in rec.items() if not isinstance(v, (dict, list))}
    f = dict(rec.get("facts") or {})
    bw = (ph.get("terms", {}).get("brightness") or {}).get(f.get("brightness"))
    if bw:
        f["brightness_word"] = bw
    ctx["f"] = f
    ctx.update({k: v for k, v in (rec.get("fields") or {}).items()})

    parts = []
    if ph.get("infobox_fields"):
        rows = ['{| class="infobox" style="width:22em; float:right; clear:right; '
                'margin:0 0 1em 1em; border:1px solid #a2a9b1; background:#f8f9fa; '
                'border-spacing:3px; font-size:90%;"',
                f'! colspan="2" style="text-align:center; font-size:125%; '
                f'background:#e3e9e3; padding:0.4em;" | {ctx.get("name")}']
        if rec.get("image"):
            rows.append(f'|-\n| colspan="2" style="text-align:center;" '
                        f'| [[File:{rec["image"]}|250px]]')
        for key, label in ph["infobox_fields"].items():
            if ctx.get(key) not in (None, "", []):
                rows.append(f'|-\n! {label}\n| {ctx[key]}')
        rows.append("|}")
        parts.append("\n".join(rows))

    parts += ["", r(pick(ph["lead"], q, lang, "lead"), **ctx), ""]
    for key in sections:
        if key not in ph:
            continue
        pool = ph[key]
        if isinstance(pool, dict):                  # branched on a data value
            branch = ctx.get(pool.get("_on", ""), "default")
            pool = pool.get(branch) or pool.get("default") or []
        if not pool:
            continue
        try:
            body = r(pick(pool, q, lang, key), **ctx)
        except Exception:
            continue
        if body.strip():
            parts += [f"== {st[key]} ==", body, ""]

    parts += [f"== {st['references']} ==",
              "{{Reflist}}" if cfg.get("use_templates", True)
              else "\n".join(rec.get("sources_text") or ["* Catalogue data"]), ""]
    if rec.get("external"):
        parts += [f"== {st['other_websites']} ==", *rec["external"], ""]
    for c in (rec.get("categories") or [])[:8]:
        parts.append(f"[[Category:{c}]]")

    text = "\n".join(parts).replace("\n\n\n", "\n\n").strip() + "\n"
    return text, word_count(text)


def render_article(rec, ph, lang, cfg, known=None):
    ctx = build_context(rec, ph, lang)
    st = ph["section_titles"]
    bucket = rec.get("habitat_bucket") or cfg["default_habitat_bucket"]
    refs = inline_refs(rec)
    q = rec["qid"]

    lead = r(pick(ph["lead"], q, lang, "lead"), **ctx)
    if cfg.get("use_templates", True):
        dr = dataset_refs(rec)
        if refs:
            lead += refs[0]
        elif dr.get("taxonomy"):
            lead += dr["taxonomy"]

    fs = fact_sentences(rec, ph, lang)
    # Categories this article files itself under, PLUS every category the registry
    # already created in earlier batches. Without the second part an article can
    # only ever link to its own categories, and the wiki never becomes connected.
    linkable = filed_categories(ctx, rec, ph)
    if known:
        for rank in LADDER:
            v = ctx.get(rank)
            if v and v not in linkable and v in known:
                linkable[v] = v
    F = factmod.collect(rec.get("traits") or {})
    visual = ""
    if F.get("diet"):
        visual = diagmod.diet_table(F["diet"], ph)
    # The photo already sits inside the infobox; a second standalone thumb was
    # showing the same image twice on every page.
    parts = [infobox(ctx, ph, rec, lang, linkable), "", lead, ""]
    for key in ("description", "habitat", "food", "reproduction"):
        extra = " ".join(fs.get(key, []))
        # If we have real per-species numbers for this section, the generic
        # group-level paragraph is redundant AND slightly contradicts them
        # ("it eats almost only fish" followed by "birds in this group take
        # insects, seeds, fruit"). So data wins and the filler is dropped.
        # Cite the dataset that ACTUALLY supplied the numbers in this section.
        # Keying on the section name attached EltonTraits to reproduction figures
        # that came from PanTHERIA.
        dref = dataset_refs(rec)
        if extra:
            group = {"food": ("diet", "foraging", "activity"),
                     "reproduction": ("breeding",),
                     "habitat": ("range",),
                     "description": ("size",)}.get(key, ())
            prov = set()
            for g in group:
                prov.update((fs.get("_sources") or {}).get(g, []))
            for src in sorted(prov):
                if dref.get(src):
                    extra = extra.rstrip() + dref.pop(src)
        # Built from fs["_diet"], which has already been through the phrase
        # bank's terms.diet map. Using F["diet"] here printed the raw English
        # keys ("plants", "invertebrates") inside an otherwise Telugu table.
        if key == "food" and fs.get("_diet"):
            visual = diagmod.diet_table(fs["_diet"], ph)
        if key == "food" and visual:
            extra = (extra + "\n" + visual).strip()
        if extra and key == "food":
            # Real percentages replace the generic "what it eats" paragraph, which
            # would contradict them. A diet-NEUTRAL context sentence still follows.
            cls = (rec.get("classification") or {}).get("class") or "default"
            fc = ph.get("food_context", {})
            body = (extra + " " + fc.get(cls, fc.get("default", ""))).strip()
        elif extra:
            body = (extra + " " + r(pick(ph[key], q, lang, key), **ctx)).strip()
        else:
            body = r(pick(ph[key], q, lang, key), **ctx)
        parts += [f"== {st[key]} ==", body, ""]

    cons_pool = ph["conservation"].get(bucket) or ph["conservation"]["general"]
    cons = r(pick(cons_pool, q, lang, "conservation"), **ctx)
    if len(refs) > 1 and cfg.get("use_templates", True):
        cons += refs[1]
    parts += [f"== {st['conservation']} ==", cons, ""]

    parts += [f"== {st['classification']} ==",
              r(pick(ph["classification_intro"], q, lang, "cls"), **ctx), ""]
    # One table is enough. The bullet list repeated it verbatim, and the infobox
    # and diagram box already show the same ladder twice more.
    parts += [classification_table(ctx, ph, lang, linkable), ""]

    use_tpl = cfg.get("use_templates", True)
    if use_tpl and cfg.get("use_taxonbar", False) and q and str(q).startswith("Q"):
        parts += ["{{Taxonbar|from=" + str(q) + "}}", ""]
    parts += [f"== {st['references']} ==",
              "{{Reflist}}" if use_tpl else "\n".join(source_list(rec)), ""]
    ext = external_links(rec, ph)
    if ext:
        parts += [f"== {st['other_websites']} ==", *ext, ""]

    cats = []
    for tpl in ph["categories"]:
        try:
            val = r(tpl, **ctx)
        except Exception:
            continue
        if val and "None" not in val:
            cats.append(f"[[Category:{val}]]")
    if ctx["iucn_label"]:
        # Category names are reader-facing, so they follow the language. The one
        # exception is SciWiki Articles, which is the project's own tracking
        # category and is deliberately identical across every language.
        catfmt = (ph.get("terms", {}).get("categories") or {})
        iucn_cat = catfmt.get("iucn_status")
        cats.append(f"[[Category:{iucn_cat.format(status=ctx['iucn_label'])}]]"
                    if iucn_cat else
                    f"[[Category:IUCN Red List {ctx['iucn_code']} species]]")
    for p in (rec.get("endemic_to") or [])[:1]:
        fauna = (ph.get("terms", {}).get("categories") or {}).get("fauna_of")
        cats.append(f"[[Category:{fauna.format(place=p)}]]"
                    if fauna else f"[[Category:Fauna of {p}]]")
    cats.append("[[Category:SciWiki Articles]]")

    seen, uniq = set(), []
    for c in cats:
        if c not in seen:
            seen.add(c)
            uniq.append(c)
    parts += uniq[:8]

    text = "\n".join(parts).replace("\n\n\n", "\n\n").strip() + "\n"
    return text, word_count(text)


# sandbox.indicwiki.org is ONE wiki holding every language, unlike te.wikipedia
# and hi.wikipedia which are separate sites. So two languages generating the same
# Latin binomial as a title silently overwrite each other on import. Where a title
# is not already language-distinct, it gets the language's own name appended.
LANG_TAG = {"te": "తెలుగు", "hi": "हिन्दी", "ta": "தமிழ்", "bn": "বাংলা",
            "kn": "ಕನ್ನಡ", "gu": "ગુજરાતી", "mr": "मराठी", "en": None}


def disambiguate(title, rec, lang, policy="suffix"):
    """Make a title unique across languages on a shared wiki.

    Only applied when the title fell back to the scientific name — a real Telugu
    name like ఏనుగు is already distinct from the Hindi one, and tagging it would
    just be noise."""
    if policy == "none" or lang == "en":
        return title
    # The real test is whether the title came FROM the target language. A Latin
    # binomial and an English common name are both language-neutral fallbacks and
    # both collide; only a curated local name is genuinely distinct.
    if (rec.get("local_names") or {}).get(lang):
        return title
    tag = LANG_TAG.get(lang)
    if not tag:
        return title
    return f"{title} ({tag})" if policy == "suffix" else f"{lang}:{title}"


def page_title(rec, mode="sci", lang="en"):
    if mode == "bilingual":
        # English name first, local name in brackets: "Asian elephant (ఏనుగు)".
        # Falls back cleanly when either half is missing.
        eng = rec.get("common_name") or rec.get("taxon_name")
        loc = (rec.get("local_names") or {}).get(lang)
        if lang == "en" or not loc:
            return eng
        return f"{eng} ({loc})" if loc != eng else eng
    """sci   = Latin binomial (unique by construction, safe for 30,000 pages)
       local = the curated name in this language when one exists, else the binomial
       common= English common name when present"""
    if mode == "local":
        loc = (rec.get("local_names") or {}).get(lang)
        if loc:
            return loc
    if mode == "common" and rec.get("common_name"):
        return rec["common_name"]
    return rec["taxon_name"]


def redirect_titles(rec, mode="sci", lang="en"):
    """Every other name a reader might type. Each becomes a redirect."""
    main = page_title(rec, mode, lang)
    alts = [rec.get("taxon_name"), rec.get("common_name"),
            (rec.get("local_names") or {}).get(lang)]
    out, seen = [], {main.strip().lower()}
    for a in alts:
        if a and a.strip().lower() not in seen:
            seen.add(a.strip().lower())
            out.append(a)
    return out


def redirect_title(rec, mode="sci", lang="en"):
    r = redirect_titles(rec, mode, lang)
    return r[0] if r else None
