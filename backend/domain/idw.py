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


def nearest_height(rows,east,north):
    """Height of the closest benchmark; equal distances break by code.

    A same-point benchmark is returned directly (distance 0). The deterministic
    ``(distance, code)`` ordering keeps retrospective comparisons reproducible.
    """
    if not rows:
        raise DomainError(409,"At least one same-datum benchmark is required")
    closest=min(rows,key=lambda r:(distance(r,east,north),str(r.get("code",""))))
    return {"height_m":closest["height_m"],"code":closest.get("code"),
            "distance_m":distance(closest,east,north)}


def estimate_method(method,rows,east,north):
    """Dispatch a new-order estimate by the network-wide selected method."""
    if method=="idw":
        return estimate(rows,east,north)
    if method=="nearest":
        return nearest_height(rows,east,north)["height_m"]
    raise DomainError(422,f"Unknown estimation method {method!r}")


def model(rows,east,north,method="idw"):
    connections=[r for r in rows if distance(r,east,north)<=160]
    if len(connections)<4:
        raise DomainError(409,"At least four same-datum nearby benchmarks support a relocation")
    if not (min(x["east_m"] for x in connections)<=east<=max(x["east_m"] for x in connections)
            and min(x["north_m"] for x in connections)<=north<=max(x["north_m"] for x in connections)):
        raise DomainError(409,"Destination lies outside the local benchmark support")
    if method=="nearest":
        predicted=nearest_height(connections,east,north)["height_m"]
        errors=[]
        for ref in connections:
            peers=[x for x in connections if x["code"]!=ref["code"]]
            errors.append(abs(nearest_height(peers,ref["east_m"],ref["north_m"])["height_m"]-ref["height_m"]))
    else:
        if method!="idw":
            raise DomainError(422,f"Unknown estimation method {method!r}")
        predicted=estimate(connections,east,north)
        errors=[]
        for ref in connections:
            peers=[x for x in connections if x["code"]!=ref["code"]]
            errors.append(abs(estimate(peers,ref["east_m"],ref["north_m"])-ref["height_m"]))
    return {"predicted_height":round(predicted,4),
            "holdout_mae":round(mean(errors),4),"anchors":[r["code"] for r in connections],
            "method":method}
