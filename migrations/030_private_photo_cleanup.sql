-- Apply before the privacy update. No existing account or list is modified.
BEGIN;
CREATE TABLE IF NOT EXISTS public.wn_photo_cleanup (
    list_id text NOT NULL CHECK (list_id ~ '^[A-Za-z0-9_-]{32}$'),
    photo_id text NOT NULL CHECK (photo_id ~ '^[A-Za-z0-9_-]{32}$'),
    retry_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(list_id,photo_id)
);
CREATE INDEX IF NOT EXISTS wn_photo_cleanup_due ON public.wn_photo_cleanup(retry_at);
ALTER TABLE public.wn_photo_cleanup ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.wn_photo_cleanup FROM PUBLIC;
DO $$
DECLARE r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon','authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=r) THEN
            EXECUTE format('REVOKE ALL ON public.wn_photo_cleanup FROM %I',r);
        END IF;
    END LOOP;
END $$;
COMMIT;
