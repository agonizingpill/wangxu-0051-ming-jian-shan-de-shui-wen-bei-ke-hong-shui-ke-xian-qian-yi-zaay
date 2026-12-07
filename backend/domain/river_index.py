"""Historical river-mark catalog and shared coordinate datum."""
from typing import Annotated

from pydantic import BaseModel, Field

from core.errors import DomainError

Code = r"^[A-Z0-9-]{3,28}$"
LocalM = Annotated[float, Field(ge=-50000, le=50000, allow_inf_nan=False)]
Height = Annotated[float, Field(ge=-50,le=2500,allow_inf_nan=False)]


class Survey(BaseModel):
    code: str = Field(pattern=Code)
    reach: str = Field(min_length=2,max_length=80)
    vertical_datum: str = Field(pattern=Code)
    epoch: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}$")


class Original(BaseModel):
    code: str = Field(pattern=Code)
    survey: str = Field(pattern=Code)
    stone: str = Field(pattern=Code)
    old_east: LocalM
    old_north: LocalM
    impression: str = Field(pattern=Code)
    event_label: str = Field(min_length=3,max_length=60)


def add_survey(conn,body):
    return conn.execute("INSERT INTO surveys VALUES(%s,%s,%s,%s) RETURNING *",
                        (body.code,body.reach,body.vertical_datum,body.epoch)).fetchone()


def add_mark(conn,body):
    return conn.execute("INSERT INTO flood_marks VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                        (body.code,body.survey,body.stone,body.old_east,body.old_north,body.impression,body.event_label)).fetchone()


def mark(conn,code):
    row=conn.execute("SELECT f.*,s.vertical_datum,s.epoch FROM flood_marks f JOIN surveys s ON f.survey=s.code "
                     "WHERE f.code=%s",(code,)).fetchone()
    if row is None:
        raise DomainError(404,"Original inscription not registered")
    return row
