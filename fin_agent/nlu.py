"""Разбор текста задания (общий для режима A и офлайн-политики)."""
from __future__ import annotations
import re
from dataclasses import dataclass, field

METRIC_PATTERNS = [
    ("roe", r"рентабельност\w*\s+собственного\s+капитала|\bROE\b"),
    ("roa", r"рентабельност\w*\s+активов|\bROA\b"),
    ("ocf_margin", r"рентабельност\w*\s+по\s+денежному\s+потоку"),
    ("net_margin", r"рентабельност\w*\s+продаж|чист\w*\s+маржинальност|чист\w*\s+маржа"),
    ("ocf_to_ni", r"денежн\w*\s+поток\w*\s+к\s+(?:чист\w*\s+)?прибыл|качество\s+прибыли"),
    ("debt_to_equity", r"финансов\w*\s+рычаг|обязательств\w*\s+к\s+собственному"),
    ("debt_ratio", r"дол(?:я|ю|ей)\s+обязательств|долг\w*\s+нагрузк"),
    ("equity_ratio", r"автономи|дол(?:я|ю|ей)\s+собственного\s+капитала"),
    ("current_ratio", r"текущ\w*\s+ликвидност|ликвидност"),
]
FLAGS = dict(
    advice=r"стоит\s+ли\s+(?:инвестировать|покупать|купить|продавать)|\bкупить\b|\bпродать\b|инвестировать|инвестиционн\w+\s+рекоменд",
    quick=r"быстр\w+\s+ликвидност|срочн\w+\s+ликвидност|абсолютн\w+\s+ликвидност",
    trend=r"динамик|тренд|с\s+20\d\d\s+по\s+20\d\d|20\d\d\s*[–-]\s*20\d\d",
    contradiction=r"противореч|расхожд|прибыл\w*\s+рос\w*.*денежн",
    balance=r"баланс",
    rank_max=r"наибольш|максимальн|самой\s+высок|наилучш|лидер",
    rank_min=r"наименьш|минимальн|самой\s+низк|наихудш",
    all_companies=r"пяти\s+компаний|всех\s+компаний|все\s+компании|среди\s+(?:всех\s+)?компаний",
    compare=r"сравните|сравнение",
    profile=r"финансов\w*\s+профиль|комплексн",
)


@dataclass
class Intent:
    dataset: str = "base"
    companies: list = field(default_factory=list)
    years: list = field(default_factory=list)
    metrics: list = field(default_factory=list)
    flags: dict = field(default_factory=dict)

    def f(self, name):
        return self.flags.get(name, False)


def parse_goal(text: str) -> Intent:
    it = Intent()
    m = re.search(r"Набор данных:\s*([\w\-]+)", text)
    if m:
        it.dataset = m.group(1)
    body = re.sub(r"Набор данных:\s*[\w\-]+\.?", "", text)
    for c in re.findall(r"\b[Ff]\d{2}\b", body):
        c = c.upper()
        if c not in it.companies:
            it.companies.append(c)
    it.years = sorted({int(y) for y in re.findall(r"\b(20\d{2})\b", body)})
    it.flags = {k: bool(re.search(p, body, re.I)) for k, p in FLAGS.items()}
    if it.f("quick"):
        it.flags["quick"] = True
    found = []
    spans = []
    for name, pat in METRIC_PATTERNS:
        for mm in re.finditer(pat, body, re.I):
            if any(mm.start() < e and mm.end() > s for s, e in spans):
                continue
            found.append((mm.start(), name)); spans.append((mm.start(), mm.end()))
    for _, name in sorted(found):
        if name not in it.metrics:
            it.metrics.append(name)
    if it.f("profile") and not it.metrics:
        it.metrics = ["current_ratio", "debt_ratio", "net_margin"]
    if (it.f("rank_max") or it.f("rank_min")) and not it.companies:
        it.flags["all_companies"] = True
    return it
