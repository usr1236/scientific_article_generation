"""Data-extraction modules: bulk SPARQL + single-record + auto-detect."""
from extractors.wikidata_extractor import WikidataExtractor
from extractors.single_record import (
    fetch_single_record,
    detect_domain_from_qid,
)

__all__ = [
    "WikidataExtractor",
    "fetch_single_record",
    "detect_domain_from_qid",
]
