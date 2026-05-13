"""
========================================================================
  UNIFIED PIPELINE FLAGS - EDIT THESE TO CONTROL BEHAVIOUR
========================================================================
"""


SOURCE_MODE = "sciwiki"


WIKIPEDIA_XML_INPUT = "data/samples/wikipedia_export.xml"


DOMAIN = "species"


INPUT_MODE  = "single"
SINGLE_QID  = "Q170461"


USE_EXTERNAL_VERIFICATION = True


USE_GBIF      = True
USE_PUBCHEM   = True
USE_CROSSREF  = True


USE_LLM = "none"


LLM_API_PROVIDER = "anthropic"
LLM_API_MODEL    = "claude-opus-4-7"


LLM_HF_MODEL     = "meta-llama/Llama-3.1-8B-Instruct"
LLM_HF_DEVICE    = "cuda"


LLM_OLLAMA_HOST  = "http://localhost:11434"
LLM_OLLAMA_MODEL = "llama3.1:8b"
LLM_POLISH_MIN_CHARS = 30


USE_TRANSLATION     = True


TRANSLATION_BACKEND = "google"


import os as _os
SARVAM_API_KEY     = _os.getenv("SARVAM_API_KEY",     "")
SARVAM_API_URL     = _os.getenv("SARVAM_API_URL",     "https://api.sarvam.ai/translate")


SARVAM_TRANSLATION_MODE = _os.getenv("SARVAM_TRANSLATION_MODE", "")
AI4BHARAT_API_KEY  = _os.getenv("AI4BHARAT_API_KEY",  "")
AI4BHARAT_API_URL  = _os.getenv("AI4BHARAT_API_URL",  "https://api.ai4bharat.org/translate")
BHASHINI_API_KEY   = _os.getenv("BHASHINI_API_KEY",   "")
BHASHINI_API_URL   = _os.getenv("BHASHINI_API_URL",   "https://meity-auth.ulcacontrib.org/ulca/apis/v0/model/compute")


USE_TRANSLITERATION     = False
TRANSLITERATION_BACKEND = "indicxlit"


USE_WIKI_LOOKUP   = False
USE_WIKI_CONTEXT  = False
WIKI_CACHE_PATH   = "data/cache/wiki_lookup_cache.json"
WIKI_USER_AGENT   = "UnifiedArticlePipeline/1.0 (research)"


TARGET_LANG = "hi"
SOURCE_LANG = "hi"


TEMPLATE_MODE = "per_language"


OUTPUT_FORMAT = "xml"
OUTPUT_DIR    = "output"
RANDOM_SEED   = 42


USE_REGISTRY  = True
REGISTRY_PATH = "output/registry.json"
UPDATE_MODE   = "force"


PYWIKIBOT_SUMMARY     = "Automated article update via UnifiedArticlePipeline"
PYWIKIBOT_SITE_FAMILY = "wikipedia"
PYWIKIBOT_SITE_CODE   = "test"


PYWIKIBOT_XML_INPUT          = ""
PYWIKIBOT_XML_DRY_RUN        = True
PYWIKIBOT_XML_LIMIT          = None
PYWIKIBOT_XML_SKIP_EXISTING  = False
PYWIKIBOT_XML_ONLY_MAIN      = True
PYWIKIBOT_XML_MINOR_EDIT     = False
PYWIKIBOT_XML_SLEEP_SECONDS  = 0.0


import os as _os
CROSSREF_MAILTO  = _os.getenv("CROSSREF_MAILTO", "")
CROSSREF_TIMEOUT = 15


SCIWIKI_ENABLED       = True
SCIWIKI_PROJECT_NAME  = "SciWiki"


SCIWIKI_MODE = "single"


SCIWIKI_XML_WRITE_BULK  = False
SCIWIKI_XML_WRITE_SPLIT = True
SCIWIKI_SPLIT_XML_DIR   = "split_xml"


SCIWIKI_SINGLE_TITLES = [
    "नीम",
]


SCIWIKI_ROUTING = "source_first"


SCIWIKI_FALLBACK_TO_ENGLISH = True


SCIWIKI_LANGUAGE_NAMES = {
    "en": "English",  "te": "Telugu",   "hi": "Hindi",
    "ta": "Tamil",    "kn": "Kannada",  "ml": "Malayalam",
    "bn": "Bengali",  "mr": "Marathi",  "gu": "Gujarati",
}
SCIWIKI_DOMAIN_NAMES = {
    "species":           "Species",
    "chemicals":         "Chemical",
    "minerals":          "Mineral",
    "astronomy":         "Astronomy",
    "biography":         "Biography",
    "disease":           "Disease",
    "scholarly_article": "Scholarly",
}


XML_ARTICLE_ID_START = 60000


SCIWIKI_LANGUAGE_TARGETS = {
    "te": 30000,
    "hi": 30000,
    "ta": 5000,
    "bn": 5000,
    "kn": 5000,
    "gu": 5000,
    "mr": 5000,
}


SCIWIKI_TRANSLATE_WIKIDATA_FALLBACK = True


TARGET_WIKI_HAS_TAXONBAR    = False
TARGET_WIKI_HAS_SPECIESBOX  = False
TARGET_WIKI_HAS_CHEMBOX     = False
TARGET_WIKI_HAS_REFLIST     = True


BATCH_SIZE   = 50
MAX_RECORDS  = 1
MIN_ARTICLE_WORDS = 303
LOG_LEVEL    = "INFO"
DRY_RUN      = False
HTTP_TIMEOUT = 30
