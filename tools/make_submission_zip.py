"""Submission packaging and secret scanner for local_ai_mail_digest.

Walks the project root, excludes virtual environments, caches, logs, databases,
and unversioned environment files, and packages allowlisted files into a zip file
suitable for external sharing (e.g., job application portfolios).
Aborts with exit code 1 if any private tokens, keys, credentials, or personal paths
are detected in any included file.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

EXCLUDED_DIR_NAMES = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    "data",
    "exports",
    "logs",
    "dist",
}

EXCLUDED_DIR_PATHS = {
    "demo/exports",
}

ALLOWLIST_PATTERNS = (
    "*.py",
    "*.md",
    "*.yaml",
    "*.yml",
    "*.html",
    "*.txt",
    "*.ps1",
    "*.cmd",
    "*.bat",
    "*.toml",
    "*.cfg",
    "Dockerfile",
    ".env.example",
    ".gitignore",
)

EXCLUDED_FILE_PATTERNS = (
    "*.db",
    "*.db-wal",
    "*.db-shm",
    "*.sqlite*",
    "*.log",
    "*.pyc",
)

EXCLUDED_EXACT_FILES = {
    "rules.generated.yaml",
    "demo/rules.generated.demo.yaml",
}

# Secret scanning regexes
TELEGRAM_BOT_TOKEN_RE = re.compile(r"\d{8,10}:[A-Za-z0-9_-]{35}")
PRIVATE_KEY_HEADER_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
API_KEY_RE = re.compile(r"sk-[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{35}")

# Absolute personal paths:
# Windows: [A-Za-z]:\Users\<name> or [A-Za-z]:/Users/<name>
WINDOWS_USER_PATH_RE = re.compile(
    r"[A-Za-z]:(?:\\{1,2}|/)Users(?:\\{1,2}|/)[^\\/\s\"'`<>]+",
    re.IGNORECASE,
)
# macOS / Linux: /Users/<name>/ or /home/<name>/
UNIX_USER_PATH_RE = re.compile(
    r"(?:^|(?<=[\s\"'`<(]))/(?:Users|home)/[^\\/\s\"'`<>]+(?:/|$)",
    re.IGNORECASE,
)

CONFIG_OR_MD_EXTS = {".yaml", ".yml", ".toml", ".cfg", ".ini", ".md"}

# Matches KEY=value or KEY: value
KEY_VALUE_RE = re.compile(
    r"(?:^|[\s,;`])(?P<key>[A-Za-z0-9_.-]*(?:TOKEN|PASSWORD|API_KEY|SECRET)[A-Za-z0-9_.-]*)\s*[:=]\s*(?P<val>\"[^\"]*\"|'[^']*'|[^\s,;`]*)"
)

CREDENTIAL_KEY_EXCLUDE_SUFFIXES = ("_HEADER", "_TYPE", "_URL", "_PATH", "_FILE")


@dataclass(frozen=True)
class Finding:
    """Represents a sensitive finding detected by the secret scanner."""

    rel_path: str
    line_number: int
    pattern_name: str

    def __str__(self) -> str:
        return f"{self.rel_path}:{self.line_number}: {self.pattern_name}"


def is_file_included(rel_path: Path) -> bool:
    """Determine whether a file relative to project root is included in the submission zip."""
    # 1. Directory exclusion
    parts = rel_path.parts[:-1]
    if any(part in EXCLUDED_DIR_NAMES for part in parts):
        return False

    rel_posix = rel_path.as_posix()
    for excluded_dir in EXCLUDED_DIR_PATHS:
        if rel_posix.startswith(f"{excluded_dir}/") or rel_posix == excluded_dir:
            return False

    # 2. File exclusion
    if rel_posix in EXCLUDED_EXACT_FILES:
        return False

    name = rel_path.name
    name_lower = name.lower()

    # .env and .env.* except .env.example
    if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
        return False

    # Excluded file patterns (*.db, *.db-wal, *.db-shm, *.sqlite*, *.log, *.pyc)
    for pat in EXCLUDED_FILE_PATTERNS:
        if fnmatch.fnmatch(name_lower, pat):
            return False

    # 3. Allowlist
    if rel_posix in {".dockerignore", "pytest.ini"}:
        return True
    for pat in ALLOWLIST_PATTERNS:
        if pat == "Dockerfile" and name == "Dockerfile":
            return True
        if pat.lower() == name_lower:
            return True
        if fnmatch.fnmatch(name_lower, pat.lower()):
            return True

    return False


def collect_files(root: Path) -> list[Path]:
    """Walk root and return a sorted list of relative Paths for included files."""
    root = root.resolve()
    included: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root)
        rel_dir_posix = rel_dir.as_posix()
        if rel_dir_posix == ".":
            rel_dir_posix = ""

        # Prune excluded directories
        kept_dirs = []
        for d in dirnames:
            if d in EXCLUDED_DIR_NAMES:
                continue
            child_posix = f"{rel_dir_posix}/{d}" if rel_dir_posix else d
            if child_posix in EXCLUDED_DIR_PATHS or any(
                child_posix.startswith(f"{p}/") for p in EXCLUDED_DIR_PATHS
            ):
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for f in filenames:
            rel_file = rel_dir / f if rel_dir_posix else Path(f)
            if is_file_included(rel_file):
                included.append(rel_file)

    included.sort(key=lambda p: p.as_posix())
    return included


def is_credential_key(key: str) -> bool:
    """Check whether a key name represents a credential (token, password, api key, secret)."""
    k = key.upper()
    if any(k.endswith(suffix) for suffix in CREDENTIAL_KEY_EXCLUDE_SUFFIXES):
        return False
    return any(target in k for target in ("TOKEN", "PASSWORD", "API_KEY", "SECRET"))


def is_placeholder_value(val: str) -> bool:
    """Check if a credential value is an allowed placeholder."""
    v = val.strip().strip("'\"")
    if not v:
        return True
    v_lower = v.lower()
    if v_lower in {"123456789", "changeme"}:
        return True
    for prefix in ("your", "replace", "xxx", "<"):
        if v_lower.startswith(prefix):
            return True
    if "changeme" in v_lower or "replace" in v_lower:
        return True
    if ":" in v_lower:
        parts = v_lower.split(":", 1)
        if any(parts[1].startswith(prefix) for prefix in ("your", "replace", "xxx", "<")):
            return True
        if "replace" in parts[1] or "your" in parts[1]:
            return True
    return False


def scan_line_for_secrets(
    rel_path: str,
    line_no: int,
    line: str,
    check_config_keys: bool,
) -> list[Finding]:
    """Scan a single line of text for any forbidden sensitive patterns."""
    findings: list[Finding] = []
    seen_patterns: set[str] = set()

    def add_finding(pattern_name: str) -> None:
        if pattern_name not in seen_patterns:
            seen_patterns.add(pattern_name)
            findings.append(Finding(rel_path, line_no, pattern_name))

    # 1. Telegram bot token
    if TELEGRAM_BOT_TOKEN_RE.search(line):
        add_finding("Telegram bot token")

    # 2. Private key header
    if PRIVATE_KEY_HEADER_RE.search(line):
        add_finding("Private key header")

    # 3. API keys
    if API_KEY_RE.search(line):
        add_finding("API key")

    # 4. Absolute personal path
    if WINDOWS_USER_PATH_RE.search(line) or UNIX_USER_PATH_RE.search(line):
        add_finding("Absolute personal path")

    # 5. KEY=value in config or md files
    if check_config_keys:
        for match in KEY_VALUE_RE.finditer(line):
            key = match.group("key")
            val = match.group("val")
            if is_credential_key(key) and not is_placeholder_value(val):
                add_finding("Credential in configuration")

    return findings


def scan_file_for_secrets(root: Path, rel_path: Path) -> list[Finding]:
    """Scan an included file for secret patterns."""
    full_path = root / rel_path
    is_config_or_md = (
        rel_path.name == ".env.example"
        or rel_path.suffix.lower() in CONFIG_OR_MD_EXTS
    )
    findings: list[Finding] = []
    rel_posix = rel_path.as_posix()

    try:
        content = full_path.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        findings.append(Finding(rel_posix, 1, f"Failed to read file: {exc}"))
        return findings

    lines = content.splitlines()
    for line_no, line in enumerate(lines, start=1):
        line_findings = scan_line_for_secrets(
            rel_posix, line_no, line, is_config_or_md
        )
        findings.extend(line_findings)

    return findings


def scan_all_files(root: Path, files: list[Path]) -> list[Finding]:
    """Scan all included files for secrets and return any findings."""
    all_findings: list[Finding] = []
    for rel_path in files:
        all_findings.extend(scan_file_for_secrets(root, rel_path))
    return all_findings


def build_submission_zip(root: Path, files: list[Path], output_zip: Path) -> int:
    """Build the submission zip under top-level folder local_ai_mail_digest/.

    Returns the total size of the zip archive in bytes.
    """
    root = root.resolve()
    output_zip = output_zip.resolve()
    output_zip.parent.mkdir(parents=True, exist_ok=True)

    sorted_files = sorted(files, key=lambda p: p.as_posix())
    with zipfile.ZipFile(output_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_file in sorted_files:
            arcname = f"local_ai_mail_digest/{rel_file.as_posix()}"
            abs_file = root / rel_file
            zf.write(abs_file, arcname=arcname)

    return output_zip.stat().st_size


def run_packaging(
    root: Path,
    output_zip: Path,
    dry_run: bool = False,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Execute collection, secret scanning, and packaging.

    Returns 0 on success, 1 on secret findings or errors.
    """
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr

    root = root.resolve()
    files = collect_files(root)

    findings = scan_all_files(root, files)
    if findings:
        print("发现敏感信息，打包已终止：", file=err)
        for finding in findings:
            print(f"  {finding}", file=err)
        return 1

    if dry_run:
        print("[预检模式] 扫描通过，未发现敏感信息。", file=out)
        print(f"[预检模式] 包含文件列表 (共 {len(files)} 个文件):", file=out)
        for f in files:
            print(f"  local_ai_mail_digest/{f.as_posix()}", file=out)
        print("[预检模式] 预检完成，未生成 zip 文件。", file=out)
        return 0

    size_bytes = build_submission_zip(root, files, output_zip)
    size_kb = size_bytes / 1024.0

    print("扫描通过，未发现敏感信息。", file=out)
    print("成功构建提交包：", file=out)
    print(f"  文件数量: {len(files)}", file=out)
    print(f"  输出路径: {output_zip}", file=out)
    print(f"  压缩包大小: {size_bytes} 字节 ({size_kb:.1f} KB)", file=out)
    return 0


def main(argv: list[str] | None = None) -> int:
    default_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        description="Clean submission zip builder for local_ai_mail_digest"
    )
    parser.add_argument(
        "--output",
        "-o",
        default="dist/local_ai_mail_digest.zip",
        help="输出 zip 文件路径 (默认: dist/local_ai_mail_digest.zip)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅执行文件扫描和列表打印，不实际写入 zip 文件",
    )
    parser.add_argument(
        "--root",
        dest="root",
        default=None,
        help="项目根目录 (默认: tools/ 的上级目录)",
    )
    args = parser.parse_args(argv)

    root = Path(args.root).resolve() if args.root else default_root
    output_path = Path(args.output)
    if not output_path.is_absolute():
        output_path = (root / output_path).resolve()

    return run_packaging(
        root=root,
        output_zip=output_path,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    sys.exit(main())
