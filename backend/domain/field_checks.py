"""Capture physical original mark and a same-datum reference level."""
from pydantic import BaseModel, Field

from core.errors import DomainError
from domain import benchmarks,relocations,river_index


class FieldCheck(BaseModel):
    tied_benchmark: str = Field(pattern=river_index.Code)
    original_impression: str = Field(pattern=river_index.Code)
    measured_height: river_index.Height
    field_ref: str = Field(pattern=river_index.Code)


def register(conn,code,body,actor):
    move=relocations.get(conn,code,lock=True)
    original=river_index.mark(conn,move["origin"])
    station=benchmarks.get(conn,body.tied_benchmark)
    if move["state"]!="planned":
        raise DomainError(409,"Signed relocation cannot receive new measurements")
    if original["survey"]!=station["survey"] or not station["usable"]:
        raise DomainError(409,"Field reference must be an active benchmark in the original datum and epoch")
    if body.original_impression!=original["impression"]:
        raise DomainError(409,"Wax impression belongs to another inscription")
    return conn.execute(
        "INSERT INTO field_check VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(relocation) DO UPDATE SET "
        "tied_benchmark=EXCLUDED.tied_benchmark,original_impression=EXCLUDED.original_impression,"
        "measured_height=EXCLUDED.measured_height,field_ref=EXCLUDED.field_ref,checked_by=EXCLUDED.checked_by RETURNING *",
        (code,body.tied_benchmark,body.original_impression,body.measured_height,body.field_ref,actor),
    ).fetchone()
