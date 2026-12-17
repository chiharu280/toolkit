"""Local, disposable per-corpus FTS5 indexes. Markdown always wins."""
from __future__ import annotations

import errno
import hashlib
import json
import os
import posixpath
import re
import sqlite3
import sys
import unicodedata
from datetime import date
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .core import (MD, OFFICIAL, SECRET, Invalid, bounded, discover, document,
                   index_lines, local_file, redact, schema)

FORMAT = 4


def normalized(text):
    return unicodedata.normalize("NFKC", text).casefold()


def cache_path(root, corpus):
    if sys.platform == "win32":
        home = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    elif sys.platform == "darwin":
        home = Path.home() / "Library/Caches"
    else:
        home = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    base = Path(os.environ.get("KB_CACHE_DIR", home / "engineering-kb")).expanduser()
    key = hashlib.blake2b(os.fsencode(os.path.normcase(root)), digest_size=12).hexdigest()
    folder = base / key
    if folder.resolve().is_relative_to(root) or folder.is_symlink():
        raise Invalid()
    return folder / (corpus + ".sqlite3")


def connect(root, corpus):
    p = cache_path(root, corpus)
    if p.is_symlink():
        raise Invalid()
    try:
        p.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
        if not os.access(p.parent, os.W_OK) or (p.exists() and not os.access(p, os.W_OK)):
            raise PermissionError(errno.EACCES, "read-only cache")
        if not p.exists():
            try:
                os.close(os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            except FileExistsError:
                pass
        db = sqlite3.connect(p, timeout=30)
    except OSError as exc:
        if exc.errno not in {errno.EACCES, errno.EROFS, errno.EPERM}:
            raise
        # Read-only developer sandboxes may still have a usable earlier index.
        # Apply current Markdown changes to a private copy, never serve stale rows.
        db = sqlite3.connect(":memory:")
        if p.is_file() and os.access(p, os.R_OK):
            old = sqlite3.connect(p.as_uri() + "?mode=ro", uri=True, timeout=30)
            try:
                old.backup(db)
            finally:
                old.close()
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA temp_store=MEMORY")
    db.execute("PRAGMA secure_delete=ON")
    return db


def initialize(db, rebuild):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if not rebuild and version == FORMAT:
        return
    for table in ("terms", "sections", "docs"):
        db.execute("DROP TABLE IF EXISTS " + table)
    db.execute("""CREATE TABLE docs(
        path TEXT PRIMARY KEY, signature TEXT, info TEXT, links TEXT)""")
    db.execute("""CREATE TABLE sections(
        id INTEGER PRIMARY KEY, path TEXT, line INTEGER, heading TEXT, body TEXT)""")
    db.execute("CREATE INDEX by_path ON sections(path,line)")
    db.execute("CREATE VIRTUAL TABLE terms USING fts5(text, tokenize='trigram')")
    db.execute(f"PRAGMA user_version={FORMAT}")


def sections(doc):
    """CommonMark source locations, including setext. No headings inside fences."""
    tokens = MD.parse(doc.body)
    data = doc.body.splitlines(keepends=True)
    offset = len(doc.raw.decode("utf-8-sig").splitlines()) - len(data)
    headings, links = [], []
    for i, token in enumerate(tokens):
        if token.type == "heading_open":
            headings.append((token.map[0], tokens[i+1].content, token.tag))
        if token.type == "inline":
            for child in token.children or []:
                if child.type != "link_open":
                    continue
                try:
                    url = urlsplit(child.attrGet("href") or "")
                except ValueError:
                    continue
                if not url.scheme and not url.netloc and url.path:
                    target = posixpath.normpath(posixpath.join(
                        posixpath.dirname(doc.path), unquote(url.path)))
                    if target != doc.path and not target.startswith("../") and not SECRET.search(target):
                        links.append(target)
    title = next((h for _, h, tag in headings if tag == "h1"), Path(doc.path).stem)
    if not headings or headings[0][0] > 0:
        headings.insert(0, (0, "", ""))
    parts = []
    for i, (start, heading, _) in enumerate(headings):
        end = headings[i+1][0] if i+1 < len(headings) else len(data)
        body = "".join(data[start:end]).strip()
        if body or heading:
            parts.append((offset + start + 1, redact(heading or title), redact(body)))
    return redact(title), sorted(set(links)), parts


def metadata(doc, title, parts, official_sha):
    meta = doc.meta if doc.kb_id else {}
    versions = list(meta.get("scope", {}).get("versions", []))
    if "document_version" in meta:
        versions.append(dict(component="document", version=meta["document_version"]))
    if official_sha:
        versions.append(dict(component="snapshot", version=official_sha))
    claims = []
    for c in meta.get("evidence", []):
        if sum(h == c["section"] for _, h, _ in parts) != 1:
            continue
        if c.get("verified_on") and c["verified_on"] > date.today().isoformat():
            continue
        claims.append(c)
    info = dict(title=title, id=doc.kb_id, versions=versions,
                status=meta.get("status", "official" if official_sha else "legacy"),
                review=meta.get("review", {}), claims=claims, errors=doc.errors)
    # Metadata can include source locators and arbitrary YAML extensions.
    for field in ("claims", "versions", "review", "id"):
        if SECRET.search(json.dumps(info[field], ensure_ascii=False, default=str)):
            info[field] = [] if field in ("claims", "versions") else None
    return info


def remove(db, name):
    db.execute("DELETE FROM terms WHERE rowid IN (SELECT id FROM sections WHERE path=?)", (name,))
    db.execute("DELETE FROM sections WHERE path=?", (name,))
    db.execute("DELETE FROM docs WHERE path=?", (name,))


def refresh(db, root, corpus="core", rebuild=False):
    """One atomic transaction. Detect even equal-size/mtime edits and INDEX-only edits."""
    official = corpus == "official"
    names = list(discover(root, corpus))
    lines = {} if official else index_lines(root, set(names))
    stamp = ""
    if official:
        manifest = local_file(root, OFFICIAL + "manifest.json")
        if manifest:
            stamp = json.loads(bounded(manifest))["commit"]
    spec = bounded(local_file(root, ".kb/schema.yaml")) if not official else b""
    seed = hashlib.blake2b(spec + stamp.encode(), digest_size=16)
    validator = None
    with db:
        db.execute("BEGIN IMMEDIATE")
        initialize(db, rebuild)
        old = dict(db.execute("SELECT path,signature FROM docs"))
        missing = old.keys() - set(names)
        counts = dict(added=0, updated=0, removed=len(missing), unchanged=0, skipped=0)
        for name in missing:
            remove(db, name)
        for name in names:
            summary = lines.get(name, "")
            try:
                raw = bounded(local_file(root, name))
                sig = seed.copy()
                sig.update(raw + b"\0" + summary.encode())
                signature = sig.hexdigest()
                if old.get(name) == signature:
                    counts["unchanged"] += 1
                    continue
                if not official and validator is None:
                    validator = schema(root)
                doc = document(name, raw, validator, official)
            except (OSError, Invalid, UnicodeError):
                remove(db, name)
                counts["skipped"] += 1
                continue
            if name in old:
                remove(db, name)
            counts["updated" if name in old else "added"] += 1
            title, links, parts = sections(doc)
            info = metadata(doc, title, parts, stamp)
            db.execute("INSERT INTO docs VALUES(?,?,?,?)",
                       (name, signature, json.dumps(info, default=str), json.dumps(links)))
            fields = " ".join((name, title, info["id"] or "", summary))
            for line, heading, body in [(0, title, fields), *parts]:
                cur = db.execute("INSERT INTO sections(path,line,heading,body) VALUES(?,?,?,?)",
                                 (name, line, heading, body))
                db.execute("INSERT INTO terms(rowid,text) VALUES(?,?)",
                           (cur.lastrowid, normalized(heading + "\n" + body)))
        counts["documents"] = db.execute("SELECT count(*) FROM docs").fetchone()[0]
        counts["sections"] = db.execute("SELECT count(*) FROM sections WHERE line>0").fetchone()[0]
    counts["storage"] = "disk" if db.execute("PRAGMA database_list").fetchone()[2] else "memory"
    return counts
