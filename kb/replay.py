"""Reproduce the frozen Git corpus and benchmark current Markdown separately."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import statistics
import subprocess
from urllib.parse import unquote

from kbcli.core import INDEX_LINK, core_path, digest, document, index_lines, ranks, schema
from kbcli.index import connect, refresh
from kbcli.search import rank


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


def metrics(rows):
    return {**{f"top{k}": sum(0 < n <= k for n in rows) for k in (1, 3, 5)},
            "total": len(rows), "mrr": round(statistics.mean(1/n if n else 0 for n in rows), 4)}


def replay(root):
    folder = root / ".kb/tests"
    commit = (folder / "baseline.commit").read_text().strip()
    if not re.fullmatch("[0-9a-f]{40,64}", commit):
        raise ValueError("invalid baseline revision")

    def get(path):
        return subprocess.check_output(["git", "-C", str(root), "cat-file", "blob",
                                        commit + ":" + path], stderr=subprocess.DEVNULL)

    frozen = json.loads(get(".kb/baseline.json"))
    # Only the checked-out JSONL accepts Windows text transport. Frozen Git
    # objects, original evidence and the official manifest stay byte-exact.
    raw_cases = (folder / "retrieval.jsonl").read_bytes().replace(b"\r\n", b"\n")
    cases = [json.loads(row) for row in raw_cases.splitlines()]
    if digest(raw_cases) != frozen["cases_sha256"] or len(cases) != 36:
        raise ValueError("changed questions")
    index = get("INDEX.md")
    paths = {unquote(p) for p in INDEX_LINK.findall(index.decode("utf-8-sig"))}
    paths = {p for p in paths if core_path(p)}
    corpus = hashlib.sha256()
    docs, headings, validator = {}, {}, schema(root)
    for path in sorted(paths | {"INDEX.md"}, key=lambda p: Path(p).parts):
        raw = get(path)
        data = original(raw, frozen["original_sha256"].get(path))
        corpus.update(path.encode() + b"\0" + data + b"\0")
        if path != "INDEX.md":
            docs[path] = document(path, raw, validator)
            headings[path] = data.decode().splitlines()
    if len(docs) != frozen["core_docs"] or corpus.hexdigest() != frozen["retrieval_sha256"]:
        raise ValueError("changed corpus")
    lines = index_lines(root, docs, index)
    legacy = {m: [] for m in ("B0", "B1", "B2")}
    for case in cases:
        target = case["target"]
        heading = headings[target][case["heading_line_m0"]-1]
        if not heading.startswith("#") or heading not in docs[target].body.splitlines():
            raise ValueError("changed heading")
        found = ranks(docs, lines, case["terms"])
        for i, mode in enumerate(legacy):
            hits = found[mode]
            place = hits.index(target)+1 if target in hits else 0
            if place != case["rank"][i]:
                raise ValueError("changed baseline rank")
            legacy[mode].append(place)
    return cases, {k: metrics(v) for k, v in legacy.items()}


def evaluate(db, cases, keywords=False):
    places, details = [], []
    correct = first = 0
    for case in cases:
        q = " ".join(case["terms"]) if keywords else case["question"]
        hits = rank(db, q)
        paths = [item[1] for item in hits]
        target = case["target"]
        place = paths.index(target)+1 if target in paths else 0
        places.append(place)
        row = {"id": case["id"], "rank": place}
        if "section" in case:
            if not db.execute("SELECT 1 FROM sections WHERE path=? AND heading=? AND line>0",
                              (target, case["section"])).fetchone():
                raise ValueError("unknown gold section " + case["id"])
            sections = rank(db, q, sections=True)
            row["section_top3"] = any(p == target and sec["heading"] == case["section"]
                                      for _, p, sec, _ in sections[:3])
            first += int(bool(sections) and sections[0][1] == target
                         and sections[0][2]["heading"] == case["section"])
            correct += row["section_top3"]
        details.append(row)
    result = metrics(places)
    if "section" in cases[0]:
        result["section_top1"] = first
        result["section_top3"] = correct
    return result, details


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--details", action="store_true")
    opts = parser.parse_args()
    root = opts.root.resolve()
    cases, results = replay(root)
    holdout = [json.loads(line) for line in (root / ".kb/tests/holdout.jsonl").read_bytes().splitlines()]
    ok = True
    with closing(connect(root, "core")) as db:
        refresh(db, root)
        for group, items in [("keywords", cases), ("questions", cases), ("holdout", holdout)]:
            score, details = evaluate(db, items, group == "keywords")
            results[group] = score
            if group != "holdout":
                ok &= (score["top1"] >= 31 and score["top3"] >= 35 and score["top5"] == 36
                       and score["mrr"] >= .90)
            if opts.details:
                results[group]["details"] = details
    print(json.dumps(results))
    return int(not ok)


if __name__ == "__main__":
    raise SystemExit(main())
