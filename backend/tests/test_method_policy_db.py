"""Database-backed checks for method policy versions and DB ledger rebuild.

Skipped automatically when no PostgreSQL is reachable. In the compose layout
the default root URL targets the published DB port; override with
``MC_TEST_ROOT_URL`` / ``MC_TEST_DB``. Run with::

    cd backend && python -I tests/test_method_policy_db.py
"""
import os
import sys
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

ROOT_URL = os.environ.get(
    "MC_TEST_ROOT_URL",
    "postgresql://wangxu:wangxu-local-only@127.0.0.1:18130/postgres",
)
TEST_DB = os.environ.get("MC_TEST_DB", "wangxu_method_test")
os.environ.setdefault("DATABASE_URL", ROOT_URL.rsplit("/", 1)[0] + "/" + TEST_DB)
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:16379/0")
os.environ.setdefault("PROJECT_ID", "wangxu-0051-test")
os.environ.setdefault("JWT_SECRET", "test-secret-key-at-least-32-characters-long")
os.environ["SEED_DEMO"] = "false"

import psycopg  # noqa: E402
from psycopg.types.json import Jsonb  # noqa: E402

try:
    _probe = psycopg.connect(ROOT_URL, connect_timeout=2)
    _probe.close()
    DB_AVAILABLE = True
except Exception:
    DB_AVAILABLE = False


@unittest.skipUnless(DB_AVAILABLE, "PostgreSQL not reachable; DB policy tests skipped")
class MethodPolicyDbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from core.bootstrap import migrate
        with psycopg.connect(ROOT_URL, autocommit=True) as conn:
            conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB}")
            conn.execute(f"CREATE DATABASE {TEST_DB}")
        migrate()

    def setUp(self):
        from core.db import transaction
        with transaction() as conn:
            conn.execute(
                "TRUNCATE method_policy_history, method_policy_state, method_comparisons, "
                "inscription_cards, interpolation_sheets, relocations, flood_marks, "
                "benchmarks, surveys RESTART IDENTITY CASCADE")
            # Migration seeds the v0 state; reset to the shipped default for tests.
            conn.execute("DELETE FROM method_policy_history")
            conn.execute("UPDATE method_policy_state SET active_method='idw', active_version=0")
            conn.execute(
                "INSERT INTO method_policy_history(version,method,actor,note) "
                "VALUES(0,'idw','system','旧版默认') ON CONFLICT(version) DO NOTHING")

    def _seed_card_chain(self, conn):
        conn.execute("INSERT INTO surveys(code,reach,vertical_datum,epoch) "
                      "VALUES('SUR-TEST','河街山口同测网','DAT-TEST','2026-11')")
        benches = [
            ("T-A", 0, 0, 12.00), ("T-B", 0, 20, 12.03),
            ("T-C", 20, 0, 12.02), ("T-D", 20, 20, 12.05),
            ("K-A", 120, 60, 13.64), ("K-B", 120, 100, 13.80),
            ("K-C", 160, 60, 13.74), ("K-D", 160, 100, 13.90),
        ]
        for code, e, n, h in benches:
            conn.execute(
                "INSERT INTO benchmarks(code,survey,mark,east_m,north_m,height_m) "
                "VALUES(%s,'SUR-TEST',%s,%s,%s,%s)", (code, "M-" + code, e, n, h))
        conn.execute("INSERT INTO flood_marks(code,survey,stone,old_east,old_north,"
                     "impression,event_label) VALUES('FM-T','SUR-TEST','STONE-ORIG',0,0,"
                     "'WAX-T','test event')")
        conn.execute("INSERT INTO relocations(code,origin,requested_by,destination_stone,"
                     "east_m,north_m,state) VALUES('MOVE-T','FM-T','operator','STONE-DISP-1',"
                     "5,5,'certified')")
        sheet_result = {"predicted_height": 12.0146, "holdout_mae": 0.01,
                        "anchors": ["T-A", "T-B", "T-C", "T-D"], "survey": "SUR-TEST",
                        "vertical_datum": "DAT-TEST", "method": "idw"}
        cur = conn.execute(
            "INSERT INTO interpolation_sheets(relocation,result,sample_hash) "
            "VALUES('MOVE-T',%s,%s) RETURNING id",
            (Jsonb(sheet_result), "a" * 64))
        sheet_id = cur.fetchone()["id"]
        conn.execute(
            "INSERT INTO inscription_cards(relocation,card,sheet,checked_height,"
            "reference_datum,signed_by,site,late) VALUES('MOVE-T','CARD-DB-HE-1',%s,12.013,"
            "'DAT-TEST','admin','河街',false)", (sheet_id,))

    def test_default_method_is_idw_and_activation_is_versioned(self):
        from core.db import transaction
        from domain import method_policy
        with transaction() as conn:
            self.assertEqual(method_policy.get_active_method(conn), "idw")
            state = method_policy.activate(conn, "nearest", "admin", note="test switch")
            self.assertEqual(state["active_method"], "nearest")
            self.assertEqual(state["active_version"], 1)
            self.assertEqual(method_policy.get_active_method(conn), "nearest")
            history = method_policy.list_history(conn)
            self.assertEqual([h["method"] for h in history], ["nearest", "idw"])
        # A fresh transaction sees the committed switch (interruption would
        # have rolled this back and left v0/idw in place).
        with transaction() as conn:
            self.assertEqual(method_policy.get_active_method(conn), "nearest")

    def test_db_report_and_comparison_persistence(self):
        from core.db import transaction
        from domain import method_policy
        with transaction() as conn:
            self._seed_card_chain(conn)
            report = method_policy.build_db_report(conn)
            self.assertEqual(report["network"]["n"], 1)
            self.assertEqual(report["cards"][0]["site"], "河街")
            self.assertEqual(report["cards"][0]["benchmark_count"], 4)
            row = method_policy.save_comparison(conn, report, "admin")
            self.assertEqual(row["chosen_method"], report["decision"]["method"])
            self.assertIn("估高法比选工作表", row["worksheet_md"])
            state = method_policy.activate(conn, report["decision"]["method"], "admin",
                                           comparison_id=row["id"])
            self.assertIsNotNone(state["active_method"])
            fetched = method_policy.get_comparison(conn, row["id"])
            self.assertEqual(fetched["ledger_hash"], report["ledger_hash"])
            latest = method_policy.latest_comparison(conn)
            self.assertEqual(latest["id"], row["id"])

    def test_infer_site_fallback_from_card_code(self):
        from domain.method_policy import infer_site
        self.assertEqual(infer_site({"card": "CARD-HE-9", "site": None}), "河街")
        self.assertEqual(infer_site({"card": "CARD-SK-2", "site": None}), "山口")
        self.assertEqual(infer_site({"card": "INSCR-075", "site": "山口"}), "山口")


if __name__ == "__main__":
    unittest.main(verbosity=2)
