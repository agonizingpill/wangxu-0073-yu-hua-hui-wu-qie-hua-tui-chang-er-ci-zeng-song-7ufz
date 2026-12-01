-- Power-outage supplementary recording of per-bundle room-temperature transfers.
-- A supplement is one idempotent duty submission ("same re-record retries once").
CREATE TABLE outage_supplements (
    id bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    code text PRIMARY KEY,
    offer text NOT NULL REFERENCES donation_offers(code),
    submitted_by text NOT NULL REFERENCES users(username),
    role text NOT NULL DEFAULT 'active' CHECK (role IN ('active', 'archived')),
    state text NOT NULL DEFAULT 'recorded' CHECK (state IN ('recorded', 'estimated', 'failed')),
    job_id bigint REFERENCES jobs(id),
    error text,
    note text,
    created_at timestamptz NOT NULL DEFAULT now(),
    estimated_at timestamptz
);
CREATE INDEX outage_supplements_offer ON outage_supplements(offer, id DESC);

-- Raw per-bundle start/end spans as reported by the duty desk.
CREATE TABLE outage_intervals (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    supplement text NOT NULL REFERENCES outage_supplements(code),
    offer text NOT NULL REFERENCES donation_offers(code),
    bundle text NOT NULL REFERENCES flower_bundles(code),
    started_at timestamptz NOT NULL,
    ended_at timestamptz NOT NULL CHECK (ended_at > started_at),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (supplement, bundle, started_at, ended_at)
);
CREATE INDEX outage_intervals_offer_bundle ON outage_intervals(offer, bundle);
CREATE INDEX outage_intervals_supplement ON outage_intervals(supplement);

-- One mixed-condition, exit-age-accumulated survival assessment per bundle per supplement run.
CREATE TABLE bundle_survival (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    offer text NOT NULL REFERENCES donation_offers(code),
    bundle text NOT NULL REFERENCES flower_bundles(code),
    supplement text NOT NULL REFERENCES outage_supplements(code),
    variety text NOT NULL,
    threshold double precision NOT NULL DEFAULT 0.75 CHECK (threshold BETWEEN 0 AND 1),
    probability double precision NOT NULL CHECK (probability BETWEEN 0 AND 1),
    cool_shape double precision,
    cool_scale_hours double precision,
    room_shape double precision,
    room_scale_hours double precision,
    segment_count integer NOT NULL CHECK (segment_count > 0),
    merged_room_intervals jsonb NOT NULL,
    segments jsonb NOT NULL,
    training_digest text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (offer, bundle, supplement)
);
CREATE INDEX bundle_survival_offer_bundle ON bundle_survival(offer, bundle, id DESC);

-- Immutable snapshot of the merged intervals and per-bundle probabilities adopted by pickup signing.
CREATE TABLE signing_assessments (
    offer text PRIMARY KEY REFERENCES donation_offers(code),
    pickup_offer text NOT NULL UNIQUE REFERENCES recipient_pickups(offer),
    supplement text REFERENCES outage_supplements(code),
    threshold double precision NOT NULL,
    min_probability double precision NOT NULL CHECK (min_probability BETWEEN 0 AND 1),
    interval_count integer NOT NULL CHECK (interval_count >= 0),
    adopted_intervals jsonb NOT NULL,
    bundle_probabilities jsonb NOT NULL,
    adopted_by text NOT NULL REFERENCES users(username),
    adopted_at timestamptz NOT NULL DEFAULT now()
);
