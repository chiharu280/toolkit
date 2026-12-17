"""Native user instruction files. No implicit model calls, hooks or Git writes."""
import json
import os
from pathlib import Path
import shutil
import subprocess

AGENTS = ("codex", "claude", "gemini")
MARK = "engineering-kb:p1.1"
ENTRY = f"""<!-- {MARK} -->
技术任务开始先执行 `kb search "任务关键词" --json`，再用 `kb doctor --json` 定位并按 protocol 读取公共协议和相关原文。结束前主动检查长期增量，按协议查重、验证和反馈。无新增不写，已完成不重复提交。遵守项目例外，不推送。
找不到 kb 时用 ~/.local/bin/kb，Windows 用 %LOCALAPPDATA%/engineering-kb/bin/kb.cmd。仍不可用时按 KB_ROOT 或 KB_CONFIG 指向的配置（默认 Linux $XDG_CONFIG_HOME 或 ~/.config、macOS ~/Library/Application Support、Windows %APPDATA% 下 engineering-kb/config.json）定位 root，直接读 .kb/PROTOCOL.md 和 Markdown。
收尾简报：已检索 / 跳过 / 失败，已沉淀 / 无需沉淀 / 跳过 / 失败，附依据。
<!-- /{MARK} -->
"""


def files():
    home = Path.home()
    return {
        "codex": Path(os.environ.get("CODEX_HOME", home / ".codex")) / "AGENTS.md",
        "claude": Path(os.environ.get("CLAUDE_CONFIG_DIR", home / ".claude")) / "CLAUDE.md",
        "gemini": Path(os.environ.get("GEMINI_CLI_HOME", home)) / ".gemini/GEMINI.md",
    }


def state(agent, path):
    if agent == "codex":
        override = path.with_name("AGENTS.override.md")
        if override.is_file() and override.read_bytes().strip():
            return "shadowed"
    if agent == "gemini":
        settings = path.with_name("settings.json")
        if settings.is_file():
            try:
                names = json.loads(settings.read_text(encoding="utf-8-sig")).get(
                    "context", {}).get("fileName", "GEMINI.md")
                if "GEMINI.md" not in (names if isinstance(names, list) else [names]):
                    return "shadowed"
            except (ValueError, AttributeError):
                return "settings_unverified"
    if path.is_symlink() or (path.exists() and not path.is_file()):
        return "conflict"
    if not path.exists():
        return "missing"
    try:
        content = path.read_text(encoding="utf-8-sig")
    except UnicodeError:
        return "conflict"
    if content.startswith(ENTRY) and content.count(MARK) == 2:
        return "configured"
    return "conflict"


def inventory():
    return {name: {"file": str(path), "executable": shutil.which(name),
                   "entry": state(name, path), "loaded": None}
            for name, path in files().items()}


def probe_codex():
    """Only render prompt-input. Never print or retain prompts or credentials."""
    try:
        p = subprocess.run(["codex", "debug", "prompt-input", "检查当前项目的构建说明。"],
                           capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
        if p.returncode == 0:
            items = json.loads(p.stdout)
            return all(term in str(items) for term in (MARK, "kb search", "结束前主动检查"))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return None
