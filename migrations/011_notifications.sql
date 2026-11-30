BEGIN;

CREATE TABLE public.identity_notifications (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    recipient_id uuid NOT NULL REFERENCES public.identities(id) ON DELETE CASCADE,
    actor_id uuid NOT NULL REFERENCES public.identities(id) ON DELETE CASCADE,
    connection_id uuid NOT NULL REFERENCES public.identity_connections(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('connection_request', 'connection_accepted')),
    created_at timestamptz NOT NULL DEFAULT now(),
    read_at timestamptz,
    CHECK (recipient_id <> actor_id),
    UNIQUE (recipient_id, connection_id, kind)
);
CREATE INDEX identity_notifications_recipient_idx
    ON public.identity_notifications (recipient_id, created_at DESC, id DESC);
CREATE INDEX identity_notifications_unread_idx
    ON public.identity_notifications (recipient_id) WHERE read_at IS NULL;
CREATE INDEX identity_notifications_actor_idx
    ON public.identity_notifications (actor_id);
CREATE INDEX identity_notifications_connection_idx
    ON public.identity_notifications (connection_id);

CREATE TABLE public.identity_notification_preferences (
    identity_id uuid PRIMARY KEY REFERENCES public.identities(id) ON DELETE CASCADE,
    connection_requests boolean NOT NULL DEFAULT true,
    connection_accepted boolean NOT NULL DEFAULT true,
    circle_invitations boolean NOT NULL DEFAULT true,
    circle_accepted boolean NOT NULL DEFAULT true,
    quick_ask_requests boolean NOT NULL DEFAULT true,
    quick_ask_responses boolean NOT NULL DEFAULT true,
    quick_ask_completed boolean NOT NULL DEFAULT true,
    show_previews boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- The notification and its connection change commit together. No network I/O.
CREATE FUNCTION public.record_identity_connection_notification()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF OLD.status = NEW.status THEN RETURN NEW; END IF;
        DELETE FROM public.identity_notifications
        WHERE connection_id = NEW.id AND kind = 'connection_request';
    END IF;
    IF NEW.status = 'pending' THEN
        INSERT INTO public.identity_notifications (recipient_id, actor_id, connection_id, kind)
        VALUES (NEW.recipient_id, NEW.requester_id, NEW.id, 'connection_request')
        ON CONFLICT (recipient_id, connection_id, kind) DO NOTHING;
    ELSIF TG_OP = 'UPDATE' AND NEW.status = 'accepted' THEN
        INSERT INTO public.identity_notifications (recipient_id, actor_id, connection_id, kind)
        VALUES (NEW.requester_id, NEW.recipient_id, NEW.id, 'connection_accepted')
        ON CONFLICT (recipient_id, connection_id, kind) DO NOTHING;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER identity_connection_notification_event
    AFTER INSERT OR UPDATE OF status ON public.identity_connections
    FOR EACH ROW EXECUTE FUNCTION public.record_identity_connection_notification();

ALTER TABLE public.identity_notifications ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.identity_notification_preferences ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.identity_notifications FROM PUBLIC;
REVOKE ALL ON public.identity_notification_preferences FROM PUBLIC;
REVOKE ALL ON FUNCTION public.record_identity_connection_notification() FROM PUBLIC;
COMMIT;
