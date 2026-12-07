"""Benchmarks belong to an immutable survey and shared level datum."""
from pydantic import BaseModel, Field

from core.errors import DomainError
from domain.river_index import Code, Height, LocalM


class Benchmark(BaseModel):
    code: str = Field(pattern=Code)
    survey: str = Field(pattern=Code)
    mark: str = Field(pattern=Code)
    east_m: LocalM
    north_m: LocalM
    height_m: Height


def add(conn,body):
    return conn.execute(
        "INSERT INTO benchmarks(code,survey,mark,east_m,north_m,height_m) VALUES(%s,%s,%s,%s,%s,%s) RETURNING *",
        (body.code,body.survey,body.mark,body.east_m,body.north_m,body.height_m),
    ).fetchone()


def references(conn,survey):
    return conn.execute("SELECT * FROM benchmarks WHERE survey=%s AND usable ORDER BY code",(survey,)).fetchall()


def get(conn,code):
    row=conn.execute("SELECT * FROM benchmarks WHERE code=%s",(code,)).fetchone()
    if row is None:
        raise DomainError(404,"Survey benchmark not found")
    return row
