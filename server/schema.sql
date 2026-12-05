-- PrintOS storage schema. Runs once, on the first start of an empty database, after
-- initdb/01-roles.sh has created the printos_app and printos_janitor roles.
--
-- Design notes
--   * Scan pages are stored as bytea. Deleting a scan deletes its pages in the same
--     statement, so there is nothing to clean up afterwards.
--   * Row-level security stops the print server from ever reading an expired scan, even if
--     the janitor is late. The owner (printos_admin) and the janitor function are not
--     subject to it.
--   * The janitor role can run one function. It cannot read or write any table.

BEGIN;

-- ---------------------------------------------------------------- settings

CREATE TABLE settings (
  key        text PRIMARY KEY,
  value      jsonb NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO settings (key, value) VALUES
  ('retention_hours',  '48'),      -- how long a new scan is kept: 24, 48 or 72
  ('storage_limit_mb', '2048'),    -- oldest scans are removed first when this is exceeded
  ('share_name',       '"PrintOS Office"');

-- ---------------------------------------------------------------- PIN

-- One row, shared by every print server that uses this database.
-- pin_hash is NULL until the first PIN is set from the UI. Hash it in the app (argon2id).
CREATE TABLE auth (
  id              smallint PRIMARY KEY CHECK (id = 1),
  pin_hash        text,
  failed_attempts integer NOT NULL DEFAULT 0 CHECK (failed_attempts >= 0),
  locked_until    timestamptz
);

INSERT INTO auth (id) VALUES (1);

-- ---------------------------------------------------------------- scans

CREATE TABLE scans (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  created_at     timestamptz NOT NULL DEFAULT now(),
  expires_at     timestamptz NOT NULL,            -- filled from settings if left NULL
  name           text NOT NULL,
  format         text NOT NULL CHECK (format IN ('pdf', 'jpg')),
  resolution_dpi smallint CHECK (resolution_dpi > 0),
  colour_mode    text CHECK (colour_mode IN ('color', 'gray', 'bw')),
  duplex         text CHECK (duplex IN ('none', 'native', 'manual')),
  page_count     integer NOT NULL DEFAULT 0 CHECK (page_count >= 0),  -- maintained by trigger
  size_bytes     bigint  NOT NULL DEFAULT 0 CHECK (size_bytes >= 0)   -- maintained by trigger
);

CREATE INDEX scans_created_idx ON scans (created_at DESC);
CREATE INDEX scans_expires_idx ON scans (expires_at);

CREATE TABLE scan_pages (
  scan_id   uuid    NOT NULL REFERENCES scans (id) ON DELETE CASCADE,
  page_no   integer NOT NULL CHECK (page_no > 0),
  side      text    CHECK (side IN ('front', 'back')),   -- NULL for one-sided scans
  mime_type text    NOT NULL CHECK (mime_type IN ('image/jpeg', 'image/png', 'application/pdf')),
  data      bytea   NOT NULL,
  PRIMARY KEY (scan_id, page_no)
);

-- Images are already compressed, so skip the pointless compression pass.
ALTER TABLE scan_pages ALTER COLUMN data SET STORAGE EXTERNAL;

-- Fill expires_at from the retention setting when the app does not supply one.
CREATE FUNCTION printos_set_expiry() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE hours integer;
BEGIN
  IF NEW.expires_at IS NULL THEN
    SELECT (value #>> '{}')::integer INTO hours FROM settings WHERE key = 'retention_hours';
    NEW.expires_at := now() + make_interval(hours => COALESCE(hours, 48));
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER scans_set_expiry BEFORE INSERT ON scans
  FOR EACH ROW EXECUTE FUNCTION printos_set_expiry();

-- Keep page_count and size_bytes honest, so the size limit does not rely on the app.
CREATE FUNCTION printos_count_page() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  UPDATE scans
     SET page_count = page_count + 1,
         size_bytes = size_bytes + octet_length(NEW.data)
   WHERE id = NEW.scan_id;
  RETURN NULL;
END $$;

CREATE TRIGGER scan_pages_count AFTER INSERT ON scan_pages
  FOR EACH ROW EXECUTE FUNCTION printos_count_page();

-- ---------------------------------------------------------------- favourites, activity

CREATE TABLE favourites (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name       text NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
  email      text NOT NULL UNIQUE CHECK (email ~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$'),
  created_at timestamptz NOT NULL DEFAULT now()
);

-- The "Recent" list on the home screen. Trimmed by the janitor.
CREATE TABLE activity (
  id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  at   timestamptz NOT NULL DEFAULT now(),
  text text NOT NULL CHECK (length(text) <= 300)
);

CREATE INDEX activity_at_idx ON activity (at DESC);

-- ---------------------------------------------------------------- expiry and size limit

-- Called every 10 minutes by the janitor (container or systemd timer). Returns the number of scans removed.
CREATE FUNCTION printos_purge_expired() RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  removed     integer := 0;
  step        integer;
  limit_bytes bigint;
BEGIN
  DELETE FROM scans WHERE expires_at <= now();
  GET DIAGNOSTICS removed = ROW_COUNT;

  SELECT ((value #>> '{}')::bigint) * 1024 * 1024 INTO limit_bytes
    FROM settings WHERE key = 'storage_limit_mb';

  -- Over the size limit: remove the oldest scans until under it.
  WHILE limit_bytes IS NOT NULL
        AND (SELECT COALESCE(sum(size_bytes), 0) FROM scans) > limit_bytes LOOP
    DELETE FROM scans
     WHERE id = (SELECT id FROM scans ORDER BY created_at ASC LIMIT 1);
    GET DIAGNOSTICS step = ROW_COUNT;
    EXIT WHEN step = 0;
    removed := removed + step;
  END LOOP;

  -- Keep the activity list short.
  DELETE FROM activity
   WHERE at < now() - interval '30 days'
      OR id NOT IN (SELECT id FROM activity ORDER BY id DESC LIMIT 200);

  RETURN removed;
END $$;

-- ---------------------------------------------------------------- row-level security

ALTER TABLE scans      ENABLE ROW LEVEL SECURITY;
ALTER TABLE scan_pages ENABLE ROW LEVEL SECURITY;

-- The print server only ever sees, changes or adds scans that have not expired.
CREATE POLICY scans_live ON scans
  FOR ALL TO printos_app
  USING      (expires_at > now())
  WITH CHECK (expires_at > now());

CREATE POLICY scan_pages_live ON scan_pages
  FOR ALL TO printos_app
  USING      (EXISTS (SELECT 1 FROM scans s WHERE s.id = scan_id AND s.expires_at > now()))
  WITH CHECK (EXISTS (SELECT 1 FROM scans s WHERE s.id = scan_id AND s.expires_at > now()));

-- ---------------------------------------------------------------- privileges

REVOKE ALL ON DATABASE printos FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL TABLES    IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;

GRANT CONNECT ON DATABASE printos TO printos_app, printos_janitor;
GRANT USAGE   ON SCHEMA public    TO printos_app, printos_janitor;

-- Print server: normal read and write on its own data.
GRANT SELECT, INSERT, UPDATE, DELETE ON scans, scan_pages, favourites, settings, activity TO printos_app;
GRANT SELECT, UPDATE ON auth TO printos_app;

-- Janitor: one function, no tables.
GRANT EXECUTE ON FUNCTION printos_purge_expired() TO printos_janitor;

COMMIT;
