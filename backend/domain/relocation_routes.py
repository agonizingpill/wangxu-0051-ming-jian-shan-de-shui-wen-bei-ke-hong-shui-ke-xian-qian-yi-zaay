"""Draft the relocation and run intermittent spatial analysis in a worker."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from core.jobs import enqueue
from domain import interpolation_sheets,relocations

router=APIRouter(tags=["Replica moves"])


@router.post("/relocations",status_code=201)
def add(body:relocations.Move,actor=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return relocations.add(conn,body,actor["username"])


@router.get("/relocations/{code}")
def get(code:str,_actor=Depends(allow())):
    with transaction() as conn:
        return relocations.get(conn,code)


@router.post("/relocations/{code}/interpolate",status_code=202)
def review(code:str,_actor=Depends(allow("operator","admin"))):
    with transaction() as conn:
        relocations.get(conn,code)
        return enqueue(conn,"idw",{"code":code})


@router.get("/sheets/{ident}")
def sheet(ident:int,_actor=Depends(allow())):
    with transaction() as conn:
        return interpolation_sheets.get(conn,ident)
