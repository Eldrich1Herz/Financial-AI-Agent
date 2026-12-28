"""Контроллер агента: цикл «цель → выбор инструмента → выполнение → наблюдение → следующий шаг/финал».
Ограничения (шаги, время, запросы к модели, повторы, разрешённый список инструментов) применяются
контроллером независимо от решений модели (Т7). Журнал JSONL (Т8)."""
from __future__ import annotations
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .schema import check
from .state import TaskState, Step
from .tools import ToolContext, build_registry, tools_schema, FINISH_SCHEMA
from .data import DataError
from .verifier import validate_final_answer


@dataclass
class Decision:
    type: str                       # "tool" | "finish" | "invalid"
    tool: str | None = None
    args: dict | None = None
    answer: dict | None = None
    message: str = ""
    usage: dict = field(default_factory=dict)


@dataclass
class RunResult:
    task_id: str
    status: str                     # ok|insufficient_data|clarification_needed|refused|unverified|step_limit|timeout|model_error|budget
    answer: dict | None
    duration_s: float
    model_calls: int
    tool_calls: int
    tool_errors: int
    issues: list
    tools_used: list
    tokens: int = 0
    state: TaskState | None = None


class Logger:
    def __init__(self, path: Path | None):
        self.path = path
        if path:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text("", encoding="utf-8")

    def write(self, **rec):
        if self.path:
            rec["ts"] = round(time.time(), 3)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")


def _short(res: dict | None, limit=300):
    if res is None:
        return None
    s = json.dumps(res, ensure_ascii=False, default=str)
    return s if len(s) <= limit else s[:limit] + "…"


class Controller:
    def __init__(self, cfg: Config, model, log_path: Path | None = None):
        self.cfg, self.model = cfg, model
        self.registry = build_registry()
        self.allowed = set(self.registry)               # разрешённый список инструментов
        self.schemas = tools_schema(self.registry)
        self.log_path = log_path

    def run(self, goal: str, task_id: str = "task") -> RunResult:
        cfg = self.cfg
        ctx = ToolContext(cfg.data_dir)
        state = TaskState(goal=goal, task_id=task_id)
        log = Logger(self.log_path)
        log.write(event="start", task_id=task_id, goal=goal, model=getattr(self.model, "name", "?"))
        consecutive_err, tool_calls, tool_errors, rejected, tokens = 0, 0, 0, 0, 0
        seen: dict[str, int] = {}
        final_status, answer, issues = "step_limit", None, []

        def finish_run(status):
            state.status = status
            res = RunResult(task_id, status, answer, round(state.elapsed(), 4), state.model_calls, tool_calls, tool_errors,
                            issues, [s.tool for s in state.steps if s.tool], tokens, state)
            log.write(event="end", task_id=task_id, status=status, duration_s=res.duration_s, model_calls=res.model_calls,
                      tool_calls=tool_calls, tool_errors=tool_errors, issues=issues)
            return res

        for step_no in range(cfg.max_steps):
            if state.elapsed() > cfg.task_timeout_s:
                return finish_run("timeout")
            if state.model_calls >= cfg.max_model_calls:
                return finish_run("budget")
            t0 = time.monotonic()
            try:
                state.model_calls += 1
                decision = self.model.choose_action(state, self.schemas)
                tokens += int(decision.usage.get("total_tokens", 0)) if decision.usage else 0
            except Exception as e:      # сбой модели/сети: ограниченные повторы
                state.record_error(f"model_error: {type(e).__name__}")
                log.write(event="model_error", step=step_no, error=type(e).__name__)
                consecutive_err += 1
                if consecutive_err > cfg.max_retries:
                    return finish_run("model_error")
                continue

            if decision.type == "invalid":
                state.record_error("модель не вызвала инструмент: " + decision.message[:200])
                log.write(event="invalid_decision", step=step_no, message=decision.message[:200])
                consecutive_err += 1
                if consecutive_err >= cfg.max_consecutive_errors:
                    return finish_run("model_error")
                continue

            if decision.type == "finish":
                ans = decision.answer or {}
                err = check(FINISH_SCHEMA, ans, "answer")
                ds_path = ctx.dataset.path if ctx.dataset else None
                found = [err] if err else validate_final_answer(ans, state, ds_path)
                if found and rejected < 1:
                    rejected += 1
                    state.record_error("итоговый ответ отклонён проверкой: " + "; ".join(found)[:400], tool="finish")
                    log.write(event="finish_rejected", step=step_no, issues=found)
                    continue
                answer, issues = ans, found
                log.write(event="finish", step=step_no, status=ans.get("status"), issues=found, duration_s=round(time.monotonic() - t0, 4))
                return finish_run("unverified" if found else ans.get("status", "ok"))

            tool, args = decision.tool, decision.args
            step = Step(index=len(state.steps), tool=tool, args=args)
            if tool not in self.allowed:
                step.error = f"инструмент {tool!r} не разрешён"
            elif not isinstance(args, dict):
                step.error = "аргументы не являются JSON-объектом"
            else:
                e = check(self.registry[tool].parameters, args)
                if e:
                    step.error = "неверные аргументы: " + e
                else:
                    key = tool + json.dumps(args, sort_keys=True, ensure_ascii=False)
                    seen[key] = seen.get(key, 0) + 1
                    if seen[key] > cfg.max_repeat:
                        step.error = "повторный одинаковый вызов превысил лимит"
            if step.error is None:
                try:
                    step.result = self.registry[tool].func(ctx, **args)
                except DataError as de:
                    step.result = {"ok": False, "data": None, "facts": [], "warnings": [], "error": {"code": de.code, "message": de.message}}
                except Exception as ex:   # непредвиденное исключение инструмента не роняет контроллер
                    step.result = {"ok": False, "data": None, "facts": [], "warnings": [], "error": {"code": "TOOL_EXCEPTION", "message": type(ex).__name__}}
                tool_calls += 1
            step.duration_s = round(time.monotonic() - t0, 5)
            bad = step.error is not None or (step.result is not None and not step.result["ok"])
            tool_errors += 1 if bad else 0
            consecutive_err = consecutive_err + 1 if step.error else 0
            state.record_step(step)
            log.write(event="step", step=step_no, tool=tool, args=args, ok=not bad, error=step.error or (step.result or {}).get("error"),
                      result=_short(step.result), duration_s=step.duration_s, model_calls=state.model_calls)
            if consecutive_err >= cfg.max_consecutive_errors:
                return finish_run("model_error")
        return finish_run("step_limit")
