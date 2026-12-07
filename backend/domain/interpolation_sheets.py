"""Store measured support and holdout error for a proposed destination."""
from hashlib import sha256
import json

from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain import benchmarks,idw,method_policy,relocations,river_index


def fingerprint(rows):
    return sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def review(conn,code):
    move=relocations.get(conn,code,lock=True)
    if move["state"]!="planned":
        raise DomainError(409,"Historical replica is already certified")
    origin=river_index.mark(conn,move["origin"])
    rows=benchmarks.references(conn,origin["survey"])
    method=method_policy.get_active_method(conn)
    estimates=idw.model(rows,move["east_m"],move["north_m"],method=method)
    estimates["vertical_datum"]=origin["vertical_datum"]
    estimates["survey"]=origin["survey"]
    digest=fingerprint(rows)
    return conn.execute(
        "INSERT INTO interpolation_sheets(relocation,result,sample_hash) VALUES(%s,%s,%s) RETURNING *",
        (code,Jsonb(estimates),digest),
    ).fetchone()


def get(conn,ident):
    row=conn.execute("SELECT * FROM interpolation_sheets WHERE id=%s",(ident,)).fetchone()
    if row is None:
        raise DomainError(404,"Interpolation sheet not found")
    return row
