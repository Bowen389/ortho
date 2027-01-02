"""Unit tests for ORTHO-v2 five orthogonal engines, opening verifier, and report persistence."""
from __future__ import annotations

import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engines
import feed
import opening
import ortho
import report


def _empty_plan(day: str, nxt: str | None = "2026-12-22") -> dict:
    groups = {k: engines.group(k, True, "测试", []) for k in engines.SPECS}
    groups["fore"]["sealed_universe"] = {}
    return report.make_plan(day, nxt, groups)


class TestOrtho(unittest.TestCase):
    def test_exact_tick_price_bands(self):
        self.assertEqual(set(engines.SPECS.keys()), {"rebound_v2", "g3", "b2", "rl", "fore"})
        self.assertEqual(engines.price_band("rl", 10.00), (970, 1070))
        self.assertEqual(engines.price_band("g3", 5.57), (502, 612))
        self.assertEqual(engines.price_band("b2", 5.70), (542, 581))
        self.assertEqual(engines.price_band("b2", 10.00), (950, 1020))
        self.assertEqual(engines.price_band("fore", 10.00, "C"), (950, 969))
        self.assertEqual(engines.price_band("fore", 10.00, "C_exp"), (950, 979))
        self.assertEqual(engines.price_band("fore", 10.00, "M2"), (980, 990))
        self.assertEqual(engines.price_band("rebound_v2", 10.00, "Arm1"), (950, 1060))
        self.assertEqual(engines.price_band("rebound_v2", 10.00, "V6"), (950, 1099))

    def test_open_verifier_rebound_v2_dumbbell_and_industry_dedup(self):
        plan = _empty_plan("2026-12-21", "2026-12-22")
        # Stock A: Arm1 post_score=50 -> [-5%,-2%) gets +20 => 70 (>=65 PASS); [0%,+2%) gets +0 => 50 (FAIL flat-open valley!)
        a = engines.candidate(
            "rebound_v2", "600001", "甲", 10.00, "Arm1",
            tier="Arm1", post_score=50, in_arm1=True, in_arm2=False, industry="C39", amt_yi=12.0,
        )
        # Stock B: Same industry C39, lower score -> deduped out!
        b = engines.candidate(
            "rebound_v2", "600002", "乙", 10.00, "Arm1",
            tier="Arm1", post_score=45, in_arm1=True, in_arm2=False, industry="C39", amt_yi=8.0,
        )
        # Stock C: Arm2 V6 oversold, different industry -> open +1% passes via V6 even though in [0,+2%)!
        c = engines.candidate(
            "rebound_v2", "600003", "丙", 10.00, "V6",
            tier="V6", post_score=0, in_arm1=False, in_arm2=True, industry="C38", amt_yi=4.0,
        )
        plan["strategies"]["rebound_v2"] = engines.group("rebound_v2", True, "ok", [a, b, c])

        # Scenario 1: A opens -3% (70pt PASS), B opens -3% (65pt same ind C39 DEDUP), C opens +1% (V6 PASS)
        q1 = {
            "600001": dict(name="甲", pc=1000, open=970, cup=1100, cdn=900),
            "600002": dict(name="乙", pc=1000, open=970, cup=1100, cdn=900),
            "600003": dict(name="丙", pc=1000, open=1010, cup=1100, cdn=900),
        }
        r1 = opening.evaluate_open(plan, q1)
        self.assertEqual([x["code"] for x in r1["strategies"]["rebound_v2"]["triggered"]], ["600001", "600003"])

        # Scenario 2: A opens +1% (flat-open valley => 50 < 65 REJECTED!), B opens -3% (65 PASS), C opens -6% (V6 nuclear open REJECTED)
        q2 = {
            "600001": dict(name="甲", pc=1000, open=1010, cup=1100, cdn=900),
            "600002": dict(name="乙", pc=1000, open=970, cup=1100, cdn=900),
            "600003": dict(name="丙", pc=1000, open=940, cup=1100, cdn=900),
        }
        r2 = opening.evaluate_open(plan, q2)
        self.assertEqual([x["code"] for x in r2["strategies"]["rebound_v2"]["triggered"]], ["600002"])
        st_a = next(row["status"] for row in r2["strategies"]["rebound_v2"]["rows"] if row["code"] == "600001")
        self.assertIn("平开谷", st_a)

    def test_schedule_and_calendar(self):
        f = lambda h: dt.datetime(2026, 12, 19, h, tzinfo=feed.CN)
        self.assertEqual(feed.anchor(f(8)), "2026-12-18")
        self.assertEqual(feed.anchor(f(18)), "2026-12-19")
        self.assertEqual(feed.calendar("2026-12-19"), (False, None))
        cal = {"2026-12-18": True, "2026-12-19": False, "2026-12-20": False, "2026-12-21": True}
        with patch.object(feed, "month", return_value=cal):
            self.assertEqual(feed.calendar("2026-12-18"), (True, "2026-12-21"))

    def test_overlaps_and_pending_exclusion(self):
        plan = _empty_plan("2026-12-21")
        row_g3 = engines.candidate("g3", "002212", "天融信", 7.55, "A池")
        row_rb2 = engines.candidate("rebound_v2", "002212", "天融信", 7.55, "Arm1", tier="Arm1")
        row_rl = engines.candidate("rl", "600030", "样本", 10.00, "3连板")
        groups = plan["strategies"]
        groups["g3"] = engines.group("g3", True, "ok", [row_g3])
        groups["rebound_v2"] = engines.group("rebound_v2", True, "ok", [row_rb2])
        groups["rl"] = engines.group("rl", True, "ok", [row_rl], missing=["600030"])
        p = report.make_plan("2026-12-21", "2026-12-22", groups)
        self.assertFalse(p["complete"])
        self.assertEqual(p["distinct"], 1)
        self.assertEqual(p["overlaps"]["002212"]["engines"], ["Rebound-S+ v2", "G3 单独运行"])

    def test_open_verifier_fore_c_priority_and_m2_peers(self):
        plan = _empty_plan("2026-12-21", "2026-12-22")
        c_item = engines.candidate("fore", "600001", "甲", 10.00, "C", tier="C", sub_module="C", amount=200_000_000)
        m2_item = engines.candidate(
            "fore", "600002", "乙", 10.00, "M2", tier="M2", sub_module="M2",
            amount=500_000_000, industry="C38", industry_peers=["600010", "600011"],
        )
        plan["strategies"]["fore"] = engines.group(
            "fore", True, "ok", [c_item, m2_item],
            sealed_universe={
                "600001": dict(close=10.0, close_cents=1000, name="甲"),
                "600002": dict(close=10.0, close_cents=1000, name="乙"),
                "600010": dict(close=10.0, close_cents=1000, name="伴1"),
                "600011": dict(close=10.0, close_cents=1000, name="伴2"),
            },
        )
        # Case 1: Both C and M2 in band -> C wins exclusively
        q1 = {
            "600001": dict(name="甲", pc=1000, open=960, cup=1100, cdn=900),
            "600002": dict(name="乙", pc=1000, open=985, cup=1100, cdn=900),
            "600010": dict(name="伴1", pc=1000, open=1010, cup=1100, cdn=900),
            "600011": dict(name="伴2", pc=1000, open=1020, cup=1100, cdn=900),
        }
        r1 = opening.evaluate_open(plan, q1)
        self.assertEqual([x["code"] for x in r1["strategies"]["fore"]["triggered"]], ["600001"])

        # Case 2: C out of band, M2 peers positive -> M2 triggers
        q2 = dict(q1)
        q2["600001"] = dict(name="甲", pc=1000, open=1010, cup=1100, cdn=900)
        r2 = opening.evaluate_open(plan, q2)
        self.assertEqual([x["code"] for x in r2["strategies"]["fore"]["triggered"]], ["600002"])

        # Case 3: M2 peers median <= 0 -> M2 rejected
        q3 = dict(q2)
        q3["600010"] = dict(name="伴1", pc=1000, open=990, cup=1100, cdn=900)
        q3["600011"] = dict(name="伴2", pc=1000, open=995, cup=1100, cdn=900)
        r3 = opening.evaluate_open(plan, q3)
        self.assertEqual(r3["strategies"]["fore"]["triggered"], [])

    def test_open_quote_staleness_rejected(self):
        fields = [""] * 52
        fields[1:6] = ["样本", "600001", "10", "10", "9.60"]
        fields[47:49] = ["11.00", "9.00"]
        for stamp, ok in [("20261222092458", False), ("20261221093200", False), ("20261222093200", True)]:
            fields[30] = stamp
            payload = ("~".join(fields)).encode("gbk")
            with patch.object(feed, "get", return_value=payload):
                if ok:
                    q = feed.opening({"600001"}, "2026-12-22")
                    self.assertEqual(q["600001"]["open"], 960)
                else:
                    with self.assertRaises(ValueError):
                        feed.opening({"600001"}, "2026-12-22")

    def test_persistence_idempotence_and_no_rollback(self):
        with tempfile.TemporaryDirectory() as tmp, patch("builtins.print"):
            out = Path(tmp)
            p1 = _empty_plan("2026-12-18", "2026-12-21")
            self.assertTrue(report.save_plan(p1, out))
            self.assertTrue(report.intact(out / "2026-12-18.json", "2026-12-18"))
            self.assertFalse(report.save_plan(dict(p1, complete=False), out))
            self.assertTrue(report.save_plan(_empty_plan("2026-12-15", "2026-12-16"), out))
            self.assertEqual(report.read_json(out / "latest.json")["date"], "2026-12-18")
            # Open check window guard
            at_early = dt.datetime(2026, 12, 22, 8, 50, tzinfo=feed.CN)
            self.assertEqual(ortho.run_open("2026-12-22", out, at_early, False), 0)


if __name__ == "__main__":
    unittest.main()
