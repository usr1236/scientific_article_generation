"""
facts.py — sentences built from NUMBERS, so they differ for every species.

The complaint this answers: with a fixed phrase bank, the Food section reads
identically for every frog. That is honest but dull.

The fix is not more template variants and not an LLM. It is per-species DATA. A
diet breakdown of 70% invertebrates / 20% fruit / 10% seeds produces a different
sentence from 100% fish, because the numbers are different. Nothing is invented —
every number below comes from a column in EltonTraits, AmphiBIO or PanTHERIA.

Each function returns a list of sentence *keys and slots*, not finished prose, so
the wording still lives in the per-language phrase bank and stays translatable.
A fact with no data returns nothing, and the section falls back to the generic
taxon-level sentence.
"""

# Which dataset each column actually comes from. Without this, reproduction
# numbers read from PanTHERIA were being cited to EltonTraits — a citation error
# that would have propagated into all 85,000 articles in every language.
COLUMN_SOURCE = {
    # EltonTraits: diet percentages, foraging stratum, body mass
    **{k: "elton" for k in (
        "Diet.Inv", "Diet.Vend", "Diet.Vect", "Diet.Vfish", "Diet.Scav",
        "Diet.Fruit", "Diet.Nect", "Diet.Seed", "Diet.PlantO", "Diet.Vunk",
        "ForStrat.watbelowsurf", "ForStrat.wataroundsurf", "ForStrat.ground",
        "ForStrat.understory", "ForStrat.midhigh", "ForStrat.canopy",
        "ForStrat.aerial", "BodyMass.Value", "Activity.Nocturnal",
        "Activity.Crepuscular", "Activity.Diurnal", "Noc", "Crepuscular", "Diu")},
    # PanTHERIA: mammal life history, range and density
    **{k: "pantheria" for k in (
        "AdultBodyMass_g", "AdultHeadBodyLen_mm", "LitterSize", "LittersPerYear",
        "GestationLen_d", "WeaningAge_d", "MaxLongevity_m", "HomeRange_km2",
        "HabitatBreadth", "GR_MinLat_dd", "GR_MaxLat_dd", "GR_Area_km2",
        "PopulationDensity_n.km2", "ActivityCycle", "DispersalAge_d")},
    # AmphiBIO: amphibian clutch and offspring
    **{k: "amphibio" for k in (
        "Litter_size_min_n", "Litter_size_max_n", "Reproductive_output_y",
        "Offspring_size_min_mm", "Age_at_maturity_min_y", "Body_mass_g",
        "Body_size_mm")},
}


def sources_used(rec, keys):
    """Which datasets actually supplied values for these columns."""
    out = set()
    for k in keys:
        v = rec.get(k)
        try:
            if v is not None and float(v) == float(v) and k in COLUMN_SOURCE:
                out.add(COLUMN_SOURCE[k])
        except (TypeError, ValueError):
            pass
    return out


DIET_KEYS = {
    "Diet.Inv": "invertebrates", "Diet.Vend": "endotherms",
    "Diet.Vect": "ectotherms", "Diet.Vfish": "fish",
    "Diet.Scav": "carrion", "Diet.Fruit": "fruit", "Diet.Nect": "nectar",
    "Diet.Seed": "seeds", "Diet.PlantO": "plants",
}
PLANT = {"Diet.Fruit", "Diet.Nect", "Diet.Seed", "Diet.PlantO"}
ANIMAL = {"Diet.Inv", "Diet.Vend", "Diet.Vect", "Diet.Vfish", "Diet.Vunk", "Diet.Scav"}
STRATA = {
    "ForStrat.watbelowsurf": "underwater", "ForStrat.wataroundsurf": "watersurface",
    "ForStrat.ground": "ground", "ForStrat.understory": "understory",
    "ForStrat.midhigh": "midtree", "ForStrat.canopy": "canopy",
    "ForStrat.aerial": "aerial",
}


def _pct(rec, key):
    v = rec.get(key)
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if v == v else None          # drop NaN


def diet_facts(rec, main_at=50, also_at=15):
    """Rank diet categories. Returns (dominant, [secondary]) with percentages."""
    parts = [(DIET_KEYS[k], _pct(rec, k)) for k in DIET_KEYS if _pct(rec, k)]
    if not parts:
        return None
    parts.sort(key=lambda x: -x[1])
    plant = sum(_pct(rec, k) or 0 for k in PLANT)
    animal = sum(_pct(rec, k) or 0 for k in ANIMAL)
    total = plant + animal or 1
    if plant / total >= 0.8:
        dtype, dword = "herbivore", "plants"
    elif animal / total >= 0.8:
        dtype, dword = "carnivore", "other animals"
    else:
        dtype, dword = "omnivore", "both plants and animals"
    top, top_pct = parts[0]
    others = [(n, p) for n, p in parts[1:] if p >= also_at]
    return {
        "dtype": dtype, "dword": dword,
        "plant_pct": round(100 * plant / total), "animal_pct": round(100 * animal / total),
        "top": top, "top_pct": round(top_pct),
        "specialist": top_pct >= 90,                 # "almost all" must mean it
        "generalist": top_pct < main_at,             # no category dominates
        "others": others[:2],
    }


def foraging_fact(rec, at=40):
    best = max(((STRATA[k], _pct(rec, k)) for k in STRATA if _pct(rec, k)),
               key=lambda x: x[1], default=None)
    return {"where": best[0], "pct": round(best[1])} if best and best[1] >= at else None


def human_mass(g):
    """Scale AND return the unit as a key, so Telugu does not read '2.9 tonnes'."""
    if g >= 1_000_000:
        return (f"{g/1_000_000:.1f}", "tonnes")
    if g >= 1000:
        return (f"{g/1000:,.0f}", "kg")
    return (f"{g:.0f}", "g")


def human_months(m):
    return (f"{m/12:.0f}", "years") if m >= 24 else (f"{m:.0f}", "months")


def human_days(d):
    if d >= 365:
        return (f"{d/365:.1f}", "years")
    if d >= 60:
        return (f"{d/30:.0f}", "months")
    return (f"{d:.0f}", "days")


def size_fact(rec):
    out = {}
    for src, dst in (("BodyMass.Value", "mass_g"), ("Body_mass_g", "mass_g"),
                     ("Body_size_mm", "length_mm")):
        v = _pct(rec, src)
        if v:
            out[dst] = round(v, 1) if v < 10 else round(v)
            if dst == "mass_g":
                out["mass_n"], out["mass_u"] = human_mass(v)
    return out or None


def breeding_fact(rec):
    """AmphiBIO / PanTHERIA clutch and offspring fields."""
    lo, hi = _pct(rec, "Litter_size_min_n"), _pct(rec, "Litter_size_max_n")
    out = {}
    if lo and hi:
        out["clutch_min"], out["clutch_max"] = round(lo), round(hi)
    elif lo or hi:
        out["clutch_one"] = round(lo or hi)
    per_year = _pct(rec, "Reproductive_output_y")
    if per_year:
        out["per_year"] = round(per_year, 1)
    off = _pct(rec, "Offspring_size_min_mm")
    if off:
        out["offspring_mm"] = round(off, 1)
    mat = _pct(rec, "Age_at_maturity_min_y")
    if mat:
        out["maturity_y"] = round(mat, 1)
    return out or None


def activity_fact(rec):
    """Only claim a pattern when the data says ONE. Several species carry all three
    flags, meaning active round the clock — reporting the first match as 'at night'
    is simply wrong."""
    flags = {"night": ("Activity.Nocturnal", "Noc", "Nocturnal"),
             "twilight": ("Activity.Crepuscular", "Crepuscular"),
             "day": ("Activity.Diurnal", "Diu", "Diurnal")}
    on = [label for label, keys in flags.items()
          if any(_pct(rec, k) == 1 for k in keys)]
    if not on:
        return None
    if len(on) >= 3:
        return {"when": "roundclock"}
    if len(on) == 2:
        return {"when": "+".join(on)}
    return {"when": on[0]}


def range_fact(rec):
    out = {}
    hr = _pct(rec, "HomeRange_km2")
    if hr:
        out["home_km2"] = round(hr, 2) if hr < 10 else round(hr)
    hb = _pct(rec, "HabitatBreadth")
    if hb:
        out["habitat_breadth"] = int(hb)
        out["habitat_word"] = ("one" if hb <= 1 else "few" if hb <= 2 else "many")
    lo, hi = _pct(rec, "GR_MinLat_dd"), _pct(rec, "GR_MaxLat_dd")
    if lo is not None and hi is not None:
        out["lat_min"], out["lat_max"] = round(lo), round(hi)
        out["lat_span"] = round(abs(hi - lo))
    dens = _pct(rec, "PopulationDensity_n.km2")
    if dens:
        out["density"] = round(dens, 2)
    return out or None


def mammal_breeding(rec):
    out = {}
    for src, dst in (("LitterSize", "clutch_one"), ("AdultBodyMass_g", None),
                     ("GestationLen_d", "gestation_d"), ("WeaningAge_d", "weaning_d"),
                     ("MaxLongevity_m", "longevity_m"), ("LittersPerYear", "per_year")):
        v = _pct(rec, src)
        if v and dst:
            out[dst] = round(v, 1) if v < 10 else round(v)
            if dst == "gestation_d":
                out["gestation_n"], out["gestation_u"] = human_days(v)
            elif dst == "weaning_d":
                out["weaning_n"], out["weaning_u"] = human_days(v)
            elif dst == "longevity_m":
                out["longevity_n"], out["longevity_u"] = human_months(v)
    return out or None


GROUP_COLUMNS = {
    "diet": list(DIET_KEYS),
    "foraging": list(STRATA),
    "size": ["BodyMass.Value", "AdultBodyMass_g", "Body_mass_g", "Body_size_mm",
             "AdultHeadBodyLen_mm"],
    "breeding": ["Litter_size_min_n", "Litter_size_max_n", "Reproductive_output_y",
                 "Offspring_size_min_mm", "Age_at_maturity_min_y", "LitterSize",
                 "LittersPerYear", "GestationLen_d", "WeaningAge_d", "MaxLongevity_m"],
    "activity": ["Activity.Nocturnal", "Activity.Crepuscular", "Activity.Diurnal",
                 "Noc", "Crepuscular", "Diu", "ActivityCycle"],
    "range": ["HomeRange_km2", "HabitatBreadth", "GR_MinLat_dd", "GR_MaxLat_dd",
              "PopulationDensity_n.km2"],
}


def collect(rec):
    """Everything we can say about THIS species from data. Empty dict is fine."""
    out = {}
    for name, fn in (("diet", diet_facts), ("foraging", foraging_fact),
                     ("size", size_fact), ("breeding", breeding_fact),
                     ("activity", activity_fact), ("range", range_fact)):
        v = fn(rec)
        if v:
            out[name] = v
    if "breeding" not in out:
        mb = mammal_breeding(rec)
        if mb:
            out["breeding"] = mb
    # Tag each group with the dataset that actually supplied it, so render.py can
    # cite the right paper for the right sentence.
    out["_sources"] = {g: sorted(sources_used(rec, cols))
                       for g, cols in GROUP_COLUMNS.items() if g in out}
    return out
