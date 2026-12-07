CREATE TABLE surveys (
    code text PRIMARY KEY, reach text NOT NULL, vertical_datum text NOT NULL, epoch text NOT NULL
);
CREATE TABLE benchmarks (
    code text PRIMARY KEY, survey text NOT NULL REFERENCES surveys(code), mark text NOT NULL,
    east_m double precision NOT NULL, north_m double precision NOT NULL, height_m double precision NOT NULL,
    usable boolean NOT NULL DEFAULT true,
    UNIQUE(survey,east_m,north_m)
);
CREATE TABLE flood_marks (
    code text PRIMARY KEY, survey text NOT NULL REFERENCES surveys(code), stone text NOT NULL,
    old_east double precision NOT NULL, old_north double precision NOT NULL,
    impression text NOT NULL UNIQUE, event_label text NOT NULL
);
