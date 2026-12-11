# Quickstart

```bash
pip install jinja2 pyyaml pandas pyreadr        # pywikibot only if you upload by API
```

## One command does everything

```bash
python make.py --lang te --count 500
```

Downloads the data, builds records, picks the 500 species with the most
trait data, renders the articles, checks them, splits into import-sized
files and writes the link lists.

Output lands in `output/te/`:

```
te_batch_0001.xml ... 100 pages each, import these
manifest_te.csv       page_id -> title -> species -> which file
te_links.txt          every page URL
te_wikilist.txt       wiki markup, to paste as an index page
rejected_te.csv       anything that failed a check, and why
```

## Other things you will want

```bash
python make.py --list                             # which languages are ready
python make.py --lang te --count 500 --enrich     # add photos + IUCN (needs network)
python make.py --lang hi --count 2000             # another language
python make.py --lang te --count 500 --chunk 25   # if 100 times out on import
python make.py --lang te --count 500 --title-mode sci   # Latin titles only
```

## Uploading

Browser: `Special:Import`, one file at a time, Interwiki prefix **blank**.

pywikibot:
```bash
python upload.py --xml "output/te/te_batch_*.xml" --live
```
Needs `writeapi` enabled on the wiki. See CREDENTIALS.md.

## Filling in a new language

```bash
python seed_phrases.py export --lang ta      # 98 rows to a CSV
python backend_indictrans2.py --lang ta      # optional machine draft
python seed_phrases.py import --lang ta --machine
python seed_phrases.py check  --lang ta
python terms_ledger.py extract --lang ta     # proper nouns, one spelling each
```

## Current state

| lang | status |
|---|---|
| en, te, hi | ready |
| ta | 13% filled |
| bn, kn, gu, mr | stubs — articles come out in English |

14,968 species available (birds + mammals). AmphiBIO is bundled but its file
is corrupt; download the original CSV to add ~6,700 amphibians.
