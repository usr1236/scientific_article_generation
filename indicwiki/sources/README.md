# Data loaders

| file | domain | status |
|---|---|---|
| `traitsource.py` (top level) | species | **tested** — 14,968 birds + mammals |
| `openngc.py` | galaxies | **tested** — 11,405 objects with full data |
| `ibtracs.py` | cyclones | **written, never run** — NOAA unreachable from the sandbox this was built in |
| `nasa_exoplanet.py` | exoplanets | **written, never run** — same reason |

Each loader writes `data/raw/<domain>.jsonl` in one shape:

```json
{"id": "...", "name": "...", "image": null,
 "fields":  {"anything the phrase bank references"},
 "facts":   {"derived keys, e.g. brightness: naked_eye"},
 "sources_text": ["* Citation [url]"],
 "external": ["* [url Label]"],
 "categories": [...], "domain": "..."}
```

`fields` are injected into the Jinja templates by name, so adding a column means
adding it here and referencing `{{ column }}` in the phrase bank. No code change.

Run the untested two in Colab first — it can reach NASA and NOAA.
