#!/usr/bin/env python3
"""Load the 河街/山口 comparison ledger into the application database.

The ledger JSON (``backend/data/ledger_hejie_shankou.json``) is the register of
past signed cards and the benchmark stones recorded on each card's original
worksheet.  This script materializes it into the existing schema
(surveys/benchmarks/flood_marks/relocations/interpolation_sheets/
inscription_cards) so ``POST /method-comparison/run`` and
``python -I scripts/method_compare.py --db`` can rebuild the comparison from
the system of record.  Safe to run once per demo database; parent rows use
``ON CONFLICT DO NOTHING``.

Inside docker compose the environment variables are already set; locally::

    DATABASE_URL=postgresql://node@127.0.0.1:15432/wangxu_app_test \\
    REDIS_URL=redis://127.0.0.1:6379/0 PROJECT_ID=wangxu-0051 \\
    JWT_SECRET=at-least-32-characters-long python -I scripts/seed_method_ledger.py
"""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from psycopg.types.json import Jsonb  # noqa: E402

from core.bootstrap import migrate  # noqa: E402
from core.db import transaction  # noqa: E402
from domain import idw, method_compare as mc  # noqa: E402

DEFAULT_LEDGER = BACKEND_ROOT / "data" / "ledger_hejie_shankou.json"
SURVEY = "SUR-HE-SHAN"
DATUM = "DAT-HE-SHAN"


def seed_ledger(conn, ledger_path: str | Path = DEFAULT_LEDGER, actor: str = "admin") -> dict:
    ledger = mc.load_ledger(ledger_path)
    cards = ledger["cards"]
    pool = {r["code"]: r for r in ledger.get("benchmark_pool", [])}
    # Benchmark rows embedded per card are authoritative; merge the pool too.
    for card in cards:
        for row in card.get("benchmarks", []):
            pool.setdefault(row["code"], row)

    conn.execute(
        "INSERT INTO surveys(code,reach,vertical_datum,epoch) VALUES(%s,%s,%s,%s) "
        "ON CONFLICT (code) DO NOTHING",
        (SURVEY, "河街·山口同一测网（合成比选台账）", DATUM, "2026-11"),
    )
    for code, row in sorted(pool.items()):
        conn.execute(
            "INSERT INTO benchmarks(code,survey,mark,east_m,north_m,height_m,usable) "
            "VALUES(%s,%s,%s,%s,%s,%s,true) ON CONFLICT (code) DO NOTHING",
            (code, SURVEY, row.get("mark") or f"SILL-{code}",
             row["east_m"], row["north_m"], row["height_m"]),
        )

    inserted_cards = 0
    for card in cards:
        card_code = card["card"]
        relocation = card["relocation"]
        flood_code = f"FM-{card_code}"
        impression = f"WAX-{card_code}"
        signed_at = mc.parse_dt(card.get("signed_at"))
        conn.execute(
            "INSERT INTO flood_marks(code,survey,stone,old_east,old_north,impression,event_label) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (code) DO NOTHING",
            (flood_code, SURVEY, f"STONE-ORIG-{card_code}", card["east_m"], card["north_m"],
             impression, f"{card['site']}往次签卡（合成）"),
        )
        conn.execute(
            "INSERT INTO relocations(code,origin,requested_by,destination_stone,"
            "east_m,north_m,state) VALUES(%s,%s,%s,%s,%s,%s,'certified') "
            "ON CONFLICT (code) DO NOTHING",
            (relocation, flood_code, actor, f"STONE-DISP-{card_code}",
             card["east_m"], card["north_m"]),
        )
        sheet_result = idw.model(card["benchmarks"], card["east_m"], card["north_m"],
                                  method=mc.METHOD_IDW)
        sheet_result["vertical_datum"] = card.get("datum", DATUM)
        sheet_result["survey"] = card.get("survey", SURVEY)
        sheet_hash = mc.canonical_hash(card["benchmarks"])[:64]
        sheet_id = conn.execute(
            "INSERT INTO interpolation_sheets(relocation,result,sample_hash) "
            "VALUES(%s,%s,%s) RETURNING id",
            (relocation, Jsonb(sheet_result), sheet_hash),
        ).fetchone()["id"]
        cur = conn.execute(
            "INSERT INTO inscription_cards(relocation,card,sheet,checked_height,"
            "reference_datum,signed_by,signed_at,site,late) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (relocation) DO NOTHING "
            "RETURNING card",
            (relocation, card_code, sheet_id, card["actual_height_m"],
             card.get("datum", DATUM), actor, signed_at, card["site"],
             bool(card.get("late", False))),
        ).fetchone()
        if cur is not None:
            inserted_cards += 1
    return {"cards_in_ledger": len(cards), "inserted_cards": inserted_cards,
            "benchmarks": len(pool)}


def main() -> int:
    migrate()
    with transaction() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(884302)")
        result = seed_ledger(conn)
    print(f"[seed-method-ledger] {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
