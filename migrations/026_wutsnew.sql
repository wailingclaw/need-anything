-- Apply only to an isolated test DB after 025. Roll back by reverting the app first.
-- Keep these tables on rollback so history remains recoverable.
BEGIN;
CREATE TABLE IF NOT EXISTS public.wn_thread_messages (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 pair_id uuid NOT NULL REFERENCES public.identity_quick_ask_recipients(id) ON DELETE CASCADE,
 author uuid NOT NULL REFERENCES public.identities(id) ON DELETE CASCADE,
 client_id uuid NOT NULL,
 body text NOT NULL CHECK (char_length(btrim(body)) BETWEEN 1 AND 1000),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 read_at timestamptz,
 UNIQUE(pair_id,author,client_id)
);
CREATE INDEX IF NOT EXISTS wn_pair_history ON public.wn_thread_messages(pair_id,id DESC);
ALTER TABLE public.wn_thread_messages ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.wn_thread_messages FROM PUBLIC;
CREATE TABLE IF NOT EXISTS public.wn_inbox_options (
 owner_id uuid PRIMARY KEY REFERENCES public.identities(id) ON DELETE CASCADE,
 options jsonb NOT NULL DEFAULT '{}'
);
ALTER TABLE public.wn_inbox_options ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.wn_inbox_options FROM PUBLIC;
CREATE TABLE IF NOT EXISTS public.wn_inbox_lists (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 list_id text NOT NULL,
 recipient_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES public.identities(id) ON DELETE CASCADE,
 kind text NOT NULL CHECK(kind IN ('start','done','lastCall','changes')),
 trip text,
 edits integer NOT NULL DEFAULT 1,
 created_at timestamptz NOT NULL DEFAULT now(),
 read_at timestamptz,
 dismissed_at timestamptz,
 FOREIGN KEY(list_id,recipient_id) REFERENCES public.wn_list_access(list_id,account_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS wn_list_inbox_idx ON public.wn_inbox_lists(recipient_id,created_at DESC);
ALTER TABLE public.wn_inbox_lists ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.wn_inbox_lists FROM PUBLIC;
COMMIT;
