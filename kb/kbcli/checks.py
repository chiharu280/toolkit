"""Diagnostics never print evidence, config values, Git output or link targets."""
from __future__ import annotations

import hashlib
import posixpath
import re
import subprocess
import unicodedata
from collections import Counter
from datetime import date
from urllib.parse import unquote, urlsplit

from .core import MD, SECRET, bounded, core_path, local_file, mapped, relative, split_header
from .paths import key

HOME = re.compile(r"(?<![\w/])(?:/(?:home|Users)/[^/\s]+|[a-zA-Z]:[\\/]|/(?:mnt|media|workspace|data)/)")


def structure(text):
    tokens = MD.parse(text)
    headings, links = [], []
    for i, token in enumerate(tokens):
        if token.type == "heading_open":
            headings.append((token.tag, tokens[i+1].content))
        if token.type == "inline":
            for child in token.children or ():
                if child.type in {"link_open", "image"}:
                    links.append(child.attrGet("href") or child.attrGet("src") or "")
    return headings, links


def slug(title):
    return "".join(c for c in title.lower().replace(" ", "-")
                   if c in "-_" or unicodedata.category(c)[0] in "LMN")


def git_states(root, docs):
    # No status, checkout, filters, hook execution or Git index refresh.
    def git(*args):
        return subprocess.run(
            ["git", "--no-optional-locks", "--literal-pathspecs", "-c", "core.fsmonitor=false",
             "-C", str(root), *args], capture_output=True, check=True, timeout=10
        ).stdout

    try:
        if git("rev-parse", "--show-prefix").strip():
            return None
        entries = {}
        for start in range(0, len(docs), 40):
            paths = list(docs)[start:start+40]
            for entry in git("ls-tree", "-z", "HEAD", "--", *paths).split(b"\0"):
                if entry:
                    meta, name = entry.split(b"\t", 1)
                    entries[name.decode()] = meta.split()[-1].decode()
        states = {}
        for name, doc in docs.items():
            oid = entries.get(name)
            if not oid:
                states[name] = "absent_from_head"
                continue
            header = f"blob {len(doc.raw)}\0".encode()
            actual = hashlib.new("sha1" if len(oid) == 40 else "sha256", header + doc.raw)
            if actual.hexdigest() != oid:
                # Only the working-tree state of core Markdown is text-based.
                # Do not change document.raw, source hashes or external evidence.
                if doc.raw.replace(b"\r\n", b"\n") != git("cat-file", "blob", oid).replace(b"\r\n", b"\n"):
                    states[name] = "bytes_differ_from_head"
        return states
    except (OSError, subprocess.SubprocessError, UnicodeError, ValueError):
        return None


def link_status(path, href, structures):
    try:
        parsed = urlsplit(href)
    except ValueError:
        return "invalid_link"
    if parsed.scheme in ("https", "http", "mailto"):
        return None
    src = unquote(parsed.path)
    if parsed.scheme or parsed.netloc or src.startswith(("/", "~")) or "\\" in src:
        return "external_unavailable"
    target = posixpath.normpath(posixpath.join(posixpath.dirname(path), src)) if src else path
    if target.startswith("../") or target == "..":
        return "external_unavailable"
    if target not in structures:
        return "missing_link" if core_path(target) or target in {"INDEX.md", "TASK_INDEX.md"} else "link_unchecked"
    anchor = unquote(parsed.fragment)
    if anchor and not any(anchor in (h, slug(h)) for _, h in structures[target][0]):
        return "missing_anchor"
    return None


def inspect(root, docs, lines, repos, audit=False):
    issues = []
    ids, claims, names = set(), set(), set()
    by_body, by_title = {}, {}
    structures = {p: structure(d.body) for p, d in docs.items() if not d.errors}
    for name in ("INDEX.md", "TASK_INDEX.md", "AGENTS.md", ".kb/README.md", ".kb/PROTOCOL.md", "README.md", "02-Tech-Stack/Ultralytics/INDEX.md"):
        nav = local_file(root, name)
        if nav:
            structures[name] = structure(bounded(nav).decode("utf-8-sig"))
    for name in ("INDEX.md", "TASK_INDEX.md"):
        for href in structures.get(name, ([], []))[1]:
            code = link_status(name, href, structures)
            if code == "link_unchecked":
                dest = unquote(urlsplit(href).path)
                if dest.startswith("02-Tech-Stack/Ultralytics/") and local_file(root, dest):
                    continue
                code = "missing_link"
            if code:
                issues.append(dict(path=name, code=code, count=1, severity="error"))
    states = git_states(root, docs) if audit else {}
    for path, doc in docs.items():
        def add(code, severity="error", count=1):
            issues.append(dict(path=path, code=code, severity=severity, count=count))

        if doc.errors:
            for error in doc.errors:
                add(error)
            continue
        headings, links = structures[path]
        normalized = key(path)
        if normalized in names:
            add("path_collision")
        names.add(normalized)
        if path not in lines:
            add("not_in_index")
        if sum(tag == "h1" for tag, _ in headings) != 1:
            add("h1_count")
        # Match the original text, not the redacted display body. Keep whitespace
        # inside the document (code blocks, Markdown hard breaks) significant.
        _, body = split_header(doc.raw.decode("utf-8-sig"))
        fingerprint = hashlib.sha256(body.replace("\r\n", "\n").encode()).digest()
        primary = by_body.setdefault(fingerprint, path)
        title = next((key(t.strip()) for tag, t in headings if tag == "h1"), "")
        same_title = by_title.setdefault(title, path)
        if primary != path and (not doc.kb_id or not docs[primary].kb_id):
            issues.append(dict(code="duplicate_legacy_body", path=path, other=primary,
                               severity="error", count=1))
        elif title and same_title != path and (not doc.kb_id or not docs[same_title].kb_id):
            issues.append(dict(code="duplicate_legacy_title", path=path, other=same_title,
                               severity="warning", count=1))
        if doc.kb_id:
            if doc.kb_id in ids:
                add("duplicate_id")
            ids.add(doc.kb_id)
            if doc.meta.get("category", doc.category) != doc.category:
                add("category")
            review = doc.meta.get("review", {})
            if review.get("reviewed_on") and review["reviewed_on"] > date.today().isoformat():
                add("future_review")
            if (review.get("reviewed_on") and review.get("review_after")
                    and review["review_after"] < review["reviewed_on"]):
                add("review_order")
            for claim in doc.meta.get("evidence", []):
                if claim["claim_id"] in claims:
                    add("duplicate_claim_id")
                claims.add(claim["claim_id"])
                if sum(h == claim["section"] for _, h in headings) != 1:
                    add("claim_section")
                if claim.get("verified_on") and claim["verified_on"] > date.today().isoformat():
                    add("future_verification")
                source = claim.get("source", {})
                if source.get("kind") == "repository":
                    if not relative(source["path"]):
                        add("unsafe_evidence_path")
                    elif not mapped(source, repos):
                        add("external_unavailable", "warning")
        for code, count in Counter(link_status(path, link, structures) for link in links).items():
            if code:
                severity = "warning" if code in ("link_unchecked", "external_unavailable") else "error"
                add(code, severity, count)
        if audit:
            if states and path in states:
                add(states[path], "warning")
            for rule, code in [(HOME, "machine_path"), (SECRET, "secret_candidate")]:
                count = len(rule.findall(doc.raw.decode("utf-8-sig")))
                if count:
                    add(code, "warning" if rule is HOME else "error", count)
    if states is None:
        issues.append(dict(code="git_unavailable", severity="warning", count=1))
    return issues
