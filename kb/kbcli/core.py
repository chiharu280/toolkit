"""Markdown discovery, local paths and structured metadata."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from markdown_it import MarkdownIt
from referencing import Registry

CATEGORIES = dict(zip(
    ("01-Projects", "02-Tech-Stack", "03-Workflow-Tools", "04-Standard-Specs", "05-Daily-Log"),
    ("project", "tech", "workflow", "standard", "daily_log"),
))
ID = re.compile(r"[a-z][a-z0-9-]{2,95}")
# Never store or echo matching lines, including example tokens.
SECRET = re.compile(
    r"-----BEGIN (?:\w+ )*PRIVATE KEY-----|https?://[^/\s:]+:[^/\s]+@|"
    r"""(?:password|access_token|api_key|secret|passwd)["']?\s*[:=]\s*["']?[\w-]{8,}|"""
    r"\b(?:github_pat_[\w]{50,}|gh[pousr]_[\w]{30,}|AKIA[A-Z0-9]{16}|"
    r"sk-[\w-]{25,}|bearer +[\w.-]{18,})", re.I
)
MD = MarkdownIt("commonmark").enable("table")
INDEX_LINK = re.compile(r"\]\(([^)]+\.md)\)")
MAX_BYTES = 4 * 1024 * 1024


class Invalid(Exception):
    """Never forward the underlying parser error or offending text."""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pairs(items):
    result = {}
    for key, value in items:
        if not isinstance(key, str) or key in result:
            raise Invalid()
        result[key] = value
    return result


class Safe(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        if not isinstance(node, yaml.MappingNode):
            raise Invalid()
        return pairs((self.construct_object(k, deep), self.construct_object(v, deep))
                     for k, v in node.value)


def parse_yaml(text):
    if len(text) > 65536:
        raise Invalid()
    for token in yaml.scan(text, Loader=Safe):
        if isinstance(token, (yaml.tokens.AnchorToken, yaml.tokens.AliasToken,
                              yaml.tokens.TagToken, yaml.tokens.DirectiveToken)):
            raise Invalid()
    value = yaml.load(text, Loader=Safe)
    if not isinstance(value, dict):
        raise Invalid()
    return value


def split_header(text):
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        return {}, text
    for i, line in enumerate(lines[1:], 1):
        if line.rstrip("\r\n") == "---":
            return parse_yaml("".join(lines[1:i])), "".join(lines[i+1:])
    raise Invalid()


def relative(name):
    if not isinstance(name, str) or not name or re.search(r'[\\:\x00-\x1f<>|"?*]', name):
        return False
    return all(p not in {"", ".", ".."} and not p.endswith((" ", "."))
               for p in name.split("/"))


EXCLUDED = {"99-raw", "raw", "00-personal-cv", "个人履历", "待删除", "ultralytics", "agents.md"}


def core_path(name):
    if not relative(name) or not name.lower().endswith(".md"):
        return False
    parts = name.split("/")
    return (len(parts) >= 2 and parts[0] in CATEGORIES
            and not any(p.startswith(".") or p.casefold() in EXCLUDED for p in parts[1:]))


def local_file(root, name):
    """Check components before descending. Do not follow symlinks or junctions."""
    if not relative(name):
        return None
    path = root
    try:
        for part in name.split("/"):
            path /= part
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                return None
        if stat.S_ISREG(info.st_mode) and path.resolve().is_relative_to(root):
            return path
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def bounded(path):
    if path is None:
        raise Invalid()
    with path.open("rb") as handle:
        data = handle.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise Invalid()
    return data


def default_config():
    if os.environ.get("KB_CONFIG"):
        return Path(os.environ["KB_CONFIG"])
    if sys.platform == "win32":
        home = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming"))
    elif sys.platform == "darwin":
        home = Path.home() / "Library/Application Support"
    else:
        home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return home / "engineering-kb/config.json"


def config(root_arg=None, config_arg=None):
    file = Path(config_arg).expanduser() if config_arg else default_config()
    cfg = {}
    if config_arg or os.environ.get("KB_CONFIG") or file.exists():
        cfg = json.loads(bounded(file).decode("utf-8-sig"), object_pairs_hook=pairs)
        if not isinstance(cfg, dict):
            raise Invalid()
    source = cfg.get("root") if config_arg else os.environ.get("KB_ROOT")
    root = Path(root_arg or source or cfg.get("root") or ".").expanduser().resolve()
    if not local_file(root, "INDEX.md"):
        raise Invalid()
    repos = cfg.get("repositories", {})
    if not isinstance(repos, dict) or any(
        not ID.fullmatch(k) or not isinstance(v, str) or not Path(v).is_absolute()
        for k, v in repos.items()
    ):
        raise Invalid()
    return root, repos


OFFICIAL = "02-Tech-Stack/Ultralytics/snapshot/"
PAGES = OFFICIAL + "upstream/docs/en/"


def discover(root, corpus="core"):
    """Enumerate files independently of INDEX.md. Prune before traversing directories."""
    starts = [PAGES.rstrip("/")] if corpus == "official" else CATEGORIES
    for start in starts:
        # Check every ancestor before walking, including the official corpus prefix.
        base = root
        for part in start.split("/"):
            base /= part
            if base.is_symlink() or not base.is_dir() or linked(base):
                break
        else:
            for folder, dirs, names in os.walk(base, onerror=walk_error):
                here = Path(folder)
                dirs[:] = sorted(d for d in dirs if not linked(here / d)
                                 and not d.startswith(".") and (corpus == "official"
                                 or d.casefold() not in EXCLUDED))
                for leaf in sorted(names):
                    path = here / leaf
                    name = path.relative_to(root).as_posix()
                    if leaf.startswith(".") or not leaf.lower().endswith(".md"):
                        continue
                    if corpus == "core" and not core_path(name):
                        continue
                    if not linked(path) and path.is_file() and relative(name):
                        yield name


def walk_error(exc):
    raise exc


def linked(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def schema(root):
    spec = parse_yaml(bounded(local_file(root, ".kb/schema.yaml")).decode("utf-8-sig"))
    # No remote schema fetching, including custom metaschemas.
    def guard(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ("$ref", "$dynamicRef") and not value.startswith("#/"):
                    raise Invalid()
                if key == "$schema" and value != "https://json-schema.org/draft/2020-12/schema":
                    raise Invalid()
                guard(value)
        elif isinstance(node, list):
            for item in node:
                guard(item)
    guard(spec)
    Draft202012Validator.check_schema(spec)
    return Draft202012Validator(spec, registry=Registry(), format_checker=FormatChecker())


@dataclass
class Document:
    path: str
    raw: bytes
    body: str
    meta: dict
    errors: list = field(default_factory=list)

    @property
    def kb_id(self):
        return self.meta.get("id") if "kb_schema" in self.meta else None

    @property
    def category(self):
        return CATEGORIES[self.path.split("/", 1)[0]]


def redact(text):
    text = re.sub(r"-----BEGIN (?:\w+ )*PRIVATE KEY-----[ \t]*\r?\n.*?(?:-----END (?:\w+ )*PRIVATE KEY-----|\Z)",
                  lambda m: "[redacted]" + "\n"*m[0].count("\n"), text, flags=re.S)
    return "".join("[redacted]" + ("\n" if line.endswith("\n") else "")
                   if SECRET.search(line) else line for line in text.splitlines(keepends=True))


def document(name, raw, validator, official=False):
    if b"\0" in raw:
        raise Invalid()
    text = raw.decode("utf-8-sig")
    if official:
        # Upstream uses a different schema. Skip its optional YAML header.
        m = re.match(r"\A---\r?\n.*?\n---(?:\r?\n|$)", text, re.S)
        return Document(name, raw, redact(text[m.end():] if m else text), {})
    try:
        meta, body = split_header(text)
    except (Invalid, yaml.YAMLError, ValueError, RecursionError):
        return Document(name, raw, "", {}, ["front_matter"])
    if "kb_schema" in meta:
        valid = validator.is_valid(meta)
    else:
        valid = not {"claim_id", "evidence", "verified_on", "evidence_level"}.intersection(meta)
    return Document(name, raw, redact(body), meta if valid else {}, [] if valid else ["schema"])


def load_docs(root, validator, corpus="core", names=None):
    result = {}
    for name in discover(root, corpus) if names is None else names:
        try:
            raw = bounded(local_file(root, name))
            result[name] = document(name, raw, validator, corpus == "official")
        except (Invalid, OSError, UnicodeError):
            result[name] = Document(name, b"", "", {}, ["unreadable"])
    return result


def index_lines(root, docs, raw=None):
    if not docs:
        return {}
    result = {}
    if raw is None:
        raw = bounded(local_file(root, "INDEX.md"))
    for line in raw.decode("utf-8-sig").splitlines():
        links = [unquote(p) for p in INDEX_LINK.findall(line)]
        if len(links) == 1 and links[0] in docs:
            result.setdefault(links[0], redact(line))
    return result


def ranks(docs, lines, terms):
    """B0: index line AND. B1: whole body AND. B2: stable union, index first."""
    keys = [term.casefold() for term in terms]

    def match(text):
        folded = text.casefold()
        return all(k in folded for k in keys)

    index = [p for p in lines if not docs[p].errors and match(lines[p])]
    order = list(lines) + sorted(docs.keys() - lines.keys())
    body = [p for p in order if not docs[p].errors and match(docs[p].body)]
    return {"B0": index, "B1": body, "B2": list(dict.fromkeys(index + body))}


def mapped(source, repos):
    alias = source["repo"]
    if alias not in repos or not relative(source["path"]):
        return False
    try:
        root = Path(repos[alias]).resolve(strict=True)
        return local_file(root, source["path"]) is not None
    except (OSError, RuntimeError):
        return False
