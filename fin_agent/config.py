"""Конфигурация. Секреты (ключ API) в конфиг не пишутся: берутся из переменной окружения."""
from __future__ import annotations
import json
from dataclasses import dataclass, asdict, fields
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Config:
    provider: str = "offline_policy"      # offline_policy | openai_compat
    base_url: str = ""
    model: str = ""
    api_key_env: str = "LLM_API_KEY"
    temperature: float = 0.0
    max_steps: int = 10
    max_model_calls: int = 12
    task_timeout_s: float = 60.0
    request_timeout_s: float = 30.0
    max_retries: int = 2
    max_repeat: int = 2                   # одинаковый вызов (инструмент+аргументы) не более N раз
    max_consecutive_errors: int = 3
    max_observation_chars: int = 6000
    budget_max_requests: int = 500
    data_dir: str = str(ROOT / "data")

    def public(self) -> dict:
        return asdict(self)


def load_config(path: str | None = None) -> Config:
    cfg = Config()
    if path:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        known = {f.name for f in fields(Config)}
        for k, v in raw.items():
            if k in known:
                setattr(cfg, k, v)
    return cfg
