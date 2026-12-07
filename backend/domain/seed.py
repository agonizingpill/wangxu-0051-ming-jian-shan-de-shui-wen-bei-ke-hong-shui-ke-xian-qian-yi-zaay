"""Two incompatible historic vertical surveys and a local anchor cluster."""


def seed(conn):
    with conn.cursor() as cursor:
        cursor.executemany("INSERT INTO surveys VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",[
            ("SUR-NORTH","High ravine section","DAT-1985","1985-09"),
            ("SUR-SOUTH","Lower chute section","DAT-1963","1963-06"),
        ])
        cursor.executemany(
            "INSERT INTO benchmarks(code,survey,mark,east_m,north_m,height_m) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            [("BEN-A","SUR-NORTH","SILL-A",0,0,13.04),("BEN-B","SUR-NORTH","SILL-B",0,30,13.08),
             ("BEN-C","SUR-NORTH","SILL-C",40,0,13.02),("BEN-D","SUR-NORTH","SILL-D",40,30,13.06),
             ("BEN-X","SUR-SOUTH","SILL-X",15,15,13.05)],
        )
        cursor.execute("INSERT INTO flood_marks VALUES('FM-1954','SUR-NORTH','STONE-14',14,14,'WAX-1954','1954 autumn event') "
                       "ON CONFLICT DO NOTHING")
