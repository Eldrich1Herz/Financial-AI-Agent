"""Чистые формулы показателей. Проценты хранятся в процентных пунктах (5.99 = 5,99 %)."""
from __future__ import annotations

# name: (label, columns, unit, kind, group)
METRICS = {
    "current_ratio":  ("Коэффициент текущей ликвидности", ("current_assets_rub", "current_liabilities_rub"), "коэф.", "liquidity"),
    "debt_ratio":     ("Доля обязательств в активах", ("liabilities_rub", "assets_rub"), "коэф.", "leverage"),
    "equity_ratio":   ("Коэффициент автономии", ("equity_rub", "assets_rub"), "коэф.", "leverage"),
    "debt_to_equity": ("Финансовый рычаг (обязательства / капитал)", ("liabilities_rub", "equity_rub"), "коэф.", "leverage"),
    "net_margin":     ("Рентабельность продаж", ("net_income_rub", "revenue_rub"), "%", "profitability"),
    "roa":            ("Рентабельность активов (ROA)", ("net_income_rub", "assets_rub"), "%", "profitability"),
    "roe":            ("Рентабельность собственного капитала (ROE)", ("net_income_rub", "equity_rub"), "%", "profitability"),
    "ocf_to_ni":      ("Отношение операционного денежного потока к чистой прибыли", ("operating_cash_flow_rub", "net_income_rub"), "коэф.", "cashflow"),
    "ocf_margin":     ("Операционный денежный поток к выручке", ("operating_cash_flow_rub", "revenue_rub"), "%", "cashflow"),
}
PERCENT = {"net_margin", "roa", "roe", "ocf_margin"}
RUB_FACTS = {"balance_discrepancy": "RUB"}


class MetricError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def compute(metric: str, vals: dict) -> float:
    label, cols, unit, _ = METRICS[metric]
    num, den = vals[cols[0]], vals[cols[1]]
    if den == 0:
        raise MetricError("ZERO_DIVISION", f"{label}: знаменатель равен нулю")
    if den < 0:
        raise MetricError("NONPOSITIVE_DENOMINATOR", f"{label}: знаменатель отрицателен, показатель не имеет смысла")
    if metric == "ocf_to_ni" and den <= 0:
        raise MetricError("NONPOSITIVE_DENOMINATOR", f"{label}: чистая прибыль не положительна")
    v = num / den
    return v * 100.0 if metric in PERCENT else v


def required_columns(metric: str):
    return list(METRICS[metric][1])
