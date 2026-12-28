"""Режим A: детерминированная программа без языковой модели (честный baseline).
Разбирает запрос регулярными выражениями и выполняет фиксированный конвейер над теми же проверенными функциями расчёта.
Нет цикла выбора действий, нет журнала контроллера и верификации."""
from __future__ import annotations
import time
from . import render
from .config import Config
from .nlu import parse_goal
from .policy_offline import metric_call, needs_clarification
from .tools import ToolContext, build_registry
from .data import DataError


def run_mode_a(goal: str, cfg: Config):
    t0 = time.monotonic()
    it = parse_goal(goal)
    reg, ctx = build_registry(), ToolContext(cfg.data_dir)
    triples = []

    def call(tool, **args):
        try:
            r = reg[tool].func(ctx, **args)
        except DataError as e:
            r = {"ok": False, "data": None, "facts": [], "warnings": [], "error": {"code": e.code, "message": e.message}}
        triples.append((tool, args, r))
        return r

    def out(t):
        status, text, claims = t
        return dict(status=status, text=text, claims=claims, duration_s=time.monotonic() - t0, tool_calls=len(triples))

    if it.f("advice"):
        return out(render.refusal())
    q = needs_clarification(it)
    if q:
        return out(render.clarification(q))
    r = call("load_and_validate_data", dataset=it.dataset)
    if not r["ok"]:
        return out(render.insufficient(r["error"]["message"]))
    if it.f("quick") and "inventory_rub" not in r["data"]["columns"]:
        return out(render.insufficient("для быстрой ликвидности нужна статья «запасы», в наборе данных её нет"))
    ids = [c["company_id"] for c in r["data"]["companies"]]
    if it.f("contradiction"):
        for c in it.companies or ids:
            call("detect_cashflow_contradictions", company_id=c)
    elif it.f("rank_max") or it.f("rank_min"):
        y = it.years[0]
        a = dict(metric=it.metrics[0], year=y, **({"company_ids": it.companies} if it.companies else {}))
        rr = call("compare_companies", **a)
        if rr["ok"] and not rr["data"]["excluded"]:
            tgt = rr["data"]["ranking"][0 if it.f("rank_max") else -1]["company_id"]
            for m in it.metrics[1:]:
                t, aa = metric_call(m, tgt, y); call(t, **aa)
            if it.f("balance"):
                call("check_balance_identity", company_id=tgt, year=y)
    elif it.f("balance"):
        for c in it.companies:
            for y in it.years:
                call("check_balance_identity", company_id=c, year=y)
    elif it.f("trend"):
        for m in it.metrics:
            for c in it.companies:
                call("get_trend", metric=m, company_id=c, start_year=it.years[0], end_year=it.years[-1])
    elif it.f("compare") and (len(it.companies) > 1 or it.f("all_companies")):
        a = dict(metric=it.metrics[0], year=it.years[0], **({"company_ids": it.companies} if it.companies else {}))
        call("compare_companies", **a)
    else:
        for m in it.metrics:
            for c in it.companies:
                for y in it.years:
                    t, a = metric_call(m, c, y); call(t, **a)
    return out(render.compose(triples))
