BEGIN;

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS postgis;

CREATE TABLE app_user (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email text NOT NULL UNIQUE CHECK (email = lower(email)),
    display_name text,
    role text NOT NULL DEFAULT 'viewer' CHECK (role IN ('admin', 'operator', 'analyst', 'gis', 'viewer')),
    is_active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_login_at timestamptz
);

CREATE TABLE email_login_code (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email text NOT NULL UNIQUE,
    code_hash bytea NOT NULL,
    expires_at timestamptz NOT NULL,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    consumed_at timestamptz,
    requested_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE user_session (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES app_user(id),
    token_hash bytea NOT NULL UNIQUE,
    csrf_token text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz
);

CREATE TABLE rate_bucket (
    key text PRIMARY KEY,
    started_at timestamptz NOT NULL,
    count integer NOT NULL CHECK (count >= 0)
);

CREATE TABLE staged_import (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_user_id uuid NOT NULL REFERENCES app_user(id),
    mode text NOT NULL CHECK (mode IN ('single_sector', 'multi_sector')),
    root_name text NOT NULL,
    status text NOT NULL DEFAULT 'uploading' CHECK (status IN ('uploading', 'ready', 'confirmed', 'failed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    confirmed_at timestamptz
);

CREATE TABLE staged_upload (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    staged_import_id uuid NOT NULL REFERENCES staged_import(id) ON DELETE CASCADE,
    relative_path text NOT NULL,
    byte_size bigint NOT NULL CHECK (byte_size >= 0),
    sha256 bytea NOT NULL CHECK (octet_length(sha256) = 32),
    uploaded_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (staged_import_id, relative_path)
);

CREATE INDEX staged_upload_import_idx ON staged_upload(staged_import_id);

CREATE TABLE survey_site (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    code text NOT NULL UNIQUE,
    name text NOT NULL,
    description text,
    boundary geometry(MultiPolygon, 4326),
    is_active boolean NOT NULL DEFAULT true
);

CREATE TABLE sector (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id uuid NOT NULL REFERENCES survey_site(id),
    name text NOT NULL,
    normalized_name text NOT NULL,
    boundary geometry(Polygon, 4326),
    is_active boolean NOT NULL DEFAULT true,
    UNIQUE (site_id, normalized_name)
);

CREATE TABLE detector_system (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    code text NOT NULL UNIQUE,
    scintillator_material text NOT NULL,
    crystal_model text,
    crystal_dimensions text,
    crystal_serial text,
    pmt_model text,
    pmt_serial text,
    digitizer_model text,
    digitizer_serial text,
    identification_status text NOT NULL DEFAULT 'declared',
    identification_note text,
    is_active boolean NOT NULL DEFAULT true
);

CREATE TABLE detector_configuration (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    detector_id uuid NOT NULL REFERENCES detector_system(id),
    valid_from timestamptz NOT NULL,
    valid_to timestamptz,
    gain double precision,
    shaping_time_us double precision,
    conversion_gain integer,
    lower_level_discriminator integer,
    upper_level_discriminator integer,
    high_voltage_v double precision,
    factory_resolution_percent_662kev double precision,
    parameters jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_note text,
    CHECK (valid_to IS NULL OR valid_to > valid_from),
    CHECK (conversion_gain IS NULL OR conversion_gain > 0)
);

CREATE TABLE import_job (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id uuid NOT NULL REFERENCES survey_site(id),
    imported_by uuid NOT NULL REFERENCES app_user(id),
    source_root text NOT NULL,
    mode text NOT NULL CHECK (mode IN ('single_sector', 'multi_sector')),
    common_parameters jsonb NOT NULL DEFAULT '{}'::jsonb,
    status text NOT NULL DEFAULT 'staged' CHECK (status IN ('staged', 'confirmed', 'processing', 'completed', 'partially_completed', 'failed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    confirmed_at timestamptz
);

CREATE TABLE import_batch (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    import_job_id uuid NOT NULL REFERENCES import_job(id),
    sector_id uuid NOT NULL REFERENCES sector(id),
    detector_id uuid NOT NULL REFERENCES detector_system(id),
    source_folder_name text NOT NULL,
    survey_mode text NOT NULL CHECK (survey_mode IN ('continuous', 'discrete')),
    coordinate_mode text NOT NULL CHECK (coordinate_mode IN ('embedded_gnss', 'discrete_grid', 'mixed')),
    measurement_date date,
    campaign_or_shift text,
    operator_comment text,
    revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
    status text NOT NULL DEFAULT 'staged',
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (import_job_id, source_folder_name, revision)
);

CREATE TABLE raw_blob (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    sha256 bytea NOT NULL UNIQUE CHECK (octet_length(sha256) = 32),
    byte_size bigint NOT NULL CHECK (byte_size >= 0),
    content bytea NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE raw_file (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id uuid NOT NULL REFERENCES import_batch(id),
    blob_id uuid NOT NULL REFERENCES raw_blob(id),
    relative_path text NOT NULL,
    original_filename text NOT NULL,
    role text NOT NULL CHECK (role IN ('measurement', 'calibration', 'log', 'unsupported')),
    format text CHECK (format IN ('field_csv', 'legacy_chn_csv', 'ortec_chn')),
    filename_claims jsonb NOT NULL DEFAULT '{}'::jsonb,
    imported_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (batch_id, relative_path)
);

CREATE TABLE measurement_run (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id uuid NOT NULL REFERENCES import_batch(id),
    ordinal integer NOT NULL CHECK (ordinal > 0),
    started_at timestamptz,
    ended_at timestamptz,
    boundary_reason text,
    UNIQUE (batch_id, ordinal)
);

CREATE TABLE location (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    raw_latitude text,
    raw_longitude text,
    point geometry(Point, 4326),
    elevation_m double precision,
    source text NOT NULL CHECK (source IN ('embedded', 'grid', 'operator', 'interpolated')),
    quality_flags text[] NOT NULL DEFAULT '{}'
);

CREATE TABLE measurement (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    raw_file_id uuid NOT NULL UNIQUE REFERENCES raw_file(id),
    run_id uuid REFERENCES measurement_run(id),
    sequence_no integer,
    acquired_at timestamptz,
    live_time_s double precision NOT NULL CHECK (live_time_s > 0),
    real_time_s double precision CHECK (real_time_s IS NULL OR real_time_s > 0),
    total_counts integer NOT NULL CHECK (total_counts >= 0),
    reported_calibration jsonb NOT NULL DEFAULT '{}'::jsonb,
    location_id uuid REFERENCES location(id),
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE spectrum (
    measurement_id uuid PRIMARY KEY REFERENCES measurement(id),
    channel_offset integer NOT NULL DEFAULT 0,
    counts integer[] NOT NULL,
    CHECK (array_length(counts, 1) = 1024)
);

CREATE TABLE calibration_event (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id uuid NOT NULL REFERENCES import_batch(id),
    raw_file_id uuid NOT NULL UNIQUE REFERENCES raw_file(id),
    acquired_at timestamptz,
    source_nuclide text NOT NULL DEFAULT 'Cs-137' CHECK (source_nuclide = 'Cs-137'),
    reference_energy_kev double precision NOT NULL DEFAULT 661.657,
    counts integer[] NOT NULL CHECK (array_length(counts, 1) = 1024),
    live_time_s double precision NOT NULL CHECK (live_time_s > 0),
    fit_result jsonb,
    qc_status text
);

CREATE TABLE calibration_model (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    detector_id uuid NOT NULL REFERENCES detector_system(id),
    batch_id uuid REFERENCES import_batch(id),
    algorithm_version text NOT NULL,
    valid_from timestamptz NOT NULL,
    valid_to timestamptz,
    coefficients jsonb NOT NULL,
    covariance jsonb,
    quality jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (valid_to IS NULL OR valid_to > valid_from)
);

CREATE TABLE nuclide_line (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    nuclide text NOT NULL,
    energy_kev double precision NOT NULL CHECK (energy_kev > 0),
    emission_probability double precision CHECK (emission_probability IS NULL OR emission_probability BETWEEN 0 AND 1),
    line_role text NOT NULL DEFAULT 'analysis',
    source text NOT NULL,
    source_version text,
    enabled boolean NOT NULL DEFAULT true,
    UNIQUE (nuclide, energy_kev, source, source_version)
);

CREATE TABLE analysis_profile (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    parameters jsonb NOT NULL,
    created_by uuid NOT NULL REFERENCES app_user(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (name, version)
);

CREATE TABLE analysis_run (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id uuid NOT NULL REFERENCES import_batch(id),
    profile_id uuid NOT NULL REFERENCES analysis_profile(id),
    calibration_model_id uuid REFERENCES calibration_model(id),
    algorithm_version text NOT NULL,
    resolution_model_version text NOT NULL,
    parameters jsonb NOT NULL,
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
    created_by uuid NOT NULL REFERENCES app_user(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz
);

CREATE TABLE analysis_spectrum (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    analysis_run_id uuid NOT NULL REFERENCES analysis_run(id),
    anchor_measurement_id uuid NOT NULL REFERENCES measurement(id),
    window_size integer NOT NULL CHECK (window_size > 0 AND window_size % 2 = 1),
    support_measurement_ids uuid[] NOT NULL,
    summed_live_time_s double precision NOT NULL CHECK (summed_live_time_s > 0),
    support_geometry geometry(LineString, 4326),
    fit_quality jsonb NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE (analysis_run_id, anchor_measurement_id, window_size)
);

CREATE TABLE nuclide_result (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    analysis_spectrum_id uuid NOT NULL REFERENCES analysis_spectrum(id),
    nuclide text NOT NULL,
    estimated_cps double precision NOT NULL,
    standard_uncertainty_cps double precision NOT NULL CHECK (standard_uncertainty_cps >= 0),
    decision_threshold_cps double precision CHECK (decision_threshold_cps IS NULL OR decision_threshold_cps >= 0),
    detection_limit_cps double precision CHECK (detection_limit_cps IS NULL OR detection_limit_cps >= 0),
    detected boolean NOT NULL,
    fit_quality jsonb NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE (analysis_spectrum_id, nuclide)
);

CREATE TABLE qc_event (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_type text NOT NULL,
    entity_id uuid NOT NULL,
    code text NOT NULL,
    severity text NOT NULL CHECK (severity IN ('info', 'warning', 'error')),
    details jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    resolved_by uuid REFERENCES app_user(id),
    resolved_at timestamptz
);

CREATE TABLE export_run (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    analysis_run_id uuid NOT NULL REFERENCES analysis_run(id),
    profile text NOT NULL CHECK (profile IN ('scientific', 'gis_legacy', 'gis_smoothed', 'gis_interpolated')),
    parameters jsonb NOT NULL,
    output_sha256 bytea CHECK (output_sha256 IS NULL OR octet_length(output_sha256) = 32),
    output_filename text,
    output_media_type text,
    output_content bytea,
    created_by uuid NOT NULL REFERENCES app_user(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE export_value (
    export_run_id uuid NOT NULL REFERENCES export_run(id),
    nuclide_result_id uuid NOT NULL REFERENCES nuclide_result(id),
    mapping_value_cps double precision,
    mapping_value_method text NOT NULL,
    PRIMARY KEY (export_run_id, nuclide_result_id)
);

CREATE TABLE audit_event (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    actor_user_id uuid REFERENCES app_user(id),
    action text NOT NULL,
    entity_type text NOT NULL,
    entity_id uuid,
    before_data jsonb,
    after_data jsonb,
    algorithm_version text,
    ip inet,
    user_agent text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX sector_site_idx ON sector(site_id);
CREATE INDEX raw_file_batch_idx ON raw_file(batch_id);
CREATE INDEX measurement_run_time_idx ON measurement(run_id, acquired_at);
CREATE INDEX location_point_gix ON location USING gist(point);
CREATE INDEX analysis_run_batch_idx ON analysis_run(batch_id, created_at);
CREATE INDEX nuclide_result_detected_idx ON nuclide_result(nuclide, detected);
CREATE INDEX qc_event_entity_idx ON qc_event(entity_type, entity_id);
CREATE INDEX audit_event_entity_idx ON audit_event(entity_type, entity_id, created_at);

CREATE TABLE report_recipients (
    id integer PRIMARY KEY,
    emails json NOT NULL,
    updated_by uuid NOT NULL REFERENCES app_user(id),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE map_legend_settings (
    id integer PRIMARY KEY,
    configuration json NOT NULL,
    revision integer NOT NULL DEFAULT 1,
    updated_by uuid NOT NULL REFERENCES app_user(id),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE report_delivery (
    id uuid PRIMARY KEY,
    created_by uuid NOT NULL REFERENCES app_user(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    recipients json NOT NULL,
    export_ids json NOT NULL,
    run_ids json NOT NULL,
    status varchar(20) NOT NULL DEFAULT 'pending',
    filename varchar(255) NOT NULL,
    sha256 varchar(64) NOT NULL,
    error varchar(2000),
    passport json
);

CREATE TABLE chartmap_project (
    id uuid PRIMARY KEY,
    title varchar(150) NOT NULL,
    document json NOT NULL,
    revision integer NOT NULL DEFAULT 1,
    created_by uuid NOT NULL REFERENCES app_user(id),
    updated_by uuid NOT NULL REFERENCES app_user(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_chartmap_project_updated_at ON chartmap_project(updated_at);

CREATE TABLE roseplot_project (
    id uuid PRIMARY KEY,
    title varchar(150) NOT NULL,
    document json NOT NULL,
    revision integer NOT NULL DEFAULT 1,
    created_by uuid NOT NULL REFERENCES app_user(id),
    updated_by uuid NOT NULL REFERENCES app_user(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_roseplot_project_updated_at ON roseplot_project(updated_at);

CREATE TABLE IF NOT EXISTS user_section_access (
	user_id UUID NOT NULL,
	sections JSON NOT NULL,
	revision INTEGER NOT NULL,
	updated_by UUID NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (user_id),
	FOREIGN KEY(user_id) REFERENCES app_user (id),
	FOREIGN KEY(updated_by) REFERENCES app_user (id)
);

CREATE TABLE IF NOT EXISTS user_access_change (
	id UUID NOT NULL,
	actor_id UUID NOT NULL,
	user_id UUID NOT NULL,
	before_data JSON,
	after_data JSON NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(actor_id) REFERENCES app_user (id),
	FOREIGN KEY(user_id) REFERENCES app_user (id)
);

CREATE INDEX IF NOT EXISTS ix_user_access_change_created_at ON user_access_change (created_at);

CREATE INDEX IF NOT EXISTS ix_user_access_change_user_id ON user_access_change (user_id);

CREATE TABLE IF NOT EXISTS gk_import_batch (
	id UUID NOT NULL,
	kind VARCHAR(20) NOT NULL,
	title VARCHAR(150) NOT NULL,
	site_name VARCHAR(150) NOT NULL,
	measurement_date DATE,
	comment VARCHAR(2000) NOT NULL,
	document JSON NOT NULL,
	created_by UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(created_by) REFERENCES app_user (id)
);

CREATE INDEX IF NOT EXISTS ix_gk_import_batch_created_at ON gk_import_batch (created_at);

CREATE INDEX IF NOT EXISTS ix_gk_import_batch_kind ON gk_import_batch (kind);

CREATE INDEX IF NOT EXISTS ix_gk_import_batch_site_name ON gk_import_batch (site_name);

CREATE TABLE IF NOT EXISTS gk_raw_file (
	id UUID NOT NULL,
	batch_id UUID NOT NULL,
	ordinal INTEGER NOT NULL,
	filename VARCHAR(255) NOT NULL,
	content BYTEA NOT NULL,
	sha256 BYTEA NOT NULL,
	byte_size BIGINT NOT NULL,
	parser_version VARCHAR(50) NOT NULL,
	parsed_data JSON NOT NULL,
	metadata_overrides JSON NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (batch_id, ordinal),
	FOREIGN KEY(batch_id) REFERENCES gk_import_batch (id)
);

CREATE INDEX IF NOT EXISTS ix_gk_raw_file_batch_id ON gk_raw_file (batch_id);

COMMIT;
