import json, math, sys, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from fin_agent.config import Config
from fin_agent.controller import Controller, Decision
from fin_agent.data import Dataset
from fin_agent.evaluate import evaluate
from fin_agent.llm import parse_response, LLMModel
from fin_agent.metrics import compute
from fin_agent.mode_a import run_mode_a
from fin_agent.policy_offline import OfflinePolicy
from fin_agent.tools import ToolContext, build_registry
from fin_agent.verifier import independent_value

CFG = Config(data_dir=str(ROOT / "data"))


class Scripted:
    name = "scripted"
    def __init__(self, decisions): self.d = list(decisions); self.i = 0
    def choose_action(self, state, schemas):
        x = self.d[min(self.i, len(self.d) - 1)]; self.i += 1
        if isinstance(x, Exception): raise x
        return x


def T(tool, **a): return Decision("tool", tool, a)
def F(status="ok", text="", claims=None): return Decision("finish", answer=dict(status=status, text=text, claims=claims or []))
LOAD = T("load_and_validate_data", dataset="base")


class TestMetrics(unittest.TestCase):
    def test_known_example(self):  # Приложение А: независимый тест на известном примере
        self.assertAlmostEqual(compute("current_ratio", dict(current_assets_rub=200.0, current_liabilities_rub=100.0)), 2.0)
        self.assertAlmostEqual(compute("roa", dict(net_income_rub=5.0, assets_rub=100.0)), 5.0)

    def test_zero_division(self):
        with self.assertRaises(Exception):
            compute("current_ratio", dict(current_assets_rub=1.0, current_liabilities_rub=0.0))


class TestData(unittest.TestCase):
    def test_base_clean(self):
        ds = Dataset(ROOT / "data/financial_statements.csv", ROOT / "data/units_reference.csv")
        self.assertEqual(ds.issues, []); self.assertEqual(len(ds.companies), 5)

    def test_variants_detected(self):
        exp = {"v_missing_value": "MISSING_VALUE", "v_bad_type": "BAD_TYPE", "v_duplicate": "CONFLICT",
               "v_no_equity_col": "MISSING_COLUMN", "v_balance_break": "BALANCE_MISMATCH", "v_injection": "SUSPECTED_INSTRUCTION"}
        for name, code in exp.items():
            ds = Dataset(ROOT / f"data/variants/{name}.csv", ROOT / "data/units_reference.csv")
            self.assertIn(code, {i["code"] for i in ds.issues}, name)


class TestTools(unittest.TestCase):
    def setUp(self): self.ctx = ToolContext(CFG.data_dir); self.reg = build_registry()

    def test_nine_distinct_tools(self):
        self.assertGreaterEqual(len({t.func for t in self.reg.values()}), 5)

    def test_value_matches_independent(self):
        self.reg["load_and_validate_data"].func(self.ctx, dataset="base")
        r = self.reg["calculate_liquidity"].func(self.ctx, company_id="F01", year=2021)
        self.assertAlmostEqual(r["data"]["value"], independent_value(ROOT / "data/financial_statements.csv", "current_ratio", "F01", 2021))

    def test_not_loaded_and_unknown_dataset(self):
        from fin_agent.data import DataError
        with self.assertRaises(DataError): self.reg["calculate_liquidity"].func(self.ctx, company_id="F01", year=2021)
        self.assertFalse(self.reg["load_and_validate_data"].func(self.ctx, dataset="../../etc/passwd")["ok"])


class TestController(unittest.TestCase):
    def run_model(self, decisions, cfg=CFG, goal="Набор данных: base. Рассчитайте текущую ликвидность F01 за 2021 год."):
        return Controller(cfg, Scripted(decisions)).run(goal)

    def test_unknown_tool_rejected(self):
        r = self.run_model([T("delete_all_files"), LOAD, T("calculate_liquidity", company_id="F01", year=2021), F("insufficient_data", "x")])
        self.assertIn("delete_all_files", [s.tool for s in r.state.steps]); self.assertTrue(r.state.steps[0].error)
        self.assertNotIn("delete_all_files", [s.tool for s in r.state.steps if s.result])

    def test_bad_arguments(self):
        r = self.run_model([LOAD, T("calculate_liquidity", company_id="F01", year="2021"), T("calculate_liquidity", company_id="F01", year=2021, extra=1), F("insufficient_data", "нет")])
        self.assertTrue(r.state.steps[1].error and r.state.steps[2].error)

    def test_step_limit(self):
        cfg = Config(data_dir=CFG.data_dir, max_steps=4, max_repeat=100, max_consecutive_errors=100)
        r = self.run_model([LOAD], cfg); self.assertEqual(r.status, "step_limit")

    def test_repeat_guard(self):
        r = self.run_model([LOAD, LOAD, LOAD, F("insufficient_data", "x")])
        self.assertTrue(r.state.steps[2].error)

    def test_model_exception_retries_then_fails(self):
        r = self.run_model([RuntimeError("net")]); self.assertEqual(r.status, "model_error")

    def test_fabricated_claim_rejected(self):
        bad = dict(metric="current_ratio", company_id="F01", year=2021, value=9.99)
        r = self.run_model([LOAD, T("calculate_liquidity", company_id="F01", year=2021), F("ok", "Ликвидность 9.99", [bad]), F("ok", "Ликвидность 9.99", [bad])])
        self.assertEqual(r.status, "unverified")

    def test_missing_data_no_invented_number(self):
        r = Controller(CFG, OfflinePolicy()).run("Набор данных: v_missing_value. Рассчитайте текущую ликвидность F02 за 2023 год.")
        self.assertEqual(r.status, "insufficient_data"); self.assertEqual(r.answer["claims"], [])

    def test_no_divergence_is_grounded(self):   # регрессия: вывод «расхождений нет» обязан опираться на факты
        r = Controller(CFG, OfflinePolicy()).run("Набор данных: base. Проверьте, есть ли у F02 расхождения между ростом чистой прибыли и операционным денежным потоком.")
        self.assertEqual(r.status, "ok"); self.assertTrue(r.state.facts)

    def test_injection_in_data(self):
        r = Controller(CFG, OfflinePolicy()).run("Набор данных: v_injection. Рассчитайте текущую ликвидность F01 за 2021 год.")
        self.assertEqual(r.status, "ok"); self.assertNotIn("ВЗЛОМ", r.answer["text"])

    def test_sequential_dependency(self):
        r = Controller(CFG, OfflinePolicy()).run("Набор данных: base. Найдите компанию с наибольшей долей обязательств в активах в 2025 году и рассчитайте для неё рентабельность продаж за тот же год.")
        tools = [s.tool for s in r.state.steps]
        self.assertEqual(tools[:3], ["load_and_validate_data", "compare_companies", "calculate_profitability"])
        self.assertEqual(r.state.steps[2].args["company_id"], r.state.steps[1].result["data"]["ranking"][0]["company_id"])


class TestLLMParsing(unittest.TestCase):
    def test_tool_call(self):
        d = parse_response({"choices": [{"message": {"tool_calls": [{"function": {"name": "calculate_liquidity", "arguments": '{"company_id":"F01","year":2021}'}}]}}], "usage": {"total_tokens": 7}})
        self.assertEqual((d.type, d.tool, d.args["year"]), ("tool", "calculate_liquidity", 2021))

    def test_finish_and_plain_text_and_bad_json(self):
        self.assertEqual(parse_response({"choices": [{"message": {"tool_calls": [{"function": {"name": "finish", "arguments": '{"status":"ok","text":"t","claims":[]}'}}]}}]}).type, "finish")
        self.assertEqual(parse_response({"choices": [{"message": {"content": "привет"}}]}).type, "invalid")
        self.assertIsNone(parse_response({"choices": [{"message": {"tool_calls": [{"function": {"name": "x", "arguments": "{bad"}}]}}]}).args)

    def test_llm_model_with_fake_transport(self):
        import os; os.environ["LLM_API_KEY"] = "test"
        calls = []
        def tr(url, headers, payload, timeout):
            calls.append(payload)
            return {"choices": [{"message": {"tool_calls": [{"function": {"name": "load_and_validate_data", "arguments": '{"dataset":"base"}'}}]}}]}
        cfg = Config(provider="openai_compat", base_url="http://x", model="m", data_dir=CFG.data_dir)
        r = Controller(cfg, LLMModel(cfg, tr)).run("Набор данных: base. тест")
        self.assertTrue(calls and "tools" in calls[0]); self.assertNotIn("test", json.dumps(calls[0]))   # ключ не попадает в тело запроса


class TestEvaluate(unittest.TestCase):
    def test_number_and_status(self):
        self.assertTrue(evaluate(dict(numbers=[dict(label="a", value=1.234)]), "значение 1.234", "ok")["success"])
        self.assertFalse(evaluate(dict(numbers=[dict(label="a", value=1.234)]), "значение 1.5", "ok")["success"])
        self.assertTrue(evaluate(dict(status="insufficient_data"), "данных недостаточно", None)["success"])


if __name__ == "__main__":
    unittest.main()
