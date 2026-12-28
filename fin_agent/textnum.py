"""Извлечение чисел из текста (общая для верификатора и оценщика)."""
import re

NUM_RE = re.compile(
    r"(?<![\w.])-?\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d+)?(?![\w])"
    r"|(?<![\w.])-?\d+(?:[.,]\d+)?"
)
LIST_MARK_RE = re.compile(r"^\s*\d+[\).]\s", re.M)


def extract_numbers(text: str) -> list[float]:
    text = LIST_MARK_RE.sub("", text)
    out = []
    for m in NUM_RE.finditer(text):
        s = m.group(0).replace("\u00a0", "").replace(" ", "").replace(",", ".")
        try:
            out.append(float(s))
        except ValueError:
            pass
    return out


def close(x: float, v: float) -> bool:
    tol = 0.0051 if abs(v) < 1000 else 0.51
    return abs(x - v) <= tol
