"""
registry.py — plain-text progress, one file per language and domain.

    progress/te_species_progress.txt

        language=te
        domain=species
        base_id=22000
        block=22000-36999
        last_id=22499
        next_id=22500
        generated_count=500
        updated=2026-12-09
        ---
        title       Caluromys philander (తెలుగు)
        category    Didelphidae
        source      Caluromys philander

No database. Readable, diffable, editable by hand. The header is what a person
looks at; the lists below it are what prevent duplicates and keep links blue.

The file is OPTIONAL INPUT and AUTOMATIC OUTPUT. Delete it and the next run
rebuilds it from the manifests every batch writes. Delete the manifests too and
it starts clean at the configured base id. Nothing is unrecoverable, and nothing
has to be remembered by the person running it.

Five things this file is careful about, each of which has bitten:

 1. DOMAIN. Manifests are named manifest_<lang>.csv with no domain in the path,
    so recovery used to pull every domain's pages into one registry. After a
    galaxies batch (ids 47xxx) a species recovery came back with next_id 47101
    and then refused to write, because that is outside the species block
    (22000-36999). Rows are now filtered by the manifest's domain column, and
    for older manifests that lack it, by whether the page id falls inside this
    domain's block.

 2. BLOCK. next_id is clamped into [lo, hi+1] on load. An id outside the block
    is a bug somewhere upstream, and silently writing it would collide with
    another language or domain.

 3. RECONCILE. A progress file that parses is still not trusted on its own.
    run.py saves once, at the end, so a run killed after the manifest was
    written leaves a progress file that is BEHIND the pages on disk — and
    reusing those ids would overwrite real articles on import. Manifests are
    therefore read on every load, not only when the file is missing.

 4. LIVE WIKI. Whether a link is blue depends on the wiki, not on this file.
    known_pages.txt (written by wikicheck.py against the API) is merged in when
    present, so a category another language already created counts as linkable.

 5. CONCURRENCY. A lock file stops two runs sharing a language and domain from
    handing out the same ids and then overwriting each other's progress.

The terminology cache stays in SQLite (resolve.py). That is a lookup table hit
thousands of times per run, which is what a database is for. Progress is a few
lines read once, which is what a text file is for.
"""
import atexit, csv, errno, os, pathlib, socket, time

LOCK_STALE_SECONDS = 3600
KNOWN_PAGES = "known_pages.txt"


def progress_path(lang, domain, root="progress"):
    return pathlib.Path(root) / f"{lang}_{domain}_progress.txt"


def load_known_pages(path=KNOWN_PAGES):
    """Titles confirmed to exist on the live wiki, one per line.

    Written by wikicheck.py. Absent is fine — it only ever ADDS links we would
    otherwise have left as plain text."""
    p = pathlib.Path(path)
    if not p.exists():
        return set()
    out = set()
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.add(line)
    return out


class LockBusy(RuntimeError):
    pass


class Registry:
    def __init__(self, path, base_id=0, lang="", domain="", block=None):
        self.path = pathlib.Path(path)
        self.base_id = base_id
        self.lang = lang
        self.domain = domain
        self.block = block          # (lo, hi) or None
        self.next_id = base_id
        self.titles = set()         # every page title this lang+domain wrote
        self.categories = set()     # categories we created a description page for
        self.sources = set()        # source records already turned into articles
        self.wiki_titles = set()    # confirmed to exist on the live wiki
        self.warning = None
        self.notes = []             # things worth printing, not errors
        self._lock_fh = None
        self._load()

    # ------------------------------------------------------------------ read

    def _load(self):
        if not self.path.exists():
            return
        try:
            text = self.path.read_text(encoding="utf-8")
        except OSError as e:
            self.warning = f"could not read {self.path}: {e}"
            return
        if not text.strip():
            self.warning = f"{self.path} is empty"
            return

        head, _, body = text.partition("\n---\n")
        file_base = None
        for line in head.splitlines():
            if "=" not in line:
                continue
            k, v = (p.strip() for p in line.split("=", 1))
            if k == "base_id" and v.lstrip("-").isdigit():
                file_base = int(v)
            elif k == "next_id" and v.lstrip("-").isdigit():
                self.next_id = int(v)
            elif k == "language":
                self.lang = self.lang or v
            elif k == "domain":
                self.domain = self.domain or v

        # The caller's base_id comes from config.yaml and is authoritative. An
        # older file may carry a base from before start_index or the domain
        # shares were changed; honouring that silently would write ids into
        # another block.
        if file_base is not None and self.base_id and file_base != self.base_id:
            self.notes.append(
                f"progress file says base_id={file_base}, config says "
                f"{self.base_id} — using config")
        elif file_base is not None and not self.base_id:
            self.base_id = file_base

        for line in body.splitlines():
            if "\t" not in line:
                continue
            kind, value = line.split("\t", 1)
            value = value.strip()
            if kind == "title":
                self.titles.add(value)
            elif kind == "category":
                self.categories.add(value)
            elif kind == "source":
                self.sources.add(value)

        if self.titles and self.next_id <= self.base_id:
            self.warning = f"{self.path} lists pages but has no usable next_id"

    # ----------------------------------------------------------------- write

    def save(self):
        """Atomic: write beside the target, then rename over it.

        The temp name carries the pid, so two processes cannot write the same
        temp file. (They should not be running at once anyway — see lock() —
        but an atomic write that is only atomic for one writer is not one.)"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lo_hi = f"{self.block[0]}-{self.block[1]}" if self.block else ""
        lines = [f"language={self.lang}",
                 f"domain={self.domain}",
                 f"base_id={self.base_id}",
                 f"block={lo_hi}",
                 f"last_id={self.next_id - 1}",
                 f"next_id={self.next_id}",
                 f"generated_count={len(self.sources)}",
                 f"updated={time.strftime('%Y-%m-%d')}",
                 "---"]
        lines += [f"title\t{t}" for t in sorted(self.titles)]
        lines += [f"category\t{c}" for c in sorted(self.categories)]
        lines += [f"source\t{s}" for s in sorted(self.sources)]
        tmp = self.path.with_name(self.path.name + f".{os.getpid()}.tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    # ------------------------------------------------------------------ lock

    def lock_path(self):
        return self.path.with_name(self.path.name + ".lock")

    def lock(self):
        """Refuse to start if another run holds this language and domain.

        Without this, two runs load the same next_id, hand out the same page
        ids, and whichever finishes last overwrites the other's progress — so
        the duplicate ids are invisible until the import fails."""
        lp = self.lock_path()
        lp.parent.mkdir(parents=True, exist_ok=True)
        for attempt in (1, 2):
            try:
                fd = os.open(str(lp), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                age, owner = self._lock_age(lp)
                if attempt == 1 and age is not None and age > LOCK_STALE_SECONDS:
                    print(f"  ! stale lock from {owner} ({int(age/60)} min old) "
                          f"— taking over")
                    try:
                        lp.unlink()
                    except OSError:
                        pass
                    continue
                raise LockBusy(
                    f"{self.lang}/{self.domain} is locked by {owner}.\n"
                    f"Another run is writing this language and domain. Wait for "
                    f"it, or delete {lp} if that run is dead.")
            except OSError as e:
                if e.errno in (errno.EACCES, errno.EROFS):
                    return self            # read-only dir: proceed unlocked
                raise
            else:
                os.write(fd, f"pid={os.getpid()} host={socket.gethostname()} "
                             f"started={int(time.time())}\n".encode())
                os.close(fd)
                self._lock_fh = lp
                # Ctrl-C and crashes must not leave the lock behind, or the
                # next run refuses to start for an hour.
                atexit.register(self.unlock)
                return self
        raise LockBusy(f"could not take the lock at {lp}")

    @staticmethod
    def _lock_age(lp):
        try:
            txt = lp.read_text(encoding="utf-8")
            started = int(txt.split("started=")[1].split()[0])
            owner = txt.split("pid=")[1].split()[0]
            return time.time() - started, f"pid {owner}"
        except Exception:
            try:
                return time.time() - lp.stat().st_mtime, "an unknown run"
            except OSError:
                return None, "an unknown run"

    def unlock(self):
        if self._lock_fh is not None:
            try:
                self._lock_fh.unlink()
            except OSError:
                pass
            self._lock_fh = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.unlock()
        return False

    # ------------------------------------------------------------- behaviour

    def take_id(self):
        i = self.next_id
        if self.block and not (self.block[0] <= i <= self.block[1]):
            raise RuntimeError(
                f"page id {i} is outside the {self.lang}/{self.domain} block "
                f"{self.block[0]}-{self.block[1]}")
        self.next_id += 1
        return i

    def has_title(self, t):
        return t.strip() in self.titles

    def done(self, source_id):
        return str(source_id) in self.sources

    def add(self, title, source_id=None, categories=()):
        self.titles.add(title.strip())
        if source_id:
            self.sources.add(str(source_id))
        self.categories.update(c.strip() for c in categories if c)

    def can_link(self, target):
        """True when a link will not be red.

        Three sources, in order of authority:
          1. the live wiki (known_pages.txt, if wikicheck.py has run)
          2. a category we are creating a description page for in this run
          3. a page this language and domain wrote earlier

        2 and 3 are predictions — they are true only once the XML is actually
        imported. 1 is the only one that is a fact."""
        t = target.strip()
        if t in self.wiki_titles:
            return True
        if t.startswith("Category:"):
            return t[len("Category:"):] in self.categories
        return t in self.titles

    def linkable_categories(self):
        """Category names safe to link, from both the registry and the wiki."""
        live = {t[len("Category:"):] for t in self.wiki_titles
                if t.startswith("Category:")}
        return self.categories | live

    def status(self):
        return {"language": self.lang, "domain": self.domain,
                "base_id": self.base_id, "next_id": self.next_id,
                "block": self.block,
                "generated": len(self.sources), "pages": len(self.titles),
                "categories": len(self.categories),
                "wiki_known": len(self.wiki_titles),
                "file": str(self.path), "exists": self.path.exists()}

    # -------------------------------------------------------------- recovery

    @classmethod
    def load_or_rebuild(cls, lang, domain, base_id, out_root,
                        progress_root="progress", quiet=False, block=None,
                        known_pages=KNOWN_PAGES):
        """The only entry point callers need.

        The progress file is read if it is there, and the manifests are read
        EVERY time either way. Whichever is further ahead wins. A file that
        parses is not evidence that it is current: run.py saves once at the end,
        so a run killed after writing a batch leaves a file that is behind the
        pages already on disk, and reusing those ids would overwrite real
        articles at import."""
        p = progress_path(lang, domain, progress_root)
        r = cls(p, base_id, lang, domain, block)

        from_file = bool(r.path.exists() and not r.warning and
                         (r.titles or r.sources))
        if r.warning and not quiet:
            print(f"  ! {r.warning} — rebuilding from manifests")
        if not from_file:
            r.titles.clear()
            r.sources.clear()
            r.categories.clear()
            r.next_id = base_id

        m = cls._scan_manifests(out_root, lang, domain, block)
        if m["manifests"]:
            behind = m["next_id"] - r.next_id
            new_titles = len(m["titles"] - r.titles)
            r.titles |= m["titles"]
            r.categories |= m["categories"]
            r.sources |= m["sources"]
            r.next_id = max(r.next_id, m["next_id"])
            if not quiet:
                if from_file and (behind > 0 or new_titles):
                    print(f"  ! progress file was behind the manifests by "
                          f"{max(behind, 0)} id(s) and {new_titles} page(s) "
                          f"— an earlier run was probably interrupted; "
                          f"reconciled to next id {r.next_id}")
                    # Write the reconciled state now, so the warning does not
                    # repeat on every load until the next run finishes.
                    try:
                        r.save()
                    except OSError:
                        pass
                elif not from_file:
                    print(f"  recovered from {len(m['manifests'])} manifest(s): "
                          f"{len(r.sources)} articles done, "
                          f"next id {r.next_id}")
        elif not from_file and not quiet:
            print(f"  nothing to recover from — starting at {base_id}")

        # An id outside the block cannot be written, so refuse to carry one.
        if block:
            lo, hi = block
            if r.next_id < lo:
                r.next_id = lo
            elif r.next_id > hi + 1:
                r.notes.append(
                    f"next_id {r.next_id} was outside the block {lo}-{hi}; "
                    f"clamped to {hi + 1} (the block is full)")
                r.next_id = hi + 1
        r.wiki_titles = load_known_pages(known_pages)
        if r.wiki_titles and not quiet:
            print(f"  {len(r.wiki_titles)} page(s) confirmed on the live wiki "
                  f"({known_pages})")
        for n in r.notes:
            if not quiet:
                print(f"  ! {n}")
        return r

    @staticmethod
    def _scan_manifests(out_root, lang, domain, block):
        """Rows belonging to THIS language and domain.

        A manifest written by a current run carries a domain column. Older ones
        do not, so fall back to the id block: a page id inside this domain's
        range came from this domain, because blocks never overlap."""
        out = {"titles": set(), "categories": set(), "sources": set(),
               "next_id": 0, "manifests": []}
        root = pathlib.Path(out_root)
        hi_seen = -1
        for man in sorted(root.rglob(f"manifest_{lang}.csv")):
            try:
                rows = list(csv.DictReader(open(man, encoding="utf-8")))
            except OSError:
                continue
            used = False
            for row in rows:
                row_domain = (row.get("domain") or "").strip()
                try:
                    pid = int(row["page_id"])
                except (ValueError, KeyError, TypeError):
                    pid = None
                if row_domain:
                    if row_domain != domain:
                        continue
                elif block and pid is not None:
                    if not (block[0] <= pid <= block[1]):
                        continue
                elif block:
                    continue        # no domain, no id: cannot place it — skip
                used = True
                title = row.get("title", "")
                if title:
                    out["titles"].add(title)
                    if title.startswith("Category:"):
                        out["categories"].add(title[len("Category:"):])
                    elif row.get("qid"):
                        out["sources"].add(row["qid"])
                if pid is not None:
                    hi_seen = max(hi_seen, pid)
            if used:
                out["manifests"].append(man)
        out["next_id"] = hi_seen + 1 if hi_seen >= 0 else 0
        return out


def category_pages(categories, lang, ph):
    """A description page for every category used.

    MediaWiki populates a category's MEMBER LIST as soon as an article is filed
    under it, but it does NOT create the category's description page — so a link
    to [[:Category:X]] renders red until that page exists."""
    blurb = (ph.get("terms", {}).get("category_page")
             or "Articles about {name}.")
    out = []
    for cat in sorted(categories):
        # A Latin taxon category is shared by every language on this wiki, so its
        # page must be language-NEUTRAL. A Telugu description followed by a Hindi
        # one means whichever imported last silently overwrites the other.
        if cat.isascii():
            text = ("Articles about the taxon " + cat
                    + ", in every language on this wiki.\n\n"
                      "[[Category:SciWiki Articles]]\n")
        else:
            text = blurb.format(name=cat) + "\n\n[[Category:SciWiki Articles]]\n"
        out.append((f"Category:{cat}", text))
    return out
