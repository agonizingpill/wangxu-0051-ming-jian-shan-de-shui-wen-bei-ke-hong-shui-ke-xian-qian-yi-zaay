"""网络内估高法比选：距权估高（IDW）对最近标石高度，按两地处置阈值定选法。

业务口径（地志室本次比选）
--------------------------
* **同一测网**：所有往次签卡取自同一高程基准测网；不跨测网取数。
* **原工作表标石**：每张卡只用该卡原工作表上记录的标石集合（即签卡时
  复核单 ``anchors`` 对应的那批同网标石），不拿后来新增/停用的标石重算。
* **两种估高法**：
  - ``idw`` 距权估高：与 ``domain.idw.estimate`` 完全一致——距离平方倒数
    加权（``w = 1/d^2``），目标与某标石同点时直接取该石高度；
  - ``nearest`` 最近标石：取平面距离最近的标石高度；等距时按标石编号
    字典序确定唯一一块，保证可复现。
* **跟卡上实高比**：以签卡上登记的现场实测高度
  （``inscription_cards.checked_height``）为真值，误差
  ``Δ = 估高 - 实高``，报告厘米级绝对差。
* **两地处置阈值**：河街展台多，``|Δ| >= 0.02 m``（2 cm）即触发修线；
  山口展台少，``|Δ| >= 0.05 m``（5 cm）即触发再进山一趟。阈值判定按
  报告精度（厘米）做包含边界比较。
* **迟到签卡**：显式 ``late=true`` 或签卡时间晚于本次比选截止
  ``cutoff`` 的记录一律不进入本次计算，只登记到 ``excluded_late``，
  留给下次比选。
* **全网只选一种**：主判据为各卡越过本地处置阈值的**触发事件总数**
  （每次超限都对应一次确定的现场处置），平手再比网络合并 MAE；后果
  加权分与费用敏感性只作“两地得失”的旁证，不改变预登记判据。
* **换法中断保留旧版**：策略状态由 :mod:`domain.method_policy`（数据库
  单例 + 版本历史，单事务提交）或本模块的原子文件策略
  （临时文件 + fsync + ``os.replace``）承载；切换未提交/被中断时，
  新单估高仍解析到旧版 ``idw``（代码内默认且始终保留的旧算法）。

本模块只依赖标准库与 :mod:`domain.idw` 的纯函数，不触碰数据库。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

from core.errors import DomainError
from domain.idw import estimate as idw_estimate
from domain.idw import nearest_height

METHOD_IDW = "idw"
METHOD_NEAREST = "nearest"
METHODS = (METHOD_IDW, METHOD_NEAREST)
METHOD_LABELS = {
    METHOD_IDW: "距权估高（距离平方倒数加权）",
    METHOD_NEAREST: "最近标石高度",
}

SITE_HEJIE = "河街"
SITE_SHANKOU = "山口"

#: 两地的处置阈值与作业后果（阈值来自任务书，费用权重为规划用显式假设）。
DEFAULT_SITE_POLICIES: dict[str, dict] = {
    SITE_HEJIE: {
        "threshold_m": 0.02,
        "threshold_cm": 2.0,
        "action": "修线",
        "exposure": "展台多，签卡/新单频次高",
        "unit_cost": 1.0,
        "cost_label": "一次修线",
    },
    SITE_SHANKOU: {
        "threshold_m": 0.05,
        "threshold_cm": 5.0,
        "action": "再进山一趟",
        "exposure": "展台少，单次复核成本高",
        "unit_cost": 10.0,
        "cost_label": "一次进山复核（默认按 10 个修线工次估）",
    },
}

#: 费用敏感性里山口/河街单次处置成本比的取值。
COST_RATIO_SENSITIVITY = (1, 2, 5, 10, 20)
#: 基础后果加权采用的山口/河街成本比（规划假设，仅作旁证）。
DEFAULT_SHANKOU_COST_RATIO = 10.0

REPORT_SCHEMA = "method-comparison/v1"
POLICY_FILENAME = "method_policy.json"


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def parse_dt(value) -> datetime | None:
    """Parse ISO-8601 strings (``Z`` accepted) or pass datetimes through."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:
        raise DomainError(422, f"无法解析时间戳: {value!r}") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def canonical_hash(payload) -> str:
    """Stable sha256 over JSON-serializable content (sorted keys)."""
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _row_height(row: dict) -> float:
    for key in ("height_m", "height", "actual_height_m"):
        if key in row and row[key] is not None:
            return float(row[key])
    raise DomainError(422, f"标石缺少高度字段: {row!r}")


def _card_actual(card: dict) -> float:
    for key in ("actual_height_m", "checked_height", "actual_height"):
        if key in card and card[key] is not None:
            return float(card[key])
    raise DomainError(422, f"签卡 {card.get('card')!r} 缺少卡上实高")


def _card_coord(card: dict, prefix: str) -> float:
    for key in (f"{prefix}_m", prefix):
        if key in card and card[key] is not None:
            return float(card[key])
    raise DomainError(422, f"签卡 {card.get('card')!r} 缺少 {prefix} 坐标")


def _cm(meters: float, digits: int = 2) -> float:
    return round(meters * 100.0, digits)


# ---------------------------------------------------------------------------
# 迟到过滤
# ---------------------------------------------------------------------------

def is_late(card: dict, cutoff: datetime | None) -> bool:
    """A card is late when explicitly flagged or signed after the cutoff."""
    if bool(card.get("late", False)):
        return True
    signed = parse_dt(card.get("signed_at") or card.get("signed_time"))
    if cutoff is not None and signed is not None and signed > cutoff:
        return True
    return False


# ---------------------------------------------------------------------------
# 单卡评估
# ---------------------------------------------------------------------------

def evaluate_card(card: dict, policies: dict[str, dict] | None = None) -> dict:
    """Compute both estimates for one signed card against its actual height."""
    policies = policies or DEFAULT_SITE_POLICIES
    site = str(card["site"])
    if site not in policies:
        raise DomainError(422, f"签卡 {card.get('card')} 的地点 {site!r} 没有处置阈值配置")
    policy = policies[site]
    rows = card.get("benchmarks") or card.get("sheet_benchmarks") or []
    if not rows:
        raise DomainError(422, f"签卡 {card.get('card')} 原工作表没有标石")

    east = _card_coord(card, "east")
    north = _card_coord(card, "north")
    actual = _card_actual(card)
    threshold_cm = float(policy["threshold_cm"])

    def one(method: str) -> dict:
        if method == METHOD_IDW:
            predicted = float(idw_estimate(rows, east, north))
            anchor = None
            distance = None
        elif method == METHOD_NEAREST:
            near = nearest_height(rows, east, north)
            predicted = float(near["height_m"])
            anchor = near["code"]
            distance = round(near["distance_m"], 6)
        else:
            raise DomainError(422, f"未知估高法 {method!r}")
        error_m = predicted - actual
        abs_cm = _cm(abs(error_m))
        # 厘米级包含边界：恰好等于阈值也算触发（“差两厘米就得修线”）。
        breach = abs_cm + 1e-9 >= threshold_cm
        return {
            "method": method,
            "predicted_height_m": round(predicted, 4),
            "error_m": round(error_m, 4),
            "signed_error_cm": _cm(error_m),
            "abs_error_cm": abs_cm,
            "threshold_cm": threshold_cm,
            "breach": bool(breach),
            "anchor": anchor,
            "nearest_distance_m": distance,
        }

    return {
        "card": str(card.get("card") or card.get("code") or ""),
        "site": site,
        "signed_at": card.get("signed_at"),
        "survey": card.get("survey"),
        "relocation": card.get("relocation"),
        "east_m": east,
        "north_m": north,
        "actual_height_m": round(actual, 4),
        "benchmark_count": len(rows),
        "benchmark_codes": [str(r.get("code")) for r in rows if r.get("code")],
        "results": {m: one(m) for m in METHODS},
    }


# ---------------------------------------------------------------------------
# 汇总与决策
# ---------------------------------------------------------------------------

def _stats(evaluated: list[dict], method: str) -> dict:
    rows = [c["results"][method] for c in evaluated]
    if not rows:
        return {"n": 0}
    abs_m = [abs(r["error_m"]) for r in rows]
    signed_cm = [r["signed_error_cm"] for r in rows]
    abs_cm = [r["abs_error_cm"] for r in rows]
    breach_cards = [c["card"] for c in evaluated if c["results"][method]["breach"]]
    return {
        "n": len(rows),
        "mae_cm": round(mean(abs_cm), 2),
        "rmse_cm": round((sum(e * e for e in abs_m) / len(abs_m)) ** 0.5 * 100, 2),
        "max_abs_cm": round(max(abs_cm), 2),
        "bias_cm": round(mean(signed_cm), 2),
        "breach_count": len(breach_cards),
        "breach_cards": breach_cards,
        "within_count": len(rows) - len(breach_cards),
    }


def _site_stats(evaluated: list[dict], site: str) -> dict:
    group = [c for c in evaluated if c["site"] == site]
    return {
        "n": len(group),
        "methods": {m: _stats(group, m) for m in METHODS},
    }


def _consequence(evaluated: list[dict], policies: dict[str, dict],
                 cost_ratio: float) -> dict:
    """Weighted action cost with 河街 unit cost 1 and 山口 ratio ``cost_ratio``."""
    scores = {}
    events = {}
    for method in METHODS:
        per_site = {}
        total = 0.0
        for site, policy in policies.items():
            n_breach = sum(1 for c in evaluated
                            if c["site"] == site and c["results"][method]["breach"])
            weight = float(policy["unit_cost"])
            if site == SITE_SHANKOU:
                weight = float(policies[SITE_HEJIE]["unit_cost"]) * cost_ratio
            per_site[site] = {"breach_events": n_breach, "unit_cost": weight}
            total += n_breach * weight
        events[method] = per_site
        scores[method] = round(total, 3)
    winner = min(METHODS, key=lambda m: (scores[m], m))
    return {"ratio_shankou_to_hejie": cost_ratio, "events": events,
            "weighted_loss": scores, "winner": winner}


def decide(network_methods: dict, sites: dict, consequence_base: dict) -> dict:
    """Pre-registered rule: fewest threshold breaches, then pooled MAE."""
    ranking = sorted(
        METHODS,
        key=lambda m: (
            network_methods[m]["breach_count"],
            network_methods[m]["mae_cm"],
            network_methods[m]["max_abs_cm"],
        ),
    )
    chosen = ranking[0]
    reasons = []
    for m in METHODS:
        st = network_methods[m]
        reasons.append(
            f"{METHOD_LABELS[m]}：全网 {st['n']} 卡，阈值超限 {st['breach_count']} 卡次"
            f"（{ '、'.join(st['breach_cards']) or '无'}），合并 MAE {st['mae_cm']} cm，"
            f"最大绝对差 {st['max_abs_cm']} cm，系统偏差 {st['bias_cm']} cm。"
        )
    primary = network_methods[chosen]
    why = [
        f"按预登记判据（先比两地各自处置阈值的超限卡次总数，再比合并 MAE），"
        f"{METHOD_LABELS[chosen]} 全网超限 {primary['breach_count']} 卡次最少"
        f"（合并 MAE {primary['mae_cm']} cm），故全网统一采用 {chosen}。",
    ]
    # 两地谁更优（按超限数、再按 MAE）。
    site_tradeoffs = {}
    for site, block in sites.items():
        ss = block["methods"]
        order = sorted(METHODS, key=lambda m: (
            ss[m]["breach_count"], ss[m]["mae_cm"]))
        better, worse = order[0], order[-1]
        site_tradeoffs[site] = {
            "better": better,
            "better_breach": ss[better]["breach_count"],
            "better_mae_cm": ss[better]["mae_cm"],
            "worse": worse,
            "worse_breach": ss[worse]["breach_count"],
            "worse_mae_cm": ss[worse]["mae_cm"],
        }
    return {
        "method": chosen,
        "label": METHOD_LABELS[chosen],
        "ranking": ranking,
        "rule": "min(threshold-breach card events across both sites); tie -> pooled MAE cm -> max abs cm",
        "why": why + reasons,
        "site_tradeoffs": site_tradeoffs,
        "cost_view_winner": consequence_base["winner"],
    }


def build_comparison(records: list[dict], *, cutoff=None,
                     policies: dict[str, dict] | None = None,
                     generated_at: str | None = None) -> dict:
    """Run the full comparison over raw card records and return a report dict."""
    policies = dict(policies or DEFAULT_SITE_POLICIES)
    cutoff_dt = parse_dt(cutoff) if cutoff is not None else None
    eligible_raw, late = [], []
    for card in records:
        if is_late(card, cutoff_dt):
            late.append({
                "card": str(card.get("card") or card.get("code") or ""),
                "site": card.get("site"),
                "signed_at": card.get("signed_at"),
                "reason": "台账标记为迟到签卡（late=true）" if bool(card.get("late", False))
                          else f"签卡时间晚于本次比选截止 {cutoff_dt.isoformat()}",
            })
        else:
            eligible_raw.append(card)

    evaluated = [evaluate_card(c, policies) for c in eligible_raw]
    sites = {site: _site_stats(evaluated, site) for site in policies if any(
        c["site"] == site for c in evaluated)}
    network_methods = {m: _stats(evaluated, m) for m in METHODS}

    consequence_base = _consequence(evaluated, policies, DEFAULT_SHANKOU_COST_RATIO)
    sensitivity = [_consequence(evaluated, policies, ratio)
                   for ratio in COST_RATIO_SENSITIVITY]
    decision = decide(network_methods, sites, consequence_base)

    # Fingerprint the *input register* (all cards, their worksheet stones and
    # the cutoff/policy parameters), not the generated report wording, so the
    # same ledger always yields the same hash across code revisions.
    ledger_hash = canonical_hash({
        "cutoff": cutoff_dt.isoformat() if cutoff_dt else None,
        "policies": policies,
        "records": records,
    })

    return {
        "schema": REPORT_SCHEMA,
        "generated_at": generated_at or iso_now(),
        "cutoff": cutoff_dt.isoformat() if cutoff_dt else None,
        "policies": policies,
        "decision": decision,
        "network": {"n": len(evaluated), "methods": network_methods},
        "sites": sites,
        "consequence": consequence_base,
        "cost_sensitivity": sensitivity,
        "cards": evaluated,
        "excluded_late": late,
        "ledger_hash": ledger_hash,
    }


# ---------------------------------------------------------------------------
# 台账读写与产物渲染
# ---------------------------------------------------------------------------

def load_ledger(path: str | Path) -> dict:
    """Load a ledger JSON: either ``{"meta":..., "cards":[...]}`` or a list."""
    p = Path(path)
    with p.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return {"cards": data}
    if not isinstance(data, dict) or "cards" not in data:
        raise DomainError(422, f"台账文件 {p} 结构应为 {{'cards': [...]}} 或卡片列表")
    return data


def cards_csv(report: dict) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["卡号", "地点", "签卡时间", "测网", "估点东m", "估点北m",
                     "标石数", "卡上实高m", "方法", "估高m", "误差(估-实)m",
                     "绝对差cm", "本地阈值cm", "是否超限", "最近锚石", "最近距离m"])
    for card in report["cards"]:
        for m in METHODS:
            r = card["results"][m]
            writer.writerow([
                card["card"], card["site"], card.get("signed_at") or "",
                card.get("survey") or "", card["east_m"], card["north_m"],
                card["benchmark_count"], card["actual_height_m"],
                METHOD_LABELS[m], r["predicted_height_m"], r["error_m"],
                r["abs_error_cm"], r["threshold_cm"],
                "是" if r["breach"] else "否",
                r.get("anchor") or "", r.get("nearest_distance_m") or "",
            ])
    return buf.getvalue()


def _fmt_cm(value) -> str:
    return f"{value:.2f}" if isinstance(value, (int, float)) else "—"


def _site_detail_table(report: dict, site: str) -> str:
    lines = [
        f"### {site}（阈值 {report['policies'][site]['threshold_cm']:.0f} cm ｜ "
        f"超限即{report['policies'][site]['action']}；{report['policies'][site]['exposure']}）",
        "",
        "| 卡号 | 签卡时间 | 标石数 | 卡上实高(m) | 距权估高(m) | 距权差(cm) | 距权判定 | "
        "最近估高(m) | 最近锚石(距m) | 最近差(cm) | 最近判定 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for c in report["cards"]:
        if c["site"] != site:
            continue
        iw, nr = c["results"][METHOD_IDW], c["results"][METHOD_NEAREST]
        lines.append(
            f"| {c['card']} | {c.get('signed_at') or '—'} | {c['benchmark_count']} "
            f"| {c['actual_height_m']:.3f} | {iw['predicted_height_m']:.4f} "
            f"| {iw['signed_error_cm']:+.2f}（{iw['abs_error_cm']:.2f}） "
            f"| {'**超限·' + report['policies'][site]['action'] + '**' if iw['breach'] else '在限内'} "
            f"| {nr['predicted_height_m']:.4f} | {nr.get('anchor') or '—'}"
            f"（{nr.get('nearest_distance_m') or 0:.1f}） "
            f"| {nr['signed_error_cm']:+.2f}（{nr['abs_error_cm']:.2f}） "
            f"| {'**超限·' + report['policies'][site]['action'] + '**' if nr['breach'] else '在限内'} |"
        )
    lines.append("")
    return "\n".join(lines)


def _stats_table(report: dict) -> str:
    lines = [
        "| 范围 | 方法 | 卡数 | MAE(cm) | RMSE(cm) | 最大绝对差(cm) | 系统偏差(cm) | 阈值超限卡次 | 超限卡号 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for scope, stats in (("全网", report["network"]["methods"]),):
        for m in METHODS:
            s = stats[m]
            lines.append(
                f"| {scope} | {METHOD_LABELS[m]} | {s['n']} | {s['mae_cm']:.2f} "
                f"| {s['rmse_cm']:.2f} | {s['max_abs_cm']:.2f} | {s['bias_cm']:+.2f} "
                f"| **{s['breach_count']}** | {('、'.join(s['breach_cards']) or '—')} |"
            )
    for site, block in report["sites"].items():
        for m in METHODS:
            s = block["methods"][m]
            lines.append(
                f"| {site} | {METHOD_LABELS[m]} | {s['n']} | {s['mae_cm']:.2f} "
                f"| {s['rmse_cm']:.2f} | {s['max_abs_cm']:.2f} | {s['bias_cm']:+.2f} "
                f"| **{s['breach_count']}** | {('、'.join(s['breach_cards']) or '—')} |"
            )
    return "\n".join(lines)


def render_worksheet_md(report: dict, policy_state: dict | None = None) -> str:
    d = report["decision"]
    lines: list[str] = []
    add = lines.append
    add("# 估高法比选工作表（河街 · 山口 同一测网）")
    add("")
    add("> 地志室为同一测网新单估高遴选方法的比选记录。每种方法都用每张往次签卡")
    add("> **原工作表上的标石**重算，再与卡上登记的**实高**比较；迟到签卡不参与本次比选。")
    add("")
    add("| 项目 | 内容 |")
    add("|---|---|")
    add(f"| 工作表编号 | `MC-{report['generated_at'][:10].replace('-', '')}-{report['ledger_hash'][:8]}` |")
    add(f"| 编制时间 | {report['generated_at']} |")
    add(f"| 比选截止 | {report['cutoff'] or '未设截止（以台账 late 标记为准）'} |")
    add(f"| 参与比选签卡 | 全网 {report['network']['n']} 张"
        f"（河街 {report['sites'].get(SITE_HEJIE, {}).get('n', 0)} 张、"
        f"山口 {report['sites'].get(SITE_SHANKOU, {}).get('n', 0)} 张） |")
    add(f"| 剔除迟到记录 | {len(report['excluded_late'])} 张（留待下次比选） |")
    add(f"| 台账指纹 | `{report['ledger_hash'][:16]}…` |")
    if policy_state:
        add(f"| 新单现行策略 | **{METHOD_LABELS[policy_state['active_method']]}**"
            f"（策略版本 v{policy_state['version']}） |")
    add("")

    add("## 一、比选口径")
    add("")
    add("1. **距权估高（idw）**：对原工作表全部标石按距离平方倒数加权，"
        "`H = Σ(hᵢ/dᵢ²) / Σ(1/dᵢ²)`；目标与某标石重合时直接取该石高度。与现网 "
        "`backend/domain/idw.py` 的旧版算法逐式一致。")
    add("2. **最近标石高度（nearest）**：取估点平面距离最近的标石高度；等距按编号字典序唯一取舍。")
    add("3. **真值**：签卡上的卡上实高（现场水准实测）。误差 `Δ = 估高 − 实高`，"
        "下表同时给出带符号偏差与绝对差（厘米）。")
    add("4. **处置阈值（任务书规定）**：")
    add("")
    add("| 地点 | 展台情况 | 阈值 | 达到即触发的处置 |")
    add("|---|---|---|---|")
    for site in (SITE_HEJIE, SITE_SHANKOU):
        p = report["policies"][site]
        add(f"| {site} | {p['exposure']} | **{p['threshold_cm']:.0f} cm**"
            f"（|Δ| ≥ {p['threshold_m']:.2f} m，含边界） | {p['action']} |")
    add("")
    add("5. **选法判据（预登记，不因结果调整）**：全网只选一种；先比较两法在两地各自阈值下的")
    add("   **超限卡次总数**（每次超限对应一次必须发生的现场处置），平手再比全网合并 MAE、")
    add("   最大绝对差。后果加权分仅用于展示两地得失与费用敏感性。")
    add("")

    add("## 二、逐卡比选明细")
    add("")
    for site in (SITE_HEJIE, SITE_SHANKOU):
        if site in report["sites"]:
            add(_site_detail_table(report, site))
    add("")

    add("## 三、两地汇总")
    add("")
    add(_stats_table(report))
    add("")
    add("### 两地的得失（按逐卡实测误差核算）")
    add("")
    chosen = d["method"]
    alternative = METHOD_NEAREST if chosen == METHOD_IDW else METHOD_IDW
    for site in (SITE_HEJIE, SITE_SHANKOU):
        block = report["sites"].get(site)
        st = d["site_tradeoffs"].get(site)
        if not block or not st:
            continue
        pol = report["policies"][site]
        cs = block["methods"][chosen]
        os_ = block["methods"][alternative]
        add(f"**{site}（{pol['exposure']}；阈值 {pol['threshold_cm']:.0f} cm，"
            f"超限即{pol['action']}）**")
        add("")
        add(f"- **选定 {d['label']} 在{site}之得**：{cs['n']} 张卡中仅 "
            f"**{cs['breach_count']} 卡次**越过 {pol['threshold_cm']:.0f} cm 线"
            f"（{('、'.join(cs['breach_cards']) or '无')}），MAE {cs['mae_cm']:.2f} cm、"
            f"最大绝对差 {cs['max_abs_cm']:.2f} cm；相比 {METHOD_LABELS[alternative]} 的 "
            f"{os_['breach_count']} 卡次超限、MAE {os_['mae_cm']:.2f} cm，"
            f"少触发 {max(os_['breach_count'] - cs['breach_count'], 0)} 次「{pol['action']}」。")
        if cs["breach_count"]:
            margin = pol["threshold_cm"] - cs["max_abs_cm"]
            add(f"- **选定法在{site}之失／残余风险**：仍有 {cs['breach_count']} 张卡需"
                f"「{pol['action']}」；最大偏差 {cs['max_abs_cm']:.2f} cm"
                + (f"，已越过阈值 {abs(margin):.2f} cm。" if margin < 0 else
                   f"，距处置线仅余 {margin:.2f} cm 余量，锚石变动或新增时可能越线。"))
        else:
            add(f"- **选定法在{site}之失／残余风险**：本批无超限卡，但最大绝对差 "
                f"{cs['max_abs_cm']:.2f} cm 距 {pol['threshold_cm']:.0f} cm 处置线仅余 "
                f"{pol['threshold_cm'] - cs['max_abs_cm']:.2f} cm；该侧锚石密度不足时"
                f"新单仍可能触发「{pol['action']}」。")
        add(f"- **反事实：若全网改用 {METHOD_LABELS[alternative]}**：{site}将有 "
            f"**{os_['breach_count']} 卡次**触发「{pol['action']}」"
            f"（{('、'.join(os_['breach_cards']) or '无')}），最大偏差 "
            f"{os_['max_abs_cm']:.2f} cm——这是本次不选该法在两地保住的处置成本。")
        add("")

    add("## 四、全网比选结论")
    add("")
    add(f"### 选定方法：**{d['label']}（`{d['method']}`）**")
    add("")
    for why in d["why"]:
        add(f"- {why}")
    add("")
    add("### 处置后果与费用敏感性（旁证）")
    add("")
    cb = report["consequence"]
    add("以河街一次修线为 1 个工次当量、山口一次进山按 "
        f"{cb['ratio_shankou_to_hejie']:.0f} 个工次当量估，两法后果加权分为：")
    add("")
    add("| 方法 | 河街超限卡次 | 山口超限卡次 | 加权后果分 |")
    add("|---|---|---|---|")
    for m in METHODS:
        ev = cb["events"][m]
        add(f"| {METHOD_LABELS[m]} | {ev[SITE_HEJIE]['breach_events']} | "
            f"{ev[SITE_SHANKOU]['breach_events']} | **{cb['weighted_loss'][m]}** |")
    add("")
    add("山口/河街单次处置成本比变化时的最优法：")
    add("")
    add("| 成本比（山口:河街） | 距权估高加权分 | 最近标石加权分 | 费用视角最优 |")
    add("|---|---|---|---|")
    for row in report["cost_sensitivity"]:
        add(f"| {row['ratio_shankou_to_hejie']:.0f} | {row['weighted_loss'][METHOD_IDW]} "
            f"| {row['weighted_loss'][METHOD_NEAREST]} | {METHOD_LABELS[row['winner']]} |")
    add("")
    add("> 主判据只数“是否触发处置”，不依赖费用比值；费用表说明两地得失对处置成本假设的")
    add("> 敏感程度。无论成本比取 1–20，逐卡明细与阈值超限事实不变。")
    add("")

    add("## 五、迟到签卡记录（留给下次比选）")
    add("")
    if report["excluded_late"]:
        add("| 卡号 | 地点 | 签卡时间 | 剔除原因 | 处置 |")
        add("|---|---|---|---|---|")
        for e in report["excluded_late"]:
            add(f"| {e['card']} | {e.get('site') or '—'} | {e.get('signed_at') or '—'} "
                f"| {e['reason']} | 原样登记入下次比选台账，本次不计算、不回改本表 |")
    else:
        add("本次无迟到记录。")
    add("")

    add("## 六、换法与旧版保留")
    add("")
    add("- 选法结果经策略版本表（数据库 `method_policy_state/history`，单事务提交）或")
    add("  原子策略文件（临时文件写入 + fsync + `os.replace` 同盘替换，并留 `.bak`）生效；")
    add("  新单估高在复核单生成时读取当前生效方法。")
    add("- **切换中断保护**：激活在事务提交/原子替换完成前若进程中断或报错，旧策略行/旧策略文件")
    add("  原封不动，新单仍按旧版 **距权估高（`idw`，`domain/idw.py` 始终保留）** 估高；")
    add("  策略文件缺失或损坏时也回退到 `idw`，不会出现无方法可用或半切换状态。")
    add("- 每张已签发的原工作表（`interpolation_sheets`）与签卡（`inscription_cards`）")
    add("  原样保留、不可被换法改写；换法只影响之后的新单。迟到记录与补测标石一并进入下次比选。")
    add("")

    add("## 七、后续建议")
    add("")
    add(f"1. 按本结论将新单估高统一切到 **{d['label']}**，并在策略历史中登记本次比选台账指纹。")
    add("2. 山口现有锚石偏稀、选定方法在该地的最大误差已接近 5 cm 处置线，建议下次比选前")
    add("   在山口补录同测网标石（参照演示中补录 BEN-E 后旧工作表作废重算的规程），")
    add("   新增标石后所有新工作表必须重算。")
    add("3. 本次剔除的迟到签卡与山口补石后的新配对，合并进**下次比选**重新计算、重新选法。")
    add("")
    add("## 签署")
    add("")
    add("| 角色 | 签名 | 日期 |")
    add("|---|---|---|")
    add("| 地志室比选编制 | ＿＿＿＿＿＿ | ＿＿＿＿＿＿ |")
    add("| 河街展台记录复核 | ＿＿＿＿＿＿ | ＿＿＿＿＿＿ |")
    add("| 山口展台记录复核 | ＿＿＿＿＿＿ | ＿＿＿＿＿＿ |")
    add("| 地志室负责人签发（全网选法） | ＿＿＿＿＿＿ | ＿＿＿＿＿＿ |")
    add("")
    return "\n".join(lines)


def write_artifacts(report: dict, out_dir: str | Path,
                    worksheet_path: str | Path | None = None,
                    policy_state: dict | None = None) -> dict:
    """Write markdown worksheet + CSV + JSON atomically-ish into ``out_dir``."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    md = render_worksheet_md(report, policy_state=policy_state)
    csv_text = cards_csv(report)
    json_text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=False)

    written = {"worksheet_md": None, "cards_csv": str(out / "method_comparison_cards.csv"),
               "report_json": str(out / "method_comparison.json")}
    targets = [
        (out / "method_comparison_cards.csv", csv_text, "utf-8-sig"),
        (out / "method_comparison.json", json_text, "utf-8"),
    ]
    if worksheet_path is not None:
        ws = Path(worksheet_path)
        ws.parent.mkdir(parents=True, exist_ok=True)
        targets.append((ws, md, "utf-8"))
        written["worksheet_md"] = str(ws)
    for path, text, enc in targets:
        tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
        with tmp.open("w", encoding=enc, newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    return written


# ---------------------------------------------------------------------------
# 原子文件策略：换法中断仍保留旧版
# ---------------------------------------------------------------------------

def default_policy() -> dict:
    return {
        "active_method": METHOD_IDW,
        "version": 0,
        "updated_at": None,
        "history": [{
            "version": 0, "method": METHOD_IDW, "actor": "system",
            "at": None, "note": "旧版默认：距权估高（domain.idw，代码内始终保留）",
        }],
    }


def load_policy_file(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        return default_policy()
    try:
        with p.open("r", encoding="utf-8") as f:
            doc = json.load(f)
        if doc.get("active_method") not in METHODS or not isinstance(doc.get("version"), int):
            raise ValueError("bad policy document")
        doc.setdefault("history", [])
        return doc
    except (json.JSONDecodeError, ValueError, OSError):
        # 半写/损坏文件不得让新单失去估高法：回退旧版 idw。
        return default_policy()


def active_method_from_file(path: str | Path, default: str = METHOD_IDW) -> str:
    doc = load_policy_file(path)
    return doc.get("active_method") if doc.get("active_method") in METHODS else default


def activate_policy_file(path: str | Path, method: str, *,
                         actor: str = "地志室", note: str = "",
                         now: str | None = None) -> dict:
    """Atomically activate ``method``; a failed/interrupted switch keeps the old file."""
    if method not in METHODS:
        raise DomainError(422, f"未知估高法 {method!r}")
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        # No policy on disk yet: the in-memory v0 is the shipped old default.
        # The first formal selection is always persisted as v1 (even when the
        # chosen method is the old idw itself), so the worksheet's decision
        # has a durable policy record.
        current = default_policy()
    else:
        current = load_policy_file(p)
        if current["active_method"] == method:
            return {**current, "changed": False}
    new_version = int(current["version"]) + 1
    entry = {"version": new_version, "method": method, "actor": actor,
             "at": now or iso_now(), "note": note or f"比选后全网统一切换为 {METHOD_LABELS[method]}"}
    doc = {
        "active_method": method,
        "version": new_version,
        "updated_at": entry["at"],
        "history": list(current.get("history", [])) + [entry],
    }
    if p.exists():
        shutil.copy2(p, p.with_name(p.name + ".bak"))
    tmp = p.with_name(f".{p.name}.tmp-{os.getpid()}")
    try:
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)  # 同目录原子替换：中断只可能留下旧文件或新文件
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return {**doc, "changed": True}
