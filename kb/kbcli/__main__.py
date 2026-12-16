"""kb entry point. stdout is one JSON value with --json, including errors."""
import argparse
import json
import sys
from pathlib import Path
from collections import Counter

from .checks import inspect
from .core import Invalid, config, index_lines, load_docs, local_file, mapped, ranks, schema


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Invalid()


def parse(argv):
    parser = Parser(prog="kb", description="Offline, allowlisted engineering notes.", allow_abbrev=False)
    parser.add_argument("command", choices=["search", "check", "audit", "stats", "doctor"])
    parser.add_argument("terms", nargs="*", help="literal AND terms, one argument per term")
    parser.add_argument("--root")
    parser.add_argument("--config")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--mode", choices=["B0", "B1", "B2"])
    parser.add_argument("--top", type=int)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_intermixed_args(argv)
    if args.command == "search":
        if not args.terms or any(not t.strip() for t in args.terms):
            raise Invalid()
        if args.top is not None and args.top < 1:
            raise Invalid()
    elif args.terms or args.mode or args.top is not None:
        raise Invalid()
    if args.strict and args.command not in ("check", "audit"):
        raise Invalid()
    return args


def run(args):
    root, grants, repos = config(args.root, args.config)
    validator = schema(root)
    if args.command == "doctor":
        toolkit = repos.get("toolkit")
        available = bool(toolkit and local_file(Path(toolkit).resolve(), "kb/pyproject.toml"))
        return 0, dict(schema=1, python=sys.version.split()[0], backend="text",
                       configured=bool(grants), persistent_cache=False, toolkit_available=available)
    docs = load_docs(root, grants, validator)
    if not docs:
        return 3, {"error": "no_authorized_documents"}
    lines = index_lines(root, docs)
    if args.command == "search":
        mode = args.mode or "B2"
        paths = ranks(docs, lines, args.terms)[mode][:args.top]
        results = []
        for p in paths:
            doc = docs[p]
            claims = []
            for claim in doc.meta.get("evidence", []) if doc.kb_id else []:
                ref = claim.get("source", {})
                row = {"claim_id": claim["claim_id"], "state": claim["state"]}
                if ref.get("kind") == "repository" and not mapped(ref, repos):
                    row["warning"] = "external_unavailable"
                claims.append(row)
            results.append({"path": p, "id": doc.kb_id, "claims": claims,
                            "status": doc.meta["status"] if doc.kb_id else "legacy"})
        return (0 if results else 3), dict(mode=mode, results=results)
    if args.command == "stats":
        valid = [d for d in docs.values() if not d.errors]
        return 0, dict(documents=len(valid), categories=dict(Counter(d.category for d in valid)),
                       schema_v1=sum(bool(d.kb_id) for d in valid),
                       claims=sum(len(d.meta.get("evidence", [])) for d in valid if d.kb_id))
    issues = inspect(root, docs, lines, repos, audit=args.command == "audit")
    if len(grants) != len(docs):
        issues.append(dict(code="grant_unavailable", severity="error", count=1))
    failed = any(i["severity"] == "error" or args.strict for i in issues)
    return int(failed), dict(checked=len(docs), issues=issues)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        code, out = run(parse(argv))
    except Exception:
        # Parser exceptions may include raw YAML, filenames, credentials, or search terms.
        code, out = 2, {"error": "invalid_arguments_config_or_schema"}
    if "--json" in argv:
        print(json.dumps(out, ensure_ascii=True, sort_keys=True))
    else:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
