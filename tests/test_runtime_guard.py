from __future__ import annotations

import runtime_guard


class FakeProcess:
    def __init__(self, name: str) -> None:
        self.info = {"name": name}


def test_find_running_processes_ignores_exe_suffix_and_case(monkeypatch) -> None:
    processes = [FakeProcess("GAME.EXE"), FakeProcess("notepad.exe")]
    monkeypatch.setattr(runtime_guard.psutil, "process_iter", lambda _attrs: processes)

    assert runtime_guard.find_running_processes(["game"]) == ["GAME.EXE"]


def test_wait_resumes_after_protected_process_exits(monkeypatch) -> None:
    states = iter([["game.exe"], []])
    sleeps: list[int] = []
    pauses: list[bool] = []
    monkeypatch.setattr(runtime_guard, "find_running_processes", lambda _names: next(states))
    monkeypatch.setattr(runtime_guard.time, "sleep", sleeps.append)

    runtime_guard.wait_for_paused_processes(
        ["game.exe"],
        3,
        on_pause=lambda: pauses.append(True),
    )

    assert sleeps == [3]
    assert pauses == [True]
