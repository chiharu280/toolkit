"""Dependency-free first run. Use the same path for source and installed entry points."""
import argparse
from importlib import import_module
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from urllib.parse import unquote

from . import agents, install
from .paths import (Invalid, default_config, discover_pair, is_toolkit, read_settings,
                    select_root)


def capabilities():
    result = {"python": sys.version.split()[0], "python_ok": sys.version_info >= (3, 10),
              "sqlite": sqlite3.sqlite_version, "fts5": False, "trigram": False}
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE VIRTUAL TABLE a USING fts5(t)")
        result["fts5"] = True
        db.execute("CREATE VIRTUAL TABLE b USING fts5(t,tokenize='trigram')")
        result["trigram"] = True
    except sqlite3.OperationalError:
        pass
    finally:
        db.close()
    return result


def diagnostics(root, repos, file, origin, probe=False):
    from . import __version__
    from .core import schema
    from .index import cache_path

    source = Path(repos["toolkit"]) if repos.get("toolkit") else None
    available = bool(source and is_toolkit(source))
    matches = (install.fingerprint(source / "kb/kbcli") == install.fingerprint(Path(__file__).parent)
               if available else None)
    deps, healthy = install.dependency_versions()
    caps = capabilities()
    clients = agents.inventory()
    if probe:
        clients["codex"]["loaded"] = agents.probe_codex()
    _, launcher = install.location()
    which = shutil.which("kb")
    on_path = bool(which and launcher.is_file() and Path(which).resolve() == launcher.resolve())
    protocol = root / ".kb/PROTOCOL.md"
    warnings = []
    for condition, message in [
        (not caps["trigram"], "fts5_trigram_unavailable"), (not healthy, "dependencies"),
        (not available, "toolkit_unavailable"), (matches is False, "installed_code_differs"),
        (not on_path, "launcher_missing_or_shadowed"), (not protocol.is_file(), "protocol_missing"),
        (file.resolve() != default_config().resolve(), "set_KB_CONFIG_for_other_commands"),
        (os.environ.get("KB_ROOT") and Path(os.environ["KB_ROOT"]).expanduser().resolve() != root,
         "KB_ROOT_overrides_default"),
        (probe and clients["codex"]["loaded"] is not True, "codex_input_unverified"),
    ]:
        if condition:
            warnings.append(message)
    for name, client in clients.items():
        if client["executable"] and client["entry"] != "configured":
            warnings.append(name + "_" + client["entry"])
    return dict(**caps, schema=schema(root).schema["properties"]["kb_schema"]["const"],
                version=__version__, interpreter=sys.executable, dependencies=deps,
                backend="fts5" if caps["trigram"] else "text", root=str(root), root_source=origin,
                config=str(file), config_exists=file.is_file(), toolkit_available=available,
                toolkit=str(source) if source else None, source_matches=matches,
                launcher=str(launcher), command=which, on_path=on_path, protocol=str(protocol),
                cache=str(cache_path(root, "core")), agents=clients, warnings=warnings)


def doctor(args, root, repos):
    file = Path(args.config).expanduser() if args.config else default_config()
    _, origin = select_root(args.root, args.config, read_settings(file))
    report = diagnostics(root, repos, file, origin, args.probe_codex)
    return int(args.probe_codex and report["agents"]["codex"]["loaded"] is not True), report


def plan(args):
    file = (Path(args.config).expanduser() if args.config else default_config()).absolute()
    try:
        cfg = read_settings(file)
    except (ValueError, TypeError, Invalid, OSError):
        return {"error": "config_conflict", "file": str(file)}
    if file.exists() and (not isinstance(cfg.get("root"), str)
                          or not isinstance(cfg.get("repositories", {}).get("toolkit"), str)):
        return {"error": "config_conflict", "file": str(file)}
    root, toolkit = discover_pair(args, cfg)
    if file.exists() and (Path(cfg["root"]) != root or Path(cfg["repositories"]["toolkit"]) != toolkit):
        return {"error": "config_conflict", "file": str(file)}
    if file.is_symlink():
        return {"error": "config_conflict", "file": str(file)}
    clients = agents.inventory()
    selected = set(args.agent or ["auto"])
    if "auto" in selected:
        selected = {k for k, v in clients.items() if v["executable"] or Path(v["file"]).parent.is_dir()}
    elif "none" in selected:
        selected = set()
    targets = {k: clients[k] for k in sorted(selected)}
    _, path = install.location()
    out = dict(root=str(root), toolkit=str(toolkit), config=str(file), launcher=str(path),
               agents=targets, create_config=not file.exists())
    if (path.exists() or path.is_symlink()) and not install.launcher_owned(path):
        return dict(out, error="launcher_conflict")
    if any(v["entry"] not in ("configured", "missing") for v in targets.values()):
        return dict(out, error="agent_conflict", suggested_entry=agents.ENTRY)
    return out


def run_cli(env, file, *args):
    command = [str(install.executable(env, "python")), "-X", "utf8", "-IB", "-m", "kbcli",
               *args, "--config", str(file), "--json"]
    result = subprocess.run(command, capture_output=True, env=dict(os.environ, PYTHONUTF8="1"))
    try:
        out = json.loads(result.stdout)
    except ValueError:
        raise Invalid("installed_cli_failed")
    if result.returncode:
        raise Invalid(args[0] + "_failed")
    return out


def create(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)


def bootstrap(args):
    report = plan(args)
    if report.get("error"):
        return 2, report
    report["runtime"] = caps = capabilities()
    caps["dependencies"], caps["dependencies_ok"] = install.dependency_versions()
    if not (caps["python_ok"] and caps["trigram"]):
        return 2, dict(report, error="python_or_trigram_unavailable")
    for module in ("venv", "ensurepip"):
        try:
            import_module(module)
        except ImportError:
            return 2, dict(report, error="missing_dependency", module=module,
                           hint="Install venv/ensurepip for this Python interpreter and retry.")
    if args.dry_run:
        return 0, dict(report, dry_run=True)
    toolkit, root, file = (Path(report[k]) for k in ("toolkit", "root", "config"))
    cfg = json.dumps({"root": str(root), "repositories": {"toolkit": str(toolkit)}},
                     indent=2, ensure_ascii=False) + "\n"
    env, installed = install.prepare(toolkit, args.offline)
    report["installed"] = installed
    # Do not publish a broken install, or make clients reference an invalid corpus.
    with tempfile.TemporaryDirectory() as folder:
        trial = Path(folder) / "config.json"
        create(trial, cfg)
        source = trial if report["create_config"] else file
        sample = run_cli(env, source, "check")
        report["check"] = {"checked": sample["checked"], "warnings": sum(x["count"] for x in sample["issues"])}
        build = ["--rebuild"] if args.rebuild else []
        report["index"] = run_cli(env, source, "index", *build)
        if args.official:
            report["official"] = run_cli(env, source, "index", "--corpus", "official", *build)
        # An index line is not necessarily about the core corpus. Read the actual
        # title through show and require the same source in the search results.
        links = re.findall(r"\]\(([^)]+\.md)\)", (root / "INDEX.md").read_text(encoding="utf-8-sig"))
        for link in map(unquote, links):
            if not re.match(r"^0[1-5]-", link) or "/Ultralytics/" in link:
                continue
            try:
                note = run_cli(env, source, "show", link)["sections"][0]
                hits = run_cli(env, source, "search", note["title"], "--top", "5")
            except (Invalid, IndexError):
                continue
            if any(row["path"] == link for row in hits["results"]):
                report["smoke"] = link
                break
        else:
            return 2, dict(report, error="search_smoke_failed")
    if report["create_config"]:
        create(file, cfg)
    report["launcher_changed"] = install.activate(env)
    for item in report["agents"].values():
        if item["entry"] == "missing":
            create(Path(item["file"]), agents.ENTRY)
            item["entry"] = "created"
    report["doctor"] = run_cli(env, file, "doctor")
    report["path_hint"] = str(Path(report["launcher"]).parent)
    if any(report["doctor"]["agents"][k]["entry"] != "configured" for k in report["agents"]):
        return 2, dict(report, error="agent_verification_failed")
    return 0, report


def main(argv):
    parser = argparse.ArgumentParser(prog="kb bootstrap", allow_abbrev=False)
    parser.add_argument("--root")
    parser.add_argument("--toolkit")
    parser.add_argument("--config")
    parser.add_argument("--agent", action="append", choices=[*agents.AGENTS, "auto", "none"])
    for name in ("offline", "rebuild", "official", "dry-run", "json"):
        parser.add_argument("--" + name, action="store_true")
    args = parser.parse_args(argv)
    if args.agent and len(args.agent) > 1 and {"auto", "none"}.intersection(args.agent):
        parser.error("auto and none cannot be combined")
    try:
        code, result = bootstrap(args)
    except Invalid as exc:
        code, result = 2, {"error": str(exc) or "invalid_config"}
    except (OSError, subprocess.SubprocessError, ValueError, TypeError) as exc:
        code, result = 2, {"error": type(exc).__name__,
                           "hint": "Check Python >=3.10, venv/ensurepip, pip packages and writable paths."}
    print(json.dumps(result, ensure_ascii=True, indent=None if args.json else 2))
    return code
