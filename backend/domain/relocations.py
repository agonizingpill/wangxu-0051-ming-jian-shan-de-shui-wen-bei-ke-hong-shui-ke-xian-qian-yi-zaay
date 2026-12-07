"""Open a proposed replica placement against a specific historical stone."""
from pydantic import BaseModel, Field

from core.errors import DomainError
from domain.river_index import Code, LocalM, mark


class Move(BaseModel):
    code: str = Field(pattern=Code)
    original: str = Field(pattern=Code)
    destination_stone: str = Field(pattern=Code)
    east_m: LocalM
    north_m: LocalM


def add(conn,body,actor):
    original=mark(conn,body.original)
    if original["stone"]==body.destination_stone:
        raise DomainError(409,"Replica needs its own stone reference")
    return conn.execute(
        "INSERT INTO relocations(code,origin,requested_by,destination_stone,east_m,north_m) VALUES(%s,%s,%s,%s,%s,%s) RETURNING *",
        (body.code,body.original,actor,body.destination_stone,body.east_m,body.north_m),
    ).fetchone()


def get(conn,code,*,lock=False):
    sql="SELECT * FROM relocations WHERE code=%s"
    row=conn.execute(sql+(" FOR UPDATE" if lock else ""),(code,)).fetchone()
    if row is None:
        raise DomainError(404,"Historical mark proposal not found")
    return row
