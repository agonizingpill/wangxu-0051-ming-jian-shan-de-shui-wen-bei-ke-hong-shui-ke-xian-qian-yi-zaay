"""Check the historical reconstruction and leave a durable replica card."""
from pydantic import BaseModel, Field

from core.errors import DomainError
from domain import benchmarks, interpolation_sheets, relocations, river_index


class Card(BaseModel):
    sheet: int = Field(gt=0)
    card: str = Field(pattern=river_index.Code)


def sign(conn,code,body,actor):
    move=relocations.get(conn,code,lock=True)
    report=interpolation_sheets.get(conn,body.sheet)
    field=conn.execute("SELECT * FROM field_check WHERE relocation=%s",(code,)).fetchone()
    if move["state"]!="planned" or report["relocation"]!=code:
        raise DomainError(409,"Signed or wrong-scope relocation cannot use this sheet")
    if field is None or field["checked_by"]==actor or move["requested_by"]==actor:
        raise DomainError(409,"A separate signer must review actual field confirmation")
    computed=report["result"]
    current = benchmarks.references(conn, computed["survey"])
    if interpolation_sheets.fingerprint(current) != report["sample_hash"]:
        raise DomainError(409, "Archived survey anchors changed after this sheet")
    if computed["holdout_mae"]>.12 or field["tied_benchmark"] not in computed["anchors"]:
        raise DomainError(409,"Insufficient current benchmark holdout or field anchor")
    if abs(computed["predicted_height"]-field["measured_height"])>.10:
        raise DomainError(409,"Field reading deviates from interpolated height")
    conn.execute("UPDATE relocations SET state='certified' WHERE code=%s",(code,))
    return conn.execute(
        "INSERT INTO inscription_cards(relocation,card,sheet,checked_height,reference_datum,signed_by) "
        "VALUES(%s,%s,%s,%s,%s,%s) RETURNING *",
        (code,body.card,body.sheet,field["measured_height"],computed["vertical_datum"],actor),
    ).fetchone()


def get(conn,code):
    row=conn.execute("SELECT * FROM inscription_cards WHERE relocation=%s",(code,)).fetchone()
    if row is None:
        raise DomainError(404,"Signed inscription card not found")
    return row
