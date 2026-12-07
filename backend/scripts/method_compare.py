#!/usr/bin/env python3
"""Run the 河街/山口 estimation-method comparison and write the worksheet.

Ledger mode (default, no database)::

    python -I scripts/method_compare.py \
        --ledger data/ledger_hejie_shankou.json

It reads each card's original worksheet benchmarks, recomputes both
distance-weighted (idw) and nearest-benchmark heights, compares them with the
card's actual height, excludes late records, chooses one network-wide method,
and writes:

* ``<repo>/估高法比选工作表.md``      — the worksheet with results and trade-offs
* ``<repo>/artifacts/method_comparison_cards.csv``
* ``<repo>/artifacts/method_comparison.json``
* ``<repo>/artifacts/method_policy.json`` — atomic versioned policy switch

Database mode (inside the compose environment, with DATABASE_URL set)::

    python -m scripts.method_compare --db [--cutoff 2026-12-07T12:00:00+08:00] \
        --activate-db admin

``--activate-db`` records the chosen method in ``method_policy_state/history``
in one transaction; without it the DB run only persists the comparison sheet.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_ROOT.parent
sys.path.insert(0, str(BACKEND_ROOT))

from domain import method_compare as mc  # noqa: E402

DEFAULT_LEDGER = BACKEND_ROOT / "data" / "ledger_hejie_shankou.json"
DEFAULT_WORKSHEET = REPO_ROOT / "估高法比选工作表.md"
DEFAULT_OUTDIR = REPO_ROOT / "artifacts"
DEFAULT_POLICY = DEFAULT_OUTDIR / mc.POLICY_FILENAME


def _print_summary(report: dict, policy_state: dict | None) -> None:
    d = report["decision"]
    print(f"[method-compare] ledger hash {report['ledger_hash'][:16]}")
    print(f"[method-compare] eligible cards: {report['network']['n']}  "
          f"late excluded: {len(report['excluded_late'])} "
          f"({', '.join(e['card'] for e in report['excluded_late']) or 'none'})")
    for scope, stats in (("network", report["network"]["methods"]),):
        for m in mc.METHODS:
            s = stats[m]
            print(f"  {scope:7s} {m:8s} MAE {s['mae_cm']:5.2f} cm  "
                  f"max {s['max_abs_cm']:5.2f} cm  breaches {s['breach_count']}  "
                  f"{s['breach_cards']}")
    for site, block in report["sites"].items():
        for m in mc.METHODS:
            s = block["methods"][m]
            print(f"  {site:7s} {m:8s} n={s['n']:2d} MAE {s['mae_cm']:5.2f} cm "
                  f"breaches {s['breach_count']} {s['breach_cards']}")
    print(f"[method-compare] DECISION: {d['method']} ({d['label']})  ranking={d['ranking']}")
    if policy_state is not None:
        print(f"[method-compare] policy file v{policy_state.get('version')} "
              f"active={policy_state.get('active_method')} changed={policy_state.get('changed')}")


def run_ledger(args) -> int:
    ledger_path = Path(args.ledger).resolve()
    ledger = mc.load_ledger(ledger_path)
    meta = ledger.get("meta", {})
    cutoff = args.cutoff or meta.get("cutoff")
    cards = ledger["cards"]
    report = mc.build_comparison(cards, cutoff=cutoff)

    outdir = Path(args.outdir).resolve()
    worksheet = Path(args.worksheet).resolve() if args.worksheet else DEFAULT_WORKSHEET
    policy_path = Path(args.policy_file).resolve() if args.policy_file else DEFAULT_POLICY

    policy_state = None
    if args.activate:
        policy_state = mc.activate_policy_file(
            policy_path, report["decision"]["method"],
            actor=args.actor or "地志室比选",
            note=f"比选台账 {report['ledger_hash'][:12]} 选定；旧版 idw 保留为回退",
        )
    written = mc.write_artifacts(report, outdir, worksheet, policy_state=policy_state)
    _print_summary(report, policy_state)
    print("[method-compare] wrote:")
    for key, value in written.items():
        if value:
            print(f"  {key}: {value}")
    if args.activate:
        print(f"  policy: {policy_path}")
    return 0


def run_db(args) -> int:
    # Imported lazily so ledger mode needs no DATABASE_URL / config.
    from core.db import transaction
    from domain import method_policy

    with transaction() as conn:
        report = method_policy.build_db_report(conn, cutoff=args.cutoff)
        row = method_policy.save_comparison(conn, report, args.actor or "admin")
        policy_state = None
        if args.activate_db:
            state = method_policy.activate(
                conn, report["decision"]["method"], args.actor or "admin",
                comparison_id=row["id"],
                note=f"DB 比选工作表 #{row['id']} 选定")
            policy_state = {"active_method": state["active_method"],
                            "version": state["active_version"], "changed": True}
    outdir = Path(args.outdir).resolve()
    worksheet = Path(args.worksheet).resolve() if args.worksheet else DEFAULT_WORKSHEET
    mc.write_artifacts(report, outdir, worksheet, policy_state=None)
    _print_summary(report, policy_state)
    print(f"[method-compare] comparison row id={row['id']}")
    print(f"[method-compare] worksheet: {worksheet}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="河街/山口估高法比选与全网选法")
    p.add_argument("--ledger", default=str(DEFAULT_LEDGER), help="台账 JSON 路径")
    p.add_argument("--db", action="store_true", help="从 PostgreSQL 在库签卡重建台账")
    p.add_argument("--cutoff", default=None, help="比选截止时间（ISO8601），默认取台账 meta.cutoff")
    p.add_argument("--outdir", default=str(DEFAULT_OUTDIR), help="CSV/JSON 产物目录")
    p.add_argument("--worksheet", default=str(DEFAULT_WORKSHEET), help="工作表 Markdown 输出路径")
    p.add_argument("--policy-file", default=str(DEFAULT_POLICY), help="原子策略文件路径")
    p.add_argument("--actor", default="地志室比选", help="策略登记操作人")
    switch = p.add_mutually_exclusive_group()
    switch.add_argument("--activate", action="store_true", default=True,
                        help="按结论原子写入文件策略（默认开启）")
    switch.add_argument("--no-activate", dest="activate", action="store_false",
                        help="只出工作表，不写策略文件")
    p.add_argument("--activate-db", action="store_true",
                   help="DB 模式下在同一事务激活选定方法")
    args = p.parse_args(argv)
    if args.db:
        return run_db(args)
    return run_ledger(args)


if __name__ == "__main__":
    raise SystemExit(main())
