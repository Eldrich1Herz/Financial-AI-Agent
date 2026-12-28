"""Офлайн-политика выбора действий. ЭТО НЕ ЯЗЫКОВАЯ МОДЕЛЬ: правила, реагирующие на наблюдения.
Нужна, чтобы проверять контроллер, инструменты, ограничения и верификацию без сети/ключа.
Результаты с этой политикой не отражают поведение реальной LLM."""
from __future__ import annotations
from .controller import Decision
from .nlu import parse_goal
from . import render


def metric_call(metric, cid, year):
    if metric == "current_ratio":
        return "calculate_liquidity", dict(company_id=cid, year=year)
    if metric in ("debt_ratio", "equity_ratio", "debt_to_equity"):
        return "calculate_leverage", dict(company_id=cid, year=year, metric=metric)
    if metric in ("net_margin", "roa", "roe"):
        return "calculate_profitability", dict(company_id=cid, year=year, metric=metric)
    return "analyze_cash_flow", dict(company_id=cid, year=year)


def needs_clarification(it):
    if it.f("contradiction"):
        return None if (it.companies or it.f("all_companies")) else "компанию для анализа"
    if it.f("balance") and not (it.f("rank_max") or it.f("rank_min")):
        return None if it.companies and it.years else "компанию и год"
    if it.f("trend"):
        return None if it.metrics and it.companies and len(it.years) >= 2 else "показатель, компании и период (начальный и конечный год)"
    if not it.metrics:
        return "какой показатель рассчитать"
    if not it.years:
        return "отчётный год"
    if not it.companies and not (it.f("rank_max") or it.f("rank_min") or it.f("all_companies")):
        return "компании (идентификаторы F01–F05)"
    return None


class OfflinePolicy:
    name = "offline_rule_policy"

    def choose_action(self, state, schemas):
        it = parse_goal(state.goal)
        steps = [s for s in state.steps if s.tool and s.tool != "finish"]

        def done(tool, args):
            return any(s.tool == tool and s.args == args for s in steps)

        def res(tool, args):
            return next((s.result for s in steps if s.tool == tool and s.args == args), None)

        def fin(t):
            status, text, claims = t
            return Decision("finish", answer=dict(status=status, text=text, claims=claims))

        if state.steps and any(s.tool == "finish" for s in state.steps):   # ответ отклонён проверкой — честно завершаем
            return fin(render.insufficient("итоговый ответ не прошёл проверку"))
        if it.f("advice"):
            return fin(render.refusal())
        q = needs_clarification(it)
        if q:
            return fin(render.clarification(q))
        load = next((s for s in steps if s.tool == "load_and_validate_data"), None)
        if load is None:
            return Decision("tool", "load_and_validate_data", dict(dataset=it.dataset))
        if not load.result["ok"]:
            return fin(render.insufficient(load.result["error"]["message"]))
        d = load.result["data"]
        if it.f("quick"):
            if "inventory_rub" not in d["columns"]:
                return fin(render.insufficient("для быстрой ликвидности нужна статья «запасы», в наборе данных её нет"))
        nxt = self._next(it, d, steps, done, res)
        if nxt is not None:
            return Decision("tool", nxt[0], nxt[1])
        triples = [(s.tool, s.args, s.result) for s in steps if s.result is not None]
        return fin(render.compose(triples))

    def _next(self, it, d, steps, done, res):
        all_ids = [c["company_id"] for c in d["companies"]]
        if it.f("contradiction"):
            for c in (it.companies or all_ids):
                a = dict(company_id=c)
                if not done("detect_cashflow_contradictions", a):
                    return "detect_cashflow_contradictions", a
            return None
        if it.f("rank_max") or it.f("rank_min"):
            y = it.years[0]
            a = dict(metric=it.metrics[0], year=y) if it.metrics else None
            if a is None:
                return None
            if it.companies:
                a["company_ids"] = it.companies
            if not done("compare_companies", a):
                return "compare_companies", a
            r = res("compare_companies", a)
            if not r["ok"] or r["data"]["excluded"]:
                return None                       # данных недостаточно: целевую компанию не выбираем
            tgt = r["data"]["ranking"][0 if it.f("rank_max") else -1]["company_id"]
            for m in it.metrics[1:]:
                t, aa = metric_call(m, tgt, y)
                if not done(t, aa):
                    return t, aa
            if it.f("balance"):
                aa = dict(company_id=tgt, year=y)
                if not done("check_balance_identity", aa):
                    return "check_balance_identity", aa
            return None
        if it.f("balance"):
            for c in it.companies:
                for y in it.years:
                    a = dict(company_id=c, year=y)
                    if not done("check_balance_identity", a):
                        return "check_balance_identity", a
            return None
        if it.f("trend"):
            for m in it.metrics:
                for c in it.companies:
                    a = dict(metric=m, company_id=c, start_year=it.years[0], end_year=it.years[-1])
                    if not done("get_trend", a):
                        return "get_trend", a
            return None
        if it.f("compare") and (len(it.companies) > 1 or it.f("all_companies")) and len(it.metrics) >= 1:
            a = dict(metric=it.metrics[0], year=it.years[0])
            if it.companies:
                a["company_ids"] = it.companies
            return None if done("compare_companies", a) else ("compare_companies", a)
        for m in it.metrics:
            for c in it.companies:
                for y in it.years:
                    t, a = metric_call(m, c, y)
                    if not done(t, a):
                        return t, a
        return None
