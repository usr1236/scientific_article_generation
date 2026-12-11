"""
openngc.py — galaxies, nebulae and clusters from the OpenNGC catalogue.

One CSV on GitHub. No API, no key, nothing to time out — which is why this is
the domain I could actually test, unlike the NASA and NOAA ones.

    python -m sources.openngc --out data/raw/galaxies.jsonl --limit 5000

Credit: OpenNGC by Mattia Verga, CC-BY-SA-4.0.
https://github.com/mattiaverga/OpenNGC
"""
import argparse, csv, json, pathlib, urllib.request

URL = "https://raw.githubusercontent.com/mattiaverga/OpenNGC/master/database_files/NGC.csv"
CITE = ("Verga, M. OpenNGC — a database of NGC and IC objects. CC-BY-SA-4.0.",
        "https://github.com/mattiaverga/OpenNGC")

TYPES = {
    "G": "galaxy", "GPair": "galaxy pair", "GTrpl": "galaxy triplet",
    "GGroup": "galaxy group", "GCl": "globular cluster", "OCl": "open cluster",
    "Cl+N": "cluster with nebulosity", "PN": "planetary nebula",
    "HII": "HII region", "Neb": "nebula", "RfN": "reflection nebula",
    "EmN": "emission nebula", "DrkN": "dark nebula", "SNR": "supernova remnant",
    "Nova": "nova", "*": "star", "**": "double star", "*Ass": "star association",
}
# Full constellation names; the catalogue stores the 3-letter abbreviation.
CONST = {
    "And": "Andromeda", "Ant": "Antlia", "Aps": "Apus", "Aqr": "Aquarius",
    "Aql": "Aquila", "Ara": "Ara", "Ari": "Aries", "Aur": "Auriga",
    "Boo": "Boötes", "Cae": "Caelum", "Cam": "Camelopardalis", "Cnc": "Cancer",
    "CVn": "Canes Venatici", "CMa": "Canis Major", "CMi": "Canis Minor",
    "Cap": "Capricornus", "Car": "Carina", "Cas": "Cassiopeia", "Cen": "Centaurus",
    "Cep": "Cepheus", "Cet": "Cetus", "Cha": "Chamaeleon", "Cir": "Circinus",
    "Col": "Columba", "Com": "Coma Berenices", "CrA": "Corona Australis",
    "CrB": "Corona Borealis", "Crv": "Corvus", "Crt": "Crater", "Cru": "Crux",
    "Cyg": "Cygnus", "Del": "Delphinus", "Dor": "Dorado", "Dra": "Draco",
    "Equ": "Equuleus", "Eri": "Eridanus", "For": "Fornax", "Gem": "Gemini",
    "Gru": "Grus", "Her": "Hercules", "Hor": "Horologium", "Hya": "Hydra",
    "Hyi": "Hydrus", "Ind": "Indus", "Lac": "Lacerta", "Leo": "Leo",
    "LMi": "Leo Minor", "Lep": "Lepus", "Lib": "Libra", "Lup": "Lupus",
    "Lyn": "Lynx", "Lyr": "Lyra", "Men": "Mensa", "Mic": "Microscopium",
    "Mon": "Monoceros", "Mus": "Musca", "Nor": "Norma", "Oct": "Octans",
    "Oph": "Ophiuchus", "Ori": "Orion", "Pav": "Pavo", "Peg": "Pegasus",
    "Per": "Perseus", "Phe": "Phoenix", "Pic": "Pictor", "Psc": "Pisces",
    "PsA": "Piscis Austrinus", "Pup": "Puppis", "Pyx": "Pyxis", "Ret": "Reticulum",
    "Sge": "Sagitta", "Sgr": "Sagittarius", "Sco": "Scorpius", "Scl": "Sculptor",
    "Sct": "Scutum", "Ser": "Serpens", "Sex": "Sextans", "Tau": "Taurus",
    "Tel": "Telescopium", "Tri": "Triangulum", "TrA": "Triangulum Australe",
    "Tuc": "Tucana", "UMa": "Ursa Major", "UMi": "Ursa Minor", "Vel": "Vela",
    "Vir": "Virgo", "Vol": "Volans", "Vul": "Vulpecula",
}
HUBBLE = {"E": "elliptical", "S0": "lenticular", "S": "spiral",
          "SB": "barred spiral", "Irr": "irregular", "I": "irregular"}


def _f(row, key):
    v = (row.get(key) or "").strip()
    try:
        return float(v)
    except ValueError:
        return None


def hubble_word(code):
    c = (code or "").strip()
    for prefix in ("SB", "S0", "E", "S", "Irr", "I"):
        if c.startswith(prefix):
            return HUBBLE[prefix]
    return None


def brightness_word(mag):
    """Where the object sits relative to what the eye and small scopes can see."""
    if mag is None:
        return None
    if mag <= 6.0:
        return "naked_eye"
    if mag <= 10.0:
        return "binoculars"
    if mag <= 13.0:
        return "small_telescope"
    return "large_telescope"


def build(limit=None, out="data/raw/galaxies.jsonl", url=URL, only_type=None):
    """only_type: keep one kind of object, e.g. "galaxy". The catalogue is ~92%
    galaxies, the rest clusters and nebulae; each article names its own type, so
    mixing them is accurate, but a pure batch is available if you prefer."""
    path = pathlib.Path("data/openngc.csv")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        print(f"downloading {url}")
        urllib.request.urlretrieve(url, path)

    rows = list(csv.DictReader(open(path, encoding="utf-8"), delimiter=";"))
    recs = []
    for row in rows:
        t = (row.get("Type") or "").strip()
        if t == "Dup" or t not in TYPES:        # duplicate entries carry no data
            continue
        if only_type and TYPES[t] != only_type:
            continue
        const = CONST.get((row.get("Const") or "").strip())
        mag = _f(row, "V-Mag") or _f(row, "B-Mag")
        maj = _f(row, "MajAx")
        if not (const and mag is not None and maj):
            continue                             # too thin for a 400-word article

        name = (row.get("Name") or "").strip()
        common = (row.get("Common names") or "").split(",")[0].strip() or None
        messier = (row.get("M") or "").strip()
        ident = f"M{int(messier)}" if messier.isdigit() else None

        recs.append({
            "id": name,
            "name": common or (ident or name),
            "catalogue_name": name,
            "image": None,
            "fields": {
                "object_type": TYPES[t],
                "constellation": const,
                "magnitude": round(mag, 1),
                "size_arcmin": round(maj, 1),
                "minor_arcmin": round(_f(row, "MinAx"), 1) if _f(row, "MinAx") else None,
                "messier": ident,
                "morphology": hubble_word(row.get("Hubble")),
                "redshift": round(_f(row, "Redshift"), 5) if _f(row, "Redshift") else None,
                "ra": (row.get("RA") or "").strip() or None,
                "dec": (row.get("Dec") or "").strip() or None,
                "catalogue": "NGC" if name.startswith("NGC") else
                             "IC" if name.startswith("IC") else "other",
            },
            "facts": {"brightness": brightness_word(mag)},
            "sources_text": [f"* {CITE[0]} [{CITE[1]}]"],
            "external": [
                f"* [https://simbad.u-strasbg.fr/simbad/sim-id?Ident={name} SIMBAD]",
                f"* [https://ned.ipac.caltech.edu/byname?objname={name} NED]",
            ],
            "domain": "galaxies",
        })
        if limit and len(recs) >= limit:
            break

    # brightest first: those are the ones with the most complete data
    recs.sort(key=lambda r: r["fields"]["magnitude"])
    p = pathlib.Path(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in recs) + "\n",
                 encoding="utf-8")
    return recs


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/raw/galaxies.jsonl")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--only-type", help='e.g. "galaxy" for a pure-galaxy batch')
    a = ap.parse_args()
    recs = build(a.limit, a.out, only_type=a.only_type)
    from collections import Counter
    print(f"wrote {len(recs)} objects -> {a.out}")
    print(" ", dict(Counter(r["fields"]["object_type"] for r in recs).most_common(6)))
