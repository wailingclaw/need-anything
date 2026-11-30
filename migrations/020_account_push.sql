BEGIN;
CREATE TABLE public.identity_push_devices (
 endpoint_hash text PRIMARY KEY CHECK (length(endpoint_hash)=64),
 session_id uuid NOT NULL REFERENCES public.identity_sessions(id) ON DELETE CASCADE,
 subscription jsonb NOT NULL, language text NOT NULL CHECK(language IN ('en','es')),
 enrolled_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX identity_push_devices_session_idx ON public.identity_push_devices(session_id);
CREATE TABLE public.identity_push_attempts (
 notification_id uuid NOT NULL REFERENCES public.identity_notifications(id) ON DELETE CASCADE,
 endpoint_hash text NOT NULL REFERENCES public.identity_push_devices(endpoint_hash) ON DELETE CASCADE,
 attempted_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(notification_id,endpoint_hash)
);
ALTER TABLE public.identity_push_devices ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.identity_push_attempts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.identity_push_devices,public.identity_push_attempts FROM PUBLIC;
ALTER TABLE public.identity_notification_preferences ADD COLUMN list_invitations boolean NOT NULL DEFAULT true, ADD COLUMN list_accepted boolean NOT NULL DEFAULT true;
COMMIT;
