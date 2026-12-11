"""
xmlexport.py — wikitext pages -> MediaWiki export-0.11 XML, split into chunks.

Two things worth knowing before you rely on the ID numbering:

1. Special:Import and maintenance/importDump.php assign their own page_id values
   on the receiving wiki. The <id> we write is honoured only by a direct database
   restore. Treat the index as YOUR identifier — it is written to manifest.csv so
   you can map "article 22417" back to a QID and a title — and verify against your
   own sandbox with a 10-page test batch before committing to a numbering scheme.
2. Chunk size matters more than it looks. Special:Import runs in one request; past
   roughly 1,000 pages you will hit max_execution_time or upload_max_filesize.
   For the full 85,000 use maintenance/importDump.php from the shell instead.
"""
import csv, hashlib, pathlib
from xml.sax.saxutils import escape

NAMESPACES = [(-2, "Media"), (-1, "Special"), (0, ""), (1, "Talk"), (2, "User"),
              (3, "User talk"), (4, "Project"), (5, "Project talk"), (6, "File"),
              (7, "File talk"), (8, "MediaWiki"), (9, "MediaWiki talk"),
              (10, "Template"), (11, "Template talk"), (12, "Help"), (13, "Help talk"),
              (14, "Category"), (15, "Category talk")]


def mw_sha1(text):
    """MediaWiki stores revision sha1 as base36, left-padded to 31 chars."""
    n = int(hashlib.sha1(text.encode("utf-8")).hexdigest(), 16)
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    s = ""
    while n:
        n, rem = divmod(n, 36)
        s = digits[rem] + s
    return (s or "0").rjust(31, "0")


def header(site, lang):
    ns = "\n".join(
        f'      <namespace key="{k}" case="first-letter">{escape(v)}</namespace>' if v
        else f'      <namespace key="{k}" case="first-letter" />' for k, v in NAMESPACES)
    return (
        '<mediawiki xmlns="http://www.mediawiki.org/xml/export-0.11/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:schemaLocation="http://www.mediawiki.org/xml/export-0.11/ '
        'http://www.mediawiki.org/xml/export-0.11.xsd" '
        f'version="0.11" xml:lang="{lang}">\n'
        "  <siteinfo>\n"
        f'    <sitename>{escape(site["sitename"])}</sitename>\n'
        f'    <dbname>{escape(site["dbname"])}</dbname>\n'
        f'    <base>{escape(site["base"])}</base>\n'
        f'    <generator>{escape(site["generator"])}</generator>\n'
        f'    <case>{site["case"]}</case>\n'
        f"    <namespaces>\n{ns}\n    </namespaces>\n"
        "  </siteinfo>\n")


def page_xml(title, page_id, rev_id, text, timestamp, contributor, comment):
    body = escape(text)
    return (
        "  <page>\n"
        f"    <title>{escape(title)}</title>\n"
        "    <ns>0</ns>\n"
        f"    <id>{page_id}</id>\n"
        "    <revision>\n"
        f"      <id>{rev_id}</id>\n"
        f"      <timestamp>{timestamp}</timestamp>\n"
        "      <contributor>\n"
        f'        <username>{escape(contributor["username"])}</username>\n'
        f'        <id>{contributor["id"]}</id>\n'
        "      </contributor>\n"
        f"      <comment>{escape(comment)}</comment>\n"
        "      <model>wikitext</model>\n"
        "      <format>text/x-wiki</format>\n"
        f'      <text bytes="{len(text.encode("utf-8"))}" xml:space="preserve">{body}</text>\n'
        f"      <sha1>{mw_sha1(text)}</sha1>\n"
        "    </revision>\n"
        "  </page>\n")


class ChunkedWriter:
    def __init__(self, outdir, lang, site, chunk_size, timestamp, contributor,
                 rev_offset, domain="species"):
        self.dir = pathlib.Path(outdir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lang, self.site, self.chunk_size = lang, site, chunk_size
        self.domain = domain
        self.timestamp, self.contributor, self.rev_offset = timestamp, contributor, rev_offset
        self.fh = None
        self.n_in_chunk = 0
        self.chunk_no = 0
        self.files = []
        self.manifest = open(self.dir / f"manifest_{lang}.csv", "w", newline="", encoding="utf-8")
        self.csv = csv.writer(self.manifest)
        # The domain column is what lets registry.py tell a galaxies batch from
        # a species one: both are written to manifest_<lang>.csv, so without it
        # recovery mixes the two and hands out ids from the wrong block.
        self.csv.writerow(["page_id", "rev_id", "lang", "domain", "title",
                           "qid", "words", "chunk_file"])
        self.manifest.flush()

    def _roll(self):
        if self.fh:
            self.fh.write("</mediawiki>\n")
            self.fh.close()
        self.chunk_no += 1
        name = f"{self.lang}_batch_{self.chunk_no:04d}.xml"
        self.files.append(name)
        self.fh = open(self.dir / name, "w", encoding="utf-8")
        self.fh.write(header(self.site, self.lang))
        self.n_in_chunk = 0

    def add(self, title, page_id, text, qid, words):
        if self.fh is None or self.n_in_chunk >= self.chunk_size:
            self._roll()
        rev_id = page_id + self.rev_offset
        comment = f"Bot: article generated from Wikidata {qid} (batch {self.lang}-{self.chunk_no:04d})"
        self.fh.write(page_xml(title, page_id, rev_id, text, self.timestamp, self.contributor, comment))
        self.csv.writerow([page_id, rev_id, self.lang, self.domain, title,
                           qid, words, self.files[-1]])
        # Flushed per row: an interrupted run must leave a manifest that says
        # which ids it used, or the next run reuses them.
        self.manifest.flush()
        self.n_in_chunk += 1

    def close(self):
        if self.fh:
            self.fh.write("</mediawiki>\n")
            self.fh.close()
        self.manifest.close()
        return self.files
