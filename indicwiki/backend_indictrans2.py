"""
backend_indictrans2.py — draft a phrase bank with IndicTrans2, locally.

Fills the `translation` column of the CSV that seed_phrases.py exported. Runs on
your machine, no API, no rate limits. Chosen over a frontier model because
IndicTrans2 was trained on Indic-native corpora (Samanantar, BPCC) rather than
English-centric web text, so its mistakes are DIFFERENT from a frontier model's.
That matters if you later run consensus or back-translation: two systems with the
same blind spot agreeing tells you nothing.

    pip install torch transformers indictranstoolkit

If this will not install or run, use backend_api.py instead —
same CSV in and out, an external API in the middle.

    python seed_phrases.py export --lang ta
    python backend_indictrans2.py --lang ta
    python seed_phrases.py import --lang ta --machine
    python seed_phrases.py check  --lang ta

NOT TESTED against the real model — I had no network access to HuggingFace when
writing this. Expect to fix small things on first run. What IS certain: whatever
comes out, `seed_phrases.py import` verifies every __N__ placeholder survived and
refuses the whole file if any went missing. So a bad translation cannot silently
reach an article.

THE PLACEHOLDER PROBLEM. Rows contain __0__, __1__ standing in for Jinja slots.
MT models often mangle these — splitting them, translating them, or dropping them.
Two defences here: IndicProcessor's own entity masking, and a retry that wraps
survivors differently. Anything still broken is reported, left blank, and falls
back to English rather than shipping damaged.
"""
import argparse, csv, pathlib, re, sys

# FLORES-200 codes. IndicTrans2 will not accept "ta" or "hi".
FLORES = {
    "te": "tel_Telu", "hi": "hin_Deva", "ta": "tam_Taml", "bn": "ben_Beng",
    "kn": "kan_Knda", "gu": "guj_Gujr", "mr": "mar_Deva", "as": "asm_Beng",
    "ml": "mal_Mlym", "pa": "pan_Guru", "or": "ory_Orya", "ur": "urd_Arab",
}
TOKEN = re.compile(r"__(\d+)__")

MODELS = {
    "1B": "ai4bharat/indictrans2-en-indic-1B",          # better quality
    "200M": "ai4bharat/indictrans2-en-indic-dist-200M",  # distilled, fits small GPUs / CPU
}


def load(model_key, device):
    import torch
    from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
    from IndicTransToolkit.processor import IndicProcessor

    name = MODELS[model_key]
    print(f"loading {name} on {device} — first run downloads several GB", file=sys.stderr)
    tok = AutoTokenizer.from_pretrained(name, trust_remote_code=True)
    model = AutoModelForSeq2SeqLM.from_pretrained(
        name, trust_remote_code=True,
        torch_dtype=torch.float16 if device == "cuda" else torch.float32,
    ).to(device).eval()
    return tok, model, IndicProcessor(inference=True)


def translate(batch, tok, model, ip, tgt, device, max_new=256):
    import torch
    pre = ip.preprocess_batch(batch, src_lang="eng_Latn", tgt_lang=tgt)
    enc = tok(pre, truncation=True, padding="longest", max_length=512,
              return_tensors="pt").to(device)
    with torch.inference_mode():
        out = model.generate(**enc, num_beams=5, num_return_sequences=1,
                             max_new_tokens=max_new, min_length=0)
    dec = tok.batch_decode(out, skip_special_tokens=True,
                           clean_up_tokenization_spaces=True)
    return ip.postprocess_batch(dec, lang=tgt)


def tokens_ok(src, out):
    return sorted(TOKEN.findall(src)) == sorted(TOKEN.findall(out))


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lang", required=True, choices=sorted(FLORES))
    ap.add_argument("--csv", help="default drafts/<lang>_strings.csv")
    ap.add_argument("--model", default="1B", choices=sorted(MODELS))
    ap.add_argument("--device", default="auto")
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--skip-glossary", action="store_true",
                    help="leave GLOSSARY rows blank — rank names and IUCN categories are "
                         "better copied from Wikidata labels than machine-translated")
    a = ap.parse_args()

    src = pathlib.Path(a.csv or f"drafts/{a.lang}_strings.csv")
    if not src.exists():
        sys.exit(f"no such file: {src} — run `seed_phrases.py export --lang {a.lang}` first")

    device = a.device
    if device == "auto":
        import torch
        device = "cuda" if torch.cuda.is_available() else "cpu"

    rows = list(csv.DictReader(open(src, encoding="utf-8")))
    todo = [r for r in rows
            if not (r["translation"] or "").strip()
            and not (a.skip_glossary and r["kind"] == "GLOSSARY")]
    if not todo:
        sys.exit("nothing to translate — every row is already filled")

    tok, model, ip = load(a.model, device)
    tgt = FLORES[a.lang]

    done = damaged = 0
    for i in range(0, len(todo), a.batch):
        chunk = todo[i:i + a.batch]
        outs = translate([r["english_masked"] for r in chunk], tok, model, ip, tgt, device)
        for r, o in zip(chunk, outs):
            o = o.strip()
            if tokens_ok(r["english_masked"], o):
                r["translation"] = o
                done += 1
            else:
                # one retry with spaced tokens, which survive tokenisation better
                spaced = TOKEN.sub(lambda m: f" __{m.group(1)}__ ", r["english_masked"])
                retry = translate([spaced], tok, model, ip, tgt, device)[0].strip()
                if tokens_ok(r["english_masked"], retry):
                    r["translation"] = re.sub(r"\s+", " ", retry)
                    done += 1
                else:
                    r["note"] = "placeholders damaged by MT — translate this row by hand"
                    damaged += 1
        print(f"  {min(i + a.batch, len(todo))}/{len(todo)}", file=sys.stderr)

    with open(src, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)

    print(f"\nfilled {done}, left blank {damaged} (placeholders did not survive)")
    print(f"wrote {src}\n")
    print(f"Next: python seed_phrases.py import --lang {a.lang} --machine")
    print(f"      python seed_phrases.py check  --lang {a.lang}")
    print("\n--machine stamps the result MACHINE_DRAFT_NEEDS_REVIEW so it cannot")
    print("quietly graduate to trusted. A speaker still has to read these 98 rows.")


if __name__ == "__main__":
    main()
