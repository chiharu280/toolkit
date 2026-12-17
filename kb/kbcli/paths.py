"""Shared, stdlib-only path selection for cold start and the installed CLI."""
import json
import os
from pathlib import Path
import sys
import unicodedata


class Invalid(Exception):
    """Never forward the underlying parser error or offending text."""


def pairs(items):
    result = {}
    for key, value in items:
        if not isinstance(key, str) or key in result:
            raise Invalid()
        result[key] = value
    return result


def key(name):
    """Lookup key only. Never use this spelling to open or write a file."""
    return unicodedata.normalize("NFC", name.replace("\\", "/")).casefold()


def default_config():
    if os.environ.get("KB_CONFIG"):
        return Path(os.environ["KB_CONFIG"]).expanduser()
    if sys.platform == "win32":
        home = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming"))
    elif sys.platform == "darwin":
        home = Path.home() / "Library/Application Support"
    else:
        home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return home / "engineering-kb/config.json"


def read_settings(file, required=False):
    if not required and not file.exists() and not file.is_symlink():
        return {}
    if file.stat().st_size > 4 * 1024 * 1024:
        raise Invalid()
    data = json.loads(file.read_text(encoding="utf-8-sig"), object_pairs_hook=pairs)
    if not isinstance(data, dict) or not isinstance(data.get("repositories", {}), dict):
        raise Invalid()
    return data


def is_root(p):
    return (p / "INDEX.md").is_file() and (p / ".kb/schema.yaml").is_file()


def is_toolkit(p):
    return (p / "kb/pyproject.toml").is_file() and (p / "kb/kbcli/__main__.py").is_file()


def select_root(explicit, config_arg, cfg):
    if explicit:
        return Path(explicit).expanduser().resolve(), "--root"
    if not config_arg and os.environ.get("KB_ROOT"):
        return Path(os.environ["KB_ROOT"]).expanduser().resolve(), "KB_ROOT"
    if cfg.get("root"):
        path = Path(cfg["root"]).expanduser()
        if not path.is_absolute():
            raise Invalid()
        return path.resolve(), "config"
    here = Path.cwd()
    return next(((p, "cwd" if p == here else "ancestor")
                 for p in (here, *here.parents) if is_root(p)), (None, "missing"))


def unique(candidates, validate, name):
    matches = set()
    for path in candidates:
        if validate(path):
            matches.add(path.resolve())
    if len(matches) != 1:
        raise Invalid(("ambiguous_" if matches else "missing_") + name)
    return matches.pop()


def discover_pair(args, cfg):
    root, _ = select_root(args.root, args.config, cfg)
    named = args.toolkit or cfg.get("repositories", {}).get("toolkit")
    if named:
        toolkit = Path(named).expanduser().resolve()
    else:
        local = Path(__file__).resolve().parents[2]
        candidates = [local, Path.home() / "toolkit"]
        if root:
            candidates.append(root.parent / "toolkit")
        if is_toolkit(local):
            toolkit = local
        else:
            toolkit = unique(candidates, is_toolkit, "toolkit")
    if not is_toolkit(toolkit):
        raise Invalid("missing_toolkit")
    if root is None:
        root = unique([toolkit.parent / "knowledgeBase", Path.home() / "knowledgeBase"],
                      is_root, "root")
    if not is_root(root):
        raise Invalid("missing_root")
    if not (root / ".kb/PROTOCOL.md").is_file():
        raise Invalid("missing_protocol")
    return root, toolkit
