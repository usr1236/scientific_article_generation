"""
Cross-reference verifier - RULE-BASED, NO LLM.

When USE_CROSSREF is True, every record is sanity-checked against
authoritative scientific databases (GBIF for species, PubChem for
chemicals, etc.) using deterministic rule-based comparison.

This module never calls an LLM.
"""
from __future__ import annotations

import logging
from typing import Any

import requests

log = logging.getLogger(__name__)


class CrossReferencer:
    """Rule-based cross-reference engine. Pure deterministic logic."""

    GBIF_SPECIES_API = "https://api.gbif.org/v1/species/match"
    PUBCHEM_API = (
        "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/"
        "{name}/property/MolecularFormula,MolecularWeight/JSON"
    )

    def __init__(self, timeout: int = 10):
        self.timeout = timeout

    def verify(self, record: dict[str, Any], domain: str) -> dict[str, Any]:
        """
        Verify record against external DB. Returns the record annotated
        with `_xref_status` and `_xref_notes` fields.

        Honours per-source flags (USE_GBIF, USE_PUBCHEM, USE_CROSSREF).
        """
        from config import flags

        if domain == "species":
            if not flags.USE_GBIF:
                record["_xref_status"] = "skipped"
                record["_xref_notes"] = "USE_GBIF=False"
                return record
            return self._verify_species(record)

        if domain == "chemicals":
            if not flags.USE_PUBCHEM:
                record["_xref_status"] = "skipped"
                record["_xref_notes"] = "USE_PUBCHEM=False"
                return record
            return self._verify_chemical(record)

        if domain == "scholarly_article":
            if not flags.USE_CROSSREF:
                record["_xref_status"] = "skipped"
                record["_xref_notes"] = "USE_CROSSREF=False"
                return record
            from verifiers.crossref import enrich_with_crossref
            record = enrich_with_crossref(record)
            record["_xref_status"] = record.get("_crossref_status", "unknown")
            record["_xref_notes"]  = "crossref enrichment"
            return record

        record["_xref_status"] = "skipped"
        record["_xref_notes"] = f"no cross-ref source for domain={domain}"
        return record


    def _verify_species(self, rec: dict[str, Any]) -> dict[str, Any]:
        name = rec.get("taxonName") or rec.get("itemLabel")
        if not name:
            rec["_xref_status"] = "fail"
            rec["_xref_notes"] = "no taxon name in record"
            return rec
        try:
            r = requests.get(
                self.GBIF_SPECIES_API,
                params={"name": name},
                timeout=self.timeout,
            )
            r.raise_for_status()
            data = r.json()
        except Exception as e:
            log.warning("GBIF lookup failed for %s: %s", name, e)
            rec["_xref_status"] = "unknown"
            rec["_xref_notes"] = f"gbif unreachable: {e}"
            return rec

        match_type = data.get("matchType", "NONE")
        if match_type in ("EXACT", "FUZZY"):
            rec["_xref_status"] = "ok"
            rec["_xref_notes"] = f"GBIF {match_type} match"
            rec["_xref_gbif_key"] = data.get("usageKey")

            for src, dst in [
                ("kingdom", "kingdom"),
                ("phylum", "phylum"),
                ("class", "class"),
                ("order", "order"),
                ("family", "family"),
                ("genus", "genus"),
            ]:
                if data.get(src):
                    rec[f"gbif_{dst}"] = data[src]
        else:
            rec["_xref_status"] = "fail"
            rec["_xref_notes"] = f"GBIF returned {match_type}"
        return rec


    def _verify_chemical(self, rec: dict[str, Any]) -> dict[str, Any]:
        name = rec.get("itemLabel")
        if not name:
            rec["_xref_status"] = "fail"
            rec["_xref_notes"] = "no compound name"
            return rec
        try:
            url = self.PUBCHEM_API.format(name=name)
            r = requests.get(url, timeout=self.timeout)
            r.raise_for_status()
            props = (
                r.json()
                .get("PropertyTable", {})
                .get("Properties", [{}])[0]
            )
        except Exception as e:
            rec["_xref_status"] = "unknown"
            rec["_xref_notes"] = f"pubchem unreachable: {e}"
            return rec

        formula_pubchem = props.get("MolecularFormula")
        formula_wd = rec.get("formula")
        if formula_wd and formula_pubchem and formula_wd != formula_pubchem:
            rec["_xref_status"] = "fail"
            rec["_xref_notes"] = (
                f"formula mismatch wikidata={formula_wd} pubchem={formula_pubchem}"
            )
        else:
            rec["_xref_status"] = "ok"
            rec["_xref_notes"] = "pubchem confirmed"
            rec["pubchem_formula"] = formula_pubchem
            rec["pubchem_mw"] = props.get("MolecularWeight")
        return rec


def cross_reference_batch(
    records: list[dict[str, Any]], domain: str
) -> list[dict[str, Any]]:
    """Convenience: verify a list of records and return them annotated."""
    xref = CrossReferencer()
    return [xref.verify(r, domain) for r in records]
