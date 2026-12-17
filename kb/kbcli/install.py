"""Install a tested console script in a user-owned, versioned virtual environment."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from .paths import Invalid


def location():
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "engineering-kb"
        return base / "envs", base / "bin/kb.cmd"
    return Path.home() / ".local/opt/engineering-kb", Path.home() / ".local/bin/kb"


def fingerprint(package):
    h = hashlib.sha256()
    for path in sorted(package.glob("*.py")):
        h.update(path.name.encode() + b"\0" + path.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def executable(env, name):
    if sys.platform == "win32":
        return env / "Scripts" / (name + ".exe")
    return env / "bin" / name


def probe(env, source):
    python = executable(env, "python")
    if not python.is_file() or not os.access(executable(env, "kb"), os.X_OK):
        return False
    code = ("from kbcli import __main__, install; from pathlib import Path; "
            "print(install.fingerprint(Path(install.__file__).parent))")
    try:
        p = subprocess.run([python, "-IB", "-c", code], capture_output=True, timeout=30)
        if p.returncode or p.stdout.strip() != source.encode() or not dependencies_ok(python):
            return False
        help_text = subprocess.run([executable(env, "kb"), "--help"], capture_output=True, timeout=30)
        return help_text.returncode == 0 and b"kb bootstrap" in help_text.stdout
    except (OSError, subprocess.TimeoutExpired):
        return False


def prepare(toolkit, offline=False):
    import venv

    base, _ = location()
    src = toolkit / "kb"
    source = fingerprint(src / "kbcli")
    build = hashlib.sha256((source + sys.version + str(sys.base_prefix)).encode()
                           + (src / "pyproject.toml").read_bytes()).hexdigest()[:16]
    base.mkdir(parents=True, exist_ok=True)
    for env in sorted(base.glob(build + "-*")):
        if (env / ".kb-managed").is_file() and probe(env, source):
            return env, False

    # Never rewrite a live venv in place. Pip scripts contain absolute paths.
    env = Path(tempfile.mkdtemp(dir=base, prefix=build + "-"))
    try:
        venv.EnvBuilder(system_site_packages=True, with_pip=True).create(env)
        python = executable(env, "python")
        with tempfile.TemporaryDirectory() as stage:
            shutil.copyfile(src / "pyproject.toml", Path(stage) / "pyproject.toml")
            pkg = Path(stage) / "kbcli"
            pkg.mkdir()
            for path in (src / "kbcli").glob("*.py"):
                shutil.copyfile(path, pkg / path.name)
            cmd = [str(python), "-IB", "-m", "pip", "--disable-pip-version-check",
                   "--no-input", "install", "--force-reinstall", "--no-deps"]
            # Prefer the interpreter's existing build tools and dependencies.
            local = subprocess.run(cmd + ["--no-index", "--no-build-isolation", stage],
                                   capture_output=True)
            if local.returncode or not probe(env, source):
                if offline:
                    raise Invalid("offline_dependencies_missing")
                subprocess.run(cmd[:-2] + ["--ignore-installed", stage], check=True, capture_output=True)
            if not probe(env, source):
                raise Invalid("install_verification_failed")
        (env / ".kb-managed").write_text(build, encoding="ascii")
        return env, True
    except BaseException:
        shutil.rmtree(env, ignore_errors=True)
        raise


def dependencies_ok(python):
    code = ("from kbcli.install import dependency_versions; "
            "raise SystemExit(not dependency_versions()[1])")
    return subprocess.run([python, "-IB", "-c", code], capture_output=True).returncode == 0


def dependency_versions():
    from importlib.metadata import PackageNotFoundError, version
    versions = {}
    ok = True
    for name, low, high in (("PyYAML", (6,), 7), ("markdown-it-py", (3,), 5),
                            ("jsonschema", (4, 18), 5), ("referencing", (0, 28), None)):
        try:
            value = version(name)
            versions[name] = value
            parts = tuple(int(v) for v in value.split(".")[:len(low)])
            ok &= parts >= low and (high is None or parts[0] < high)
        except (PackageNotFoundError, ValueError):
            versions.setdefault(name, None)
            ok = False
    return versions, ok


def launcher_owned(path):
    base, _ = location()
    if path.is_symlink() and sys.platform != "win32":
        target = path.resolve()
        if target.parent.name != "bin" or target.name != "kb":
            return False
        env = target.parents[1]
        return (env.parent == base.resolve() and (env / ".kb-managed").is_file()
                or env == base.parent.resolve() / "engineering-kb-0.2.0"
                and (env / "pyvenv.cfg").is_file())
    if sys.platform == "win32" and path.is_file() and not path.is_symlink():
        import re
        return bool(re.fullmatch(rb'@echo off\r\n@"%~dp0\.\.\\envs\\[\w-]+\\Scripts\\kb.exe" %\*\r\n',
                                 path.read_bytes()))
    return False


def activate(env):
    _, path = location()
    target = executable(env, "kb")
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = ('@echo off\r\n@"%~dp0..\\envs\\' + env.name + '\\Scripts\\kb.exe" %*\r\n').encode()
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        new = Path(folder) / path.name
        if sys.platform == "win32":
            new.write_bytes(cmd)
        else:
            new.symlink_to(target)
        if path.exists() or path.is_symlink():
            if not launcher_owned(path):
                raise Invalid("launcher_conflict")
            if (path.is_symlink() and path.resolve() == target.resolve()
                    or not path.is_symlink() and path.read_bytes() == cmd):
                return False
        os.replace(new, path)
    return True
