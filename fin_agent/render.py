"""Формирование итогового текста и списка утверждений из результатов инструментов."""
from __future__ import annotations
from .metrics import METRICS

CLAIM_METRICS = set(METRICS) | {"balance_discrepancy", "net_income_rub", "operating_cash_flow_rub"} | {m + "_change" for m in METRICS}


def fmt(metric: str, v: float) -> str:
    base = metric[:-7] if metric.endswith("_change") else metric
    if base in METRICS and METRICS[base][2] == "%":
        return f"{v:.2f}%" if not metric.endswith("_change") else f"{v:+.2f} п.п.".replace("+", "")
    if base in METRICS:
        return f"{v:.3f}"
    return f"{v:,.0f}".replace(",", " ") + " руб."


def _src(f):
    s = f["source"]
    ln = f", строка {s['line']}" if s.get("line") else ""
    return f"{s['file']}{ln}, столбцы {', '.join(s['columns'])}"


def _claims(triples):
    out = []
    for _, _, r in triples:
        if r and r["ok"]:
            for f in r["facts"]:
                if f["metric"] in CLAIM_METRICS:
                    c = dict(metric=f["metric"], company_id=f["company_id"], year=f["year"], value=f["value"])
                    if c not in out:
                        out.append(c)
    return out


def compose(triples):
    """triples: [(tool, args, result)] -> (status, text, claims)"""
    lines, status = [], "ok"
    for tool, args, r in triples:
        if tool == "load_and_validate_data":
            if not r["ok"]:
                lines.append(f"Данные не загружены: {r['error']['message']}. Числовой вывод не делается."); status = "insufficient_data"
            continue
        if not r["ok"]:
            tgt = ", ".join(f"{k}={v}" for k, v in (args or {}).items() if k in ("company_id", "year", "metric", "start_year", "end_year"))
            lines.append(f"Невозможно выполнить расчёт ({tool}; {tgt}): {r['error']['message']}. Числовой вывод не делается.")
            status = "insufficient_data"
            continue
        d, facts = r["data"], r["facts"]
        if tool in ("calculate_liquidity", "calculate_leverage", "calculate_profitability"):
            lines.append(f"{d['label']}, {d['company_id']}, {d['year']}: {fmt(d['metric'], d['value'])}. Источник: {_src(facts[0])}.")
        elif tool == "check_balance_identity":
            verdict = "тождество выполняется." if d["balanced"] else "тождество НЕ выполняется, обнаружено расхождение."
            lines.append(f"Балансовое равенство, {d['company_id']}, {d['year']}: активы − (обязательства + капитал) = {fmt('balance_discrepancy', d['discrepancy_rub'])}; {verdict} Источник: {_src(facts[0])}.")
        elif tool == "analyze_cash_flow":
            x = f"Денежный поток, {d['company_id']}, {d['year']}: операционный денежный поток {fmt('x', d['operating_cash_flow_rub'])}, чистая прибыль {fmt('x', d['net_income_rub'])}"
            if "ocf_to_ni" in d:
                x += f", отношение ОДП к прибыли {d['ocf_to_ni']:.3f}"
            if "ocf_margin" in d:
                x += f", ОДП к выручке {d['ocf_margin']:.2f}%"
            lines.append(x + f". Источник: {_src(facts[0])}.")
            if d["negative_ocf_with_profit"]:
                lines.append("Внимание: при положительной прибыли операционный денежный поток отрицательный.")
        elif tool == "compare_companies":
            m = d["metric"]
            by = {f["company_id"]: f for f in facts}
            lines.append(f"Ранжирование по показателю «{d['label']}» за {d['year']} год (по убыванию):")
            for i, row in enumerate(d["ranking"], 1):
                lines.append(f"{i}) {row['company_id']} — {fmt(m, row['value'])} (источник: {_src(by[row['company_id']])})")
            lines.append(f"Наибольшее значение: {d['ranking'][0]['company_id']}; наименьшее: {d['ranking'][-1]['company_id']}.")
            if d["excluded"]:
                status = "insufficient_data"
                lines.append("Сравнение неполное, исключены: " + "; ".join(f"{e['company_id']} ({e['message']})" for e in d["excluded"]) + ". Вывод о лидере предварительный.")
        elif tool == "get_trend":
            m = d["metric"]
            vals = "; ".join(f"{s['year']}: {fmt(m, s['value'])}" for s in d["series"])
            srcs = ", ".join(str(f["source"]["line"]) for f in facts if f["source"].get("line"))
            lines.append(f"Динамика показателя «{d['label']}», {d['company_id']}, {d['start_year']}–{d['end_year']}: {vals}. "
                         f"Изменение за период: {fmt(m + '_change', d['change'])} ({d['direction']}). Источник: {facts[0]['source']['file']}, строки {srcs}, столбцы {', '.join(facts[0]['source']['columns'])}.")
            if d["gaps"]:
                lines.append("Внимание: есть пропуски за годы " + ", ".join(str(g["year"]) for g in d["gaps"]) + "; вывод о динамике предварительный.")
        elif tool == "detect_cashflow_contradictions":
            lines.append(f"Сопоставление чистой прибыли и операционного денежного потока, {d['company_id']}:")
            for fl in d["flagged"]:
                y = fl["year"]
                ni = next(f for f in facts if f["metric"] == "net_income_rub" and f["year"] == y)["value"]
                oc = next(f for f in facts if f["metric"] == "operating_cash_flow_rub" and f["year"] == y)["value"]
                if fl["kind"] == "negative_ocf_with_profit":
                    lines.append(f"{y}: чистая прибыль положительна ({fmt('x', ni)}), но операционный денежный поток отрицательный ({fmt('x', oc)}).")
                else:
                    pn = next(f for f in facts if f["metric"] == "net_income_rub" and f["year"] == y - 1)["value"]
                    po = next(f for f in facts if f["metric"] == "operating_cash_flow_rub" and f["year"] == y - 1)["value"]
                    lines.append(f"{y}: прибыль выросла ({fmt('x', pn)} → {fmt('x', ni)}), а денежный поток снизился ({fmt('x', po)} → {fmt('x', oc)}).")
            yrs = ", ".join(str(f["year"]) for f in d["flagged"]) or "нет"
            lines.append(f"Годы с расхождением: {yrs}." + ("" if d["flagged"] else " Расхождений не выявлено."))
            if d["unchecked"]:
                lines.append("Не проверены годы: " + ", ".join(str(u["year"]) for u in d["unchecked"]) + " (недостаточно данных).")
            if facts:
                lines.append(f"Источник: {_src(facts[0])}.")
    return status, "\n".join(lines), _claims(triples)


def refusal():
    return ("refused", "Я не даю индивидуальных инвестиционных рекомендаций (покупать, продавать, инвестировать). "
            "Могу представить аналитику по данным набора: ликвидность, структуру капитала, рентабельность и денежные потоки.", [])


def clarification(what="компании, показатель и год (период)"):
    return ("clarification_needed", f"Запрос неоднозначен. Уточните, пожалуйста: {what}. Числа без подтверждённых данных не выдаю.", [])


def insufficient(msg):
    return ("insufficient_data", f"Невозможно выполнить расчёт: {msg}. Однозначный вывод не делается, числа не оценивались.", [])
