"""Прогон сценариев в режимах A/B/C. Пример:
  python -m scripts.run_experiments --suite scenarios_30 --modes A,C --repeats 3 --tag offline
Для реальной модели: --config config.json (provider=openai_compat) и переменная окружения с ключом."""
import argparse, csv, json, statistics, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from fin_agent.config import load_config
from fin_agent.controller import Controller
from fin_agent.evaluate import evaluate
from fin_agent.llm import LLMModel, run_mode_b
from fin_agent.mode_a import run_mode_a
from fin_agent.policy_offline import OfflinePolicy


def goal_of(s):
    return f"Набор данных: {s['dataset']}. {s['prompt']}"


def dataset_path(cfg, name):
    return Path(cfg.data_dir) / ("financial_statements.csv" if name == "base" else f"variants/{name}.csv")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", default="scenarios_30")
    ap.add_argument("--modes", default="A,B,C")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--tag", default="offline")
    ap.add_argument("--config", default=None)
    a = ap.parse_args()
    cfg = load_config(a.config)
    scen = json.loads((ROOT / "scenarios" / f"{a.suite}.json").read_text(encoding="utf-8"))
    out_dir = ROOT / "results" / a.tag / a.suite
    out_dir.mkdir(parents=True, exist_ok=True)
    live = cfg.provider == "openai_compat"
    rows, details = [], []
    for s in scen:
        for mode in a.modes.split(","):
            reps = a.repeats if (mode == "A" or not live or mode == "C") else a.repeats
            times, last = [], None
            for rep in range(reps if mode != "B" or live else 1):
                if mode == "B" and not live:
                    break
                t0 = time.monotonic()
                try:
                    if mode == "A":
                        r = run_mode_a(goal_of(s), cfg)
                        status, text, claims_ok, tools, calls, mcalls, tok, errs, final = r["status"], r["text"], True, r["tool_calls"], r["tool_calls"], 0, 0, 0, r["status"]
                        tools_used = []
                    elif mode == "B":
                        ds_text = dataset_path(cfg, s["dataset"]).read_text(encoding="utf-8-sig")
                        r = run_mode_b(goal_of(s), ds_text, cfg)
                        status, text, claims_ok, calls, mcalls = None, r["text"], True, 0, 1
                        tok, errs, final, tools_used = int(r["usage"].get("total_tokens", 0)), 0, "answered", []
                    else:
                        model = LLMModel(cfg) if live else OfflinePolicy()
                        logp = ROOT / "logs" / a.tag / a.suite / f"{s['id']}_rep{rep}.jsonl"
                        rr = Controller(cfg, model, logp).run(goal_of(s), s["id"])
                        ans = rr.answer or {}
                        status, text = ans.get("status"), ans.get("text", "")
                        claims_ok = not rr.issues
                        calls, mcalls, tok, errs, final, tools_used = rr.tool_calls, rr.model_calls, rr.tokens, rr.tool_errors, rr.status, rr.tools_used
                        if rr.status in ("unverified", "step_limit", "timeout", "model_error", "budget"):
                            status = rr.status
                except Exception as e:
                    status, text, claims_ok, calls, mcalls, tok, errs, final, tools_used = "exception", f"{type(e).__name__}: {e}", False, 0, 0, 0, 1, "exception", []
                dt = time.monotonic() - t0
                times.append(dt)
                ev = evaluate(s["expected"], text, status, claims_ok, tools_used)
                last = dict(id=s["id"], category=s["category"], mode=mode, rep=rep, success=int(ev["success"]), final_status=final, answer_status=status,
                            rel_error=ev["mean_rel_error"], time_s=round(dt, 5), tool_calls=calls, model_calls=mcalls, tokens=tok, errors=errs,
                            failed_components=";".join(k for k, v in ev["components"].items() if not v), tools=">".join(tools_used))
                rows.append(last)
                details.append(dict(last, prompt=s["prompt"], dataset=s["dataset"], answer_text=text))
            if mode == "B" and not live:
                rows.append(dict(id=s["id"], category=s["category"], mode="B", rep=0, success="", final_status="not_run", answer_status="", rel_error="",
                                 time_s="", tool_calls="", model_calls="", tokens="", errors="", failed_components="", tools=""))
    with open(out_dir / "results.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    (out_dir / "details.jsonl").write_text("\n".join(json.dumps(d, ensure_ascii=False) for d in details), encoding="utf-8")
    (out_dir / "run_config.json").write_text(json.dumps(dict(cfg.public(), suite=a.suite, modes=a.modes, repeats=a.repeats,
                                                               note="offline_policy = правила, не LLM" if not live else "live LLM"), ensure_ascii=False, indent=1), encoding="utf-8")
    print("written", out_dir)


if __name__ == "__main__":
    main()
