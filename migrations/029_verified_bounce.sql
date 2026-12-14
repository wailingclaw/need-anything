BEGIN;
ALTER TABLE public.identities
 ADD COLUMN bounce_best integer NOT NULL DEFAULT 0 CHECK(bounce_best>=0),
 ADD COLUMN bounce_share boolean NOT NULL DEFAULT false;
CREATE TABLE public.wn_bounce_run(
 owner_id uuid PRIMARY KEY REFERENCES public.identities(id) ON DELETE CASCADE,
 token uuid NOT NULL DEFAULT gen_random_uuid(),
 started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 position integer NOT NULL DEFAULT 0,
 snapshot jsonb NOT NULL
);
ALTER TABLE public.wn_bounce_run ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.wn_bounce_run FROM PUBLIC;
COMMIT;
