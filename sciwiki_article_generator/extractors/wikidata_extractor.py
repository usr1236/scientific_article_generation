"""
Wikidata data extractor.
Uses SPARQLWrapper to query Wikidata's public endpoint and returns
a list of plain dictionaries (one per record).
No LLM is used in this module.
"""
from __future__ import annotations

import logging
from typing import Any

from extractors.sparql_queries import get_query

log = logging.getLogger(__name__)

WIKIDATA_ENDPOINT = "https://query.wikidata.org/sparql"


class WikidataExtractor:
    """Pulls structured records from Wikidata for a given domain."""

    def __init__(self, endpoint: str = WIKIDATA_ENDPOINT,
                 user_agent: str = "IndicWikiSciencePipeline/0.1"):
        self.endpoint = endpoint
        self.user_agent = user_agent

    def extract(self, domain: str, limit: int = 100) -> list[dict[str, Any]]:
        """Run the SPARQL query for `domain` and return list of records."""
        try:
            from SPARQLWrapper import SPARQLWrapper, JSON
        except ImportError:
            log.error("SPARQLWrapper not installed; falling back to sample data.")
            return self._sample_data(domain)[:limit]

        query = get_query(domain, limit)
        sparql = SPARQLWrapper(self.endpoint, agent=self.user_agent)
        sparql.setQuery(query)
        sparql.setReturnFormat(JSON)

        log.info("Querying Wikidata for domain=%s limit=%d", domain, limit)
        try:
            results = sparql.query().convert()
        except Exception as e:
            log.error("SPARQL query failed: %s -- using sample data.", e)
            return self._sample_data(domain)[:limit]

        return self._flatten(results)

    @staticmethod
    def _flatten(sparql_json: dict) -> list[dict[str, Any]]:
        """Convert SPARQL JSON response into flat dicts."""
        out = []
        for binding in sparql_json.get("results", {}).get("bindings", []):
            row = {k: v.get("value") for k, v in binding.items()}
            out.append(row)
        return out

    @staticmethod
    def _sample_data(domain: str) -> list[dict[str, Any]]:
        """Fallback sample records used when network is unavailable."""
        if domain == "species":
            return [
                {
                    "item": "http://www.wikidata.org/entity/Q156317",
                    "itemLabel": "Azadirachta indica",
                    "taxonName": "Azadirachta indica",
                    "parentTaxonLabel": "Azadirachta",
                    "conservationStatusLabel": "Least Concern",
                    "nativeName": "Neem",
                },
                {
                    "item": "http://www.wikidata.org/entity/Q43450",
                    "itemLabel": "Mangifera indica",
                    "taxonName": "Mangifera indica",
                    "parentTaxonLabel": "Mangifera",
                    "conservationStatusLabel": "Data Deficient",
                    "nativeName": "Mango",
                },
                {
                    "item": "http://www.wikidata.org/entity/Q11036",
                    "itemLabel": "Ficus religiosa",
                    "taxonName": "Ficus religiosa",
                    "parentTaxonLabel": "Ficus",
                    "conservationStatusLabel": "Least Concern",
                    "nativeName": "Sacred Fig",
                },
            ]
        if domain == "chemicals":
            return [
                {
                    "item": "http://www.wikidata.org/entity/Q283",
                    "itemLabel": "Water",
                    "formula": "H2O",
                    "cas": "7732-18-5",
                    "molarMass": "18.015",
                    "meltingPoint": "0",
                    "boilingPoint": "100",
                },
            ]
        return []
