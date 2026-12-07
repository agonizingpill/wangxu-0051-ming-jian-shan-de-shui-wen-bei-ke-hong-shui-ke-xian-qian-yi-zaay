"""Durable estimate jobs for a marked stone."""
from core.errors import DomainError
from domain.interpolation_sheets import review


def run(conn,kind,payload):
    if kind=="idw":
        return review(conn,payload["code"])
    raise DomainError(422,"Unknown inscription reconstruction job")
