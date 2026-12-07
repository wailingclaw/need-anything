-- Stage 11C: apply with the matching server release only.
BEGIN;
CREATE TABLE public.wn_managed_lists (
    list_id text PRIMARY KEY REFERENCES public.lists(id) ON DELETE CASCADE,
    owner_id uuid REFERENCES public.identities(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
-- An owner deletion leaves a managed-list marker, never downgrades to legacy access.
CREATE TABLE public.wn_list_access (
    list_id text NOT NULL REFERENCES public.wn_managed_lists(list_id) ON DELETE CASCADE,
    account_id uuid NOT NULL REFERENCES public.identities(id) ON DELETE CASCADE,
    granted_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(list_id, account_id)
);
CREATE INDEX wn_list_access_account_idx ON public.wn_list_access(account_id);
-- Separate expiring QR/link invitations from the list's ordinary access credential.
CREATE TABLE public.wn_list_join_tokens (
    token_hash text PRIMARY KEY CHECK (token_hash ~ '^[0-9a-f]{64}$'),
    list_id text NOT NULL REFERENCES public.wn_managed_lists(list_id) ON DELETE CASCADE,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (expires_at > created_at)
);
CREATE INDEX wn_list_join_tokens_list_idx ON public.wn_list_join_tokens(list_id);
ALTER TABLE public.wn_managed_lists ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.wn_list_access ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.wn_list_join_tokens ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.wn_managed_lists, public.wn_list_access, public.wn_list_join_tokens FROM PUBLIC;
DO $$
DECLARE r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon','authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=r) THEN
            EXECUTE format('REVOKE ALL ON public.wn_managed_lists, public.wn_list_access, public.wn_list_join_tokens FROM %I',r);
        END IF;
    END LOOP;
END $$;
COMMIT;
