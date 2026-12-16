"""Only trusted, explicitly granted bytes can enter the working set."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import unicodedata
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
ACCESS = {"public", "private", "internal", "legacy"}
ID = re.compile(r"[a-z][a-z0-9-]{2,95}")
# Updating notes are quarantined on common credential patterns, without printing matches.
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


def core_path(name):
    if not relative(name) or not name.endswith(".md"):
        return False
    parts = name.split("/")
    return (len(parts) >= 2 and parts[0] in CATEGORIES
            and not any(p.startswith(".") or p.casefold() in {
                "99-raw", "00-personal-cv", "待删除", "ultralytics", "agents.md", "index.md"
            } for p in parts[1:]))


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


def grants_for(cfg):
    """Compile only explicitly named members. Constraints intersect, never fall back."""
    version = cfg.get("version", 1)
    groups, deny = cfg.get("collections", {}), cfg.get("deny", [])
    if not isinstance(groups, dict) or not isinstance(deny, list):
        raise Invalid()

    def key(path):
        return unicodedata.normalize("NFC", path).casefold()

    blocked = set()
    for item in deny:
        if not isinstance(item, str) or not relative(item.removesuffix("/")):
            raise Invalid()
        blocked.add(key(item.removesuffix("/")))

    result, spelling = {}, {}

    def include(entries, group=False):
        if not isinstance(entries, dict):
            raise Invalid()
        for path, rule in entries.items():
            if not core_path(path) or not isinstance(rule, dict):
                raise Invalid()
            name = key(path)
            if spelling.setdefault(name, path) != path:
                raise Invalid()
            if any(name == b or name.startswith(b + "/") for b in blocked):
                continue
            if set(rule) == {"access", "sha256"} and not group:
                if rule["access"] not in ACCESS or not re.fullmatch("[0-9a-f]{64}", rule["sha256"]):
                    raise Invalid()
            elif version == 2 and set(rule) == {"access", "id"}:
                if rule["access"] not in {"public", "private"} or not ID.fullmatch(rule["id"]):
                    raise Invalid()
            else:
                raise Invalid()
            previous = result.setdefault(path, {})
            if any(k in previous and previous[k] != v for k, v in rule.items()):
                raise Invalid()
            previous.update(rule)

    for label, group in groups.items():
        if not ID.fullmatch(label) or not isinstance(group, dict):
            raise Invalid()
        if set(group) != {"approved", "members"} or type(group["approved"]) is not bool:
            raise Invalid()
        if group["approved"]:
            include(group["members"], group=True)
    include(cfg.get("documents", {}))
    return result


def config(root_arg, config_arg):
    explicit = config_arg or os.environ.get("KB_CONFIG")
    file = Path(config_arg).expanduser() if config_arg else default_config()
    cfg = {}
    if explicit or file.exists():
        cfg = json.loads(bounded(file).decode("utf-8-sig"), object_pairs_hook=pairs)
        if not isinstance(cfg, dict) or type(cfg.get("version")) is not int or cfg["version"] not in (1, 2):
            raise Invalid()
        keys = {"version", "root", "documents", "repositories"}
        if cfg["version"] == 2:
            keys.update({"collections", "deny"})
        if set(cfg) - keys:
            raise Invalid()
        if not isinstance(cfg.get("root"), str) or not Path(cfg["root"]).is_absolute():
            raise Invalid()
    root = Path(root_arg or cfg.get("root") or os.environ.get("KB_ROOT") or ".").resolve()
    if cfg and (root != Path(cfg["root"]).resolve() or file.resolve().is_relative_to(root)):
        raise Invalid()
    if not local_file(root, "INDEX.md"):
        raise Invalid()
    grants, repos = grants_for(cfg), cfg.get("repositories", {})
    if not isinstance(repos, dict):
        raise Invalid()
    for key, path in repos.items():
        if not re.fullmatch("[a-z][a-z0-9-]{2,95}", key) or not Path(path).is_absolute():
            raise Invalid()
    return root, grants, repos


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


def load_docs(root, grants, validator):
    docs = {}
    for name, grant in grants.items():
        try:
            raw = bounded(local_file(root, name))
        except (Invalid, OSError):
            continue
        if "sha256" in grant and digest(raw) != grant["sha256"]:
            continue
        try:
            text = raw.decode("utf-8-sig")
            meta, body = split_header(text)
        except (Invalid, UnicodeError, yaml.YAMLError, ValueError, RecursionError):
            if "id" in grant:
                continue
            docs[name] = Document(name, raw, "", {}, ["front_matter"])
            continue
        if "id" in grant:
            if (meta.get("id") != grant["id"] or not validator.is_valid(meta)
                    or meta.get("kb_schema") != 1 or SECRET.search(text)):
                continue
            label = meta.get("access")
            if not isinstance(label, dict) or label.get("classification") != grant["access"]:
                continue
            if meta.get("category", CATEGORIES[name.split("/")[0]]) != CATEGORIES[name.split("/")[0]]:
                continue
        if "kb_schema" in meta:
            access = meta.get("access")
            if isinstance(access, dict) and "classification" in access:
                if access["classification"] != grant["access"] or grant["access"] == "legacy":
                    continue
            valid = validator.is_valid(meta)
        else:
            if grant["access"] != "legacy" or "access" in meta:
                continue
            valid = not {"claim_id", "evidence", "verified_on", "evidence_level"}.intersection(meta)
        doc = Document(name, raw, body, meta if valid else {}, [] if valid else ["schema"])
        docs[name] = doc
    return docs


def index_lines(root, docs):
    if not docs:
        return {}
    result = {}
    for line in bounded(local_file(root, "INDEX.md")).decode("utf-8-sig").splitlines():
        links = [unquote(p) for p in INDEX_LINK.findall(line)]
        if len(links) == 1 and links[0] in docs:
            result.setdefault(links[0], line)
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
