# The pipeline, in four steps

Your data + pre-written sentences → wiki articles. **No AI writes the articles.**

```
  trait databases          phrases/<domain>/<lang>.yaml
  (weight, diet, family)   (the sentences, written once per language)
           |                            |
           +------------+---------------+
                        |
                   render.py            ledger/<lang>_terms.csv
                 (fills the blanks)     (one frozen spelling per name)
                        |
                   XML files  ->  Special:Import
```

## 1. Get the data  (once, ~40 MB)

```bash
python3 traitsource.py fetch
python3 traitsource.py build --out data/raw/animals.jsonl
```

14,968 birds and mammals with weight, diet, breeding and the taxonomy ladder.

## 2. Add photos and conservation status  (needs internet; use Colab)

```bash
python3 enrich_wikidata.py enrich --source data/raw/animals.jsonl
```

Asks Wikidata for each species' photo, IUCN status, and Telugu/Hindi name.
~100 bulk queries, a few minutes. Resumable — a crash costs nothing.

**Save `data/wikidata_cache.json` afterwards.** It is the expensive part.

## 2b. Resolve terminology  (once per language)

```bash
python3 resolve.py fetch   --lang te --wikipedia  # steps 1-3: free, authoritative
python3 resolve.py pending --lang te              # steps 4-5: what is left
#   fill the `target` column with IndicTrans2 / IndicXlit / an LLM / a person
python3 resolve.py ingest  --lang te              # read it back, with checks
python3 resolve.py report  --lang te              # coverage, and by which method
python3 resolve.py gate    --lang te              # blocks if critical terms missing
```

`pending` / `ingest` are deliberately a CSV round trip, not a model call inside
the resolver. A term must get **one** spelling, decided once and frozen.
Transliterating at render time is what produced two spellings of one name — and
two separate pages — in the pipeline this project was compared against.

`ingest` refuses a value that still contains Latin letters (the
`अज़ादिर achta इंडिका` failure) or that is unchanged from the source. Leaving a
row blank keeps the original, which is a real answer: target-language Wikipedias
usually keep scientific Latin as-is.

`report` shows which method answered each term, so a human-checked `ledger:1`
is never confused with a machine-filled `translit:4`.

Every data value is resolved through one ordered cascade and cached in SQLite,
so a term is decided once per language and reused across all 85,000 articles:

```
  terminology ledger   a human checked this
        -> Wikidata label        a speaker of the language wrote this
        -> Wikipedia title       what that wiki actually calls it
        -> translation           only where a real equivalent exists
        -> transliteration       only for proper names
        -> unresolved            keep the original, and say so
```

The **category decides which steps are allowed**:

| category | cascade | unresolved means |
|---|---|---|
| `scientific_name` | preserve only | n/a — never touched |
| `sci_term` | ledger, Wikidata | **blocks the run** |
| `unit` | ledger | **blocks the run** |
| `taxon_family` | ledger, Wikidata | stays Latin |
| `common_name` | ledger, Wikidata, Wikipedia, translate | stays as-is |
| `place` `country` `person` | ledger, Wikidata, Wikipedia, transliterate | stays as-is |
| `link_label` | ledger, translate | stays English |

Scientific names are never translated or transliterated. That rule is what
prevents `Azadirachta indica` becoming `अज़ादिर achta इंडिका`.

## 3. Make the articles

```bash
python3 make.py --lang te --domain species --count 500
```

Lands in `output/te/batch1/`:

| file | what it is |
|---|---|
| `te_batch_0001.xml` ... | import these |
| `manifest_te.csv` | page_id -> title -> species -> which file |
| `te_links.txt` | every page URL |
| `rejected_te.csv` | anything that failed a check, and why |

## 3b. Progress — a plain text file per language

```
progress/te_species_progress.txt

    language=te
    domain=species
    base_id=22000
    last_id=22499
    next_id=22500
    generated_count=500
    updated=2026-12-09
    ---
    title       Caluromys philander (తెలుగు)
    category    Didelphidae
    source      Caluromys philander
```

No database. The header is what you read; the lists stop duplicates and keep
links blue. Written atomically, so a killed run cannot corrupt it.

**The same command continues automatically:**

```bash
python3 make.py --lang te --count 500     # 1-500
python3 make.py --lang te --count 500     # 501-1000
python3 make.py --lang te --count 500     # 1001-1500
```

No `--offset`. No duplicate ids. No duplicate titles. Each run writes to its own
`batchN/` folder.

**The file is optional input, automatic output:**

| situation | what happens |
|---|---|
| file missing | rebuilt from the manifests |
| file empty | rebuilt from the manifests |
| file corrupt | rebuilt from the manifests |
| no manifests either | starts clean at the base id |
| run interrupted | resumes from the last completed batch |
| article already made | skipped |

**Other commands:**

```bash
python3 make.py --lang te --status              # how far each domain has got
python3 make.py --lang te --reset               # forget progress (output kept)
python3 make.py --lang te --count 500 --start-id 25000
```

`--start-id` is checked against the language and domain's id block and refuses
if it falls outside — otherwise every page silently hits the block limit and the
run reports success with nothing written.

It also carries the link graph: an article in batch 7 can link to a category
created in batch 2, so the registry grows into something connected rather than a
pile of isolated pages.

**Category description pages are generated too.** Filing an article under a
category populates that category's member list but does NOT create its page, so
`[[:Category:X]]` stays red until the page exists. The generator emits a stub
for every category it uses, and the QA gate fails the batch if any link points
at a page the registry does not create.

Latin taxon categories are shared by all languages, so their stubs are written
language-neutral — otherwise the Hindi import would overwrite the Telugu one.

**The terminology cache stays in SQLite** (`resolve.py`). That is a lookup table
hit thousands of times per run. Progress is a few lines read once.


### 3c. What the progress file does and does not know

`registry.py` keeps one text file per language and domain. It is optional
input and automatic output: delete it and the next run rebuilds it from the
manifests; delete those too and it starts clean at the base id.

Five things it is careful about, each reproduced as a real failure first:

| problem | what happened | fix |
|---|---|---|
| manifests are `manifest_<lang>.csv` with no domain | after a galaxies batch (ids 47xxx) a species recovery came back with next_id 47101, outside the species block, and the run wrote nothing while 14,996 ids were free | manifests now carry a `domain` column; rows are filtered by it, and for older manifests by whether the page id falls in this domain's block |
| no block check on load | an id outside the block would collide with another language or domain | `next_id` is clamped into `[lo, hi+1]` on load, and `take_id()` raises if asked for one outside it |
| progress file trusted on its own | `run.py` saves once at the end, so a run killed after a batch left a file BEHIND the pages on disk; reusing those ids overwrites real articles at import | manifests are read on every load, not only when the file is missing; whichever is further ahead wins, and the reconciled state is saved at once |
| link colour predicted locally | a category another language already created was written as plain text; a page deleted on the wiki was still linked, and rendered red | `wikicheck.py` asks the API and writes `known_pages.txt`, which the registry merges in when present |
| two runs at once | both load the same `next_id`, hand out the same ids, and the last to finish overwrites the other's progress — invisible until import fails | a lock file per language and domain, released on exit including Ctrl-C, taken over after an hour if stale. **Optional** — `lock_runs: false` in config.yaml, or `--no-lock` for one run |

Manifest rows are flushed as they are written, so an interrupted run still
leaves a record of which ids it used.

**Before a large import**, confirm what is actually on the wiki:

    python3 wikicheck.py --from-output output

Read-only, no login, 50 titles per request. It writes `known_pages.txt`; the
next run picks it up with no flag. `--prune` drops titles that have since been
deleted. If the wiki is unreachable the pipeline still runs, falling back to
registry-only link decisions.

## 4. Upload

`Special:Import` -> pick one XML -> **Interwiki prefix BLANK** -> Upload.
One file at a time.

Or, if `writeapi` is enabled on the wiki:

```bash
python3 upload.py --xml "output/te/batch1/te_batch_*.xml" --live
```

---

# Options you will actually use

```bash
python3 make.py --list                                  # what is ready
python3 make.py --lang te --count 500 --offset 500      # the NEXT 500
python3 make.py --lang hi --count 2000                  # Hindi
python3 make.py --lang te --domain galaxies --count 500 # galaxies instead
python3 make.py --lang te --count 500 --chunk 25        # smaller import files
python3 make.py --lang te --count 500 --title-mode sci  # Latin titles only
```

Title modes: `bilingual` (default) gives `Elephas maximus (ఏనుగు)` with a
redirect from each name. `sci` keeps Latin only. `local` prefers Telugu.

---

# The other tools, and when you need them

| tool | when |
|---|---|
| `extract_one.py` | pull ONE article out of a batch to test before importing 100 |
| `split_batches.py` | cut each file in half if Special:Import times out |
| `qa_language.py` | checks the text is really in the target script (make.py runs it) |
| `polish_check.py` | let an LLM improve the writing, then PROVE it added no facts |
| `seed_phrases.py` | fill in a new language — 98 strings, not 5,000 articles |
| `terms_ledger.py` | one frozen spelling per proper noun, so names never vary |
| `enrich_wikidata.py taxonlabels` | get real Telugu names for taxon families |
| `enrich_wikidata.py glossary` | curated rank/IUCN words straight from Wikidata |
| `verify_articles.py` | LLM-check ~15 articles that cover every sentence combination |
| `verify_semantics.py` | back-translate a language batch and score it against the English |
| `review_phrases.py` | back-translate a phrase bank to catch meaning drift |

---

# Where it stands

| | |
|---|---|
| **Ready** | English, Telugu, Hindi · species (14,968) and galaxies (11,405) |
| **Tamil** | 13% filled — the rest falls back to English |
| **bn, kn, gu, mr** | empty — articles come out in English |
| **cyclones, exoplanets** | configured, but no data loader written (NASA/NOAA unreachable from the sandbox this was built in) |

ID blocks are in `config.yaml` and `domains.yaml`. Every language and domain
gets its own range, so a page_id tells you both:

```
te species   22000-36999      hi species   52000-66999
te cyclones  37000-41999      hi cyclones  67000-71999
te exoplanet 42000-46999      hi exoplanet 72000-76999
te galaxies  47000-51999      hi galaxies  77000-81999
```

---

# Two things that are NOT code problems

**Nobody has read the Telugu.** The phrase banks were written by an AI. A wrong
word is one line to fix now, and thousands of pages to fix later. This is the
highest-value thing left.

**Citations are routed by provenance.** Each fact knows which dataset it came
from (`facts.COLUMN_SOURCE`), so PanTHERIA numbers cite PanTHERIA. If you add a
new trait column, add it to that map or it will be cited to nothing.

**The language check is a hard gate.** `make.py` exits 1 and refuses to present
the XML if the output is not really in the target language. `--allow-qa-fail`
overrides it.

**The wiki needs two server settings:**

```php
$wgUseInstantCommons = true;                      // or photos are red links
$wgGroupPermissions['user']['writeapi'] = true;   // or pywikibot stays blocked
```


### 3d. The lock is optional

On by default, because two runs of the same language and domain hand out the
same page ids and the second import then fails on duplicates.

Turn it off for good:

    # config.yaml
    lock_runs: false

Turn it off once:

    python3 make.py --lang te --domain species --count 500 --no-lock

With it off the run prints one line saying so, and keeping the ids apart is
yours to do.

**It never blocked running several at once anyway** — the lock is per language
AND domain, and those already have separate id blocks and separate progress
files. Both of these run together with the lock on:

    python3 make.py --lang te --domain species --count 500 &
    python3 make.py --lang hi --domain species --count 500 &
    # te writes 22xxx, hi writes 52xxx — no overlap

Only a second run of the SAME language and domain is refused, with a plain
message naming the lock file to delete if that run is dead.


### 3e. Translating the phrase bank with an external API

Use this when IndicTrans2 will not run locally. Same place in the pipeline,
same CSV, nothing downstream changes.

    export SARVAM_API_KEY="..."
    python3 seed_phrases.py export --lang ta
    python3 backend_api.py --lang ta --provider sarvam --limit 5   # cheap test
    python3 backend_api.py --lang ta --provider sarvam             # the rest
    python3 seed_phrases.py import --lang ta --machine
    python3 seed_phrases.py check  --lang ta

Providers: `sarvam`, `google`, `gemini`, `openai`, plus `mock`, `mock-picky`
and `mock-bad` for testing the plumbing offline without spending anything.
Keys come from the environment, never from a file.

**Placeholders are the thing that breaks.** Rows contain `__0__`, `__1__` where
numbers get slotted in. Translators split them, translate them, or rewrite the
digits in native numerals. A row is checked after translation and retried with
a different disguise for the token — four are tried. A row that still fails is
left BLANK, which falls back to English and is visibly incomplete, rather than
filled with something quietly wrong. `seed_phrases.py import` refuses the whole
file if a damaged row slips through.

Sarvam's `numerals_format` is pinned to `international`, because `native`
rewrites digits in the local numeral system and would turn `__0__` into `__०__`.

**GLOSSARY rows are skipped by default.** Those are technical terms — "order",
"family", "genus" in the taxonomic sense. A translator returns the everyday
word, not the one the target-language Wikipedia uses, and the wrong one then
appears in thousands of category names. Look those up by hand.
`--include-glossary` overrides.

Every call is cached in `drafts/<lang>_api_cache.json`, so re-runs are free and
a crash costs nothing. The whole project is roughly 98 rows x 7 languages = 686
calls, once.
