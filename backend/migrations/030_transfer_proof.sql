CREATE TABLE field_check (
    relocation text PRIMARY KEY REFERENCES relocations(code), tied_benchmark text NOT NULL REFERENCES benchmarks(code),
    original_impression text NOT NULL, measured_height double precision NOT NULL,
    field_ref text NOT NULL UNIQUE, checked_by text NOT NULL
);
CREATE TABLE inscription_cards (
    relocation text PRIMARY KEY REFERENCES relocations(code), card text UNIQUE NOT NULL,
    sheet bigint NOT NULL REFERENCES interpolation_sheets(id), checked_height double precision NOT NULL,
    reference_datum text NOT NULL, signed_by text NOT NULL, signed_at timestamptz NOT NULL DEFAULT now()
);
