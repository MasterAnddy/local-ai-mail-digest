from __future__ import annotations

import logging
import time
from typing import Any

import psutil
import requests

from config import ModelConfig

LOGGER = logging.getLogger(__name__)
BUSY_CACHE_TTL_SECONDS = 30.0


class ModelRouter:
    def __init__(self, config: ModelConfig) -> None:
        self.config = config
        self.session = requests.Session()
        if self.config.api_key:
            header_value = self.config.api_key
            if self.config.api_key_header.lower() == "authorization" and not header_value.lower().startswith("bearer "):
                header_value = f"Bearer {header_value}"
            self.session.headers[self.config.api_key_header] = header_value
        self._available_models_cache: list[str] | None = None
        self._last_slow_model: str | None = None
        self._busy_cache_value: bool | None = None
        self._busy_cache_at: float | None = None

    def list_available_models(self, refresh: bool = False) -> list[str]:
        if self._available_models_cache is not None and not refresh:
            return self._available_models_cache
        response = self.session.get(
            f"{self.config.ollama_base_url}/api/tags",
            timeout=min(self.config.timeout_seconds, 10),
        )
        response.raise_for_status()
        payload = response.json()
        self._available_models_cache = [item.get("name", "") for item in payload.get("models", []) if item.get("name")]
        return self._available_models_cache

    @staticmethod
    def _match_model(candidate: str, available: list[str]) -> str | None:
        if candidate in available:
            return candidate
        candidate_base = candidate.split(":", 1)[0]
        for model_name in available:
            if model_name.split(":", 1)[0] == candidate_base:
                return model_name
        return None

    def _system_busy(self) -> bool:
        now = time.monotonic()
        if (
            self._busy_cache_value is not None
            and self._busy_cache_at is not None
            and (now - self._busy_cache_at) < BUSY_CACHE_TTL_SECONDS
        ):
            return self._busy_cache_value
        cpu = psutil.cpu_percent(interval=0.2)
        memory = psutil.virtual_memory().percent
        busy = cpu >= self.config.busy_cpu_percent or memory >= self.config.busy_memory_percent
        self._busy_cache_value = busy
        self._busy_cache_at = now
        return busy

    def get_candidate_models(self) -> list[str]:
        try:
            available = self.list_available_models()
        except requests.RequestException as exc:
            LOGGER.warning("无法获取 Ollama 模型列表: %s", exc)
            return []

        ordered_candidates: list[str] = []
        if self.config.use_strongest_available:
            desired = list(self.config.priority_list)
        else:
            desired = [self.config.primary_model, *[item for item in self.config.priority_list if item != self.config.primary_model]]

        for candidate in desired:
            matched = self._match_model(candidate, available)
            if matched and matched not in ordered_candidates:
                ordered_candidates.append(matched)

        fallback = self._match_model(self.config.fallback_model, available)
        if fallback and fallback not in ordered_candidates:
            ordered_candidates.append(fallback)

        if self._system_busy() or self._last_slow_model:
            preferred: list[str] = []
            if fallback:
                preferred.append(fallback)
            preferred.extend([item for item in ordered_candidates if item not in preferred])
            ordered_candidates = preferred
        LOGGER.debug("模型候选列表: %s", ordered_candidates)
        return ordered_candidates

    def unload_configured_models(self) -> None:
        try:
            response = self.session.get(
                f"{self.config.ollama_base_url}/api/ps",
                timeout=min(self.config.timeout_seconds, 5),
            )
            response.raise_for_status()
            loaded = [item.get("name", "") for item in response.json().get("models", [])]
        except requests.RequestException as exc:
            LOGGER.debug("无法查询 Ollama 驻留模型，跳过显存释放: %s", exc)
            return

        configured = {
            self.config.primary_model,
            self.config.fallback_model,
            *self.config.priority_list,
        }
        for model_name in loaded:
            if not model_name or not self._match_model(model_name, list(configured)):
                continue
            try:
                response = self.session.post(
                    f"{self.config.ollama_base_url}/api/generate",
                    json={"model": model_name, "keep_alive": 0},
                    timeout=min(self.config.timeout_seconds, 10),
                )
                response.raise_for_status()
                LOGGER.info("已卸载本地模型并释放显存: %s", model_name)
            except requests.RequestException as exc:
                LOGGER.warning("卸载本地模型失败 %s: %s", model_name, exc)

    def infer(self, messages: list[dict[str, str]]) -> dict[str, Any] | None:
        errors: list[str] = []
        for model_name in self.get_candidate_models():
            LOGGER.info("尝试本地模型: %s", model_name)
            payload = {
                "model": model_name,
                "messages": messages,
                "stream": False,
                "think": False,
                "format": "json",
                "options": {"temperature": 0.1, "num_predict": 350},
            }
            started_at = time.perf_counter()
            try:
                response = self.session.post(
                    f"{self.config.ollama_base_url}/api/chat",
                    json=payload,
                    timeout=self.config.timeout_seconds,
                )
                response.raise_for_status()
                elapsed = time.perf_counter() - started_at
                if elapsed >= self.config.degrade_latency_seconds and model_name != self.config.fallback_model:
                    self._last_slow_model = model_name
                    LOGGER.info("模型 %s 推理较慢 %.2fs，下次优先降级", model_name, elapsed)
                content = response.json().get("message", {}).get("content", "")
                if content:
                    LOGGER.info("模型响应成功: %s (%.2fs)", model_name, elapsed)
                    return {"model": model_name, "content": content, "latency_seconds": round(elapsed, 3)}
                errors.append(f"{model_name}: 空响应")
            except requests.RequestException as exc:
                errors.append(f"{model_name}: {exc}")
                LOGGER.warning("Ollama 调用失败，继续尝试下一模型: %s", exc)
        if errors:
            LOGGER.warning("所有本地模型都不可用，回退规则引擎: %s", " | ".join(errors))
        return None
