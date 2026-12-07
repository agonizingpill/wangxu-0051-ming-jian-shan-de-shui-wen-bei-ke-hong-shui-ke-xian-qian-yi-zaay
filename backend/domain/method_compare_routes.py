"""Method-comparison worksheet and the network-wide estimation policy switch."""
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from core.access import allow
from core.db import transaction
from domain import method_compare as mc
from domain import method_policy

router = APIRouter(tags=["Method selection"])


class LedgerRequest(BaseModel):
    cards: list[dict[str, Any]] = Field(min_length=1)
    cutoff: str | None = None
    policies: dict[str, dict[str, Any]] | None = None


class ActivateRequest(BaseModel):
    method: str = Field(pattern=r"^(idw|nearest)$")
    comparison_id: int | None = None
    note: str | None = None


@router.post("/method-comparison/evaluate")
def evaluate(body: LedgerRequest, _actor=Depends(allow("admin", "operator"))):
    """Run the two-method comparison on a supplied ledger (no database needed)."""
    report = mc.build_comparison(body.cards, cutoff=body.cutoff, policies=body.policies)
    return {"report": report, "worksheet_md": mc.render_worksheet_md(report)}


@router.post("/method-comparison/run", status_code=201)
def run(cutoff: str | None = None, actor=Depends(allow("admin", "operator"))):
    """Rebuild the ledger from signed cards, persist the worksheet, return it."""
    with transaction() as conn:
        report = method_policy.build_db_report(conn, cutoff=cutoff)
        row = method_policy.save_comparison(conn, report, actor["username"])
        return {"id": row["id"], "chosen_method": row["chosen_method"],
                "ledger_hash": row["ledger_hash"], "worksheet_md": row["worksheet_md"],
                "report": report}


@router.get("/method-comparisons/{ident}")
def comparison(ident: int, _actor=Depends(allow())):
    with transaction() as conn:
        return method_policy.get_comparison(conn, ident)


@router.get("/method-comparison/latest")
def latest_comparison(_actor=Depends(allow())):
    with transaction() as conn:
        row = method_policy.latest_comparison(conn)
        if row is None:
            from core.errors import DomainError
            raise DomainError(404, "No method comparison has been run")
        return row


@router.get("/method-policy")
def policy(_actor=Depends(allow())):
    with transaction() as conn:
        return {"state": method_policy.get_state(conn),
                "history": method_policy.list_history(conn)}


@router.post("/method-policy/activate")
def activate(body: ActivateRequest, actor=Depends(allow("admin"))):
    """Atomically switch the network-wide new-order estimator; old version stays."""
    with transaction() as conn:
        return method_policy.activate(
            conn, body.method, actor["username"], body.comparison_id, body.note)
