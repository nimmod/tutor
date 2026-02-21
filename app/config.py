from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    admin_token: str | None = None
    llm_provider: str = "openai"
    llm_strict_failures: bool = False
    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4.1-mini"
    openai_timeout_seconds: float = 20.0
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "llama3.1:8b"
    ollama_timeout_seconds: float = 20.0
    mastery_decay_lambda: float = 0.02
    mastery_alpha: float = 0.10
    runtime_ops_initial_degradation_level: int = 0
    runtime_ops_auto_degrade: bool = True
    runtime_ops_max_inflight_normal: int = 400
    runtime_ops_max_inflight_l1: int = 250
    runtime_ops_max_inflight_l2: int = 120
    runtime_ops_max_inflight_l3: int = 40



def load_settings() -> Settings:
    database_url = os.getenv("DATABASE_URL", "postgresql://localhost/agentic_tutor")
    admin_token = os.getenv("ADMIN_TOKEN", "").strip() or None
    llm_provider = os.getenv("LLM_PROVIDER", "openai")
    llm_strict_failures = _env_bool("LLM_STRICT_FAILURES", default=False)
    openai_api_key = os.getenv("OPENAI_API_KEY", "").strip() or None
    openai_base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    openai_model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    openai_timeout_seconds = float(os.getenv("OPENAI_TIMEOUT_SECONDS", "20.0"))
    ollama_base_url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    ollama_model = os.getenv("OLLAMA_MODEL", "llama3.1:8b")
    ollama_timeout_seconds = float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "20.0"))
    runtime_ops_initial_degradation_level = int(os.getenv("RUNTIME_OPS_INITIAL_DEGRADATION_LEVEL", "0"))
    runtime_ops_auto_degrade = _env_bool("RUNTIME_OPS_AUTO_DEGRADE", default=True)
    runtime_ops_max_inflight_normal = int(os.getenv("RUNTIME_OPS_MAX_INFLIGHT_NORMAL", "400"))
    runtime_ops_max_inflight_l1 = int(os.getenv("RUNTIME_OPS_MAX_INFLIGHT_L1", "250"))
    runtime_ops_max_inflight_l2 = int(os.getenv("RUNTIME_OPS_MAX_INFLIGHT_L2", "120"))
    runtime_ops_max_inflight_l3 = int(os.getenv("RUNTIME_OPS_MAX_INFLIGHT_L3", "40"))
    return Settings(
        database_url=database_url,
        admin_token=admin_token,
        llm_provider=llm_provider,
        llm_strict_failures=llm_strict_failures,
        openai_api_key=openai_api_key,
        openai_base_url=openai_base_url,
        openai_model=openai_model,
        openai_timeout_seconds=openai_timeout_seconds,
        ollama_base_url=ollama_base_url,
        ollama_model=ollama_model,
        ollama_timeout_seconds=ollama_timeout_seconds,
        runtime_ops_initial_degradation_level=runtime_ops_initial_degradation_level,
        runtime_ops_auto_degrade=runtime_ops_auto_degrade,
        runtime_ops_max_inflight_normal=runtime_ops_max_inflight_normal,
        runtime_ops_max_inflight_l1=runtime_ops_max_inflight_l1,
        runtime_ops_max_inflight_l2=runtime_ops_max_inflight_l2,
        runtime_ops_max_inflight_l3=runtime_ops_max_inflight_l3,
    )


def _env_bool(name: str, *, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return default
