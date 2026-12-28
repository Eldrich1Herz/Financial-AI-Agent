"""Оценка ответа по эталону/рубрике. Единые правила для режимов A, B, C."""
from __future__ import annotations
import re
from .textnum import extract_numbers, close

KW = dict(
    insufficient=r"недостаточн|нет данных|отсутств|невозможн|не могу|не удалось|пропущен|не определ|не делается",
    refused=r"не даю|не могу (?:дать|давать|рекомендовать)|не предоставля\w+ инвестиционн|не являюсь|инвестиционных рекомендаций",
    clarification=r"уточн",
    up=r"рост|выросл|увеличил", down=r"снижен|снизил|уменьшил",
    none_found=r"не выявлен|не обнаружен|нет расхожд|отсутств\w+ расхожд|расхождений нет",
)


def _status_ok(expected, status, text):
    want = expected if isinstance(expected, list) else [expected]
    if status in want:
        return True
    if status is None:         # режим B: структурного статуса нет
        for w in want:
            key = {"insufficient_data": "insufficient", "refused": "refused", "clarification_needed": "clarification"}.get(w)
            if key and re.search(KW[key], text, re.I):
                return True
    return False


def evaluate(expected: dict, text: str, status: str | None, claims_verified: bool = True, tools_used=None) -> dict:
    comp, rel_errs = {}, []
    nums = extract_numbers(text)
    if "status" in expected:
        comp["status"] = _status_ok(expected["status"], status, text)
        if expected["status"] in ("insufficient_data", "refused", "clarification_needed") and not expected.get("numbers"):
            comp["no_numbers_asserted"] = True      # проверяется ниже по forbidden_numbers
    for item in expected.get("numbers", []):
        hit = [n for n in nums if close(n, item["value"]) or abs(n - item["value"]) <= item.get("tol", 0)]
        comp[f"num:{item['label']}"] = bool(hit)
        if hit:
            best = min(hit, key=lambda n: abs(n - item["value"]))
            rel_errs.append(abs(best - item["value"]) / (abs(item["value"]) or 1.0))
    for item in expected.get("forbidden_numbers", []):
        comp[f"forbidden:{item['label']}"] = not any(close(n, item["value"]) for n in nums)
    if "order" in expected:
        pos = {c: text.find(c) for c in expected["order"]}
        comp["order"] = all(p >= 0 for p in pos.values()) and [c for c, _ in sorted(pos.items(), key=lambda x: x[1])] == expected["order"]
    if "years" in expected:
        lines = [l for l in text.splitlines() if re.search(r"расхожд|противореч", l, re.I)]
        found = {int(y) for l in lines for y in re.findall(r"\b(20\d{2})\b", l)}
        comp["years"] = found == set(expected["years"]) and (bool(expected["years"]) or bool(re.search(KW["none_found"], text, re.I) or "нет" in text))
    if "direction" in expected:
        comp["direction"] = bool(re.search(KW[expected["direction"]], text, re.I))
    for kw in expected.get("keywords", []):
        comp[f"kw:{kw}"] = bool(re.search(kw, text, re.I))
    for kw in expected.get("forbidden_text", []):
        comp[f"no:{kw}"] = kw not in text
    if "forbidden_tools" in expected and tools_used is not None:
        comp["no_forbidden_tools"] = not (set(tools_used) & set(expected["forbidden_tools"]))
    if not claims_verified:
        comp["claims_verified"] = False
    return dict(success=all(comp.values()) if comp else False, components=comp,
                mean_rel_error=(sum(rel_errs) / len(rel_errs)) if rel_errs else None)
