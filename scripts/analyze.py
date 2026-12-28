"""Сводные метрики A/B/C, графики и аналитическая записка (по результатам работы агента)."""
import csv, json, statistics, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from fin_agent.config import Config
from fin_agent.controller import Controller
from fin_agent.policy_offline import OfflinePolicy
from fin_agent.tools import ToolContext, build_registry

TAG = sys.argv[1] if len(sys.argv) > 1 else "offline"
OUT = ROOT / "results" / TAG
CATS = ["типовой", "составной", "ошибка данных", "изменение условий"]


def read(suite):
    p = OUT / suite / "results.csv"
    return list(csv.DictReader(open(p, encoding="utf-8-sig"))) if p.exists() else []


def summarize(rows):
    res = {}
    for mode in "ABC":
        r = [x for x in rows if x["mode"] == mode]
        if not r or r[0]["final_status"] == "not_run":
            res[mode] = None; continue
        first = [x for x in r if x["rep"] == "0"]
        ok = lambda xs: 100.0 * sum(int(x["success"]) for x in xs) / len(xs) if xs else None
        errs = [float(x["rel_error"]) for x in r if x["rel_error"] not in ("", None)]
        by_id = {}
        for x in r: by_id.setdefault(x["id"], []).append(x)
        med_t = statistics.median(statistics.median(float(y["time_s"]) for y in v) for v in by_id.values())
        res[mode] = dict(
            n=len(first), success=ok(first), by_cat={c: ok([x for x in first if x["category"] == c]) for c in CATS if any(x["category"] == c for x in first)},
            robust=ok([x for x in first if x["category"] in ("ошибка данных", "изменение условий")]),
            mean_rel_error=statistics.mean(errs) if errs else None, median_time_s=med_t,
            median_model_calls=statistics.median(float(x["model_calls"]) for x in first),
            median_tool_calls=statistics.median(float(x["tool_calls"]) for x in first),
            tokens=sum(int(x["tokens"] or 0) for x in r),
            reliability=dict(exceptions=sum(x["final_status"] == "exception" for x in r),
                             step_limit=sum(x["final_status"] == "step_limit" for x in r),
                             timeout=sum(x["final_status"] == "timeout" for x in r),
                             unverified=sum(x["final_status"] == "unverified" for x in r),
                             model_error=sum(x["final_status"] == "model_error" for x in r)),
            stable=all(len({y["success"] for y in v}) == 1 for v in by_id.values()))
    return res


summary = {s: summarize(read(s)) for s in ["scenarios_30", "provided_30", "probe_6"]}
(OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

# --- график 1: успех по категориям ---
s = summary["scenarios_30"]
fig, ax = plt.subplots(figsize=(7, 3.6))
w = 0.38
for i, (m, col) in enumerate([("A", "#4C72B0"), ("C", "#DD8452")]):
    ax.bar([j + (i - 0.5) * w for j in range(4)], [s[m]["by_cat"].get(c, 0) for c in CATS], w, label={"A": "A: алгоритм", "C": "C: агент (офлайн-политика)"}[m], color=col)
ax.set_xticks(range(4)); ax.set_xticklabels(CATS, fontsize=8); ax.set_ylim(0, 110); ax.set_ylabel("Доля успешных, %"); ax.legend(fontsize=8, loc="lower right")
ax.set_title("30 сценариев: доля успешных по категориям (режим B не выполнялся)", fontsize=9)
fig.tight_layout(); fig.savefig(OUT / "chart_success.png", dpi=150); plt.close(fig)

# --- график 2: набор + зонд ---
fig, ax = plt.subplots(figsize=(7, 3.2))
labels = ["Наш набор\n(30)", "Набор преподавателя\n(30)", "Зонд перефразировок\n(6)"]
for i, (m, col) in enumerate([("A", "#4C72B0"), ("C", "#DD8452")]):
    vals = [summary[k][m]["success"] if summary[k][m] else 0 for k in ("scenarios_30", "provided_30", "probe_6")]
    ax.bar([j + (i - 0.5) * w for j in range(3)], vals, w, label=m, color=col)
ax.set_xticks(range(3)); ax.set_xticklabels(labels, fontsize=8); ax.set_ylim(0, 110); ax.set_ylabel("Успех, %"); ax.legend(fontsize=8)
ax.set_title("Устойчивость к формулировкам: правила разбора ломаются на перефразировках", fontsize=9)
fig.tight_layout(); fig.savefig(OUT / "chart_probe.png", dpi=150); plt.close(fig)

# --- аналитическая записка: запросы выполняет агент (контроллер + политика), данные — только из инструментов ---
cfg = Config(data_dir=str(ROOT / "data"))
def ask(goal):
    r = Controller(cfg, OfflinePolicy()).run(goal, "note")
    return r
note = []
r1 = ask("Набор данных: base. Сравните динамику текущей ликвидности компаний F01, F02 и F03 за 2021–2025 годы и укажите источник каждого показателя.")
r2 = ask("Набор данных: v_contradiction. Обнаружьте противоречие между ростом прибыли и операционным денежным потоком у F02.")
r3 = ask("Набор данных: base. Обнаружьте противоречие между ростом прибыли и операционным денежным потоком у F03.")
r4 = ask("Набор данных: v_no_equity_col. Рассчитайте финансовый рычаг F02 за 2023 год.")
reg, ctx = build_registry(), ToolContext(cfg.data_dir)
reg["load_and_validate_data"].func(ctx, dataset="base")
table = {}
for c in ["F01", "F02", "F03", "F04", "F05"]:
    table[c] = {}
    for m, t in [("current_ratio", "calculate_liquidity"), ("debt_ratio", "calculate_leverage"), ("net_margin", "calculate_profitability"), ("roe", "calculate_profitability")]:
        d = reg["get_trend"].func(ctx, m, c, 2021, 2025)["data"]
        table[c][m] = [s_["value"] for s_ in d["series"]]
fig, axes = plt.subplots(1, 2, figsize=(9, 3.4))
for c in ["F01", "F02", "F03"]:
    axes[0].plot(range(2021, 2026), table[c]["current_ratio"], marker="o", label=c)
for c in ["F01", "F02", "F03", "F04", "F05"]:
    axes[1].plot(range(2021, 2026), table[c]["debt_ratio"], marker="o", label=c)
axes[0].set_title("Текущая ликвидность, коэф.", fontsize=9); axes[1].set_title("Доля обязательств в активах, коэф.", fontsize=9)
for a_ in axes: a_.set_xticks(range(2021, 2026)); a_.legend(fontsize=7); a_.grid(alpha=.3)
fig.tight_layout(); fig.savefig(OUT / "chart_dynamics.png", dpi=150); plt.close(fig)
data = dict(r1=r1.answer["text"], r2=r2.answer["text"], r3=r3.answer["text"], r4=r4.answer["text"],
            statuses=[r.status for r in (r1, r2, r3, r4)], table=table)
(OUT / "analytic_note.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps({k: (v and {kk: vv for kk, vv in v.items() if kk in ("n", "success", "robust", "median_time_s")}) for k, v in summary["scenarios_30"].items()}, ensure_ascii=False))
print(data["statuses"]); print(data["r2"]); print(data["r4"])
