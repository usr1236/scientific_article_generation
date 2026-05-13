"""
SciWiki batch mode - orchestrates list-of-lists topic collection, dual-mode
article rendering, SciWiki category injection.
"""
from sciwiki.categories import (
    sciwiki_categories,
    inject_sciwiki_categories,
    inject_taxonbar,
)
from sciwiki.topic_collector import collect_topics, infer_domain
from sciwiki.batch import (
    run_sciwiki_batch,
    run_sciwiki_bulk,
    run_sciwiki_single,
    render_one_topic,
)

__all__ = [
    "sciwiki_categories",
    "inject_sciwiki_categories",
    "inject_taxonbar",
    "collect_topics",
    "infer_domain",
    "run_sciwiki_batch",
    "run_sciwiki_bulk",
    "run_sciwiki_single",
    "render_one_topic",
]
