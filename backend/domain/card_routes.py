"""Capture field control readings and supervisor approval."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import cards,field_checks

router=APIRouter(prefix="/relocations",tags=["Field commit"])


@router.post("/{code}/field",status_code=201)
def inspect(code:str,body:field_checks.FieldCheck,actor=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return field_checks.register(conn,code,body,actor["username"])


@router.post("/{code}/card",status_code=201)
def sign(code:str,body:cards.Card,actor=Depends(allow("admin"))):
    with transaction() as conn:
        return cards.sign(conn,code,body,actor["username"])


@router.get("/{code}/card")
def card(code:str,_actor=Depends(allow())):
    with transaction() as conn:
        return cards.get(conn,code)
