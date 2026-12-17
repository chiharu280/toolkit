"""Isolated setup, Git and portability tests. No live agent, remote or production data."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from kbcli import agents, install, paths, setup
from kbcli.__main__ import main
from kbcli.core import digest, document, schema
from test_cli import A, B, SOURCE, TOOL


class Portable(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home = self.base / "home 用户"
        self.home.mkdir()
        self.root = self.base / "notes ü"
        self.cwd = self.base / "project"
        self.cwd.mkdir()
        env = {k: v for k, v in os.environ.items() if k in
               ("SystemRoot", "SYSTEMROOT", "PATH", "LANG", "TEMP", "TMP", "PATHEXT")}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home), GIT_CONFIG_NOSYSTEM="1",
                   PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        patcher = patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        (self.root / ".kb").mkdir(parents=True)
        shutil.copyfile(SOURCE / ".kb/schema.yaml", self.root / ".kb/schema.yaml")
        self.write(".kb/PROTOCOL.md", "# Test protocol\n")
        self.write("INDEX.md", f"[Example]({A})\n")
        self.write("TASK_INDEX.md", f"[Example]({A})\n")
        self.write(A, "# Example\n\n## Contract\n\nwidth 3\n")
        self.config = paths.default_config()
        self.args = ["bootstrap", "--root", str(self.root), "--toolkit", str(TOOL.parent),
                     "--offline", "--agent", "codex", "--agent", "claude", "--agent", "gemini"]

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode())
        return path

    def cli(self, *args, code=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = main([*args, "--json"])
        self.assertEqual(code, status, out.getvalue())
        return json.loads(out.getvalue())

    def run_at(self, *args, code=0):
        result = subprocess.run([*args, "--json"], cwd=self.cwd, capture_output=True)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "core.hooksPath=disabled",
                                        "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                                        "-C", str(self.root), *args])

    def test_minimal_python_reports_missing_stdlib(self):
        for module in ("_sqlite3", "venv", "ensurepip"):
            with self.subTest(module=module):
                code = (f"import sys; sys.modules[{module!r}] = None; "
                        f"sys.path.insert(0, {str(TOOL)!r}); "
                        "from kbcli.entry import main; sys.exit(main())")
                result = self.run_at(sys.executable, "-B", "-c", code,
                                     *self.args, "--dry-run", code=2)
                self.assertEqual(result["error"], "missing_dependency")
                self.assertEqual(result["module"], module)
                self.assertTrue(result["hint"])
                self.assertFalse(self.config.exists())

    def test_preview_has_no_side_effects(self):
        before = list(self.home.iterdir())
        self.assertTrue(self.cli(*self.args, "--dry-run")["dry_run"])
        self.assertEqual(list(self.home.iterdir()), before)

    def test_conflict_is_not_overwritten(self):
        for agent, dest in agents.files().items():
            dest.parent.mkdir(exist_ok=True)
            for original in (b"my instructions", agents.ENTRY.replace("kb search", "custom").encode()):
                dest.write_bytes(original)
                result = self.cli(*self.args, code=2)
                self.assertEqual(result["error"], "agent_conflict")
                self.assertEqual(result["agents"][agent]["entry"], "conflict")
                self.assertEqual(dest.read_bytes(), original)
                self.assertFalse(self.config.exists())
            dest.unlink()

    def test_config_and_launcher_conflicts(self):
        self.config.parent.mkdir(parents=True)
        for data in (b"not JSON", b'{"root":"elsewhere"}', b'{"root":"x","root":"y"}'):
            self.config.write_bytes(data)
            self.assertEqual(self.cli(*self.args, code=2)["error"], "config_conflict")
            self.assertEqual(self.config.read_bytes(), data)
        self.config.unlink()
        launcher = install.location()[1]
        launcher.parent.mkdir(parents=True)
        launcher.write_bytes(b"unrelated")
        self.assertEqual(self.cli(*self.args, code=2)["error"], "launcher_conflict")
        self.assertEqual(launcher.read_bytes(), b"unrelated")

    def test_shadowed_entries(self):
        codex = agents.files()["codex"]
        codex.parent.mkdir()
        codex.with_name("AGENTS.override.md").write_text("custom", encoding="utf-8")
        gemini = agents.files()["gemini"]
        gemini.parent.mkdir()
        gemini.with_name("settings.json").write_text('{"context":{"fileName":"OTHER.md"}}')
        result = self.cli(*self.args, code=2)
        self.assertEqual(result["agents"]["gemini"]["entry"], "shadowed")
        self.assertEqual(result["agents"]["codex"]["entry"], "shadowed")

    def test_platform_settings_and_missing_trigram(self):
        for target, expected in (("darwin", "Library/Application Support"), ("win32", "AppData/Roaming"),
                                 ("linux", ".config")):
            with patch.object(sys, "platform", target):
                self.assertEqual(paths.default_config(),
                                 self.home / expected / "engineering-kb/config.json")
        with patch.object(setup, "capabilities", return_value={"python_ok": True, "trigram": False}):
            self.assertEqual(self.cli(*self.args, code=2)["error"], "python_or_trigram_unavailable")
            self.assertFalse(self.config.exists())

    def test_root_precedence_and_case_safe_lookup(self):
        with patch.object(Path, "cwd", return_value=self.root / "02-Tech-Stack"):
            self.assertEqual(self.cli("doctor")["root_source"], "ancestor")
        os.environ["KB_ROOT"] = str(self.root)
        self.assertEqual(self.cli("doctor")["root_source"], "KB_ROOT")
        hit = self.cli("show", "02-tech-stack\\A.MD")
        self.assertEqual(hit["path"], A)
        self.assertEqual(self.cli("search", "no-such-word", code=3)["status"], "已检索")
        self.assertEqual(self.cli("search", "width")["status"], "已检索")
        self.assertEqual(paths.key("a/e\u0301.md"), paths.key("A\\É.MD"))

    def test_legacy_body_title_and_eol(self):
        os.environ["KB_ROOT"] = str(self.root)
        self.write("INDEX.md", f"[Example]({A})\n[Other]({B})\n")
        self.write(B, "---\r\nname: X\r\n---\r\n# Example\r\n\r\n## Contract\r\n\r\nwidth 3\r\n")
        issues = self.cli("check", code=1)["issues"]
        self.assertEqual(issues[0]["code"], "duplicate_legacy_body")
        self.assertEqual({issues[0]["path"], issues[0]["other"]}, {A, B})
        self.write(B, "# Example\n\nSomething else\n")
        self.assertEqual(self.cli("check")["issues"][0]["code"], "duplicate_legacy_title")

    def test_git_eol_vs_real_change_and_raw_bytes(self):
        self.git("init", "-q")
        self.git("add", "--", A)
        self.git("commit", "-qm", "initial")
        os.environ["KB_ROOT"] = str(self.root)
        original = (self.root / A).read_bytes()
        crlf = original.replace(b"\n", b"\r\n")
        (self.root / A).write_bytes(crlf)
        self.assertEqual(self.cli("audit")["issues"], [])
        self.assertNotEqual(digest(original), digest(crlf))
        self.assertEqual(document(A, crlf, schema(self.root), official=True).raw, crlf)
        self.write(A, "# Example\n\nwidth 4\n")
        self.assertEqual(self.cli("audit")["issues"][0]["code"], "bytes_differ_from_head")

    def test_new_install_repeat_repair_and_local_roundtrip(self):
        # Exercise installed package outside both repos. The fixture drives edits
        # explicitly, not a simulated claim that an LLM decided autonomously.
        report = self.run_at(sys.executable, str(TOOL / "kb"), *self.args)
        launcher = Path(report["launcher"])
        self.assertTrue(report["installed"])
        self.assertEqual(report["smoke"], A)
        files = [self.config, launcher, *agents.files().values()]
        stamps = [p.lstat().st_mtime_ns for p in files]
        os.environ["PATH"] = str(launcher.parent) + os.pathsep + os.environ["PATH"]
        second = self.run_at(launcher, "bootstrap", "--offline")
        self.assertFalse(second["installed"] or second["launcher_changed"])
        self.assertEqual([p.lstat().st_mtime_ns for p in files], stamps)
        self.assertTrue(second["doctor"]["on_path"])
        self.assertEqual(second["index"]["unchanged"], 1)
        for path in agents.files().values():
            self.assertEqual(path.read_text(encoding="utf-8"), agents.ENTRY)
            self.assertNotIn(str(self.base), agents.ENTRY)
        launcher.unlink()
        repaired = self.run_at(sys.executable, str(TOOL / "kb"), *self.args)
        self.assertTrue(repaired["launcher_changed"])
        self.assertFalse(repaired["installed"])
        self.assertEqual(self.run_at(launcher, "doctor")["root"], str(self.root))
        self.git("init", "-q")
        self.git("add", "--", A, "INDEX.md", "TASK_INDEX.md", ".kb/schema.yaml", ".kb/PROTOCOL.md")
        self.git("commit", "-qm", "seed")

        def task(width):
            hit = self.run_at(launcher, "search", "width")["results"][0]
            text = self.run_at(launcher, "show", hit["path"], "--section", "Contract")["sections"][0]["text"]
            if f"width {width}" in text:
                return "no_change"
            self.write(A, f"# Example\n\n## Contract\n\nwidth {width}\n")
            self.write("INDEX.md", f"[Example]({A}) width {width}\n")
            self.write("TASK_INDEX.md", f"[Example]({A}#contract)\n")
            self.assertFalse(self.run_at(launcher, "check")["issues"])
            self.assertEqual(self.run_at(launcher, "search", f"width {width}")["results"][0]["path"], A)
            self.git("add", "--", A, "INDEX.md", "TASK_INDEX.md")
            self.git("diff", "--cached", "--check")
            self.git("commit", "-qm", "width")
            return "updated"

        self.assertEqual(task(3), "no_change")
        self.assertEqual(task(4), "updated")
        self.assertEqual(task(4), "no_change")
        self.assertEqual(self.git("rev-list", "--count", "HEAD").strip(), b"2")
        self.assertFalse(self.git("status", "--porcelain"))
        other = self.base / "receiver"
        self.git("clone", "-q", "--no-local", str(self.root), str(other))
        self.assertEqual(self.run_at(launcher, "index", "--root", str(other),
                                     "--rebuild")["added"], 1)
        self.assertIn("width 4", self.run_at(launcher, "show", A, "--root", str(other),
                                             "--section", "Contract")["sections"][0]["text"])
