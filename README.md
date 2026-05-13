# Unified Article Generation Pipeline

End-to-end pipeline for wiki article generation and translation, selected by
`SOURCE_MODE` in `config/flags.py` or overridden from CLI .

Run all commands from the project root directory (the folder that contains
`main.py`). Example:

```bash
cd sciwiki_article_generator
```

```python
SOURCE_MODE = "wikidata"   # synthesize stubs from Wikidata
SOURCE_MODE = "wikipedia"  # translate from MediaWiki XML exports
SOURCE_MODE = "sciwiki"    # route per-topic across native wiki / wikidata / en->target translation 
```

---

## Modes and when to use them 

| Goal | Mode |
|---|---|
| Bootstrap many stub pages from structured data | `wikidata` |
| Translate existing exported wiki articles | `wikipedia` |
| Topic-batch production with routing/fallback logic | `sciwiki` |

---

## Quick setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 main.py --help
```

---

## Minimal config presets (copy-paste)

Use one preset at a time in `config/flags.py`, then run `python3 main.py`.

### Preset A: Wikipedia XML -> translated XML .

```python
SOURCE_MODE = "wikipedia"
WIKIPEDIA_XML_INPUT = "data/input/wikipedia_export.xml"
SOURCE_LANG = "en"
TARGET_LANG = "te"
OUTPUT_FORMAT = "xml"
USE_TRANSLATION = True
TRANSLATION_BACKEND = "google"
MAX_RECORDS = 50
```

### Preset B: Wikidata single-QID stub generation

```python
SOURCE_MODE = "wikidata"
DOMAIN = "species"
INPUT_MODE = "single"
SINGLE_QID = "Q170461"
TARGET_LANG = "hi"
OUTPUT_FORMAT = "xml"
USE_EXTERNAL_VERIFICATION = True
MAX_RECORDS = 1
```

### Preset C: SciWiki bulk from topics CSV

```python
SOURCE_MODE = "sciwiki"
SCIWIKI_MODE = "bulk"
TARGET_LANG = "hi"
SOURCE_LANG = "en"
OUTPUT_FORMAT = "xml"
TRANSLATION_BACKEND = "google"
SCIWIKI_XML_WRITE_BULK = True
SCIWIKI_XML_WRITE_SPLIT = False
MAX_RECORDS = 100
```

For SciWiki bulk, first make sure `data/input/topics.csv` exists (generate with
`python3 -m sciwiki.topic_collector`).

### Preset D: SciWiki single mode (titles list)

```python
SOURCE_MODE = "sciwiki"
SCIWIKI_MODE = "single"
TARGET_LANG = "hi"
SOURCE_LANG = "en"
OUTPUT_FORMAT = "wiki"
TRANSLATION_BACKEND = "google"
SCIWIKI_SINGLE_TITLES = ["नीम", "Ficus religiosa"]
MAX_RECORDS = 10
```

Run either:

```bash
python3 main.py
```

or override titles from CLI:

```bash
python3 main.py --mode sciwiki --sciwiki-mode single --titles "नीम" "Ficus religiosa"
```

---

## CLI (authoritative)

Current CLI options are implemented in `main.py`:

```bash
python3 main.py --help
```

Key options:

- `--mode {wikidata,wikipedia,sciwiki}`
- `--sciwiki-mode {bulk,single}`
- `--lang <code>`
- `--max <N>`
- `--titles <title1> <title2> ...` (SciWiki single mode)
- `--split-xml` / `--no-bulk-xml` / `--split-xml-dir <name>` (SciWiki bulk XML controls)
- `--upload-xml <path>` plus upload safety flags (`--upload-live`, `--upload-limit`, `--upload-skip-existing`)

---

## Wikipedia mode

Reads a MediaWiki XML export, translates article prose while preserving wiki
syntax, and writes output under `output/<lang>/wikipedia/`.

1) Put an export file somewhere local, for example:

```text
data/input/wikipedia_export.xml
```

2) Set flags in `config/flags.py`:

```python
SOURCE_MODE = "wikipedia"
WIKIPEDIA_XML_INPUT = "data/input/wikipedia_export.xml"
SOURCE_LANG = "en"
TARGET_LANG = "te"
OUTPUT_FORMAT = "xml"
TRANSLATION_BACKEND = "google"
```

3) Run:

```bash
python3 main.py
```

Typical output:

```text
output/te/wikipedia/import.xml
```

Note: `data/samples/wikipedia_export.xml` is a documented example path, not a
guaranteed bundled file.

---

## Wikidata mode

Fetches records (bulk SPARQL or single QID), validates/renders via templates,
and writes selected output format.

Example flags:

```python
SOURCE_MODE = "wikidata"
DOMAIN = "species"      # e.g. species, chemicals, minerals, astronomy...
INPUT_MODE = "single"   # "single" or "bulk"
SINGLE_QID = "Q170461"
TARGET_LANG = "hi"
OUTPUT_FORMAT = "xml"
```

Run:

```bash
python3 main.py
```

---

## SciWiki mode

SciWiki can run in `bulk` (from CSV topics) or `single` (ad-hoc titles).

### Single mode (quick manual generation)

```bash
python3 main.py --mode sciwiki --sciwiki-mode single --titles "नीम" "Ficus religiosa"
```

Output path:

```text
output/<lang>/sciwiki/single/*.wiki
```

### Bulk mode

Create/update topics first:

```bash
python3 -m sciwiki.topic_collector
```

Then run:

```bash
python3 main.py --mode sciwiki --sciwiki-mode bulk --lang hi --max 100
```

Bulk output:

```text
output/hi/sciwiki/sciwiki_import.xml
```

Split XML options:

```bash
python3 main.py --mode sciwiki --sciwiki-mode bulk --lang hi --max 100 --split-xml
python3 main.py --mode sciwiki --sciwiki-mode bulk --lang hi --max 100 --split-xml --no-bulk-xml
python3 main.py --mode sciwiki --sciwiki-mode bulk --lang hi --max 100 --split-xml --split-xml-dir per_article_xml
```

### Multi-language SciWiki batch

Uses `SCIWIKI_LANGUAGE_TARGETS` in `config/flags.py`.

```bash
python3 -m sciwiki.multilang
python3 -m sciwiki.multilang --langs hi te --max 25
```

---

## Pywikibot XML upload

Recommended flow remains:

```text
Generate XML -> import via MediaWiki Special:Import
```

If Special:Import is unavailable, upload page-by-page via Pywikibot.

Dry-run preview (no writes):

```bash
python3 main.py --upload-xml output/hi/sciwiki/sciwiki_import.xml --upload-limit 5
```

Live upload:

```bash
python3 main.py --upload-xml output/hi/sciwiki/sciwiki_import.xml --upload-live
```

Direct module usage:

```bash
python3 -m output.xml_uploader output/hi/sciwiki/sciwiki_import.xml --limit 5
```

Setup:

```bash
pip install pywikibot
pwb generate_user_files
```

Configure site in `config/flags.py`:

```python
PYWIKIBOT_SITE_FAMILY = "wikipedia"
PYWIKIBOT_SITE_CODE = "test"
PYWIKIBOT_SUMMARY = "Automated article update via UnifiedArticlePipeline"
```

---

## Sarvam translation backend

Enable in `config/flags.py`:

```python
USE_TRANSLATION = True
TRANSLATION_BACKEND = "sarvam"
SOURCE_LANG = "en"
TARGET_LANG = "hi"
```

Set API key via environment:

```bash
export SARVAM_API_KEY="your_sarvam_key_here"
python3 main.py --mode sciwiki --sciwiki-mode bulk --lang hi --max 100
```

Optional:

```bash
export SARVAM_TRANSLATION_MODE="formal"
```

---

## Project structure

```text
unified_pipeline/
├── config/flags.py
├── extractors/
├── verifiers/
├── renderers/
├── templates/
├── locales/
├── wiki_translate/
├── translators/
├── llm_clients/
├── sciwiki/
├── output/
├── data/
├── tests/
└── main.py
```

---

## Tests

Run:

```bash
pytest tests/
```

Test count can change over time; use collection output to see current total:

```bash
pytest --collect-only -q
```
