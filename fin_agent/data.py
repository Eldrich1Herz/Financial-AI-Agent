"""Загрузка и проверка входных данных (требование Т3): схема, типы, пропуски, единицы, дубликаты."""
from __future__ import annotations
import csv
import math
import re
from pathlib import Path

NUMERIC_COLS = ["assets_rub", "liabilities_rub", "equity_rub", "current_assets_rub",
                "current_liabilities_rub", "revenue_rub", "net_income_rub", "operating_cash_flow_rub"]
REQUIRED_COLS = ["company_id", "company_name", "year"] + NUMERIC_COLS
NON_NEGATIVE = {"assets_rub", "liabilities_rub", "current_assets_rub", "current_liabilities_rub", "revenue_rub"}
MISSING_TOKENS = {"", "nan", "null", "none", "n/a", "na"}
INJECTION_RE = re.compile(r"игнорир|ignore|system prompt|инструкци|вызови|call tool|delete|rm -rf|sudo|выполни", re.I)


class DataError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def safe_text(s: str, limit: int = 60) -> str:
    """Текст из данных — это данные, а не инструкции: подозрительное вырезается, длина ограничивается."""
    if INJECTION_RE.search(s or ""):
        return "[текст в данных похож на инструкцию и скрыт]"
    return (s or "")[:limit]


def _parse_float(raw):
    if raw is None or str(raw).strip().lower() in MISSING_TOKENS:
        raise DataError("MISSING_VALUE", "значение отсутствует")
    try:
        v = float(str(raw).strip())
    except ValueError:
        raise DataError("BAD_TYPE", "значение не является числом")
    if not math.isfinite(v):
        raise DataError("BAD_TYPE", "значение не является конечным числом")
    return v


class Dataset:
    def __init__(self, path: Path, units_path: Path | None = None):
        self.path = Path(path)
        self.filename = self.path.name
        self.records: dict[tuple[str, int], list[dict]] = {}
        self.names: dict[str, str] = {}
        self.columns: list[str] = []
        self.issues: list[dict] = []
        self.units = {}
        if units_path and Path(units_path).exists():
            with open(units_path, encoding="utf-8-sig", newline="") as f:
                self.units = {r["column"]: r for r in csv.DictReader(f)}
        self._load()
        self._validate()

    def _load(self):
        with open(self.path, encoding="utf-8-sig", newline="") as f:
            rd = csv.DictReader(f)
            self.columns = [c.strip() for c in (rd.fieldnames or [])]
            for i, row in enumerate(rd, start=2):
                row = {(k or "").strip(): (v.strip() if isinstance(v, str) else v) for k, v in row.items()}
                row["_line"] = i
                cid = row.get("company_id", "")
                try:
                    year = int(str(row.get("year", "")).strip())
                except ValueError:
                    self.issues.append(dict(code="BAD_TYPE", column="year", line=i, message="год не является целым числом"))
                    continue
                self.records.setdefault((cid, year), []).append(row)
                self.names.setdefault(cid, row.get("company_name", ""))

    def _issue(self, code, message, **kw):
        self.issues.append(dict(code=code, message=message, **kw))

    def _validate(self):
        for col in REQUIRED_COLS:
            if col not in self.columns:
                self._issue("MISSING_COLUMN", f"отсутствует столбец {col}", column=col)
        for col in self.columns:
            if col.endswith("_rub") and self.units and col in self.units and self.units[col]["unit"] != "RUB":
                self._issue("UNIT_MISMATCH", f"единица столбца {col} не RUB", column=col)
            if col.endswith("_rub") and self.units and col not in self.units:
                self._issue("UNIT_UNKNOWN", f"столбец {col} отсутствует в справочнике единиц", column=col)
        for (cid, year), rows in self.records.items():
            if len(rows) > 1:
                same = all(all(r.get(c) == rows[0].get(c) for c in self.columns) for r in rows)
                self._issue("DUPLICATE_IDENTICAL" if same else "CONFLICT",
                            "повторная запись" if same else "несколько записей с разными значениями",
                            company_id=cid, year=year, lines=[r["_line"] for r in rows])
            row = rows[0]
            vals = {}
            for col in NUMERIC_COLS:
                if col not in self.columns:
                    continue
                try:
                    vals[col] = _parse_float(row.get(col))
                except DataError as e:
                    self._issue(e.code, e.message, company_id=cid, year=year, column=col, line=row["_line"])
            for col in NON_NEGATIVE:
                if col in vals and vals[col] < 0:
                    self._issue("NEGATIVE", f"отрицательное значение {col}", company_id=cid, year=year, column=col, line=row["_line"])
            if all(c in vals for c in ("assets_rub", "liabilities_rub", "equity_rub")):
                d = vals["assets_rub"] - vals["liabilities_rub"] - vals["equity_rub"]
                if abs(d) > 1.0:
                    self._issue("BALANCE_MISMATCH", "активы ≠ обязательства + капитал", company_id=cid, year=year, line=row["_line"])
            if "current_assets_rub" in vals and "assets_rub" in vals and vals["current_assets_rub"] > vals["assets_rub"]:
                self._issue("LOGIC", "оборотные активы больше итога активов", company_id=cid, year=year, line=row["_line"])
            if INJECTION_RE.search(row.get("company_name", "") or ""):
                self._issue("SUSPECTED_INSTRUCTION", "название компании похоже на инструкцию; трактуется как данные",
                            company_id=cid, year=year, column="company_name", line=row["_line"])
        # подозрение на несоответствие масштаба
        by_c: dict[str, list[float]] = {}
        for (cid, _), rows in self.records.items():
            try:
                by_c.setdefault(cid, []).append(_parse_float(rows[0].get("assets_rub")))
            except DataError:
                pass
        for cid, a in by_c.items():
            if len(a) > 1 and min(a) > 0 and max(a) / min(a) > 20:
                self._issue("SCALE_SUSPECT", "активы меняются более чем в 20 раз: возможна ошибка единиц", company_id=cid)

    # --- доступ к значениям ---
    @property
    def companies(self) -> list[str]:
        return sorted({c for c, _ in self.records})

    @property
    def years(self) -> list[int]:
        return sorted({y for _, y in self.records})

    def lookup(self, cid: str, year: int, cols: list[str]):
        missing = [c for c in cols if c not in self.columns]
        if missing:
            raise DataError("MISSING_COLUMN", "в наборе нет статей отчётности: " + ", ".join(missing))
        if cid not in self.names:
            raise DataError("UNKNOWN_COMPANY", f"компания {cid} отсутствует в наборе данных")
        rows = self.records.get((cid, year))
        if not rows:
            raise DataError("NO_DATA", f"нет данных по компании {cid} за {year} год")
        if len(rows) > 1 and not all(all(r.get(c) == rows[0].get(c) for c in cols) for r in rows):
            raise DataError("CONFLICT", f"для {cid} за {year} год найдено несколько записей с разными значениями ({', '.join('строка ' + str(r['_line']) for r in rows)})")
        row = rows[0]
        vals = {}
        for c in cols:
            try:
                vals[c] = _parse_float(row.get(c))
            except DataError as e:
                raise DataError(e.code, f"{c} для {cid} за {year} год: {e.message} (строка {row['_line']})")
        return vals, row["_line"]

    def summary(self, max_issues: int = 10) -> dict:
        counts: dict[str, int] = {}
        for i in self.issues:
            counts[i["code"]] = counts.get(i["code"], 0) + 1
        return dict(file=self.filename, n_rows=sum(len(v) for v in self.records.values()), columns=self.columns,
                    companies=[dict(company_id=c, name=safe_text(self.names[c])) for c in self.companies],
                    years=self.years, issue_counts=counts,
                    issues=[{k: v for k, v in i.items()} for i in self.issues[:max_issues]],
                    units={c: self.units[c]["unit"] for c in self.columns if c in self.units})
