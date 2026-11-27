"""Pytest fixtures for test isolation.

Ensures tests do not inherit host machine configurations or leak modified
environment variables (such as dotenv loads) across test boundaries.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Iterator

import pytest


@pytest.fixture(autouse=True)
def isolate_test_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Isolate each test from host machine environment and prevent dotenv leaks.

    1. Points LOCAL_AI_MAIL_DIGEST_ENV to a non-existent file inside tmp_path so
       tests never fall back to the developer's real machine configuration in
       LOCALAPPDATA or default project paths.
    2. Deletes LOCAL_AI_MAIL_DIGEST_DATA_ROOT so tests never write to the real data root.
    3. Snapshots os.environ before the test and restores it exactly in teardown so
       load_dotenv or os.environ mutations during a test cannot leak into subsequent tests.
    """
    old_environ = dict(os.environ)

    non_existent_env = tmp_path / "non_existent.env"
    monkeypatch.setenv("LOCAL_AI_MAIL_DIGEST_ENV", str(non_existent_env))
    monkeypatch.delenv("LOCAL_AI_MAIL_DIGEST_DATA_ROOT", raising=False)

    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(old_environ)
