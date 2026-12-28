"""Состояние задачи (требование Т4): цель, действия, промежуточные факты, результаты."""
from __future__ import annotations
import json
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path


@dataclass
class Step:
    index: int
    tool: str | None
    args: dict | None
    result: dict | None = None
    error: str | None = None
    duration_s: float = 0.0
    note: str = ""


@dataclass
class TaskState:
    goal: str
    task_id: str = "task"
    steps: list = field(default_factory=list)
    facts: list = field(default_factory=list)
    model_calls: int = 0
    status: str = "running"
    started: float = field(default_factory=time.monotonic)

    def record_step(self, step: Step):
        self.steps.append(step)
        if step.result and step.result.get("ok"):
            for f in step.result.get("facts", []):
                if f not in self.facts:
                    self.facts.append(f)

    def record_error(self, msg: str, tool: str | None = None, args=None):
        self.steps.append(Step(index=len(self.steps), tool=tool, args=args, error=msg))

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def save(self, path: Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        data = dict(goal=self.goal, task_id=self.task_id, status=self.status, model_calls=self.model_calls,
                    facts=self.facts, steps=[asdict(s) for s in self.steps])
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
