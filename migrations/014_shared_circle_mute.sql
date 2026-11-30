BEGIN;
ALTER TABLE public.identity_shared_circles ADD COLUMN owner_muted boolean NOT NULL DEFAULT false;
COMMIT;
