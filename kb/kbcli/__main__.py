"""Offline CLI. stdout contains one JSON object when --json is used."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
import sys

from .checks import inspect, slug
from .core import Invalid, config, index_lines, load_docs, local_file, ranks, schema
from .index import connect, normalized, refresh
from .search import details, eligible, rank
from .paths import key
from . import setup


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Invalid()


def parse(argv):
    p = Parser(prog="kb", description="Offline Markdown search. Use kb bootstrap --help for installation and kb index --rebuild for FTS.",
               allow_abbrev=False)
    p.add_argument("command", choices=["search", "show", "context", "related", "stale",
                                      "index", "stats", "doctor", "check", "audit"])
    p.add_argument("terms", nargs="*", help="question, keywords, or path / unique ID for show and related")
    p.add_argument("--root")
    p.add_argument("--config")
    p.add_argument("--json", action="store_true")
    p.add_argument("--corpus", choices=["core", "official"], default="core")
    p.add_argument("--mode", choices=["B0", "B1", "B2", "P1"])
    p.add_argument("--top", type=int)
    p.add_argument("--sections", action="store_true", help="rank sections without grouping by document")
    p.add_argument("--section", help="exact heading, slug or source line")
    p.add_argument("--version", help="declared version, component@version or snapshot SHA")
    p.add_argument("--evidence", choices=["verified", "reported", "unverified", "contradicted"])
    p.add_argument("--level", choices=["E1", "E2", "E3", "E4", "E5"])
    p.add_argument("--chars", type=int, help="combined context body budget")
    p.add_argument("--as-of", type=date.fromisoformat)
    p.add_argument("--against", help="flag changed component@version")
    p.add_argument("--rebuild", action="store_true")
    p.add_argument("--probe-codex", action="store_true", help="render local Codex prompt input without a model call")
    p.add_argument("--strict", action="store_true")
    a = p.parse_intermixed_args(argv)
    cmd = a.command
    if (cmd in {"search", "show", "related", "context"}) != bool(a.terms):
        raise Invalid()
    if any(not s.strip() for s in a.terms) or (cmd in {"show", "related"} and len(a.terms) != 1):
        raise Invalid()
    for value, commands in [
        (a.probe_codex, ("doctor",)), (a.sections, ("search", "context")), (a.mode, ("search",)), (a.strict, ("check", "audit")), (a.section, ("show",)),
        (a.rebuild, ("index",)), (a.as_of or a.against, ("stale",)), (a.chars is not None, ("context",)),
        (a.top is not None, ("search", "context", "related")),
        (a.version or a.level or a.evidence, ("search", "context", "show")),
    ]:
        if value and cmd not in commands:
            raise Invalid()
    if a.mode in {"B0", "B1", "B2"} and (a.version or a.level or a.evidence or a.sections):
        raise Invalid()
    if a.corpus == "official" and cmd in {"check", "audit", "stale"}:
        raise Invalid()
    if (a.top is not None and a.top < 1) or (a.chars is not None and a.chars < 1):
        raise Invalid()
    if a.against and ("@" not in a.against or not all(a.against.split("@", 1))):
        raise Invalid()
    return a


def resolve(db, value):
    row = db.execute("SELECT path,info FROM docs WHERE path=?", (value,)).fetchone()
    if row:
        return row["path"], json.loads(row["info"])
    options = []
    for path, info in db.execute("SELECT path,info FROM docs"):
        data = json.loads(info)
        if key(value) == key(path) or value in (data["id"], data["title"], Path(path).stem):
            options.append((path, data))
    if len(options) > 1:
        raise Invalid()
    return options[0] if options else (None, None)


def show(db, a, repos):
    p, info = resolve(db, a.terms[0])
    if not p or not eligible(info, a.version, a.evidence, a.level):
        return 3, {"error": "not_found"}
    results = []
    for row in db.execute("SELECT * FROM sections WHERE path=? AND line>0 ORDER BY line", (p,)):
        if a.section and a.section not in (str(row["line"]), row["heading"], slug(row["heading"])):
            continue
        if eligible(info, a.version, a.evidence, a.level, row["heading"]):
            results.append(dict(details(p, info, row, repos, a.evidence, a.level), text=row["body"]))
    return (0 if results else 3), dict(path=p, sections=results)


def related(db, a):
    path, _ = resolve(db, a.terms[0])
    if not path:
        return 3, {"error": "not_found"}
    docs = {p: (json.loads(i), json.loads(links)) for p, i, links
            in db.execute("SELECT path, info, links FROM docs")}
    refs = defaultdict(list)
    for dst in docs[path][1]:
        if dst in docs:
            refs[dst].append("outgoing")
    for src, (_, links) in docs.items():
        if path in links:
            refs[src].append("incoming")
    results = [dict(path=k, title=docs[k][0]["title"], id=docs[k][0]["id"], reasons=refs[k])
               for k in sorted(refs, key=lambda k: (-len(refs[k]), k))[:a.top]]
    return 0, dict(path=path, results=results)


def stale(db, a):
    as_of = (a.as_of or date.today()).isoformat()
    rows, policies = [], 0
    for p, value in db.execute("SELECT path,info FROM docs ORDER BY path"):
        info = json.loads(value)
        review, reasons = info["review"] or {}, []
        policies += bool(review)
        if info["status"] == "deprecated":
            reasons.append("deprecated")
        if review.get("review_after") and review["review_after"] <= as_of:
            reasons.append("review_due")
        if review and not review.get("reviewed_on"):
            reasons.append("review_date_unknown")
        if a.against:
            component, version = a.against.split("@", 1)
            known = [v["version"] for v in info["versions"]
                     if v["component"].casefold() == component.casefold()]
            if known and version not in known:
                reasons.append("version_changed")
        if reasons:
            rows.append(dict(path=p, id=info["id"], reasons=reasons, versions=info["versions"]))
    return 0, dict(as_of=as_of, with_review_policy=policies, results=rows)


def query(db, a, repos):
    context = a.command == "context"
    hits = rank(db, " ".join(a.terms), version=a.version, state=a.evidence, level=a.level, sections=a.sections)
    hits = hits[:a.top or (3 if context else 10)]
    results, remaining = [], a.chars or 3200
    for i, (score, p, row, info) in enumerate(hits):
        item = details(p, info, row, repos, a.evidence, a.level)
        item["score"] = round(score, 4)
        if context:
            if not remaining:
                break
            text = row["body"][:max(1, remaining // (len(hits)-i))]
            item.update(text=text, truncated=len(text) < len(row["body"]))
            remaining -= len(text)
        results.append(item)
    return (0 if results else 3), dict(mode="P1", corpus=a.corpus, results=results)


def text_search(root, a, mode):
    docs = load_docs(root, schema(root), a.corpus)
    lines = index_lines(root, docs) if a.corpus == "core" else {}
    paths = ranks(docs, lines, a.terms)[mode][:a.top]
    results = [dict(path=p, id=docs[p].kb_id, status=docs[p].meta.get("status", "legacy"))
               for p in paths]
    return (0 if results else 3), dict(mode=mode, corpus=a.corpus, results=results)


def has_fts():
    with closing(sqlite3.connect(":memory:")) as db:
        try:
            db.execute("CREATE VIRTUAL TABLE probe USING fts5(t,tokenize='trigram')")
            return True
        except sqlite3.OperationalError:
            return False


def run(a):
    root, repos = config(a.root, a.config)
    cmd = a.command
    if cmd == "doctor":
        return setup.doctor(a, root, repos)
    if cmd in {"check", "audit", "stats"}:
        docs = load_docs(root, schema(root), a.corpus)
        if cmd == "stats":
            return 0, dict(corpus=a.corpus, documents=len(docs),
                           categories=dict(Counter(d.category if a.corpus == "core" else "official"
                                                   for d in docs.values())),
                           schema_v1=sum(bool(d.kb_id) for d in docs.values()),
                           invalid=sum(bool(d.errors) for d in docs.values()),
                           claims=sum(len(d.meta.get("evidence", [])) for d in docs.values() if d.kb_id))
        issues = inspect(root, docs, index_lines(root, docs), repos, audit=cmd == "audit")
        failed = any(i["severity"] == "error" or a.strict for i in issues)
        return int(failed), dict(checked=len(docs), issues=issues)
    if a.mode in {"B0", "B1", "B2"}:
        return text_search(root, a, a.mode)
    if not has_fts():
        if cmd == "search" and not (a.version or a.level or a.evidence or a.mode or a.sections):
            return text_search(root, a, "B2")
        return 2, {"error": "fts5_trigram_unavailable"}
    with closing(connect(root, a.corpus)) as db:
        counts = refresh(db, root, a.corpus, a.rebuild)
        db.execute("BEGIN")
        if cmd == "index":
            return 0, dict(corpus=a.corpus, **counts)
        if cmd == "show":
            return show(db, a, repos)
        if cmd == "related":
            return related(db, a)
        if cmd == "stale":
            return stale(db, a)
        return query(db, a, repos)


def render(out):
    rows = out.get("results", out.get("sections"))
    if not isinstance(rows, list):
        return json.dumps(out, ensure_ascii=False, indent=2)
    lines = []
    for item in rows:
        label = f'{item["path"]}:{item["line"]}' if "line" in item else item["path"]
        lines.append("  ".join(filter(None, [label, item.get("section"), item.get("status"),
                                             ", ".join(item.get("reasons", []))])))
        if item.get("versions"):
            lines.append("  " + ", ".join(v["component"] + "@" + v["version"] for v in item["versions"]))
        for c in item.get("claims", []):
            lines.append("  " + " ".join(filter(None, [c["claim_id"], c["state"], c.get("level"),
                                                      c.get("warning"), c["statement"]])))
            lines.append("  " + " / ".join(c["limitations"]))
        if "text" in item:
            lines.append(item["text"] + ("…" if item.get("truncated") else ""))
    return "\n".join(lines) or "(no results)"


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["bootstrap"]:
        return setup.main(argv[1:])
    try:
        code, out = run(parse(argv))
    except sqlite3.Error:
        code, out = 2, {"error": "index_error", "hint": "kb index --rebuild for this corpus"}
    except Exception:
        # Avoid copying source YAML, secrets or command arguments to diagnostics.
        code, out = 2, {"error": "invalid_arguments_config_or_source"}
    if code == 2 and argv[:1] == ["doctor"]:
        out["hint"] = "Check KB_CONFIG, KB_ROOT and --root, or run bootstrap --dry-run. Fallback: INDEX.md / TASK_INDEX.md."
    if argv[:1] == ["search"] and "--json" in argv:
        out["status"] = "已检索" if code in (0, 3) else "失败"
    print(json.dumps(out, ensure_ascii=False) if "--json" in argv else render(out))
    return code


if __name__ == "__main__":
    sys.exit(main())
