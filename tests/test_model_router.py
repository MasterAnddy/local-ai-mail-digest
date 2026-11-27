from __future__ import annotations

from config import ModelConfig
from model_router import ModelRouter


class FakeResponse:
    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {"message": {"content": '{"priority": "P2"}'}}


class FakeSession:
    def __init__(self) -> None:
        self.last_payload: dict | None = None

    def post(self, url: str, json: dict, timeout: int) -> FakeResponse:
        self.last_payload = json
        return FakeResponse()


def test_qwen_mail_classification_disables_thinking() -> None:
    config = ModelConfig(
        ollama_base_url="http://127.0.0.1:11434",
        primary_model="qwen3.8:27b-q5",
        fallback_model="phi4:latest",
        priority_list=["qwen3.8:27b-q5", "phi4:latest"],
        timeout_seconds=120,
        degrade_latency_seconds=12.0,
        use_strongest_available=True,
        busy_cpu_percent=75.0,
        busy_memory_percent=82.0,
    )
    router = ModelRouter(config)
    session = FakeSession()
    router.session = session
    router._available_models_cache = ["qwen3.8:27b-q5"]
    router._system_busy = lambda: False

    result = router.infer([{"role": "user", "content": "classify"}])

    assert result is not None
    assert session.last_payload is not None
    assert session.last_payload["model"] == "qwen3.8:27b-q5"
    assert session.last_payload["think"] is False


def test_system_busy_is_cached_for_30_seconds(monkeypatch) -> None:
    import model_router

    config = ModelConfig(
        ollama_base_url="http://127.0.0.1:11434",
        primary_model="qwen3.8:27b-q5",
        fallback_model="phi4:latest",
        priority_list=["qwen3.8:27b-q5", "phi4:latest"],
        timeout_seconds=120,
        degrade_latency_seconds=12.0,
        use_strongest_available=True,
        busy_cpu_percent=75.0,
        busy_memory_percent=82.0,
    )
    router = ModelRouter(config)
    router._available_models_cache = ["qwen3.8:27b-q5", "phi4:latest"]

    cpu_calls = 0
    now = 100.0

    def fake_cpu_percent(interval: float = 0.0) -> float:
        nonlocal cpu_calls
        cpu_calls += 1
        return 15.0

    class FakeVirtualMemory:
        percent = 40.0

    monkeypatch.setattr(model_router.psutil, "cpu_percent", fake_cpu_percent)
    monkeypatch.setattr(model_router.psutil, "virtual_memory", lambda: FakeVirtualMemory())
    monkeypatch.setattr(model_router.time, "monotonic", lambda: now)

    first = router.get_candidate_models()
    now = 115.0
    second = router.get_candidate_models()

    assert first == ["qwen3.8:27b-q5", "phi4:latest"]
    assert second == ["qwen3.8:27b-q5", "phi4:latest"]
    assert cpu_calls == 1

    now = 131.0
    router.get_candidate_models()
    assert cpu_calls == 2

