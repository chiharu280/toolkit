"""FTS candidate retrieval and section scoring, independent of test collections."""
import json
import math
import re
from collections import Counter, defaultdict

from .core import Invalid, mapped
from .index import normalized

WORD = re.compile(r"[a-z0-9]+(?:[_.-][a-z0-9]+)*(?:\+\+)?|[\u3400-\u9fff]+")
CONNECT = re.compile(r"如何|为什么|怎样|是否|什么|哪些|怎么|能否|需要|可以|应该|请问|一个|还是|分别|有什么|确认|就是|一定|代表|能|无法|[的是了和与在时吗呢该用把后先能就有做从到对着]")
COMMON = {"a", "the", "how", "is", "in", "to", "and", "of", "for", "with", "on"}


def features(query):
    q = normalized(query).strip()
    if not q or len(q) > 512:
        raise Invalid()
    items = {}

    def add(term, weight):
        items[term] = max(items.get(term, 0), weight)

    for month, day in re.findall(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日", q):
        add(f"{int(month):02}-{int(day):02}", 2)
    for word in WORD.findall(q):
        if word.isascii():
            if word not in COMMON or word == q:
                add(word, 1.5 if len(word) > 1 else .4)
                for sub in re.split(r"[_.-]", word):
                    if sub != word and len(sub) >= 3:
                        add(sub, .32)
            continue
        if len(word) <= 3:
            if not CONNECT.fullmatch(word) or word == q:
                add(word, 1 if len(word) > 1 or word == q else .25)
        else:
            for phrase in CONNECT.split(word):
                if len(phrase) < 2:
                    continue
                add(phrase, 1.2)
                for size, factor in ((3, .63), (2, .46)):
                    for i in range(len(phrase)-size+1):
                        add(phrase[i:i+size], factor)
    return items or {q: 1}


def candidates(db, terms):
    long = [w for w in terms if len(w) >= 3]
    short = [w for w in terms if len(w) < 3]
    if len(terms) > 160:
        raise Invalid()
    # FTS trigram has no postings for strings shorter than three code points.
    # Scan the normalized virtual-table content once for all short tokens.
    queries, args = [], []
    if long:
        queries.append("SELECT rowid FROM terms WHERE terms MATCH ?")
        args.append(" OR ".join('"' + w.replace('"', '""') + '"' for w in long))
    if short:
        queries.append("SELECT rowid FROM terms WHERE " + " OR ".join("instr(text,?)" for _ in short))
        args.extend(short)
    return db.execute("SELECT * FROM sections WHERE id IN (" + " UNION ".join(queries) + ")", args)


def eligible(info, version=None, state=None, level=None, heading=None):
    if version and not any(normalized(version) in
                           (normalized(v["version"]), normalized(v["component"] + "@" + v["version"]))
                           for v in info["versions"]):
        return False
    if not state and not level:
        return True
    return any((heading is None or c["section"] == heading)
               and (not state or state == c["state"]) and (not level or level == c.get("level"))
               for c in info["claims"])


def rank(db, query, *, version=None, state=None, level=None, sections=False):
    terms = features(query)
    groups = defaultdict(list)
    df = Counter()
    for row in candidates(db, terms):
        text = normalized(row["body"])
        heading = normalized(row["heading"])
        hits = {w: text.count(w) for w in terms if w in text}
        if hits:
            groups[row["path"]].append((row, hits, heading))
    for rows in groups.values():
        df.update({w for _, hits, _ in rows for w in hits})
    total = db.execute("SELECT count(*) FROM docs").fetchone()[0]
    weights = {w: factor * (1 + math.log((total+1)/(df[w]+1))) for w, factor in terms.items()}
    result = []
    for p, rows in groups.items():
        info = json.loads(db.execute("SELECT info FROM docs WHERE path=?", (p,)).fetchone()[0])
        if not eligible(info, version, state, level):
            continue
        cover = set()
        choices = []
        best, top = -1, None
        summary = 0
        for row, hits, heading in rows:
            if row["line"] == 0:
                summary = sum(weights[w] * (1.5 if w in heading else .97) for w in hits)
                continue
            if not eligible(info, version, state, level, row["heading"]):
                continue
            cover.update(hits)
            score = sum(weights[w] * (1 + .35 * math.log(min(8, n)) + 1.05 * (w in heading))
                        for w, n in hits.items())
            score /= max(1, (len(row["body"])/520)**.13)
            if heading in {"相关文档", "参考资料", "参考来源", "references"}:
                score *= .15
            choices.append((score, row))
            if score > best:
                best, top = score, row
        if top is None:
            if state or level:
                continue
            top = db.execute("SELECT * FROM sections WHERE path=? AND line>0 ORDER BY line LIMIT 1",
                             (p,)).fetchone()
            if top is None:
                continue
            best = 0
        value = best + summary + sum(weights[w] for w in cover)
        # Prefer reusable guides over incidental log mentions except for dated questions.
        if p.startswith("05-") and not re.search(r"\d+\s*月|\d{4}-|日志|当日|复盘", query):
            value *= .82
        if p.startswith(("02-", "04-")):
            value *= 1.14
        if normalized(query) in (normalized(p), normalized(info["title"]), normalized(info["id"] or "")):
            value += 10 * sum(weights.values())
        if sections and choices:
            # Keep the document score for the best section, subtract the local score gap for others.
            result.extend((value - (best-score), p, row, info) for score, row in choices)
        else:
            result.append((value, p, top, info))
    return sorted(result, key=lambda item: (-item[0], item[1]))


def details(p, info, row, repos, state=None, level=None):
    claims = []
    for c in info["claims"]:
        if c["section"] != row["heading"] or (state and state != c["state"]) or (
                level and level != c.get("level")):
            continue
        claim = dict(c)
        ref = claim.get("source", {})
        if ref.get("kind") == "repository" and not mapped(ref, repos):
            claim["warning"] = "external_unavailable"
        claims.append(claim)
    return dict(path=p, id=info["id"], title=info["title"], status=info["status"],
                section=row["heading"], line=row["line"], versions=info["versions"],
                claims=claims, errors=info["errors"])
