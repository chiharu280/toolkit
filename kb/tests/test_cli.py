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
        self.cfg = self.home / "config.json"
        env = patch.dict(os.environ, {"KB_CACHE_DIR": str(self.home / "cache"), "KB_ROOT": ""})
        env.start()
        self.addCleanup(env.stop)
        self.values = {"root": str(self.root)}
        self.write("INDEX.md", f"- [A]({A}) 量化 QNN\n")
        self.put(A, note())

    def write(self, path, data):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data.encode())
        return file

    def put(self, path, data):
        f = self.write(path, data)
        index = self.root / "INDEX.md"
        if path == B and B not in index.read_text():
            with index.open("a", encoding="utf-8") as h:
                h.write(f"- [B]({B}) 临时\n")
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
        self.put(B, "# B\n量化 qnn\n")
        for mode, paths in (("B0", [A]), ("B1", [B]), ("B2", [A, B])):
            answer = self.call("search", "QNN", "量化", "--mode", mode)
            self.assertEqual([v["path"] for v in answer["results"]], paths)
        self.assertEqual(len(self.call("search", "量化", "--top", "1")["results"]), 1)
        self.call("search", "量化", "absent", "--mode", "B2", code=3)
        self.call("search", "kb-test-one", "--mode", "B2", code=3)

    def test_legacy_header_and_unknown_fields(self):
        self.put(B, "---\nname: original\ntype: project\n---\n# Older\n")
        self.put(A, note(BASE + "custom: {other: 5}\n"))
        self.assertEqual(self.call("stats")["schema_v1"], 1)
        self.assertEqual(self.call("check")["issues"], [])

    def test_invalid_yaml_no_echo(self):
        for text in ["id: x\n", "x: !!python/name:os.system x\n", "x: &a [*a]\n",
                     "x: !local foo\n", "x: [\n", "x: {a: 1, a: 2}\n"]:
            self.put(A, note(BASE + text + "key: " + SENTINEL + "\n"))
            self.assertIn("front_matter", self.codes("check"))
            self.call("search", "量化", "--mode", "B2", code=3)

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

    def test_index_anchors_and_non_disclosure(self):
        self.put(A, note(body=f"# A\n## 演示 小节\n[ok](#演示-小节)\n[bad](#bad)\n"
                              f"[link](../01-Projects/{SENTINEL}.md)\n[external](../../{SENTINEL})\n"))
        self.assertEqual(self.codes("check"), {"missing_anchor", "external_unavailable", "missing_link"})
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
        self.values["repositories"] = SENTINEL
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
        self.put(B, "# Test\n")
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
                self.assertNotIn("level", hit["claims"][0] if hit["claims"] else {})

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
        self.assertTrue(plan["minimum_questions"] >= 12)

    def test_all_classifications_are_descriptive(self):
        for label in ("public", "private", "internal", "restricted", "unknown"):
            self.put(A, note(BASE.replace("private", label)))
            self.assertEqual(self.call("show", "kb-test-one")["path"], A)
            self.assertEqual(self.call("search", "量化")["results"][0]["path"], A)

    def test_no_config_from_any_directory(self):
        with patch("kbcli.core.default_config", return_value=self.home / "none"):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(["stats", "--root", str(self.root), "--json"]), 0)
            self.assertEqual(json.loads(out.getvalue())["documents"], 1)

    def test_discovery_before_navigation(self):
        self.write(B, "# New\n新知识 自动归档\n")
        self.assertEqual(self.call("search", "新知识")["results"][0]["path"], B)
        self.assertIn("not_in_index", self.codes("check"))
        self.write("INDEX.md", f"[new]({B}) 天枢\n[A]({A})\n")
        self.assertEqual(self.call("search", "天枢")["results"][0]["path"], B)
        self.assertEqual(self.call("show", B)["sections"][0]["line"], 1)

    def test_incremental_and_rebuild(self):
        self.write("INDEX.md", f"[A]({A})\n")
        self.assertEqual(self.call("index")["added"], 1)
        self.assertEqual(self.call("index")["unchanged"], 1)
        f = self.root / A
        t = f.stat()
        self.put(A, note(body="# Test\n\n## Output\n\n新词 FPGA\n"))
        os.utime(f, ns=(t.st_atime_ns, t.st_mtime_ns))
        self.assertEqual(self.call("index")["updated"], 1)
        self.call("search", "量化", code=3)
        fresh = self.call("search", "FPGA")
        self.assertEqual(self.call("index", "--rebuild")["added"], 1)
        self.assertEqual(fresh, self.call("search", "FPGA"))
        f.rename(self.root / "02-Tech-Stack/z.md")
        changes = self.call("index")
        self.assertEqual((changes["added"], changes["removed"]), (1, 1))
        self.call("show", A, code=3)

    def test_equal_length_edit(self):
        f = self.put(A, "# A\n旧值\n")
        t = f.stat()
        self.call("index")
        self.put(A, "# A\n新值\n")
        os.utime(f, ns=(t.st_atime_ns, t.st_mtime_ns))
        self.assertEqual(self.call("search", "新值")["results"][0]["path"], A)
        self.call("search", "旧值", code=3)

    def test_index_rolls_back_on_failure(self):
        self.call("index")
        with patch("kbcli.index.sections", side_effect=ValueError(SENTINEL)):
            self.call("index", "--rebuild", code=2)
        self.assertEqual(self.call("index")["unchanged"], 1)

    def test_excluded_material_and_outside_links(self):
        for name in ["99-raw/x.md", "00-Personal-CV/x.md", "01-Projects/Raw/x.md",
                     "01-Projects/待删除/x.md", "01-Projects/.hidden/x.md", "01-Projects/b.bin"]:
            self.write(name, "# " + SENTINEL)
        self.write("01-Projects/invalid.md", "\0binary " + SENTINEL)
        self.call("search", SENTINEL, code=3)
        self.call("show", "../x.md", code=3)
        self.assertEqual(self.call("index")["documents"], 1)

    def test_symlinks_do_not_enter_search(self):
        other = self.home / "x.md"
        other.write_text(SENTINEL)
        try:
            (self.root / "02-Tech-Stack/ref.md").symlink_to(other)
            (self.root / "01-Projects").symlink_to(self.home, target_is_directory=True)
        except OSError:
            self.skipTest("symlink unavailable")
        self.assertEqual(self.call("index")["documents"], 1)
        self.call("search", SENTINEL, code=3)

    def test_plain_terms_trigram_and_identifier(self):
        self.put(A, "# Main\n## 模型拆分\n姿态输出张量 scale_factor one-to-many\n")
        for term in ("姿", "姿态", "态输出", "姿态输出张量", "SCALE_FACTOR", "one-to-many"):
            self.assertEqual(self.call("search", term)["results"][0]["line"], 2)
        self.call("search", '" OR * "', "--top", "0", code=2)

    def test_code_fences_and_section_lines(self):
        self.put(A, note(body="# Main\n## Output\n" + chr(96)*3 + "\n## Not a heading\n" +
                         chr(96)*3 + "\nTail\n"))
        items = self.call("show", A)["sections"]
        self.assertEqual([r["line"] for r in items], [7, 8])
        self.assertIn("Not a heading", self.call("show", A, "--section", "8")["sections"][0]["text"])
        self.call("show", A, "--section", "missing", code=3)

    def test_version_and_claims_are_scoped(self):
        versions = ('scope:\n  versions: [{component: Runtime, version: "1.2"}]\n'
                    'review: {policy: version_change, reviewed_on: null}\n')
        self.put(A, note(BASE + versions + CLAIM, "# Main\nFirst\n## Output\nSecond\n"))
        self.call("search", "First", "--evidence", "reported", code=3)
        self.call("search", "Second", "--evidence", "verified", code=3)
        self.call("context", "Second", "--version", "1.3", code=3)
        self.call("search", "Second", "--level", "E3", code=3)
        row = self.call("context", "Second", "--version", "Runtime@1.2",
                        "--evidence", "reported")["results"][0]
        self.assertEqual(row["claims"][0]["state"], "reported")
        self.assertNotIn("level", row["claims"][0])
        self.assertEqual(len(self.call("show", A, "--evidence", "reported")["sections"]), 1)
        self.assertIn("version_changed", self.call("stale", "--against", "Runtime@1.4")["results"][0]["reasons"])

    def test_verified_level_and_future_date(self):
        c = CLAIM.replace("reported", "verified") + """    level: E3
    verified_on: "2024-05-10"
    method: fixture
    applies_to: synthetic
    source: {kind: test, locator: fixture}
"""
        self.put(A, note(BASE + c))
        self.assertEqual(self.call("search", "量化", "--level", "E3")["results"][0]["claims"][0]["level"], "E3")
        self.put(A, note(BASE + c.replace("2024", "2999")))
        self.assertIn("future_verification", self.codes("check"))
        self.call("search", "量化", "--level", "E3", code=3)

    def test_stale_no_guessed_dates(self):
        self.put(A, note(BASE + 'review: {policy: periodic, review_after: "2026-01-01", reviewed_on: "2025-10-01"}\n'))
        self.put(B, "# Old\n")
        self.assertEqual(self.call("stale", "--as-of", "2025-12-31")["results"], [])
        self.assertEqual(self.call("stale", "--as-of", "2026-01-01")["results"][0]["reasons"], ["review_due"])

    def test_only_real_relations_and_context_budget(self):
        self.put(A, "# One\n[Other](../01-Projects/b.md)\nshared\n")
        self.put(B, "# Two\nshared\n")
        self.assertEqual(self.call("related", A)["results"][0]["reasons"], ["outgoing"])
        self.assertEqual(self.call("related", B)["results"][0]["reasons"], ["incoming"])
        rows = self.call("context", "shared", "--chars", "9")["results"]
        self.assertEqual(len(rows), 2)
        self.assertLessEqual(sum(len(r["text"]) for r in rows), 9)
        self.put(A, "# One\nshared\n")
        self.assertEqual(self.call("related", A)["results"], [])

    def test_official_is_independent(self):
        from kbcli.index import cache_path
        prefix = core.OFFICIAL
        self.write(prefix + "manifest.json", '{"commit":"mock123"}')
        p = prefix + "upstream/docs/en/tasks/pose.md"
        self.write(p, "---\ntitle: test\n---\n# Upstream\n## Test\nexporter\n")
        self.call("search", "exporter", code=3)
        self.assertEqual(self.call("search", "exporter", "--version", "mock123",
                                   "--corpus", "official")["results"][0]["line"], 5)
        self.assertNotEqual(cache_path(self.root, "core"), cache_path(self.root, "official"))
        self.call("show", p, code=3)
        self.assertEqual(self.call("stats", "--corpus", "official")["documents"], 1)

    def test_credentials_absent_from_cache_and_context(self):
        self.put(A, "# Main\nsafe\napi_key=" + SENTINEL + "\n-----BEGIN PRIVATE KEY-----\n" +
                 SENTINEL + "\n-----END PRIVATE KEY-----\n")
        self.call("show", A)
        self.call("context", "safe")
        self.call("search", SENTINEL, "--mode", "B2", code=3)
        for f in (self.home / "cache").rglob("*.sqlite3"):
            self.assertNotIn(SENTINEL.encode(), f.read_bytes())

    def test_text_fallback_and_section_mode(self):
        self.put(A, "# Word\n## Next\nWord\n")
        self.assertEqual(len(self.call("search", "Word", "--sections")["results"]), 2)
        with patch("kbcli.__main__.has_fts", return_value=False):
            self.assertEqual(self.call("search", "Word")["mode"], "B2")
            self.call("search", "Word", "--evidence", "verified", code=2)

    def test_read_only_cache_refreshes_in_memory(self):
        self.assertEqual(self.call("index")["storage"], "disk")
        self.put(A, "# Updated\nEphemeralTerm\n")
        with patch("kbcli.index.os.access", side_effect=lambda p, mode: mode == os.R_OK):
            info = self.call("index")
            self.assertEqual((info["storage"], info["updated"]), ("memory", 1))
            self.call("search", "EphemeralTerm")
            self.call("search", "Output", code=3)
        self.assertEqual(self.call("index")["updated"], 1)

    def test_no_cache_directory_in_read_only_environment(self):
        import errno
        with patch("pathlib.Path.mkdir", side_effect=OSError(errno.EROFS, "fixture")):
            self.assertEqual(self.call("index")["storage"], "memory")
            self.call("search", "量化")
