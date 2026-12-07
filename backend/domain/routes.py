"""Compose physical archive, level surveys, and verification paths."""
from fastapi import APIRouter
from domain import card_routes,method_compare_routes,relocation_routes,river_routes

router=APIRouter()
for part in (river_routes,relocation_routes,card_routes,method_compare_routes):
    router.include_router(part.router)
