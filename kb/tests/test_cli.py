"""Synthetic fixtures only. KB_TEST_ROOT supplies the schema, never real notes."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from jsonschema import Draft202012Validator
from pathlib import Path
from unittest.mock import patch

from kbcli import core
from kbcli.__main__ import main
from kbcli.core import digest

TOOL = Path(__file__).resolve().parents[1]
SOURCE = Path(os.environ.get("KB_TEST_ROOT", TOOL.parent.parent / "knowledgeBase"))
A = "02-Tech-Stack/a.md"
B = "01-Projects/b.md"
BASE = """kb_schema: 1
id: kb-test-one
status: active
access: {classification: private}
"""
CLAIM = """evidence:
  - claim_id: demo-output-contract
    section: Output
    statement: Expected dimensions
    limitations: [synthetic]
    state: reported
"""
SENTINEL = "NEVER_EXPOSE_7b0b5d"


def note(meta=BASE, body="# Test\n\n## Output\n\n量化 QNN\n"):
    return "---\n" + meta + "---\n" + body


class KBTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.home / "kb"
        (self.root / ".kb").mkdir(parents=True)
        shutil.copyfile(SOURCE / ".kb/schema.yaml", self.root / ".kb/schema.yaml")
        self.cfg = self.home / "grants.json"
        self.values = {"root": str(self.root), "version": 1, "documents": {}}
        self.write("INDEX.md", f"- [A]({A}) 量化 QNN\n- [B]({B}) 临时\n")
        self.put(A, note())

    def write(self, path, data):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data.encode())
        return file

    def put(self, path, data, access="private"):
        f = self.write(path, data)
        self.values["documents"][path] = {"access": access, "sha256": digest(f.read_bytes())}
        return f

    def call(self, *args, code=0):
        self.cfg.write_text(json.dumps(self.values), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            actual = main([*args, "--config", str(self.cfg), "--json"])
        self.assertNotIn(SENTINEL, out.getvalue() + err.getvalue())
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(code, actual, out.getvalue())
        return json.loads(out.getvalue())

    def codes(self, *args, code=1):
        return {i["code"] for i in self.call(*args, code=code)["issues"]}

    def test_b0_b1_b2_exact_and_stable(self):
        self.put(A, note(body="# A\n"))
        self.put(B, "# B\n量化 qnn\n", "legacy")
        for mode, paths in (("B0", [A]), ("B1", [B]), ("B2", [A, B])):
            answer = self.call("search", "QNN", "量化", "--mode", mode)
            self.assertEqual([v["path"] for v in answer["results"]], paths)
        self.assertEqual(len(self.call("search", "量化", "--top", "1")["results"]), 1)
        self.call("search", "量化", "absent", code=3)
        self.call("search", "kb-test-one", code=3)

    def test_legacy_header_and_unknown_fields(self):
        self.put(B, "---\nname: original\ntype: project\n---\n# Older\n", "legacy")
        self.put(A, note(BASE + "custom: {other: 5}\n"))
        self.assertEqual(self.call("stats")["schema_v1"], 1)
        self.assertEqual(self.call("check")["issues"], [])

    def test_invalid_yaml_no_echo(self):
        for text in ["id: x\n", "x: !!python/name:os.system x\n", "x: &a [*a]\n",
                     "x: !local foo\n", "x: [\n", "x: {a: 1, a: 2}\n"]:
            self.put(A, note(BASE + text + "key: " + SENTINEL + "\n"))
            self.assertIn("front_matter", self.codes("check"))
            self.call("search", "量化", code=3)

    def test_schema_rejects_drift_and_promotions(self):
        for extra in ("level: E5\n", "verified: true\n", "scope: {versions: []}\n",
                      "review: {policy: periodic}\n", "review: {policy: manual, reviewed_on: '2026-02-30'}\n",
                      "scope: {versions: [{component: libc, version: 4.1}]}\nreview: {policy: manual}\n",
                      CLAIM.replace("reported", "verified"), CLAIM + "    level: E4\n"):
            self.put(A, note(BASE + extra))
            self.assertIn("schema", self.codes("check"))

    def test_claim_scope_and_original_id(self):
        verified = CLAIM.replace("reported", "verified") + """    level: E3
    verified_on: "2024-01-01"
    method: fixture
    applies_to: synthetic
    source: {kind: test, locator: fixture}
"""
        self.put(A, note(BASE + verified))
        self.assertEqual(self.call("check")["issues"], [])
        self.put(A, note(BASE + verified.replace("Output", "Renamed"), "# Test\n## Renamed\n"))
        self.assertEqual(self.call("check")["issues"], [])
        self.put(B, note(BASE.replace("one", "two") + CLAIM))
        self.assertIn("duplicate_claim_id", self.codes("check"))
        self.put(B, note(BASE + CLAIM.replace("Output", "Missing")))
        self.assertTrue({"duplicate_id", "claim_section"} <= self.codes("check"))

    def test_future_date_and_category(self):
        self.put(A, note(BASE + "category: project\nreview: {policy: manual, reviewed_on: '2999-01-01'}\n"))
        self.assertTrue({"category", "future_review"} <= self.codes("check"))

    def test_unauthorized_data_never_opened_or_listed(self):
        other = "01-Projects/" + SENTINEL + ".md"
        self.write(other, "# " + SENTINEL)
        self.write("INDEX.md", f"[Hidden]({other}) {SENTINEL}\n[A]({A})\n")
        original = core.bounded
        def guard(p):
            self.assertNotIn(SENTINEL, str(p))
            return original(p)
        with patch("kbcli.core.bounded", guard):
            for cmd in ["doctor", "stats", "check", "audit"]:
                self.call(cmd)
            self.call("search", SENTINEL, code=3)
            self.assertEqual(self.call("stats")["documents"], 1)
        self.assertEqual(self.call("search", "量化")["results"][0]["path"], A)

    def test_no_grants_no_results(self):
        self.values["documents"] = {}
        for cmd in (["search", "量化"], ["stats"], ["audit"], ["check"]):
            self.call(*cmd, code=3)
        self.assertFalse(self.call("doctor")["configured"])

    def test_class_mismatch_and_restricted(self):
        for label in ("internal", "restricted", "unknown"):
            self.put(B, note(BASE.replace("private", label), "# " + SENTINEL))
            self.call("search", SENTINEL, code=3)
            self.assertEqual(self.call("stats")["documents"], 1)
            self.assertIn("grant_unavailable", self.codes("check"))

    def test_raw_cv_snapshot_and_outside_never_granted(self):
        for name in ["99-raw/x.md", "00-Personal-CV/x.md", "02-Tech-Stack/Ultralytics/x.md",
                     "01-Projects/待删除/x.md", "01-Projects/../x.md", "01-Projects/.git/a.md",
                     "01-Projects/C:\\x.md", "/tmp/private.md"]:
            self.values["documents"] = {name: {"access": "legacy", "sha256": "0"*64}}
            self.call("stats", code=2)

    def test_symlink_and_changed_grant(self):
        self.write(A, SENTINEL)
        self.call("stats", code=3)
        original = self.home / "other.md"
        original.write_text(SENTINEL)
        (self.root / B).parent.mkdir()
        try:
            (self.root / B).symlink_to(original)
        except OSError:
            self.skipTest("symlink unavailable")
        self.values["documents"][B] = {"access": "legacy", "sha256": digest(original.read_bytes())}
        self.call("search", SENTINEL, code=3)

    def test_index_anchors_and_non_disclosure(self):
        self.put(A, note(body=f"# A\n## 演示 小节\n[ok](#演示-小节)\n[bad](#bad)\n"
                              f"[link](../01-Projects/{SENTINEL}.md)\n[external](../../{SENTINEL})\n"))
        self.assertEqual(self.codes("check"), {"missing_anchor", "external_unavailable", "link_unchecked"})
        self.write("INDEX.md", "# Blank\n")
        self.assertIn("not_in_index", self.codes("check"))

    def test_repository_mapping_only_checks_existence(self):
        source = "    source: {kind: repository, repo: demo, path: reports/a.md}\n"
        self.put(A, note(BASE + CLAIM + source))
        self.assertIn("external_unavailable", self.codes("check", code=0))
        self.call("check", "--strict", code=1)
        self.values["repositories"] = {"demo": str(self.home)}
        reports = self.home / "reports"
        reports.mkdir()
        (reports / "a.md").write_text(SENTINEL)
        self.assertEqual(self.call("check")["issues"], [])
        self.call("search", SENTINEL, code=3)
        self.put(A, note(BASE + CLAIM + source.replace("reports", "..")))
        self.assertIn("unsafe_evidence_path", self.codes("check"))

    def test_invalid_config_and_args_are_redacted(self):
        self.call("search", code=2)
        self.call("search", SENTINEL, "--top", "-1", code=2)
        self.call("stats", "--bad-" + SENTINEL, code=2)
        self.call("stats", "--root", str(self.home), code=2)
        self.values["extra"] = SENTINEL
        self.call("audit", code=2)

    def test_no_remote_schema(self):
        self.write(".kb/schema.yaml", "$ref: https://example.invalid/schema\n")
        self.call("doctor", code=2)

    def test_read_only_and_audit(self):
        self.put(A, note(body="# Demo\n/home/example/data\napi_key=abcdefghijk\n"))
        def snapshot():
            return {p: (digest(p.read_bytes()), p.stat().st_mtime_ns)
                    for p in self.root.rglob("*") if p.is_file()}
        before = snapshot()
        with patch("kbcli.checks.subprocess.run", side_effect=FileNotFoundError()):
            self.assertTrue({"machine_path", "secret_candidate", "git_unavailable"} <= self.codes("audit"))
        self.assertEqual(before, snapshot())

    @unittest.skipUnless(shutil.which("git"), "Git unavailable")
    def test_git_head_synthetic_only(self):
        def git(*args):
            return subprocess.check_output(["git", "-C", str(self.root), *args])
        git("init", "-q")
        git("add", "--", A)
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "-c", "commit.gpgSign=false", "-c", "core.hooksPath=disabled", "commit", "-qm", "fixture")
        self.put(B, "# Test\n", "legacy")
        self.put(A, note(body="# Changed\n"))
        before = git("status", "--porcelain")
        self.assertEqual(self.codes("audit", code=0), {"absent_from_head", "bytes_differ_from_head"})
        self.assertEqual(before, git("status", "--porcelain"))

    def test_synthetic_end_to_end(self):
        # Find a rule, exercise it, then record only what was actually checked.
        self.put(A, note(body="# Contract\nExpected width: 3\n"))
        hit = self.call("search", "Expected width")["results"][0]
        expected = int((self.root / hit["path"]).read_text().split("width: ")[1])
        self.assertEqual([len(x) == expected for x in ([1, 2, 3], [1])], [True, False])
        self.put(B, note(BASE.replace("one", "two") + CLAIM,
                         "# Observation\n## Output\nSynthetic width test passed.\n"))
        self.assertEqual(self.call("check")["issues"], [])
        self.assertEqual(self.call("stats")["claims"], 1)
        self.assertEqual(self.call("search", "width", "passed")["results"][0]["id"], "kb-test-two")
        run = subprocess.run([sys.executable, "-B", str(TOOL / "kb"), "stats",
                              "--config", str(self.cfg), "--json"], capture_output=True, check=True)
        self.assertEqual(json.loads(run.stdout)["documents"], 2)

    def test_boundary_matrix_retrieval_only(self):
        cases = [json.loads(line) for line in
                 (SOURCE / ".kb/tests/boundaries.jsonl").read_bytes().splitlines()]
        self.assertEqual(len({c["id"] for c in cases}), 10)
        for case in cases:
            with self.subTest(case=case["id"]):
                want = case["expected"]
                terms = case["terms"]
                body = "# Example\n## Output\n" + " ".join(terms)
                if want == "no_result":
                    self.write("99-raw/input.md", body)
                    self.write("00-Personal-CV/input.md", body)
                    self.put(A, note())
                    self.assertEqual(self.call("search", *terms, code=3)["results"], [])
                    continue
                meta = BASE
                if want in {"draft", "deprecated"}:
                    meta = BASE.replace("active", want)
                elif want == "external_unavailable":
                    meta += CLAIM + "    source: {kind: repository, repo: demo, path: missing.md}\n"
                else:
                    meta += CLAIM.replace("reported", want)
                self.put(A, note(meta, body))
                hit = self.call("search", *terms)["results"][0]
                if want in {"draft", "deprecated"}:
                    self.assertEqual(hit["status"], want)
                elif want == "external_unavailable":
                    self.assertEqual(hit["claims"][0]["warning"], want)
                else:
                    self.assertEqual(hit["claims"][0]["state"], want)
                self.assertNotIn("level", hit)
                self.assertNotIn("statement", json.dumps(hit))

    def test_feedback_and_holdout(self):
        folder = SOURCE / ".kb"
        validate = Draft202012Validator(json.loads((folder / "feedback.schema.json").read_bytes()))
        record = dict(id="kb-test-one", applicable=True, reason="none")
        self.assertTrue(validate.is_valid(record))
        self.assertFalse(validate.is_valid(dict(record, query=SENTINEL)))
        self.assertFalse(validate.is_valid(dict(record, applicable=False)))
        self.assertTrue(validate.is_valid(dict(record, applicable=None, reason="scope")))
        plan = json.loads((folder / "tests/holdout.plan.json").read_bytes())
        self.assertTrue(plan["exclude_from_tuning"])
        self.assertIsNone(plan["results"])

    def collection(self, approved=True):
        self.values.update(version=2, documents={}, collections={
            "learning": {"approved": approved, "members": {
                A: {"id": "kb-test-one", "access": "private"}
            }}
        })

    def test_closed_membership_and_update(self):
        self.collection(False)
        self.call("stats", code=3)
        self.values["collections"]["learning"]["approved"] = True
        self.write(B, note(BASE.replace("one", "two"), "# " + SENTINEL))
        self.write(A, note(body="# Updated\nNew marker\n"))
        self.assertEqual(self.call("search", "marker")["results"][0]["path"], A)
        self.assertEqual(self.call("stats")["documents"], 1)
        self.call("search", SENTINEL, code=3)
        self.write(A, note(BASE.replace("one", "other")))
        self.call("stats", code=3)

    def test_individual_updating_and_explicit_v1_lock(self):
        rule = {"access": "private", "id": "kb-test-one"}
        self.values["documents"][A] = rule
        self.call("stats", code=2)
        self.values["version"] = 2
        self.write(A, note(body="# Safe edit\n"))
        self.assertEqual(self.call("stats")["documents"], 1)
        for access in ("legacy", "internal", "restricted", "unknown"):
            rule["access"] = access
            self.call("stats", code=2)

    def test_pin_and_deny_override_collection(self):
        pin = self.values["documents"][A]
        self.collection()
        self.values["documents"][A] = pin
        self.assertEqual(self.call("stats")["documents"], 1)
        self.write(A, note(body="# Edited\n"))
        self.call("stats", code=3)
        self.write(A, note())
        for entry in (A, "02-Tech-Stack/", A.upper()):
            self.values["deny"] = [entry]
            with patch("kbcli.__main__.load_docs", wraps=core.load_docs) as loader:
                self.call("stats", code=3)
                self.assertEqual(loader.call_args.args[1], {})
        self.values["deny"] = []
        pin["access"] = "public"
        self.call("stats", code=2)

    def test_policy_does_not_expand_on_bad_metadata(self):
        self.collection()
        for data in (note(BASE.replace("private", "internal")), note(BASE.replace("private", "public")),
                     note(BASE.replace("private", "restricted")), note(BASE.replace("private", "unknown")),
                     note(BASE + "id: duplicate\n"), note(BASE + "category: project\n"),
                     "# Legacy", note(body="# Secure\npassword=synthetic_fixture_123\n")):
            self.write(A, data)
            for cmd in (["check"], ["search", "Test"], ["audit"], ["stats"]):
                self.call(*cmd, code=3)

    def test_no_directory_or_glob_grant(self):
        for name in ("02-Tech-Stack/*", "01-Projects/", "00-Personal-CV/c.md", "99-raw/x.md",
                     "02-Tech-Stack/Ultralytics/x.md", "02-Tech-Stack/../a.md"):
            self.collection()
            members = self.values["collections"]["learning"]["members"]
            members[name] = members.pop(A)
            self.call("stats", code=2)
        self.collection("yes")
        self.call("doctor", code=2)

    def test_discovery_from_foreign_cwd(self):
        self.collection()
        self.values["repositories"] = {"toolkit": str(TOOL.parent)}
        self.cfg.write_text(json.dumps(self.values), encoding="utf-8")
        other = self.home / "foreign"
        other.mkdir()
        (other / "INDEX.md").write_text(SENTINEL)
        (other / "config.json").write_text(SENTINEL)
        env = dict(os.environ, KB_CONFIG=str(self.cfg), PYTHONDONTWRITEBYTECODE="1")
        env["PATH"] = str(TOOL) + os.pathsep + env["PATH"]
        command = ["kb"] if os.name == "posix" else [sys.executable, str(TOOL / "kb")]
        result = subprocess.run([*command, "stats", "--json"], cwd=other, env=env,
                                check=True, capture_output=True)
        self.assertEqual(json.loads(result.stdout)["documents"], 1)
        self.assertNotIn(SENTINEL.encode(), result.stdout + result.stderr)
        self.assertTrue(self.call("doctor")["toolkit_available"])

    def test_no_implicit_grants_from_repository_config(self):
        self.collection()
        self.cfg = self.root / "config.json"
        self.call("stats", code=2)
        self.cfg = self.home / "grants.json"
        self.values["version"] = 1
        self.call("stats", code=2)

    def test_web_url_is_not_a_drive_path(self):
        self.put(A, note(body="# References\n[site](https://example.invalid/data/index)\n"))
        self.assertNotIn("machine_path", self.codes("audit", code=0))
        self.put(A, note(body="# Example\nC:\\Users\\example\\note.md\n"))
        self.assertIn("machine_path", self.codes("audit", code=0))
