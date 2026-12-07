"""Compute power-two interpolation with an auditable holdout error."""
from math import hypot
from statistics import mean

from core.errors import DomainError


def distance(row,east,north):
    return hypot(row["east_m"]-east,row["north_m"]-north)


def estimate(rows,east,north):
    totals=scale=0.0
    for r in rows:
        spacing=distance(r,east,north)
        if spacing < 1e-7:
            return r["height_m"]
        weight=1/spacing**2
        totals+=weight*r["height_m"]
        scale+=weight
    return totals/scale


def model(rows,east,north):
    connections=[r for r in rows if distance(r,east,north)<=160]
    if len(connections)<4:
        raise DomainError(409,"At least four same-datum nearby benchmarks support a relocation")
    if not (min(x["east_m"] for x in connections)<=east<=max(x["east_m"] for x in connections)
            and min(x["north_m"] for x in connections)<=north<=max(x["north_m"] for x in connections)):
        raise DomainError(409,"Destination lies outside the local benchmark support")
    errors=[]
    for ref in connections:
        peers=[x for x in connections if x["code"]!=ref["code"]]
        errors.append(abs(estimate(peers,ref["east_m"],ref["north_m"])-ref["height_m"]))
    return {"predicted_height":round(estimate(connections,east,north),4),
            "holdout_mae":round(mean(errors),4),"anchors":[r["code"] for r in connections]}
