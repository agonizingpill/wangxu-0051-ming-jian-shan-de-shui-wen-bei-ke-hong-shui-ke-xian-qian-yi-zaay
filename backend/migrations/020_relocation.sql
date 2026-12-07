CREATE TABLE relocations (
    code text PRIMARY KEY, origin text NOT NULL REFERENCES flood_marks(code), requested_by text NOT NULL,
    destination_stone text NOT NULL, east_m double precision NOT NULL, north_m double precision NOT NULL,
    state text NOT NULL DEFAULT 'planned' CHECK(state IN('planned','certified'))
);
CREATE UNIQUE INDEX one_active_destination ON relocations(destination_stone);
CREATE TABLE interpolation_sheets (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, relocation text NOT NULL REFERENCES relocations(code),
    result jsonb NOT NULL, sample_hash char(64) NOT NULL
);
