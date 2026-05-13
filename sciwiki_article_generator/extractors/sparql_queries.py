"""SPARQL query templates for every supported domain."""

SPECIES_QUERY = """
SELECT DISTINCT ?item ?itemLabel ?taxonName ?parentTaxonLabel
                ?conservationStatusLabel ?image ?nativeName WHERE {
  ?item wdt:P31 wd:Q16521.
  ?item wdt:P225 ?taxonName.
  ?item wdt:P171 ?parentTaxon.
  OPTIONAL { ?item wdt:P141 ?conservationStatus. }
  OPTIONAL { ?item wdt:P18 ?image. }
  OPTIONAL { ?item wdt:P1843 ?nativeName.
             FILTER(LANG(?nativeName) = "en") }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "[AUTO_LANGUAGE],en". }
}
LIMIT %d
"""

CHEMICALS_QUERY = """
SELECT DISTINCT ?item ?itemLabel ?formula ?cas ?molarMass
                ?meltingPoint ?boilingPoint ?inchi ?smiles WHERE {
  ?item wdt:P31 wd:Q11173.
  OPTIONAL { ?item wdt:P274  ?formula. }
  OPTIONAL { ?item wdt:P231  ?cas. }
  OPTIONAL { ?item wdt:P2067 ?molarMass. }
  OPTIONAL { ?item wdt:P2101 ?meltingPoint. }
  OPTIONAL { ?item wdt:P2102 ?boilingPoint. }
  OPTIONAL { ?item wdt:P234  ?inchi. }
  OPTIONAL { ?item wdt:P233  ?smiles. }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "[AUTO_LANGUAGE],en". }
}
LIMIT %d
"""

MINERALS_QUERY = """
SELECT DISTINCT ?item ?itemLabel ?formula ?crystalSystemLabel
                ?hardness ?density ?colorLabel WHERE {
  ?item wdt:P31 wd:Q7946.
  OPTIONAL { ?item wdt:P274  ?formula. }
  OPTIONAL { ?item wdt:P2914 ?crystalSystem. }
  OPTIONAL { ?item wdt:P1088 ?hardness. }
  OPTIONAL { ?item wdt:P2054 ?density. }
  OPTIONAL { ?item wdt:P462  ?color. }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "[AUTO_LANGUAGE],en". }
}
LIMIT %d
"""

ASTRONOMY_QUERY = """
SELECT DISTINCT ?item ?itemLabel ?constellationLabel ?distance
                ?apparentMagnitude ?spectralTypeLabel WHERE {
  ?item wdt:P31/wdt:P279* wd:Q523.
  OPTIONAL { ?item wdt:P59  ?constellation. }
  OPTIONAL { ?item wdt:P2583 ?distance. }
  OPTIONAL { ?item wdt:P1457 ?apparentMagnitude. }
  OPTIONAL { ?item wdt:P215  ?spectralType. }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "[AUTO_LANGUAGE],en". }
}
LIMIT %d
"""

BIOGRAPHY_QUERY = """
SELECT DISTINCT ?item ?itemLabel ?dob ?dod ?birthPlaceLabel
                ?citizenshipLabel ?occupationLabel ?image ?genderLabel WHERE {
  ?item wdt:P31 wd:Q5.                       # instance of: human
  ?item wdt:P106 ?occupation.
  ?occupation (wdt:P279*) wd:Q901.           # occupation in scientist tree
  OPTIONAL { ?item wdt:P569 ?dob. }
  OPTIONAL { ?item wdt:P570 ?dod. }
  OPTIONAL { ?item wdt:P19  ?birthPlace. }
  OPTIONAL { ?item wdt:P27  ?citizenship. }
  OPTIONAL { ?item wdt:P18  ?image. }
  OPTIONAL { ?item wdt:P21  ?gender. }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "[AUTO_LANGUAGE],en". }
}
LIMIT %d
"""

DISEASE_QUERY = """
SELECT DISTINCT ?item ?itemLabel ?meshId ?icd10 ?subclassOfLabel
                ?symptomLabel ?causeLabel ?treatmentLabel ?image WHERE {
  ?item wdt:P31/wdt:P279* wd:Q12136.         # disease (or subclass)
  OPTIONAL { ?item wdt:P486 ?meshId. }
  OPTIONAL { ?item wdt:P494 ?icd10. }
  OPTIONAL { ?item wdt:P279 ?subclassOf. }
  OPTIONAL { ?item wdt:P780 ?symptom. }
  OPTIONAL { ?item wdt:P828 ?cause. }
  OPTIONAL { ?item wdt:P2176 ?treatment. }
  OPTIONAL { ?item wdt:P18  ?image. }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "[AUTO_LANGUAGE],en". }
}
LIMIT %d
"""

SCHOLARLY_ARTICLE_QUERY = """
SELECT DISTINCT ?item ?itemLabel ?title ?authorLabel ?publishedInLabel
                ?publicationDate ?doi ?mainSubjectLabel ?image WHERE {
  ?item wdt:P31 wd:Q13442814.                # scholarly article
  OPTIONAL { ?item wdt:P1476 ?title. }
  OPTIONAL { ?item wdt:P50   ?author. }
  OPTIONAL { ?item wdt:P1433 ?publishedIn. }
  OPTIONAL { ?item wdt:P577  ?publicationDate. }
  OPTIONAL { ?item wdt:P356  ?doi. }
  OPTIONAL { ?item wdt:P921  ?mainSubject. }
  OPTIONAL { ?item wdt:P18   ?image. }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "[AUTO_LANGUAGE],en". }
}
LIMIT %d
"""


QUERIES = {
    "species":           SPECIES_QUERY,
    "chemicals":         CHEMICALS_QUERY,
    "minerals":          MINERALS_QUERY,
    "astronomy":         ASTRONOMY_QUERY,
    "biography":         BIOGRAPHY_QUERY,
    "disease":           DISEASE_QUERY,
    "scholarly_article": SCHOLARLY_ARTICLE_QUERY,
}


P31_TO_DOMAIN = {
    "Q13442814": "scholarly_article",
    "Q11173":    "chemicals",
    "Q16521":    "species",
    "Q7946":     "minerals",
    "Q523":      "astronomy",
    "Q12136":    "disease",
    "Q5":        "biography",
}


def get_query(domain: str, limit: int = 100) -> str:
    """Return the SPARQL query for a given domain."""
    if domain not in QUERIES:
        raise ValueError(
            f"Unknown domain: {domain}. "
            f"Valid: {list(QUERIES.keys())}"
        )
    return QUERIES[domain] % limit
