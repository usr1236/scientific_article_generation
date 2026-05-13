"""
Centralised prompt templates. Every LLM call in the pipeline uses one
of these strictly-constrained prompts to minimise hallucination risk.
"""

REWRITE_PROMPT = """You are an expert science editor.

Below is a draft article in {lang} produced by a deterministic template.
Rewrite it as flowing encyclopedic prose suitable for Wikipedia.

STRICT RULES:
- Preserve EVERY fact exactly as given. Do not add new facts.
- Do not remove any fact. Do not change numbers, dates, or names.
- Preserve all scientific Latin names verbatim.
- Maintain a neutral, encyclopedic tone.
- Do not invent citations.

Return ONLY the rewritten article, nothing else.

DRAFT:
{draft}
"""


FACT_AUDIT_PROMPT = """You are a fact-checking assistant.

Compare the ARTICLE below to the SOURCE DATA. For each factual claim in
the article, mark it as one of:
  SUPPORTED      - directly stated in source data
  CONTRADICTED   - source data states something different
  NOT_IN_DATA    - article asserts something not present in source data

Return a JSON list of objects: [{"claim": "...", "verdict": "..."}].

SOURCE DATA:
{data}

ARTICLE:
{article}
"""


BILINGUAL_CONSISTENCY_PROMPT = """Compare two versions of the same article
(one in English, one in {target_lang}). Flag any factual differences:
numbers, names, dates, or claims present in one version but not the other.

Return a JSON list of issues, or an empty list if they match.

ENGLISH:
{english}

{target_lang_upper}:
{translated}
"""
