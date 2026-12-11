# IndicWiki bulk article pipeline

Wikidata → wikitext → MediaWiki XML import files, for sandbox.indicwiki.org.

Target from the brief: te 30,000 · hi 30,000 · ta/bn/kn/gu/mr 5,000 each = **85,000 articles**.

```
harvest.py     SPARQL → data/raw/<domain>.jsonl      (network; resumable)
phrases/       per-language sentence banks + glossary + taxon-level traits
render.py      record + phrase bank → wikitext
xmlexport.py   wikitext → export-0.11 XML, chunked, + manifest.csv
run.py         orchestrator: ID blocks, dedupe, QA gates, run report
```

## Quick start

```bash
pip install jinja2 pyyaml

# offline smoke test — 8 real taxa, all 8 languages, no network needed
python run.py --all --source fixtures/sample_taxa.jsonl

# real harvest, then one language
python harvest.py --domain amphibians --country Q668 --limit 30000
python run.py --lang te --source data/raw/amphibians.jsonl --limit 30000
```

`out/` gets `<lang>_batch_NNNN.xml` (500 pages each), `manifest_<lang>.csv`
(page_id → title → QID → word count → which chunk), and `rejected_<lang>.csv`.

## Before the first import — do these three things

1. **Create the two templates.** `wiki_templates/Template_Reflist.wiki` and
   `Template_Taxonbar.wiki`. Every article calls both. If they don't exist, all
   85,000 pages show red links simultaneously. Reflist needs the Cite extension
   enabled in `LocalSettings.php`.
2. **Import 10 pages and *look at them rendered*.** Not the import log — the page.
   Check the infobox floats right, the classification table renders, `<ref>` becomes
   a numbered footnote, and the categories are blue.
3. **Confirm what happens to your page IDs.** `Special:Import` and
   `maintenance/importDump.php` assign their own `page_id` on the receiving wiki;
   the `<id>` in the XML is honoured only by a direct database restore. So the
   22000-onward index is *your* identifier — it lives in `manifest.csv` so you can
   map "article 22417" back to a QID — not necessarily the wiki's. Verify on your
   own instance with the 10-page batch before you commit to the numbering.

## ID block allocation (start 22000)

| lang | | block | count |
|---|---|---|---|
| te | Telugu | 22000–51999 | 30000 |
| hi | Hindi | 52000–81999 | 30000 |
| ta | Tamil | 82000–86999 | 5000 |
| bn | Bengali | 87000–91999 | 5000 |
| kn | Kannada | 92000–96999 | 5000 |
| gu | Gujarati | 97000–101999 | 5000 |
| mr | Marathi | 102000–106999 | 5000 |
| en | Simple English | 107000–111999 | 5000 |

Blocks are computed from `config.yaml`, so two languages can never collide.
Change `start_index` there and everything shifts together.

## Importing at scale

`Special:Import` runs in a single web request and will hit `max_execution_time` or
`upload_max_filesize` well before 30,000 pages. Use the shell for anything real:

```bash
for f in out/te_batch_*.xml; do
  php maintenance/importDump.php --no-updates "$f"
done
php maintenance/rebuildrecentchanges.php
php maintenance/initSiteStats.php --update
```

`--no-updates` skips link-table updates during the import, which is much faster;
the two rebuild scripts afterwards are what make categories and stats correct.

## Design decisions you should push back on if you disagree

**Page titles are the Latin binomial in every language.** Unique by construction,
which is what stops a 30,000-page import from colliding on title. Article *text*
is in the target language; only the title stays Latin. Switch with
`--title-mode common` if your team prefers, but then you own the deduplication.

**Display names come from curated Wikidata labels, never machine transliteration.**
`harvest.py` pulls `rdfs:label` in te/hi/ta/bn/kn/gu/mr. If a label exists, the lead
sentence uses it; if not, it falls back to the binomial. Transliterating "purple
frog" to "పర్పుల్ ఫ్రాగ్" produces English in Telugu script, and at this volume that
is a permanent quality problem, not a rough edge.

**Food and Reproduction come from taxon-level statements, keyed by class.** Wikidata
carries no diet or breeding data for the overwhelming majority of taxa. The only
alternatives were fabricating per-species facts 85,000 times, or dropping the
sections. The statements in `phrases/*.yaml` under `traits:` are generic, hedged,
and true of the group — read them and cut anything you think overreaches.

**The whole-article-machine-translation route was not taken.** Native sentence banks
plus translated data values is what the IndicWiki process doc specifies, and it
gives better output than running an English article through IndicTrans2. The cost
is that each language needs its sentence bank filled in.

**Per-language word floors, not a flat 300.** Telugu, Kannada and Tamil are
agglutinative — the same information is ~35% fewer word tokens. Holding them to 300
means padding with filler. Floors are in `config.yaml` under `min_words`.

## Current state of the phrase banks

| lang | status | what's needed |
|---|---|---|
| en | complete | — |
| te | draft, needs native review | read `phrases/te.yaml` end to end |
| hi | draft, needs native review | read `phrases/hi.yaml` end to end |
| ta bn kn gu mr | **stubs — fall back to English** | translate from te.yaml or hi.yaml |

`run.py` prints the status and a localisation percentage for every language on every
run, so a stub can't ship silently. Fill the stubs in this order — section_titles,
terms, lead, conservation, traits, then the rest — because that's roughly descending
order of how often each string appears in a reader's eye.

Do not generate the five stub languages for real until a native speaker has been
through the file. An English-fallback article sitting in the Tamil namespace is worse
than no article.

## Adding a domain

`config.yaml` already has reptiles, fishes, birds, mammals, insects, spiders,
molluscs and plants alongside amphibians. Add a `traits:` entry keyed by the class
name for anything whose generic biology isn't already covered, or it silently uses
`traits.default`, which is honest but bland.

## Fixture caveat

`fixtures/sample_taxa.jsonl` holds eight real species with real taxonomy, but the
Q-IDs are illustrative placeholders for offline testing. Never import the fixture
output. Use `harvest.py` for anything that goes on the wiki.
