"""
backend_api.py — fill the phrase-bank CSV using an external translation API.

For when IndicTrans2 will not run locally. Same place in the pipeline, same CSV
in and out, so nothing downstream changes:

    python3 seed_phrases.py export --lang ta
    python3 backend_api.py --lang ta --provider sarvam        # this file
    python3 seed_phrases.py import --lang ta --machine
    python3 seed_phrases.py check  --lang ta

This touches ~98 strings per language. It is NOT called while articles are being
written, and must never be: 85,000 articles would be 85,000 calls, and the whole
reason the output is trustworthy is that the text is a small fixed set a person
can read.

    export SARVAM_API_KEY="..."        # --provider sarvam
    export GOOGLE_API_KEY="..."        # --provider google
    export GEMINI_API_KEY="..."        # --provider gemini
    export OPENAI_API_KEY="..."        # --provider openai

Keys come from the environment, never from this file. A key committed to GitHub
is scraped within hours.

THE PLACEHOLDER PROBLEM
Rows contain __0__, __1__ where numbers and names get slotted in at render time:

    "__0__ grows to about __1__ __2__ long."

Machine translation mangles these constantly — splits them, translates them,
converts the digits to native numerals, drops them. If one goes missing the
sentence is silently wrong in every article built from it.

So each row is checked after translation, and on failure retried with a
different disguise for the placeholder (four are tried). A row that still fails
is left BLANK rather than filled with something broken — blank falls back to
English, which is visibly incomplete rather than quietly wrong.
`seed_phrases.py import` refuses the file outright if any damaged row slipped
through, so a bad translation cannot reach an article either way.

GLOSSARY ROWS ARE SKIPPED BY DEFAULT.
Those are technical terms — "order", "family", "genus" in the taxonomic sense.
A translator gives you the everyday word, not the one the target-language
Wikipedia uses, and the wrong one then appears in 5,000 category names. Look
those up by hand. --include-glossary if you disagree.

COST AND RESUMABILITY
Every call is cached in drafts/<lang>_api_cache.json keyed by the text. Re-runs
are free. A crash costs nothing. Delete the cache to force a refetch.
Roughly 98 rows x 7 languages = ~686 calls for the whole project, once.
"""
import argparse, csv, hashlib, json, os, pathlib, re, sys, time
import urllib.error, urllib.parse, urllib.request

TOKEN = re.compile(r"__(\d+)__")

# Four disguises for a placeholder, tried in order. Plain __0__ usually works;
# the others are for models that insist on "helping".
DISGUISES = [
    ("__{}__",   r"__(\d+)__"),
    ("{{{}}}",   r"\{(\d+)\}"),
    ("XX{}XX",   r"XX(\d+)XX"),
    ("<x{}/>",   r"<x(\d+)\s*/>"),
]

# Sarvam wants BCP-47-ish codes; Google wants plain ISO-639.
SARVAM_LANG = {"hi": "hi-IN", "te": "te-IN", "ta": "ta-IN", "bn": "bn-IN",
               "kn": "kn-IN", "gu": "gu-IN", "mr": "mr-IN", "pa": "pa-IN",
               "ml": "ml-IN", "or": "od-IN", "as": "as-IN", "en": "en-IN"}

LANG_NAME = {"hi": "Hindi", "te": "Telugu", "ta": "Tamil", "bn": "Bengali",
             "kn": "Kannada", "gu": "Gujarati", "mr": "Marathi",
             "pa": "Punjabi", "ml": "Malayalam", "or": "Odia"}


# --------------------------------------------------------------- disguises

def apply_disguise(text, fmt):
    """__0__ -> whatever this disguise looks like."""
    return TOKEN.sub(lambda m: fmt.format(m.group(1)), text)


def restore(text, pattern):
    """Whatever came back -> __0__ again."""
    return re.sub(pattern, lambda m: f"__{m.group(1)}__", text)


def placeholders_ok(src, out):
    """Same set of placeholders in, same set out. Order may change — Indic word
    order differs from English and that is expected and fine."""
    return sorted(TOKEN.findall(src)) == sorted(TOKEN.findall(out))


# --------------------------------------------------------------- providers

def _post(url, payload, headers, timeout=60):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def t_sarvam(text, lang, key):
    # POST https://api.sarvam.ai/translate, key in the api-subscription-key
    # header, text in `input`, answer in `translated_text`.
    # numerals_format is pinned to international: `native` rewrites digits in
    # the local numeral system, which would turn __0__ into __०__ and break
    # every placeholder in the row.
    out = _post("https://api.sarvam.ai/translate",
                {"input": text,
                 "source_language_code": "en-IN",
                 "target_language_code": SARVAM_LANG.get(lang, f"{lang}-IN"),
                 "model": "sarvam-translate:v1",
                 "numerals_format": "international"},
                {"api-subscription-key": key})
    return out["translated_text"]


def t_google(text, lang, key):
    # Cloud Translation Basic (v2) takes an API key as a query parameter.
    # format=text, because the default is html and it would escape our markup.
    url = ("https://translation.googleapis.com/language/translate/v2?"
           + urllib.parse.urlencode({"key": key}))
    out = _post(url, {"q": [text], "source": "en", "target": lang,
                      "format": "text"}, {})
    return out["data"]["translations"][0]["translatedText"]


LLM_PROMPT = """Translate this sentence from English into {language}.

Rules:
- Keep every {ph} token exactly as it is. Do not translate them, do not change
  the digits inside them, do not add or remove any.
- You may move them anywhere in the sentence. Word order differs and that is fine.
- '' and ''' are wiki markup for italic and bold. Keep them where they are.
- This is for an encyclopedia. Use plain, formal, everyday written {language}.
- Reply with the translation only. No quotes, no explanation, no alternatives.

{text}"""


def t_gemini(text, lang, key, model="gemini-2.0-flash"):
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{model}:generateContent?" + urllib.parse.urlencode({"key": key}))
    prompt = LLM_PROMPT.format(language=LANG_NAME.get(lang, lang),
                               ph="__0__", text=text)
    out = _post(url, {"contents": [{"parts": [{"text": prompt}]}],
                      "generationConfig": {"temperature": 0}}, {})
    return out["candidates"][0]["content"]["parts"][0]["text"].strip()


def t_openai(text, lang, key, model="gpt-4o-mini"):
    prompt = LLM_PROMPT.format(language=LANG_NAME.get(lang, lang),
                               ph="__0__", text=text)
    out = _post("https://api.openai.com/v1/chat/completions",
                {"model": model, "temperature": 0,
                 "messages": [{"role": "user", "content": prompt}]},
                {"Authorization": f"Bearer {key}"})
    return out["choices"][0]["message"]["content"].strip()


def t_mock(text, lang, key):
    """Offline provider, for testing the plumbing without spending anything."""
    return "«" + text + "»"


def t_mock_picky(text, lang, key):
    """Offline provider that mangles __0__ but leaves other disguises alone —
    the common real case, where swapping the disguise rescues the row."""
    return "«" + TOKEN.sub("", text) + "»"


def t_mock_bad(text, lang, key):
    """Offline provider that destroys EVERY disguise, to prove a row that
    cannot be rescued is left blank rather than filled with something broken."""
    out = text
    for _, pattern in DISGUISES:
        out = re.sub(pattern, "", out)
    return "«" + out + "»"


PROVIDERS = {"sarvam": (t_sarvam, "SARVAM_API_KEY"),
             "google": (t_google, "GOOGLE_API_KEY"),
             "gemini": (t_gemini, "GEMINI_API_KEY"),
             "openai": (t_openai, "OPENAI_API_KEY"),
             "mock": (t_mock, None),
             "mock-picky": (t_mock_picky, None),
             "mock-bad": (t_mock_bad, None)}


# ------------------------------------------------------------------- cache

class Cache:
    def __init__(self, path):
        self.path = pathlib.Path(path)
        self.d = {}
        if self.path.exists():
            try:
                self.d = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.d = {}

    @staticmethod
    def key(provider, lang, text):
        return hashlib.sha1(
            f"{provider}|{lang}|{text}".encode("utf-8")).hexdigest()[:16]

    def get(self, provider, lang, text):
        return self.d.get(self.key(provider, lang, text))

    def put(self, provider, lang, text, value):
        self.d[self.key(provider, lang, text)] = value

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(self.d, ensure_ascii=False, indent=0),
                       encoding="utf-8")
        os.replace(tmp, self.path)


# ------------------------------------------------------------------- work

def translate_row(fn, text, lang, key, pause, retries=3):
    """Try each disguise until the placeholders come back intact.

    Returns (translation, disguise_used) or (None, reason)."""
    if not TOKEN.search(text):
        got = call(fn, text, lang, key, pause, retries)
        return (got, "none") if got is not None else (None, "api_failed")

    last = None
    for fmt, pattern in DISGUISES:
        sent = apply_disguise(text, fmt)
        got = call(fn, sent, lang, key, pause, retries)
        if got is None:
            return None, "api_failed"
        out = restore(got, pattern)
        if placeholders_ok(text, out):
            return out, fmt
        last = out
    return None, "placeholders_damaged"


def call(fn, text, lang, key, pause, retries):
    for attempt in range(retries):
        try:
            out = fn(text, lang, key)
            time.sleep(pause)
            return out
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "replace")[:200]
            except Exception:
                pass
            if e.code in (401, 403):
                sys.exit(f"\nthe API rejected the key ({e.code}). "
                         f"Check the environment variable.\n{body}")
            if e.code == 429 or 500 <= e.code < 600:
                wait = 2 ** attempt * 2
                print(f"\n  {e.code}, waiting {wait}s", flush=True)
                time.sleep(wait)
                continue
            print(f"\n  HTTP {e.code}: {body}", file=sys.stderr)
            return None
        except Exception as e:
            if attempt == retries - 1:
                print(f"\n  {type(e).__name__}: {e}", file=sys.stderr)
                return None
            time.sleep(2 ** attempt)
    return None


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lang", required=True)
    ap.add_argument("--provider", default="sarvam", choices=sorted(PROVIDERS))
    ap.add_argument("--csv", help="default drafts/<lang>_strings.csv")
    ap.add_argument("--limit", type=int,
                    help="only this many rows — use 5 for a cheap first test")
    ap.add_argument("--overwrite", action="store_true",
                    help="refill rows that already have a translation")
    ap.add_argument("--include-glossary", action="store_true",
                    help="translate GLOSSARY rows too (default: leave them for "
                         "a person — a wrong term lands in 5,000 category names)")
    ap.add_argument("--pause", type=float, default=0.2,
                    help="seconds between calls (default 0.2)")
    ap.add_argument("--no-cache", action="store_true")
    a = ap.parse_args()

    fn, env = PROVIDERS[a.provider]
    key = os.environ.get(env, "") if env else ""
    if env and not key:
        sys.exit(f"set {env} first:\n    export {env}=\"...\"")

    src = pathlib.Path(a.csv or f"drafts/{a.lang}_strings.csv")
    if not src.exists():
        sys.exit(f"no such file: {src}\n"
                 f"run: python3 seed_phrases.py export --lang {a.lang}")

    rows = list(csv.DictReader(open(src, encoding="utf-8")))
    cache = Cache(f"drafts/{a.lang}_api_cache.json")

    todo = [r for r in rows
            if (a.overwrite or not (r.get("translation") or "").strip())
            and (a.include_glossary or r.get("kind") != "GLOSSARY")]
    if a.limit:
        todo = todo[:a.limit]

    skipped_glossary = sum(1 for r in rows if r.get("kind") == "GLOSSARY") \
        if not a.include_glossary else 0

    print(f"{src}: {len(rows)} rows, {len(todo)} to translate "
          f"via {a.provider}")
    if skipped_glossary:
        print(f"  {skipped_glossary} GLOSSARY row(s) left blank on purpose — "
              f"look those up on the {a.lang} Wikipedia")
    print()

    filled = cached = failed = 0
    failures = []
    for i, row in enumerate(todo, 1):
        text = row["english_masked"]
        hit = None if a.no_cache else cache.get(a.provider, a.lang, text)
        if hit:
            row["translation"] = hit
            cached += 1
            filled += 1
        else:
            out, how = translate_row(fn, text, a.lang, key, a.pause)
            if out is None:
                failed += 1
                failures.append((row["key"], how))
            else:
                row["translation"] = out
                cache.put(a.provider, a.lang, text, out)
                filled += 1
                if not a.no_cache and filled % 10 == 0:
                    cache.save()      # checkpoint, so a crash costs nothing
        print(f"\r  {i}/{len(todo)}  filled {filled}  failed {failed}",
              end="", flush=True)
    print()

    if not a.no_cache:
        cache.save()

    with open(src, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)

    print(f"\nfilled  : {filled}  ({cached} from cache, free)")
    print(f"failed  : {failed}")
    if failures:
        print("\nleft blank rather than filled with something broken:")
        for k, why in failures[:12]:
            print(f"  {k:<40} {why}")
        if len(failures) > 12:
            print(f"  ... and {len(failures) - 12} more")
        print("\n  placeholders_damaged = the API would not leave __0__ alone.")
        print("  Fill those rows by hand, or try another --provider.")
    print(f"\nwrote   : {src}")
    print(f"\nNext:\n"
          f"    python3 seed_phrases.py import --lang {a.lang} --machine\n"
          f"    python3 seed_phrases.py check  --lang {a.lang}\n"
          f"    python3 review_phrases.py      --lang {a.lang}\n"
          f"\nThen read the file yourself. {len(rows)} lines is one evening, "
          f"and it is the only review that happens before 5,000 articles.")


if __name__ == "__main__":
    main()
