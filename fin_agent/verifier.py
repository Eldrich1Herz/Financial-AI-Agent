"""Верификация итогового ответа (Т5). Независимая реализация: свой разбор CSV и свои формулы."""
from __future__ import annotations
import csv
import json
import math
from pathlib import Path

from .textnum import extract_numbers, close

_F = {
    "current_ratio": lambda r: r["current_assets_rub"] / r["current_liabilities_rub"],
    "debt_ratio": lambda r: r["liabilities_rub"] / r["assets_rub"],
    "equity_ratio": lambda r: r["equity_rub"] / r["assets_rub"],
    "debt_to_equity": lambda r: r["liabilities_rub"] / r["equity_rub"],
    "net_margin": lambda r: 100 * r["net_income_rub"] / r["revenue_rub"],
    "roa": lambda r: 100 * r["net_income_rub"] / r["assets_rub"],
    "roe": lambda r: 100 * r["net_income_rub"] / r["equity_rub"],
    "ocf_to_ni": lambda r: r["operating_cash_flow_rub"] / r["net_income_rub"],
    "ocf_margin": lambda r: 100 * r["operating_cash_flow_rub"] / r["revenue_rub"],
    "balance_discrepancy": lambda r: r["assets_rub"] - r["liabilities_rub"] - r["equity_rub"],
}
RAW = {"assets_rub", "liabilities_rub", "equity_rub", "current_assets_rub", "current_liabilities_rub",
       "revenue_rub", "net_income_rub", "operating_cash_flow_rub"}


def _rows(path: Path, cid: str, year: int):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return [r for r in csv.DictReader(f) if r.get("company_id", "").strip() == cid and r.get("year", "").strip() == str(year)]


def independent_value(path: Path, metric: str, cid: str, year: int, start_year: int | None = None):
    if metric.endswith("_change"):
        base = metric[:-7]
        a, b = independent_value(path, base, cid, start_year), independent_value(path, base, cid, year)
        return None if a is None or b is None else b - a
    rows = _rows(path, cid, year)
    if len(rows) != 1:
        return None
    try:
        r = {k: float(v) for k, v in rows[0].items() if k in RAW}
        if metric in RAW:
            return r[metric]
        return _F[metric](r)
    except (ValueError, KeyError, ZeroDivisionError):
        return None


def _walk(o, acc):
    if isinstance(o, bool):
        return
    if isinstance(o, (int, float)):
        acc.append(float(o))
    elif isinstance(o, dict):
        for v in o.values():
            _walk(v, acc)
    elif isinstance(o, list):
        for v in o:
            _walk(v, acc)
    elif isinstance(o, str):
        acc += extract_numbers(o)


def validate_final_answer(answer: dict, state, dataset_path: Path | None) -> list[str]:
    """Возвращает список замечаний; пустой список = ответ принят."""
    issues = []
    status, text = answer.get("status"), answer.get("text", "")
    if status == "ok" and not state.facts:
        issues.append("status=ok, но ни один инструмент не вернул фактов")
    for c in answer.get("claims", []):
        m, cid, y, v = c["metric"], c["company_id"], c["year"], c["value"]
        fact = next((f for f in state.facts if f["metric"] == m and f["company_id"] == cid and f["year"] == y
                     and math.isclose(f["value"], v, rel_tol=1e-6, abs_tol=1e-6)), None)
        if fact is None:
            issues.append(f"утверждение {m}/{cid}/{y}={v} не подтверждено результатами инструментов")
            continue
        if dataset_path is not None:
            ind = independent_value(dataset_path, m, cid, y, fact.get("start_year"))
            if ind is None or not math.isclose(ind, v, rel_tol=1e-9, abs_tol=1e-6):
                issues.append(f"утверждение {m}/{cid}/{y}={v} расходится с независимым расчётом ({ind})")
    allowed: list[float] = []
    _walk([s.result for s in state.steps if s.result], allowed)
    allowed += extract_numbers(state.goal)
    for n in extract_numbers(text):
        if 1990 <= n <= 2100 and float(n).is_integer():
            continue
        if not any(close(n, a) for a in allowed):
            issues.append(f"число {n} в тексте не найдено в наблюдениях инструментов")
            break
    return issues
