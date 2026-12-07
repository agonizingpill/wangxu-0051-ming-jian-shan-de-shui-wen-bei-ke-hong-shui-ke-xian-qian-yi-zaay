"""Persistent method-selection policy and database-backed comparison ledger.

The policy is a single-row state plus an append-only version history.  Activation
runs inside the caller's transaction (the web layer commits when the request
handler returns): if the switch fails or the process is interrupted before the
transaction commits, the previous state row stays active and new relocation
sheets keep estimating with the old method (default ``idw``).
"""
from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain import method_compare as mc


# ---------------------------------------------------------------------------
# 策略状态
# ---------------------------------------------------------------------------

def get_state(conn) -> dict | None:
    return conn.execute("SELECT * FROM method_policy_state WHERE id=1").fetchone()


def get_active_method(conn) -> str:
    row = get_state(conn)
    return row["active_method"] if row is not None else mc.METHOD_IDW


def list_history(conn, limit: int = 100) -> list:
    return conn.execute(
        "SELECT id, version, method, actor, comparison_id, note, created_at "
        "FROM method_policy_history ORDER BY version DESC LIMIT %s",
        (limit,),
    ).fetchall()


def activate(conn, method: str, actor: str, comparison_id: int | None = None,
             note: str | None = None) -> dict:
    """Record a new policy version atomically with the state upsert."""
    if method not in mc.METHODS:
        raise DomainError(422, f"未知估高法 {method!r}")
    if comparison_id is not None:
        exists = conn.execute(
            "SELECT 1 FROM method_comparisons WHERE id=%s", (comparison_id,)
        ).fetchone()
        if exists is None:
            raise DomainError(404, f"比选工作表 {comparison_id} 不存在")
    state = conn.execute(
        "SELECT * FROM method_policy_state WHERE id=1 FOR UPDATE"
    ).fetchone()
    next_version = int(state["active_version"]) + 1 if state is not None else 1
    conn.execute(
        "INSERT INTO method_policy_history(version,method,actor,comparison_id,note) "
        "VALUES(%s,%s,%s,%s,%s)",
        (next_version, method, actor, comparison_id,
         note or f"比选后全网统一切换为 {mc.METHOD_LABELS[method]}"),
    )
    if state is None:
        conn.execute(
            "INSERT INTO method_policy_state(id,active_method,active_version,updated_by,note) "
            "VALUES(1,%s,%s,%s,%s)",
            (method, next_version, actor, note),
        )
    else:
        conn.execute(
            "UPDATE method_policy_state SET active_method=%s, active_version=%s, "
            "updated_by=%s, updated_at=now(), note=%s WHERE id=1",
            (method, next_version, actor, note),
        )
    return get_state(conn)


# ---------------------------------------------------------------------------
# 比选结果持久化
# ---------------------------------------------------------------------------

def save_comparison(conn, report: dict, actor: str) -> dict:
    worksheet_md = mc.render_worksheet_md(report)
    row = conn.execute(
        "INSERT INTO method_comparisons"
        "(cutoff,params,report,worksheet_md,ledger_hash,chosen_method,created_by) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (report.get("cutoff"),
         Jsonb({"policies": report["policies"],
                "rule": report["decision"]["rule"],
                "decision": report["decision"]["method"]}),
         Jsonb(report), worksheet_md, report["ledger_hash"],
         report["decision"]["method"], actor),
    ).fetchone()
    return row


def get_comparison(conn, ident: int) -> dict:
    row = conn.execute("SELECT * FROM method_comparisons WHERE id=%s", (ident,)).fetchone()
    if row is None:
        raise DomainError(404, "Method comparison sheet not found")
    return row


def latest_comparison(conn) -> dict | None:
    return conn.execute(
        "SELECT * FROM method_comparisons ORDER BY id DESC LIMIT 1"
    ).fetchone()


# ---------------------------------------------------------------------------
# 从在库签卡重建比选台账
# ---------------------------------------------------------------------------

def infer_site(row: dict) -> str:
    """Resolve 河街/山口 from the new column or legacy naming/reach text."""
    site = row.get("site")
    if site in mc.DEFAULT_SITE_POLICIES:
        return site
    haystack = " ".join(str(row.get(k) or "") for k in
                        ("reach", "survey_code", "card", "relocation")).upper()
    if "河街" in " ".join(str(row.get(k) or "") for k in
                          ("reach", "survey_code", "card", "relocation")) \
            or "HEJIE" in haystack or "-HE-" in str(row.get("card") or "").upper():
        return mc.SITE_HEJIE
    if "山口" in " ".join(str(row.get(k) or "") for k in
                          ("reach", "survey_code", "card", "relocation")) \
            or "SHANKOU" in haystack or "-SK-" in str(row.get("card") or "").upper():
        return mc.SITE_SHANKOU
    raise DomainError(422, f"签卡 {row.get('card')} 无法判定河街/山口地点，"
                          "请在 inscription_cards.site 补录")


def _worksheet_benchmarks(conn, sheet_result: dict) -> list[dict]:
    anchors = sheet_result.get("anchors") or []
    if anchors:
        rows = conn.execute(
            "SELECT code,mark,east_m,north_m,height_m FROM benchmarks WHERE code = ANY(%s) "
            "ORDER BY code", (anchors,),
        ).fetchall()
        if len(rows) >= len(anchors):
            return [dict(r) for r in rows]
    survey = sheet_result.get("survey")
    if survey:
        rows = conn.execute(
            "SELECT code,mark,east_m,north_m,height_m FROM benchmarks "
            "WHERE survey=%s AND usable ORDER BY code", (survey,),
        ).fetchall()
        if rows:
            return [dict(r) for r in rows]
    raise DomainError(409, f"工作表 {sheet_result.get('survey')} 找不到原工作表标石")


def build_db_report(conn, cutoff=None, policies: dict | None = None) -> dict:
    """Rebuild the comparison ledger from signed cards and their original sheets."""
    cutoff_dt = mc.parse_dt(cutoff) if cutoff is not None else None
    rows = conn.execute(
        "SELECT c.card, c.site, c.late, c.signed_at, c.checked_height, c.sheet, "
        "c.reference_datum, c.signed_by, r.code AS relocation, r.east_m, r.north_m, "
        "s.result AS sheet_result, f.survey AS survey_code, sv.reach AS reach "
        "FROM inscription_cards c "
        "JOIN relocations r ON r.code = c.relocation "
        "JOIN interpolation_sheets s ON s.id = c.sheet "
        "JOIN flood_marks f ON f.code = r.origin "
        "JOIN surveys sv ON sv.code = f.survey "
        "ORDER BY c.signed_at, c.card",
    ).fetchall()
    records = []
    for row in rows:
        site = infer_site(dict(row))
        sheet_result = row["sheet_result"] or {}
        benchmarks = _worksheet_benchmarks(conn, sheet_result)
        records.append({
            "card": row["card"],
            "site": site,
            "survey": sheet_result.get("survey") or row["survey_code"],
            "datum": row["reference_datum"] or sheet_result.get("vertical_datum"),
            "relocation": row["relocation"],
            "signed_at": row["signed_at"].isoformat() if hasattr(row["signed_at"], "isoformat")
                          else row["signed_at"],
            "late": bool(row["late"]),
            "east_m": row["east_m"],
            "north_m": row["north_m"],
            "actual_height_m": row["checked_height"],
            "benchmarks": benchmarks,
        })
    return mc.build_comparison(records, cutoff=cutoff_dt, policies=policies)
