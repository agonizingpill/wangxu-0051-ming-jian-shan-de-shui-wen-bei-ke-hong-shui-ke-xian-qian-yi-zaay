"""Self-contained checks for the method comparison and safe policy switch.

Run from anywhere with the project interpreter, e.g.::

    cd backend && python -I tests/test_method_compare.py
    python -m pytest tests/test_method_compare.py
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from domain import idw, method_compare as mc  # noqa: E402

LEDGER_PATH = BACKEND / "data" / "ledger_hejie_shankou.json"


def bench(code, east, north, height):
    return {"code": code, "east_m": east, "north_m": north, "height_m": height}


def card(card_id, site, rows, east, north, actual, *, signed_at="2026-11-20T10:00:00+08:00",
         late=False, cutoff=None):
    return {"card": card_id, "site": site, "survey": "SUR-T",
            "signed_at": signed_at, "late": late, "east_m": east, "north_m": north,
            "actual_height_m": actual, "benchmarks": rows}


class EstimatorTests(unittest.TestCase):
    def test_idw_matches_known_four_anchor_demo(self):
        # README walkthrough: A(0,0,13.04) B(0,30,13.08) C(40,0,13.02) D(40,30,13.06)
        # at (20,15) all four distances are 25 m -> equal weights -> 13.050.
        rows = [bench("BEN-A", 0, 0, 13.04), bench("BEN-B", 0, 30, 13.08),
                bench("BEN-C", 40, 0, 13.02), bench("BEN-D", 40, 30, 13.06)]
        self.assertAlmostEqual(idw.estimate(rows, 20, 15), 13.05, places=6)
        model = idw.model(rows, 20, 15)
        self.assertEqual(model["predicted_height"], 13.05)
        self.assertEqual(model["method"], "idw")
        self.assertEqual(model["anchors"], ["BEN-A", "BEN-B", "BEN-C", "BEN-D"])

    def test_idw_same_point_uses_that_stone(self):
        rows = [bench("A", 0, 0, 12.34), bench("B", 10, 0, 9.9)]
        self.assertEqual(idw.estimate(rows, 0, 0), 12.34)

    def test_nearest_picks_closest_and_code_tiebreak(self):
        rows = [bench("B", 0, 10, 1.0), bench("A", 0, 10, 2.0), bench("C", 30, 0, 3.0)]
        near = idw.nearest_height(rows, 0, 0)
        # B and A are co-located at distance 10; C is 30 m away. The A/B
        # distance tie breaks by code -> A.
        self.assertEqual(near["code"], "A")
        self.assertEqual(near["height_m"], 2.0)
        self.assertAlmostEqual(near["distance_m"], 10.0)
        self.assertEqual(idw.nearest_height(rows, 30, 0)["code"], "C")

    def test_model_nearest_uses_loo_nearest_holdout(self):
        rows = [bench("A", 0, 0, 10.0), bench("B", 0, 10, 10.2),
                bench("C", 10, 0, 10.1), bench("D", 10, 10, 10.3)]
        model = idw.model(rows, 5, 5, method="nearest")
        self.assertEqual(model["method"], "nearest")
        # (5,5) is equidistant 7.07 from all four -> code A height 10.0.
        self.assertEqual(model["predicted_height"], 10.0)
        self.assertGreaterEqual(model["holdout_mae"], 0.0)

    def test_unknown_method_rejected(self):
        with self.assertRaises(Exception):
            idw.estimate_method("kriging", [bench("A", 0, 0, 1.0)], 0, 0)


class ThresholdAndLateTests(unittest.TestCase):
    def _report(self, he_actual, sk_actual):
        he_rows = [bench(f"H{i}", i * 10, 0, 12.0 + i * 0.01) for i in range(4)]
        sk_rows = [bench(f"S{i}", 100 + i * 10, 60 + (i % 2) * 20, 14.0 + i * 0.02)
                   for i in range(4)]
        records = [
            card("CARD-HE-T", mc.SITE_HEJIE, he_rows, 5, 0, he_actual),
            card("CARD-SK-T", mc.SITE_SHANKOU, sk_rows, 105, 60, sk_actual),
        ]
        return mc.build_comparison(records, cutoff="2026-12-01T00:00:00+08:00")

    def test_hejie_boundary_two_cm_is_breach(self):
        # Nearest at (5,0) is H0 at (0,0) height 12.0; actual 11.98 -> 2.00 cm.
        rep = self._report(he_actual=11.98, sk_actual=14.0)
        he = rep["cards"][0]["results"]["nearest"]
        self.assertAlmostEqual(he["abs_error_cm"], 2.00, places=2)
        self.assertTrue(he["breach"], "河街 |Δ|=2cm must trigger 修线")

    def test_shankou_five_cm_boundary(self):
        # Nearest at (105,60): S1=(110,60) h=14.02 distance 5 -> not closest?
        # S0=(100,60) h=14.0 distance 5 as well -> tie code S0 -> 14.0.
        rep = self._report(he_actual=12.0, sk_actual=13.95)  # 5.00 cm
        sk = rep["cards"][1]["results"]["nearest"]
        self.assertAlmostEqual(sk["abs_error_cm"], 5.00, places=2)
        self.assertTrue(sk["breach"], "山口 |Δ|=5cm must trigger 进山")
        rep2 = self._report(he_actual=12.0, sk_actual=13.951)  # 4.9 cm
        self.assertFalse(rep2["cards"][1]["results"]["nearest"]["breach"])

    def test_late_flag_and_cutoff_exclusion(self):
        rows = [bench("A", 0, 0, 1.0), bench("B", 0, 10, 1.1),
                bench("C", 10, 0, 1.2), bench("D", 10, 10, 1.3)]
        records = [
            card("EARLY", mc.SITE_HEJIE, rows, 5, 5, 1.15,
                 signed_at="2026-11-01T00:00:00+08:00"),
            card("FLAG-LATE", mc.SITE_HEJIE, rows, 5, 5, 1.15, late=True,
                 signed_at="2026-11-02T00:00:00+08:00"),
            card("CUTOFF-LATE", mc.SITE_HEJIE, rows, 5, 5, 1.15,
                 signed_at="2026-12-09T00:00:00+08:00"),
        ]
        rep = mc.build_comparison(records, cutoff="2026-12-07T12:00:00+08:00")
        self.assertEqual(rep["network"]["n"], 1)
        self.assertEqual({e["card"] for e in rep["excluded_late"]},
                         {"FLAG-LATE", "CUTOFF-LATE"})
        md = mc.render_worksheet_md(rep)
        self.assertIn("FLAG-LATE", md)
        self.assertIn("CUTOFF-LATE", md)
        self.assertIn("留给下次比选", md)


class DecisionTests(unittest.TestCase):
    def _cardinal_rows(self):
        # Four stones exactly 20 m from the origin with a 30 cm height spread.
        return [bench("A", -20, 0, 10.00), bench("B", 20, 0, 10.10),
                bench("C", 0, -20, 10.20), bench("D", 0, 20, 10.30)]

    def test_decision_rule_is_data_driven_nearest_can_win(self):
        rows = self._cardinal_rows()
        # All four are equidistant from (0,0); nearest tie-breaks to code A
        # (10.00 m), while IDW averages to 10.15 m.
        nearest_world = [card("CARD-N-1", mc.SITE_HEJIE, rows, 0, 0, 10.00)]
        rep_n = mc.build_comparison(nearest_world)
        self.assertEqual(rep_n["cards"][0]["results"]["nearest"]["predicted_height_m"], 10.0)
        self.assertTrue(rep_n["cards"][0]["results"]["idw"]["breach"])
        self.assertFalse(rep_n["cards"][0]["results"]["nearest"]["breach"])
        self.assertEqual(rep_n["decision"]["method"], mc.METHOD_NEAREST)

        idw_world = [card("CARD-I-1", mc.SITE_HEJIE, rows, 0, 0, 10.15)]
        rep_i = mc.build_comparison(idw_world)
        self.assertFalse(rep_i["cards"][0]["results"]["idw"]["breach"])
        self.assertTrue(rep_i["cards"][0]["results"]["nearest"]["breach"])
        self.assertEqual(rep_i["decision"]["method"], mc.METHOD_IDW)

    def test_canonical_ledger_selects_idw_with_expected_counts(self):
        ledger = mc.load_ledger(LEDGER_PATH)
        rep = mc.build_comparison(ledger["cards"], cutoff=ledger["meta"]["cutoff"])
        self.assertEqual(rep["network"]["n"], 20)
        self.assertEqual(len(rep["excluded_late"]), 2)
        self.assertEqual({e["card"] for e in rep["excluded_late"]},
                         {"CARD-HE-15", "CARD-SK-07"})
        net = rep["network"]["methods"]
        self.assertEqual(net["idw"]["breach_count"], 2)
        self.assertEqual(net["nearest"]["breach_count"], 8)
        self.assertLess(net["idw"]["mae_cm"], net["nearest"]["mae_cm"])
        self.assertEqual(rep["decision"]["method"], mc.METHOD_IDW)
        # 河街 2cm line: IDW only HE-13; nearest five cards.
        he = rep["sites"][mc.SITE_HEJIE]["methods"]
        self.assertEqual(he["idw"]["breach_cards"], ["CARD-HE-13"])
        self.assertEqual(len(he["nearest"]["breach_cards"]), 5)
        # 山口 5cm line: IDW only SK-06; nearest three.
        sk = rep["sites"][mc.SITE_SHANKOU]["methods"]
        self.assertEqual(sk["idw"]["breach_cards"], ["CARD-SK-06"])
        self.assertEqual(set(sk["nearest"]["breach_cards"]),
                         {"CARD-SK-01", "CARD-SK-04", "CARD-SK-06"})
        # Stable hash across runs.
        again = mc.build_comparison(ledger["cards"], cutoff=ledger["meta"]["cutoff"])
        self.assertEqual(again["ledger_hash"], rep["ledger_hash"])

    def test_worksheet_and_csv_render(self):
        ledger = mc.load_ledger(LEDGER_PATH)
        rep = mc.build_comparison(ledger["cards"], cutoff=ledger["meta"]["cutoff"])
        md = mc.render_worksheet_md(rep)
        for token in ("估高法比选工作表", "河街", "山口", "2 cm", "5 cm", "距权估高",
                      "最近标石", "CARD-HE-13", "CARD-SK-06", "CARD-HE-15",
                      "换法与旧版保留", "os.replace", "签署"):
            self.assertIn(token, md, f"worksheet missing {token}")
        csv_text = mc.cards_csv(rep)
        self.assertIn("卡号,地点,签卡时间", csv_text)
        self.assertEqual(csv_text.count("CARD-HE-01"), 2)  # one row per method
        # JSON report is serializable.
        json.dumps(rep, ensure_ascii=False)


class ArtifactAndPolicyFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_artifacts(self):
        ledger = mc.load_ledger(LEDGER_PATH)
        rep = mc.build_comparison(ledger["cards"], cutoff=ledger["meta"]["cutoff"])
        ws = self.dir / "工作表.md"
        written = mc.write_artifacts(rep, self.dir / "art", worksheet_path=ws)
        self.assertTrue(ws.exists())
        self.assertTrue(Path(written["cards_csv"]).exists())
        self.assertTrue(Path(written["report_json"]).exists())
        json.loads((self.dir / "art" / "method_comparison.json").read_text(encoding="utf-8"))

    def test_policy_default_and_atomic_activation(self):
        policy = self.dir / "method_policy.json"
        self.assertEqual(mc.active_method_from_file(policy), mc.METHOD_IDW)
        state = mc.activate_policy_file(policy, mc.METHOD_NEAREST, actor="tester")
        self.assertTrue(state["changed"])
        self.assertEqual(state["version"], 1)
        self.assertEqual(mc.active_method_from_file(policy), mc.METHOD_NEAREST)
        doc = json.loads(policy.read_text(encoding="utf-8"))
        self.assertEqual([h["method"] for h in doc["history"]], ["idw", "nearest"])
        # Idempotent re-activation of the same method.
        again = mc.activate_policy_file(policy, mc.METHOD_NEAREST)
        self.assertFalse(again["changed"])
        self.assertEqual(again["version"], 1)
        # Switching back to idw creates v2 and a .bak of the nearest document.
        back = mc.activate_policy_file(policy, mc.METHOD_IDW)
        self.assertEqual(back["version"], 2)
        self.assertTrue((self.dir / "method_policy.json.bak").exists())

    def test_interrupted_switch_keeps_old_version(self):
        policy = self.dir / "method_policy.json"
        # Establish the currently deployed old policy (v1 = idw) on disk.
        old_doc = {"active_method": "idw", "version": 1, "updated_at": "2026-12-07T17:00:00+00:00",
                   "history": [mc.default_policy()["history"][0],
                              {"version": 1, "method": "idw", "actor": "地志室比选",
                               "at": "2026-12-07T17:00:00+00:00", "note": "旧版登记"}]}
        policy.write_text(json.dumps(old_doc, ensure_ascii=False), encoding="utf-8")
        old_bytes = policy.read_bytes()
        # Simulate a crash/failure at the atomic replace step of a new switch.
        with mock.patch("domain.method_compare.os.replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                mc.activate_policy_file(policy, mc.METHOD_NEAREST)
        # The old policy document is untouched and new orders still resolve idw.
        self.assertEqual(policy.read_bytes(), old_bytes)
        self.assertEqual(mc.active_method_from_file(policy), mc.METHOD_IDW)
        doc = json.loads(policy.read_text(encoding="utf-8"))
        self.assertEqual(doc["active_method"], "idw")
        self.assertEqual(doc["version"], 1)

    def test_corrupt_policy_falls_back_to_old_idw(self):
        policy = self.dir / "method_policy.json"
        policy.write_text("{not json", encoding="utf-8")
        self.assertEqual(mc.active_method_from_file(policy), mc.METHOD_IDW)

    def test_unknown_method_rejected(self):
        with self.assertRaises(Exception):
            mc.activate_policy_file(self.dir / "p.json", "kriging")


if __name__ == "__main__":
    unittest.main(verbosity=2)
