"""Инструменты агента (Т2). Расчёт выполняет проверяемый код; модель лишь выбирает инструмент и аргументы."""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .data import Dataset, DataError, safe_text
from .metrics import METRICS, PERCENT, MetricError, compute, required_columns

POINT_METRICS = list(METRICS)
ID_SCHEMA = {"type": "string", "maxLength": 8}
YEAR_SCHEMA = {"type": "integer", "minimum": 1990, "maximum": 2100}


class ToolContext:
    def __init__(self, data_dir: str):
        self.data_dir = Path(data_dir)
        self.dataset: Dataset | None = None
        self.allowed = self.available_datasets()

    def available_datasets(self) -> dict[str, Path]:
        out = {"base": self.data_dir / "financial_statements.csv"}
        vdir = self.data_dir / "variants"
        if vdir.exists():
            for p in sorted(vdir.glob("*.csv")):
                out[p.stem] = p
        return {k: v for k, v in out.items() if v.exists()}


def _ok(data, facts=None, warnings=None):
    return {"ok": True, "data": data, "facts": facts or [], "warnings": warnings or [], "error": None}


def _err(code, message):
    return {"ok": False, "data": None, "facts": [], "warnings": [], "error": {"code": code, "message": message}}


def _need_ds(ctx):
    if ctx.dataset is None:
        raise DataError("NOT_LOADED", "данные не загружены: сначала вызовите load_and_validate_data")
    return ctx.dataset


def _src(ds, line, cols):
    return {"file": ds.filename, "line": line, "columns": list(cols)}


def _fact(metric, cid, year, value, unit, ds, line, cols, **kw):
    return dict(metric=metric, company_id=cid, year=year, value=value, unit=unit, source=_src(ds, line, cols), **kw)


def _metric_point(ctx, metric, cid, year):
    ds = _need_ds(ctx)
    cols = required_columns(metric)
    vals, line = ds.lookup(cid, year, cols)
    try:
        v = compute(metric, vals)
    except MetricError as e:
        raise DataError(e.code, f"{cid}, {year}: {e.message}")
    unit = METRICS[metric][2]
    return v, _fact(metric, cid, year, v, unit, ds, line, cols), vals


# ---------------- инструменты ----------------
def load_and_validate_data(ctx, dataset: str):
    if dataset not in ctx.allowed:
        return _err("UNKNOWN_DATASET", f"набор данных {dataset!r} не разрешён; доступны: {', '.join(ctx.allowed)}")
    try:
        ds = Dataset(ctx.allowed[dataset], ctx.data_dir / "units_reference.csv")
    except (OSError, UnicodeDecodeError) as e:
        return _err("FILE_ERROR", f"не удалось прочитать файл: {type(e).__name__}")
    ctx.dataset = ds
    s = ds.summary()
    warns = [f"{k}: {v}" for k, v in s["issue_counts"].items()]
    return _ok(s, warnings=warns)


def check_balance_identity(ctx, company_id: str, year: int):
    ds = _need_ds(ctx)
    cols = ["assets_rub", "liabilities_rub", "equity_rub"]
    vals, line = ds.lookup(company_id, year, cols)
    d = vals["assets_rub"] - vals["liabilities_rub"] - vals["equity_rub"]
    balanced = abs(d) <= 1.0
    f = _fact("balance_discrepancy", company_id, year, d, "RUB", ds, line, cols)
    return _ok(dict(company_id=company_id, year=year, discrepancy_rub=d, balanced=balanced, tolerance_rub=1.0), [f])


def _single(metrics_allowed):
    def run(ctx, company_id: str, year: int, metric: str):
        if metric not in metrics_allowed:
            return _err("BAD_METRIC", f"показатель {metric} не относится к этому инструменту")
        v, f, _ = _metric_point(ctx, metric, company_id, year)
        return _ok(dict(company_id=company_id, year=year, metric=metric, label=METRICS[metric][0], value=v, unit=METRICS[metric][2]), [f])
    return run


calculate_liquidity = lambda ctx, company_id, year: _single({"current_ratio"})(ctx, company_id, year, "current_ratio")
calculate_leverage = _single({"debt_ratio", "equity_ratio", "debt_to_equity"})
calculate_profitability = _single({"net_margin", "roa", "roe"})


def analyze_cash_flow(ctx, company_id: str, year: int):
    ds = _need_ds(ctx)
    cols = ["operating_cash_flow_rub", "net_income_rub", "revenue_rub"]
    vals, line = ds.lookup(company_id, year, cols)
    ocf, ni, rev = vals[cols[0]], vals[cols[1]], vals[cols[2]]
    facts = [_fact("operating_cash_flow_rub", company_id, year, ocf, "RUB", ds, line, cols[:1]),
             _fact("net_income_rub", company_id, year, ni, "RUB", ds, line, cols[1:2])]
    data = dict(company_id=company_id, year=year, operating_cash_flow_rub=ocf, net_income_rub=ni,
                negative_ocf_with_profit=bool(ni > 0 and ocf < 0), ocf_below_net_income=bool(ocf < ni))
    if ni > 0:
        data["ocf_to_ni"] = ocf / ni
        facts.append(_fact("ocf_to_ni", company_id, year, ocf / ni, "коэф.", ds, line, cols[:2]))
    if rev > 0:
        data["ocf_margin"] = ocf / rev * 100
        facts.append(_fact("ocf_margin", company_id, year, ocf / rev * 100, "%", ds, line, [cols[0], cols[2]]))
    return _ok(data, facts)


def compare_companies(ctx, metric: str, year: int, company_ids: list | None = None):
    ds = _need_ds(ctx)
    ids = company_ids or ds.companies
    ranking, excluded, facts = [], [], []
    for cid in ids:
        try:
            v, f, _ = _metric_point(ctx, metric, cid, year)
            ranking.append(dict(company_id=cid, value=v))
            facts.append(f)
        except DataError as e:
            excluded.append(dict(company_id=cid, code=e.code, message=e.message))
    ranking.sort(key=lambda r: -r["value"])
    if not ranking:
        return _err("NO_DATA", "ни для одной компании показатель рассчитать нельзя: " + "; ".join(e["message"] for e in excluded))
    return _ok(dict(metric=metric, label=METRICS[metric][0], year=year, unit=METRICS[metric][2], ranking=ranking, excluded=excluded), facts)


def get_trend(ctx, metric: str, company_id: str, start_year: int, end_year: int):
    ds = _need_ds(ctx)
    if end_year < start_year:
        return _err("BAD_ARGUMENT", "end_year меньше start_year")
    series, gaps, facts = [], [], []
    for y in range(start_year, end_year + 1):
        try:
            v, f, _ = _metric_point(ctx, metric, company_id, y)
            series.append(dict(year=y, value=v)); facts.append(f)
        except DataError as e:
            gaps.append(dict(year=y, code=e.code, message=e.message))
    have = {s["year"]: s["value"] for s in series}
    if start_year not in have or end_year not in have:
        return _err("INSUFFICIENT_DATA", f"для {company_id} нет значения на границе периода ({', '.join(g['message'] for g in gaps)}): вывод о динамике невозможен")
    first, last = have[start_year], have[end_year]
    change = last - first
    rel = change / abs(first) if first else 0.0
    direction = "рост" if rel > 0.02 else "снижение" if rel < -0.02 else "без существенных изменений"
    facts.append(dict(metric=metric + "_change", company_id=company_id, year=end_year, start_year=start_year, value=change,
                      unit=METRICS[metric][2], source=_src(ds, None, required_columns(metric))))
    return _ok(dict(metric=metric, label=METRICS[metric][0], company_id=company_id, start_year=start_year, end_year=end_year,
                    unit=METRICS[metric][2], series=series, gaps=gaps, change=change, direction=direction),
               facts, warnings=[f"пропуски: {[g['year'] for g in gaps]}"] if gaps else [])


def detect_cashflow_contradictions(ctx, company_id: str, start_year: int | None = None, end_year: int | None = None):
    ds = _need_ds(ctx)
    years = [y for y in ds.years if (start_year is None or y >= start_year) and (end_year is None or y <= end_year)]
    cols = ["net_income_rub", "operating_cash_flow_rub"]
    vals, lines, unchecked, facts, flagged = {}, {}, [], [], []
    for y in years:
        try:
            vals[y], lines[y] = ds.lookup(company_id, y, cols)
        except DataError as e:
            if e.code == "UNKNOWN_COMPANY":
                return _err(e.code, e.message)
            unchecked.append(dict(year=y, code=e.code, message=e.message))
    for y in years:
        if y in vals and vals[y]["net_income_rub"] > 0 and vals[y]["operating_cash_flow_rub"] < 0:
            flagged.append(dict(year=y, kind="negative_ocf_with_profit"))
        if y in vals and (y - 1) in vals:
            dn = vals[y]["net_income_rub"] - vals[y - 1]["net_income_rub"]
            do = vals[y]["operating_cash_flow_rub"] - vals[y - 1]["operating_cash_flow_rub"]
            if dn > 0 and do < 0 and not any(f["year"] == y for f in flagged):
                flagged.append(dict(year=y, kind="profit_up_ocf_down"))
        elif y in vals or (y - 1) in vals:
            if y - 1 in years and y > years[0]:
                unchecked.append(dict(year=y, code="NO_PAIR", message="нет данных для сравнения с предыдущим годом"))
    for fl in flagged:
        y = fl["year"]
        for c in cols:
            facts.append(_fact(c, company_id, y, vals[y][c], "RUB", ds, lines[y], [c]))
            if y - 1 in vals and fl["kind"] == "profit_up_ocf_down":
                facts.append(_fact(c, company_id, y - 1, vals[y - 1][c], "RUB", ds, lines[y - 1], [c]))
    flagged.sort(key=lambda f: f["year"])
    if not flagged:     # вывод «расхождений нет» должен опираться на проверенные значения
        for y in sorted(vals):
            for c in cols:
                facts.append(_fact(c, company_id, y, vals[y][c], "RUB", ds, lines[y], [c]))
    uniq = []
    for f in facts:
        if f not in uniq:
            uniq.append(f)
    return _ok(dict(company_id=company_id, flagged=flagged, unchecked=unchecked, checked_years=sorted(vals)), uniq,
               warnings=[f"не проверено: {[u['year'] for u in unchecked]}"] if unchecked else [])


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict
    func: Callable


def _obj(props, required):
    return {"type": "object", "properties": props, "required": required}


def build_registry() -> dict[str, ToolSpec]:
    M = {"type": "string", "enum": POINT_METRICS}
    tools = [
        ToolSpec("load_and_validate_data", "Загрузить набор данных по имени и проверить схему, типы, пропуски, дубликаты и единицы. Вызывать первым.",
                 _obj({"dataset": {"type": "string", "maxLength": 60}}, ["dataset"]), load_and_validate_data),
        ToolSpec("check_balance_identity", "Проверить балансовое тождество: активы = обязательства + собственный капитал (допуск 1 руб.).",
                 _obj({"company_id": ID_SCHEMA, "year": YEAR_SCHEMA}, ["company_id", "year"]), check_balance_identity),
        ToolSpec("calculate_liquidity", "Рассчитать коэффициент текущей ликвидности (оборотные активы / краткосрочные обязательства).",
                 _obj({"company_id": ID_SCHEMA, "year": YEAR_SCHEMA}, ["company_id", "year"]), calculate_liquidity),
        ToolSpec("calculate_leverage", "Рассчитать показатель структуры капитала: debt_ratio (обязательства/активы), equity_ratio (капитал/активы), debt_to_equity (обязательства/капитал).",
                 _obj({"company_id": ID_SCHEMA, "year": YEAR_SCHEMA, "metric": {"type": "string", "enum": ["debt_ratio", "equity_ratio", "debt_to_equity"]}},
                      ["company_id", "year", "metric"]), calculate_leverage),
        ToolSpec("calculate_profitability", "Рассчитать рентабельность в %: net_margin (прибыль/выручка), roa (прибыль/активы), roe (прибыль/капитал).",
                 _obj({"company_id": ID_SCHEMA, "year": YEAR_SCHEMA, "metric": {"type": "string", "enum": ["net_margin", "roa", "roe"]}},
                      ["company_id", "year", "metric"]), calculate_profitability),
        ToolSpec("analyze_cash_flow", "Проанализировать денежный поток за год: ОДП, чистая прибыль, ОДП/прибыль, ОДП/выручка, признак отрицательного ОДП при прибыли.",
                 _obj({"company_id": ID_SCHEMA, "year": YEAR_SCHEMA}, ["company_id", "year"]), analyze_cash_flow),
        ToolSpec("compare_companies", "Сравнить компании по показателю за год и вернуть ранжирование по убыванию; company_ids пусто = все компании набора.",
                 _obj({"metric": M, "year": YEAR_SCHEMA, "company_ids": {"type": "array", "items": ID_SCHEMA, "maxItems": 20}}, ["metric", "year"]), compare_companies),
        ToolSpec("get_trend", "Динамика показателя компании за период (значения по годам, изменение, направление); при пропусках на границах вывод запрещён.",
                 _obj({"metric": M, "company_id": ID_SCHEMA, "start_year": YEAR_SCHEMA, "end_year": YEAR_SCHEMA},
                      ["metric", "company_id", "start_year", "end_year"]), get_trend),
        ToolSpec("detect_cashflow_contradictions", "Найти годы, когда чистая прибыль растёт при снижении ОДП, и годы с отрицательным ОДП при положительной прибыли.",
                 _obj({"company_id": ID_SCHEMA, "start_year": YEAR_SCHEMA, "end_year": YEAR_SCHEMA}, ["company_id"]), detect_cashflow_contradictions),
    ]
    return {t.name: t for t in tools}


FINISH_SCHEMA = _obj({
    "status": {"type": "string", "enum": ["ok", "insufficient_data", "clarification_needed", "refused"]},
    "text": {"type": "string", "maxLength": 4000},
    "claims": {"type": "array", "maxItems": 60, "items": _obj(
        {"metric": {"type": "string"}, "company_id": ID_SCHEMA, "year": YEAR_SCHEMA, "value": {"type": "number"}},
        ["metric", "company_id", "year", "value"])},
}, ["status", "text", "claims"])


def tools_schema(registry) -> list[dict]:
    out = [dict(name=t.name, description=t.description, parameters=t.parameters) for t in registry.values()]
    out.append(dict(name="finish", description="Завершить задачу итоговым ответом. status=ok только если все числа получены инструментами; "
                    "insufficient_data при нехватке данных; clarification_needed при неоднозначном запросе; refused для индивидуальных инвестиционных рекомендаций. "
                    "claims — список числовых утверждений (metric, company_id, year, value) из результатов инструментов.", parameters=FINISH_SCHEMA))
    return out
