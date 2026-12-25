import contextlib
import io
import json
import unittest

import pricelift as pl


def arm(users, buyers, price=10.0, fee=0.1, refund=0.0):
    return pl.make_arm(users, buyers, price, fee, refund)


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = pl.main(argv)
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 2
    return code, out.getvalue(), err.getvalue()


class PriceLiftTest(unittest.TestCase):
    def test_arm_metrics_fee_refund_and_validation(self):
        a = arm(1000, 100, 10.0, 0.1, 0.0)
        self.assertAlmostEqual(a.conversion, 0.1)
        self.assertAlmostEqual(a.net_per_buyer, 9.0)
        self.assertAlmostEqual(a.nrpu, 0.9)
        self.assertAlmostEqual(a.var_mean, 0.1 * 0.9 * 81 / 999)
        b = arm(1000, 100, 10.0, 0.3, 0.1)
        self.assertAlmostEqual(b.net_per_buyer, 6.3)
        self.assertAlmostEqual(b.nrpu, 0.63)
        for kwargs in (
            {"users": 1, "buyers": 0},
            {"users": 10, "buyers": 11},
            {"users": 10, "buyers": 1, "price": 0},
            {"users": 10, "buyers": 1, "fee": 1.0},
            {"users": 10, "buyers": 1, "fee": -0.1},
            {"users": 10, "buyers": 1, "refund": 1.0},
            {"users": True, "buyers": 1},
            {"users": 10, "buyers": -1},
        ):
            with self.assertRaises(pl.InputError, msg=kwargs):
                arm(**kwargs)

    def test_readme_example_is_hold(self):
        old = arm(4000, 320, 6.99, 0.15)
        new = arm(4100, 290, 8.99, 0.15)
        r = pl.test_arms(old, new)
        c = r["comparison"]
        self.assertEqual(r["decision"], "HOLD")
        exp_old = 320 / 4000 * 6.99 * 0.85
        exp_new = 290 / 4100 * 8.99 * 0.85
        self.assertAlmostEqual(old.nrpu, exp_old, places=9)
        self.assertAlmostEqual(new.nrpu, exp_new, places=9)
        self.assertAlmostEqual(c["nrpu_diff"], exp_new - exp_old, places=9)
        self.assertAlmostEqual(
            c["nrpu_rel_diff"], (exp_new - exp_old) / exp_old, places=9
        )
        self.assertLess(c["ci_low"], 0.0)
        self.assertGreater(c["ci_high"], 0.0)
        self.assertAlmostEqual(c["ci_low"], -0.0129, places=4)
        self.assertAlmostEqual(c["ci_high"], 0.1432, places=4)
        self.assertAlmostEqual(c["p_value"], 0.1017, places=4)
        self.assertLess(c["conversion_diff"], 0)
        self.assertEqual(r["next"]["required_users_per_arm"], 9602)
        self.assertAlmostEqual(
            r["next"]["target_relative_lift"], (exp_new - exp_old) / exp_old, places=9
        )
        text = pl.format_test(r)
        self.assertIn("HOLD", text)
        self.assertIn("NRPU", text)
        self.assertIn("95% CI", text)
        self.assertIn("9,602", text)

    def test_clear_ship_and_rollback(self):
        ship = pl.test_arms(arm(1000, 100), arm(1000, 160))
        self.assertEqual(ship["decision"], "SHIP")
        self.assertGreater(ship["comparison"]["ci_low"], 0)
        self.assertLess(ship["comparison"]["p_value"], 0.001)
        self.assertAlmostEqual(ship["comparison"]["nrpu_rel_diff"], 0.6, places=6)
        roll = pl.test_arms(arm(2000, 200), arm(2000, 120))
        self.assertEqual(roll["decision"], "ROLLBACK")
        self.assertLess(roll["comparison"]["ci_high"], 0)
        self.assertLess(roll["comparison"]["nrpu_diff"], 0)
        # 方向相反时即使数值很大，仍按 NRPU 而不是转化率下结论
        self.assertLess(roll["comparison"]["conversion_diff"], 0)

    def test_min_users_forces_hold_even_when_ci_excludes_zero(self):
        sig = pl.test_arms(arm(50, 15), arm(50, 5), min_users=100)
        self.assertEqual(sig["decision"], "HOLD")
        self.assertLess(sig["comparison"]["ci_high"], 0)  # 统计上显著，但样本量规则优先
        self.assertIn("样本过小", sig["reason"])
        sig2 = pl.test_arms(arm(1000, 100), arm(1000, 160), min_users=5000)
        self.assertEqual(sig2["decision"], "HOLD")
        self.assertIn("样本过小", sig2["reason"])
        self.assertEqual(
            pl.test_arms(arm(1000, 100), arm(1000, 160), min_users=1000)["decision"],
            "SHIP",
        )

    def test_equal_arms_and_zero_buyers(self):
        eq = pl.test_arms(arm(500, 50), arm(500, 50))
        self.assertEqual(eq["decision"], "HOLD")
        self.assertEqual(eq["comparison"]["nrpu_diff"], 0.0)
        self.assertEqual(eq["comparison"]["p_value"], 1.0)
        self.assertLess(eq["comparison"]["ci_low"], 0)
        zero = pl.test_arms(arm(500, 0), arm(500, 0))
        self.assertEqual(zero["decision"], "HOLD")
        self.assertEqual(zero["comparison"]["p_value"], 1.0)
        self.assertIsNone(zero["comparison"]["nrpu_rel_diff"])
        self.assertIsNone(zero["next"]["required_users_per_arm"])

    def test_refund_can_flip_direction(self):
        old = arm(4000, 320, 6.99, 0.15, 0.02)
        new = arm(4100, 290, 8.99, 0.15, 0.15)
        r = pl.test_arms(old, new)
        self.assertLess(r["comparison"]["nrpu_diff"], 0)
        self.assertEqual(r["decision"], "HOLD")
        self.assertLess(new.conversion, old.conversion)
        # 同样价格下只改退款比例也会直接压低 NRPU
        self.assertLess(
            arm(100, 10, 10, 0.1, 0.5).nrpu, arm(100, 10, 10, 0.1, 0.0).nrpu
        )

    def test_alpha_and_parameter_validation(self):
        olds = arm(1000, 100)
        news = arm(1000, 160)
        c = {
            a: pl.test_arms(olds, news, alpha=a)["comparison"]
            for a in (0.05, 0.1, 0.01)
        }
        width = lambda d: d["ci_high"] - d["ci_low"]
        self.assertGreater(width(c[0.01]), width(c[0.05]))
        self.assertGreater(width(c[0.05]), width(c[0.1]))
        self.assertAlmostEqual(c[0.05]["ci_high"], 0.8044, places=3)
        for kwargs in (
            {"alpha": 0},
            {"alpha": 1},
            {"min_users": 1},
            {"mde_rel": -0.1},
            {"power": 0.0},
            {"power": 1.0},
        ):
            with self.assertRaises(pl.InputError, msg=kwargs):
                pl.test_arms(olds, news, **kwargs)

    def test_breakeven_price_increase(self):
        r = pl.breakeven(6.99, 8.99, 0.08, 0.15, 0.15, 0.0, 0.0)
        self.assertAlmostEqual(r["old_net_per_buyer"], 5.9415, places=6)
        self.assertAlmostEqual(r["new_net_per_buyer"], 7.6415, places=6)
        self.assertAlmostEqual(r["breakeven_conversion"], 0.062202, places=5)
        self.assertAlmostEqual(
            r["breakeven_conversion"] * r["new_net_per_buyer"], r["old_nrpu"], places=8
        )
        self.assertAlmostEqual(r["max_abs_conversion_drop"], 0.0177976, places=5)
        self.assertAlmostEqual(r["max_rel_conversion_drop"], 0.222469, places=4)
        self.assertTrue(r["feasible"])
        self.assertIn("新价格更高", r["note"])
        text = pl.format_breakeven(r)
        self.assertIn("保本", text)
        self.assertIn("6.22%", text)
        self.assertIn("22.25%", text)

    def test_breakeven_lower_price_and_infeasible(self):
        r = pl.breakeven(10, 8, 0.10, 0.1, 0.1)
        self.assertAlmostEqual(r["breakeven_conversion"], 0.125)
        self.assertLess(r["max_abs_conversion_drop"], 0)
        self.assertTrue(r["feasible"])
        self.assertIn("高于旧转化率", r["note"])
        bad = pl.breakeven(10, 2, 0.40, 0.0, 0.0)
        self.assertAlmostEqual(bad["breakeven_conversion"], 2.0)
        self.assertFalse(bad["feasible"])
        self.assertIn("即使 100% 转化", bad["note"])

    def test_breakeven_with_fees_refunds_and_validation(self):
        r = pl.breakeven(10, 12, 0.1, 0.1, 0.2, 0.05, 0.1)
        self.assertAlmostEqual(r["old_net_per_buyer"], 10 * 0.9 * 0.95)
        self.assertAlmostEqual(r["new_net_per_buyer"], 12 * 0.8 * 0.9)
        self.assertAlmostEqual(
            r["old_nrpu"], r["breakeven_conversion"] * r["new_net_per_buyer"], places=9
        )
        for args in (
            (0, 10, 0.1),
            (10, 0, 0.1),
            (10, 12, 0),
            (10, 12, 1.1),
            (10, 12, 0.1, 1.0),
            (10, 12, 0.1, 0.0, 0.0, 1.0),
        ):
            with self.assertRaises(pl.InputError, msg=args):
                pl.breakeven(*args)

    def test_sample_plan_reference_and_monotonicity(self):
        r = pl.sample_plan(0.08, 8.99, 0.15, 0.0, 0.10, 0.05, 0.8)
        self.assertEqual(r["required_users_per_arm"], 18053)
        self.assertEqual(r["required_total_users"], 36106)
        self.assertAlmostEqual(r["baseline_net_per_buyer"], 7.6415)
        self.assertAlmostEqual(r["baseline_nrpu"], 0.61132, places=5)
        self.assertAlmostEqual(r["absolute_nrpu_lift"], 0.061132, places=5)
        bigger_mde = pl.sample_plan(0.08, 8.99, 0.15, 0.0, 0.15, 0.05, 0.8)
        self.assertLess(
            bigger_mde["required_users_per_arm"], r["required_users_per_arm"]
        )
        higher_power = pl.sample_plan(0.08, 8.99, 0.15, 0.0, 0.10, 0.05, 0.9)
        self.assertGreater(
            higher_power["required_users_per_arm"], r["required_users_per_arm"]
        )
        looser_alpha = pl.sample_plan(0.08, 8.99, 0.15, 0.0, 0.10, 0.10, 0.8)
        self.assertLess(
            looser_alpha["required_users_per_arm"], r["required_users_per_arm"]
        )
        self.assertIn("18,053", pl.format_sample(r))

    def test_sample_plan_validation(self):
        for kwargs in (
            {"baseline_conv": 0},
            {"baseline_conv": 1},
            {"baseline_conv": -0.1},
            {"price": 0},
            {"mde_rel": 0},
            {"mde_rel": -1},
            {"fee": 1},
            {"refund": 1},
            {"alpha": 0},
            {"power": 1},
        ):
            base = {
                "baseline_conv": 0.08,
                "price": 9.99,
                "fee": 0.15,
                "refund": 0.0,
                "mde_rel": 0.1,
                "alpha": 0.05,
                "power": 0.8,
            }
            base.update(kwargs)
            with self.assertRaises(pl.InputError, msg=kwargs):
                pl.required_users_per_arm(**base)

    def test_cli_test_json_human_and_currency(self):
        argv = [
            "test",
            "--old-users",
            "4000",
            "--old-buyers",
            "320",
            "--old-price",
            "6.99",
            "--new-users",
            "4100",
            "--new-buyers",
            "290",
            "--new-price",
            "8.99",
            "--fee",
            "0.15",
        ]
        code, out, err = run_cli(argv + ["--json"])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["tool"], "pricelift")
        self.assertEqual(data["command"], "test")
        self.assertEqual(data["decision"], "HOLD")
        self.assertEqual(data["old"]["users"], 4000)
        self.assertEqual(data["thresholds"]["min_users_per_arm"], 100)
        self.assertTrue(data["assumptions"])
        self.assertEqual(
            json.dumps(data, sort_keys=True),
            json.dumps(json.loads(run_cli(argv + ["--json"])[1]), sort_keys=True),
        )
        code2, human, _ = run_cli(argv + ["--currency", "€"])
        self.assertEqual(code2, 0)
        self.assertIn("HOLD", human)
        self.assertIn("€", human)
        self.assertIn("边界:", human)

    def test_cli_breakeven_sample_and_overrides(self):
        code, out, _ = run_cli(
            [
                "breakeven",
                "--old-price",
                "6.99",
                "--new-price",
                "8.99",
                "--old-conv",
                "0.08",
                "--fee",
                "0.15",
                "--json",
            ]
        )
        self.assertEqual(code, 0)
        b = json.loads(out)
        self.assertEqual(b["command"], "breakeven")
        self.assertAlmostEqual(b["breakeven_conversion"], 0.062202, places=5)
        code, out, _ = run_cli(
            [
                "sample",
                "--conv",
                "0.08",
                "--price",
                "8.99",
                "--fee",
                "0.15",
                "--mde-rel",
                "0.10",
                "--json",
            ]
        )
        self.assertEqual(code, 0)
        s = json.loads(out)
        self.assertEqual(s["required_users_per_arm"], 18053)
        # 每臂单独的 fee/refund 覆盖 --fee/--refund；默认 min-users=100 仍允许 ship
        code, out, _ = run_cli(
            [
                "test",
                "--old-users",
                "1000",
                "--old-buyers",
                "100",
                "--old-price",
                "10",
                "--new-users",
                "1000",
                "--new-buyers",
                "160",
                "--new-price",
                "10",
                "--fee",
                "0.5",
                "--old-fee",
                "0.1",
                "--new-fee",
                "0.1",
                "--json",
            ]
        )
        self.assertEqual(code, 0)
        d = json.loads(out)
        self.assertEqual(d["decision"], "SHIP")
        self.assertAlmostEqual(d["old"]["fee"], 0.1)
        self.assertAlmostEqual(d["new"]["fee"], 0.1)

    def test_cli_invalid_inputs_return_2(self):
        cases = [
            [
                "test",
                "--old-users",
                "10",
                "--old-buyers",
                "11",
                "--old-price",
                "10",
                "--new-users",
                "10",
                "--new-buyers",
                "1",
                "--new-price",
                "10",
            ],
            [
                "test",
                "--old-users",
                "10",
                "--old-buyers",
                "1",
                "--old-price",
                "-1",
                "--new-users",
                "10",
                "--new-buyers",
                "1",
                "--new-price",
                "10",
            ],
            [
                "breakeven",
                "--old-price",
                "10",
                "--new-price",
                "12",
                "--old-conv",
                "0",
                "--json",
            ],
            ["sample", "--conv", "0.08", "--price", "10", "--mde-rel", "0", "--json"],
            [
                "test",
                "--old-users",
                "100",
                "--old-buyers",
                "10",
                "--old-price",
                "10",
                "--new-users",
                "100",
                "--new-buyers",
                "10",
                "--new-price",
                "10",
                "--min-users",
                "1",
            ],
        ]
        for argv in cases:
            code, out, err = run_cli(argv)
            self.assertEqual(code, 2, argv)
            self.assertIn("输入错误", err)
            self.assertEqual(out, "")
        # argparse 自身错误（缺子命令/缺必填参数）退出 2
        for argv in ([], ["breakeven", "--old-price", "1"]):
            code, _, _ = run_cli(argv)
            self.assertEqual(code, 2, argv)

    def test_format_functions_and_notes(self):
        ship = pl.test_arms(arm(1000, 100), arm(1000, 160))
        txt = pl.format_test(ship)
        self.assertIn("SHIP", txt)
        self.assertIn("下一步", txt)
        self.assertIn("不建模税费", txt)
        b = pl.breakeven(10, 12, 0.1)
        self.assertIn("可行", pl.format_breakeven(b))
        s = pl.sample_plan(0.08, 9.99, 0.15)
        self.assertIn("正态近似", pl.format_sample(s))


if __name__ == "__main__":
    unittest.main()
