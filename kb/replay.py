"""Explicit, local M0 comparison only. Does not create a reusable grant or print hits."""
import argparse
import hashlib
import json
import statistics
from pathlib import Path
from urllib.parse import unquote

from kbcli.core import (INDEX_LINK, bounded, core_path, digest, index_lines,
                        load_docs, local_file, ranks, schema, split_header)


def original(raw, expected):
    if not expected or digest(raw) == expected:
        return raw
    prefix, sep, body = raw.partition(b"\n---\n")
    front, marker, _ = prefix.partition(b"kb_schema: 1\n")
    if not marker:
        front, marker, _ = prefix.partition(b"kb_schema: 1")
    if not sep or not marker:
        raise ValueError()
    before = body if front == b"---\n" else front + b"---\n" + body
    if digest(before) != expected:
        raise ValueError()
    return before


def replay(root):
    def get(name):
        return bounded(local_file(root, name))

    frozen = json.loads(get(".kb/baseline.json"))
    test_bytes = get(".kb/tests/retrieval.jsonl")
    cases = [json.loads(row) for row in test_bytes.splitlines()]
    if digest(test_bytes) != frozen["cases_sha256"] or len(cases) != 36:
        raise ValueError()
    index = get("INDEX.md")
    paths = {unquote(p) for p in INDEX_LINK.findall(index.decode("utf-8-sig"))}
    paths = {p for p in paths if core_path(p)}
    if len(paths) != frozen["core_docs"]:
        raise ValueError()
    corpus = hashlib.sha256()
    grants = {}
    for name in sorted(paths | {"INDEX.md"}, key=lambda p: Path(p).parts):
        raw = get(name)
        data = original(raw, frozen["original_sha256"].get(name))
        corpus.update(name.encode() + b"\0" + data + b"\0")
        if name != "INDEX.md":
            meta, _ = split_header(raw.decode("utf-8-sig"))
            access = meta.get("access", {}).get("classification", "legacy")
            if access not in {"legacy", "public", "private", "internal"}:
                raise ValueError()
            grants[name] = {"sha256": digest(raw), "access": access}
    if corpus.hexdigest() != frozen["retrieval_sha256"]:
        raise ValueError()
    docs = load_docs(root, grants, schema(root))
    if set(docs) != paths or any(d.errors for d in docs.values()) or get("INDEX.md") != index:
        raise ValueError()
    lines = index_lines(root, docs)
    results = {"B0": [], "B1": [], "B2": []}
    for case in cases:
        target = case["target"]
        if target not in docs:
            raise ValueError()
        before = original(docs[target].raw, frozen["original_sha256"].get(target))
        heading = before.decode().splitlines()[case["heading_line_m0"] - 1]
        if not heading.startswith("#") or heading not in docs[target].body.splitlines():
            raise ValueError()
        found = ranks(docs, lines, case["terms"])
        for i, mode in enumerate(results):
            hits = found[mode]
            rank = hits.index(target) + 1 if target in hits else 0
            if rank != case["rank"][i]:
                raise ValueError()
            results[mode].append(rank)
    for mode, rows in results.items():
        results[mode] = [*(sum(0 < n <= k for n in rows) for k in (1, 3, 5, len(docs))),
                         round(statistics.mean(1/n if n else 0 for n in rows), 4)]
    if results != frozen["workspace"]:
        raise ValueError()
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--authorized-local-replay", action="store_true", required=True)
    opts = parser.parse_args()
    try:
        result = replay(opts.root.resolve())
    except Exception:
        print('{"error":"baseline_or_scope_mismatch"}')
        raise SystemExit(1)
    print(json.dumps(result))
