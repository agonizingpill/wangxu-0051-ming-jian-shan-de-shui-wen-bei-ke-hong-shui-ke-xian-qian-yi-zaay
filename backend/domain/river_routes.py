"""Register and read historical inscription lines."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import benchmarks, river_index

router=APIRouter(tags=["River archive"])


@router.get("/surveys")
def surveys(_actor=Depends(allow())):
    with transaction() as conn:
        return conn.execute("SELECT * FROM surveys ORDER BY code").fetchall()


@router.post("/surveys",status_code=201)
def survey(body:river_index.Survey,_actor=Depends(allow("admin"))):
    with transaction() as conn:
        return river_index.add_survey(conn,body)


@router.post("/flood-marks",status_code=201)
def archive(body:river_index.Original,_actor=Depends(allow("admin"))):
    with transaction() as conn:
        return river_index.add_mark(conn,body)


@router.get("/flood-marks/{code}")
def status(code:str,_actor=Depends(allow())):
    with transaction() as conn:
        return river_index.mark(conn,code)


@router.post("/benchmarks",status_code=201)
def benchmark(body:benchmarks.Benchmark,_actor=Depends(allow("admin"))):
    with transaction() as conn:
        return benchmarks.add(conn,body)


@router.get("/surveys/{survey}/benchmarks")
def control(survey:str,_actor=Depends(allow())):
    with transaction() as conn:
        return benchmarks.references(conn,survey)
