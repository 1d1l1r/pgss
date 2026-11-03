-- Additive migration; existing users and projects are preserved.
BEGIN;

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
