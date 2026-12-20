"""Build the Windows standalone launcher and both compatible release archives."""

from __future__ import annotations

import ast
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from backend.core_installer import CORE_ARCHIVE_FILENAME, CORE_DOWNLOAD_URL, CORE_ZIP_SHA256
from launcher import MANAGED_DIRS, MANAGED_ROOT, UPDATE_ASSET

MANIFEST = "update-manifest.json"
PENDING = "launcher.exe.new"


def _download_core(dst: Path) -> None:
    req = urllib.request.Request(CORE_DOWNLOAD_URL, headers={"User-Agent": "FLY-release-builder"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=120) as resp:
        blob = resp.read()
    actual = hashlib.sha256(blob).hexdigest()
    if actual != CORE_ZIP_SHA256:
        raise RuntimeError(f"pinned Mihomo SHA-256 mismatch: {actual}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(blob)


def runtime_id(root: Path) -> str:
    """Only reuse an exe with the same bootstrap, core pin and frozen dependencies."""
    digest = hashlib.sha256()
    try:
        builder = metadata.version("pyinstaller")
    except metadata.PackageNotFoundError:  # Source-only packer tests
        builder = "source"
    digest.update(f"{sys.version_info[:3]}:{builder}".encode())
    for name in ("launcher.py", "backend/instance_lock.py", "scripts/build_launcher.py"):
        digest.update((root / name).read_text(encoding="utf-8-sig").encode())
    imports = set()
    for path in [root / "main.py", *(root / "backend").rglob("*.py")]:
        for node in ast.walk(ast.parse(path.read_bytes())):
            if isinstance(node, ast.Import):
                imports.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                imports.add(node.module)
    digest.update(json.dumps(sorted(imports)).encode())
    return digest.hexdigest()[:24]


def _prepare_payload(dst: Path) -> str:
    """Copy only distribution files. Never glob the user's installation root."""
    dst.mkdir(parents=True, exist_ok=True)
    for name in (*MANAGED_ROOT, "VERSION"):
        if name not in (MANIFEST, PENDING):
            shutil.copy2(ROOT / name, dst / name)
    for name in MANAGED_DIRS:
        shutil.copytree(
            ROOT / name, dst / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
        )
    runtime = runtime_id(dst)
    manifest = {
        "schema": 1,
        "managed_dirs": MANAGED_DIRS,
        "managed_root": MANAGED_ROOT,
        "runtime_id": runtime,
    }
    (dst / MANIFEST).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return runtime


def _build_updates(payload: Path, exe: Path, runtime: str) -> None:
    # The pinned core is bundled only in launcher.exe. Older clients still
    # expect an update zip containing launcher.exe.new, even for a UI change.
    for name in (UPDATE_ASSET, f"FLY-app-{runtime}.zip"):
        archive = exe.parent / name
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(payload.rglob("*")):
                rel = path.relative_to(payload)
                if path.is_file() and rel.parts[0] != "core":
                    zf.write(path, rel.as_posix())
            if name == UPDATE_ASSET:
                zf.write(exe, PENDING, compress_type=zipfile.ZIP_STORED)
        sha = hashlib.sha256(archive.read_bytes()).hexdigest()
        archive.with_suffix(".zip.sha256").write_text(f"{sha}  {name}\n", encoding="ascii")
        print(f"built {name} ({archive.stat().st_size} bytes)")


def main() -> int:
    if os.name != "nt":
        raise SystemExit("standalone launcher release builds must run on Windows")
    with tempfile.TemporaryDirectory(prefix="fly-bootstrap-build-") as td:
        payload = Path(td) / "bootstrap"
        runtime = _prepare_payload(payload)
        _download_core(payload / "core" / CORE_ARCHIVE_FILENAME)
        cmd = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onefile",
            "--noconsole",
            "--name",
            "launcher",
            "--paths",
            str(ROOT),
            "--hidden-import",
            "main",
            "--collect-submodules",
            "backend",
            "--add-data",
            f"{payload};bootstrap",
            str(ROOT / "launcher.py"),
        ]
        subprocess.check_call(cmd, cwd=str(ROOT))
        exe = ROOT / "dist" / "launcher.exe"
        if not exe.exists() or exe.stat().st_size < 20_000_000:
            raise RuntimeError("standalone launcher.exe missing or unexpectedly small")
        print(f"built {exe} ({exe.stat().st_size} bytes)")
        _build_updates(payload, exe, runtime)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
