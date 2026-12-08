-- Recheck batches: a comparison run pins one complete clean-ice reference
-- batch.  Late arrivals never mix into a batch already in use; a whole new
-- batch of them is what takes effect, and until it is complete they wait.
CREATE TABLE reference_batches (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    training_digest text NOT NULL UNIQUE CHECK (length(training_digest) = 64),
    sheet text NOT NULL REFERENCES sheets(code),
    stone_set text NOT NULL,
    reference_count integer NOT NULL CHECK (reference_count >= 4),
    pass_limit double precision NOT NULL CHECK (pass_limit > 0),
    sealed_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE reference_batch_members (
    batch_id bigint NOT NULL REFERENCES reference_batches(id),
    ref text NOT NULL REFERENCES clean_reference_throws(ref),
    PRIMARY KEY (batch_id, ref)
);

ALTER TABLE reference_batches
    ADD CONSTRAINT reference_batches_limit_matches_count
    CHECK (pass_limit >= 0.24);

ALTER TABLE throw_comparisons ADD COLUMN reference_batch text
    REFERENCES reference_batches(training_digest);
ALTER TABLE throw_comparisons ADD COLUMN compared_at timestamptz NOT NULL DEFAULT now();

-- The start card keeps the conclusions exactly as they stood when it was
-- signed, so later reads cannot drift with the live comparison rows.
ALTER TABLE draw_start_cards ADD COLUMN results jsonb NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE draw_start_cards ADD COLUMN certified_at timestamptz NOT NULL DEFAULT now();

-- One conclusion per trial tag stays a hard invariant under reruns.
CREATE UNIQUE INDEX throw_comparisons_one_per_tag ON throw_comparisons(throw_tag);
