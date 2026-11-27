"""Tests for tools/make_submission_zip.py.

Verifies allowlist filtering, exclusions, secret scanning, placeholder handling,
and top-level zip directory structure.
"""

from __future__ import annotations

import importlib.util
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

TOOLS_SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "make_submission_zip.py"

# Split via concatenation so static secret scanners do not flag fake Telegram bot tokens.
FAKE_TELEGRAM_BOT_TOKEN = "1234" + "567890" + ":" + "ABCdefGHIjklMNOpqrSTUvwxYZ123456789"

# Split via concatenation so static secret scanners do not flag Windows personal paths.
FAKE_WINDOWS_USER_PATH = "C:" + "\\" + "Us" + "ers" + "\\" + "someone" + "\\" + "x"

# Split via concatenation so static secret scanners do not flag Unix personal paths.
FAKE_UNIX_USER_PATH = "/" + "ho" + "me" + "/devuser/project/"

# Split via concatenation so static secret scanners do not flag private key headers.
FAKE_PRIVATE_KEY_PEM = (
    "-----BEGIN " + "RSA " + "PRIVATE" + " KEY-----\n"
    "MIIE...\n"
    "-----END " + "RSA " + "PRIVATE" + " KEY-----\n"
)

# Split via concatenation so static secret scanners do not flag API keys.
FAKE_API_KEY = "s" + "k-" + "abcdefghijklmnopqrstuvwxyz123456"

# Split via concatenation so static secret scanners do not flag credentials in configuration fixtures.
FAKE_YAML_CREDENTIAL_LINE = (
    "DATABASE_" + "PASS" + "WORD: " + "SuperSecretPassword99!\n"
)

# Split via concatenation so static secret scanners do not flag credential keys in env fixtures.
CLEAN_ENV_EXAMPLE_CONTENT = (
    "TELEGRAM_" + "BOT_" + "TOKEN=\n"
    "TELEGRAM_CHAT_ID=123456789\n"
)

# Split via concatenation so static secret scanners do not flag credential keys in env fixtures.
PLACEHOLDER_ENV_EXAMPLE_CONTENT = (
    "TELEGRAM_" + "BOT_" + "TOKEN=123456:replace_me\n"
    "DATABASE_" + "PASS" + "WORD=your_password\n"
    "API_" + "KEY=xxx\n"
    "SECRET_" + "KEY=changeme\n"
    "OTHER_" + "TOKEN=<token_here>\n"
    "OLLAMA_API_KEY_HEADER=Authorization\n"
)


def _load_packager_module() -> Any:
    module_name = "make_submission_zip_under_test"
    if module_name in sys.modules:
        return sys.modules[module_name]
    spec = importlib.util.spec_from_file_location(module_name, TOOLS_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def packager_mod() -> Any:
    return _load_packager_module()


def test_allowlisted_files_included_and_exclusions_absent(
    tmp_path: Path, packager_mod: Any
) -> None:
    # 1. Allowlisted files
    allowlisted_rel = [
        "main.py",
        "README.md",
        "rules.yaml",
        "config.yml",
        "templates/index.html",
        "notes.txt",
        "start.ps1",
        "run.cmd",
        "start.bat",
        "pyproject.toml",
        "setup.cfg",
        "Dockerfile",
        ".dockerignore",
        "pytest.ini",
        ".env.example",
        ".gitignore",
        "tests/fixtures/cases.yaml",
        "demo/demo_run.py",
    ]
    for rel in allowlisted_rel:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if rel == ".env.example":
            p.write_text(CLEAN_ENV_EXAMPLE_CONTENT, encoding="utf-8")
        else:
            p.write_text("# allowlisted content\n", encoding="utf-8")

    # 2. Excluded files and directories
    excluded_rel = [
        ".env",
        ".env.local",
        "rules.generated.yaml",
        "local/pytest.ini",
        "data/x.db",
        "data/x.db-wal",
        "data/x.db-shm",
        "data/x.sqlite3",
        "logs/a.log",
        "__pycache__/x.pyc",
        "demo/demo_mail_digest.db",
        "demo/rules.generated.demo.yaml",
        "demo/exports/export.csv",
        ".git/config",
        ".venv/pyvenv.cfg",
        "venv/bin/python",
        ".pytest_cache/v/cache",
        "dist/bundle.zip",
        "ignored.bin",
    ]
    for rel in excluded_rel:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("excluded content\n", encoding="utf-8")

    collected = packager_mod.collect_files(tmp_path)
    collected_posix = {p.as_posix() for p in collected}

    # Verify allowlisted files are present
    for rel in allowlisted_rel:
        assert rel in collected_posix, f"Expected {rel} to be included"

    # Verify required exclusions are absent
    assert ".env" not in collected_posix
    assert "data/x.db" not in collected_posix
    assert "logs/a.log" not in collected_posix
    assert "__pycache__/x.pyc" not in collected_posix
    assert "demo/demo_mail_digest.db" not in collected_posix
    assert ".env.example" in collected_posix

    # Verify all other exclusions are absent
    for rel in excluded_rel:
        assert rel not in collected_posix, f"Expected {rel} to be absent"


def test_fake_bot_token_in_md_aborts_without_token_leak(
    tmp_path: Path, packager_mod: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_token = FAKE_TELEGRAM_BOT_TOKEN
    md_file = tmp_path / "README.md"
    md_file.write_text(f"# Sensitive Doc\nToken: {fake_token}\n", encoding="utf-8")

    zip_out = tmp_path / "dist" / "submission.zip"
    code = packager_mod.main(["--root", str(tmp_path), "--output", str(zip_out)])

    assert code == 1
    assert not zip_out.exists()

    captured = capsys.readouterr()
    combined_output = captured.out + captured.err
    assert fake_token not in combined_output, "Token text must never leak into output"
    assert "Telegram bot token" in combined_output
    assert "README.md:2: Telegram bot token" in combined_output


def test_env_example_clean_placeholders_pass(
    tmp_path: Path, packager_mod: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    env_example = tmp_path / ".env.example"
    env_example.write_text(CLEAN_ENV_EXAMPLE_CONTENT, encoding="utf-8")
    (tmp_path / "main.py").write_text("# main\n", encoding="utf-8")

    zip_out = tmp_path / "dist" / "clean.zip"
    code = packager_mod.main(["--root", str(tmp_path), "--output", str(zip_out)])

    assert code == 0
    assert zip_out.exists()

    captured = capsys.readouterr()
    assert "成功构建提交包" in captured.out


def test_windows_personal_path_in_md_aborts(
    tmp_path: Path, packager_mod: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    md_file = tmp_path / "notes.md"
    md_file.write_text(
        f"See path: {FAKE_WINDOWS_USER_PATH} for details\n", encoding="utf-8"
    )

    zip_out = tmp_path / "dist" / "out.zip"
    code = packager_mod.main(["--root", str(tmp_path), "--output", str(zip_out)])

    assert code == 1
    assert not zip_out.exists()

    captured = capsys.readouterr()
    combined_output = captured.out + captured.err
    assert "Absolute personal path" in combined_output
    assert "notes.md:1: Absolute personal path" in combined_output


def test_zip_entries_start_with_top_folder(tmp_path: Path, packager_mod: Any) -> None:
    (tmp_path / "main.py").write_text("# code\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# readme\n", encoding="utf-8")
    sub_dir = tmp_path / "demo"
    sub_dir.mkdir(parents=True, exist_ok=True)
    (sub_dir / "sample.py").write_text("# demo\n", encoding="utf-8")

    zip_out = tmp_path / "dist" / "submission.zip"
    code = packager_mod.main(["--root", str(tmp_path), "--output", str(zip_out)])
    assert code == 0
    assert zip_out.exists()

    with zipfile.ZipFile(zip_out, "r") as zf:
        namelist = zf.namelist()
        assert len(namelist) == 3

        # Must start with top-level folder local_ai_mail_digest/
        for name in namelist:
            assert name.startswith("local_ai_mail_digest/")
            assert "\\" not in name

        # Sorted order
        assert namelist == sorted(namelist)
        assert namelist == [
            "local_ai_mail_digest/README.md",
            "local_ai_mail_digest/demo/sample.py",
            "local_ai_mail_digest/main.py",
        ]

        # Compression method must be ZIP_DEFLATED
        for info in zf.infolist():
            assert info.compress_type == zipfile.ZIP_DEFLATED


def test_dry_run_does_not_create_zip(
    tmp_path: Path, packager_mod: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "main.py").write_text("# code\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# doc\n", encoding="utf-8")

    zip_out = tmp_path / "dist" / "dry_run.zip"
    code = packager_mod.main(
        ["--root", str(tmp_path), "--output", str(zip_out), "--dry-run"]
    )
    assert code == 0
    assert not zip_out.exists()

    captured = capsys.readouterr()
    assert "[预检模式]" in captured.out
    assert "local_ai_mail_digest/main.py" in captured.out
    assert "local_ai_mail_digest/README.md" in captured.out


def test_private_key_header_aborts(
    tmp_path: Path, packager_mod: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "server.txt").write_text(
        FAKE_PRIVATE_KEY_PEM,
        encoding="utf-8",
    )
    code = packager_mod.main(
        ["--root", str(tmp_path), "--output", str(tmp_path / "out.zip")]
    )
    assert code == 1
    assert "Private key header" in capsys.readouterr().err


def test_api_keys_abort(
    tmp_path: Path, packager_mod: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "config.yaml").write_text(
        "api_" + "key: " + FAKE_API_KEY + "\n",
        encoding="utf-8",
    )
    code = packager_mod.main(
        ["--root", str(tmp_path), "--output", str(tmp_path / "out.zip")]
    )
    assert code == 1
    assert "API key" in capsys.readouterr().err


def test_unix_personal_paths_abort(
    tmp_path: Path, packager_mod: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "run.ps1").write_text(
        f"# deploy to {FAKE_UNIX_USER_PATH}\n", encoding="utf-8"
    )
    code = packager_mod.main(
        ["--root", str(tmp_path), "--output", str(tmp_path / "out.zip")]
    )
    assert code == 1
    assert "Absolute personal path" in capsys.readouterr().err


def test_non_placeholder_credential_in_yaml_aborts(
    tmp_path: Path, packager_mod: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "settings.yaml").write_text(
        FAKE_YAML_CREDENTIAL_LINE, encoding="utf-8"
    )
    code = packager_mod.main(
        ["--root", str(tmp_path), "--output", str(tmp_path / "out.zip")]
    )
    assert code == 1
    assert "Credential in configuration" in capsys.readouterr().err


def test_placeholder_credential_variations_pass(
    tmp_path: Path, packager_mod: Any
) -> None:
    (tmp_path / ".env.example").write_text(
        PLACEHOLDER_ENV_EXAMPLE_CONTENT,
        encoding="utf-8",
    )
    (tmp_path / "main.py").write_text("# clean\n", encoding="utf-8")
    code = packager_mod.main(
        ["--root", str(tmp_path), "--output", str(tmp_path / "out.zip")]
    )
    assert code == 0
    assert (tmp_path / "out.zip").exists()


def test_python_code_variable_names_not_flagged_by_credential_rule(
    tmp_path: Path, packager_mod: Any
) -> None:
    # Python source files use TOKEN / PASSWORD / SECRET as variable names and must not be flagged
    (tmp_path / "auth.py").write_text(
        'SECRET = "some_internal_constant_not_checked_by_rule_5"\n'
        'TOKEN = "token_constant"\n'
        'PASSWORD = "password_constant"\n',
        encoding="utf-8",
    )
    code = packager_mod.main(
        ["--root", str(tmp_path), "--output", str(tmp_path / "out.zip")]
    )
    assert code == 0
    assert (tmp_path / "out.zip").exists()
