BEGIN;
-- One request, one independent record per recipient. Only people and accepted shared circles are supported.
CREATE TABLE public.identity_quick_asks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    sender_id uuid NOT NULL REFERENCES public.identities(id) ON DELETE CASCADE,
    category text NOT NULL CHECK (category IN ('groceries','food_drinks','shopping','errands','other')),
    message text NOT NULL CHECK (message = btrim(message) AND char_length(message) BETWEEN 1 AND 500),
    target_kind text NOT NULL CHECK (target_kind IN ('people','shared_circle')),
    shared_circle_id uuid REFERENCES public.identity_shared_circles(id) ON DELETE CASCADE,
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','completed','canceled')),
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL DEFAULT (now() + interval '24 hours'),
    closed_at timestamptz,
    UNIQUE (id,sender_id),
    CHECK ((target_kind = 'shared_circle') = (shared_circle_id IS NOT NULL)),
    CHECK (expires_at > created_at AND expires_at <= created_at + interval '7 days'),
    CHECK ((status = 'open' AND closed_at IS NULL) OR
           (status <> 'open' AND closed_at IS NOT NULL AND closed_at >= created_at))
);
CREATE INDEX identity_quick_asks_sender_idx ON public.identity_quick_asks(sender_id, created_at DESC, id DESC);
CREATE INDEX identity_quick_asks_shared_idx ON public.identity_quick_asks(shared_circle_id) WHERE shared_circle_id IS NOT NULL;
CREATE INDEX identity_quick_asks_expiry_idx ON public.identity_quick_asks(expires_at) WHERE status = 'open';

CREATE TABLE public.identity_quick_ask_recipients (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    ask_id uuid NOT NULL,
    sender_id uuid NOT NULL,
    recipient_id uuid NOT NULL REFERENCES public.identities(id) ON DELETE CASCADE,
    connection_id uuid NOT NULL REFERENCES public.identity_connections(id) ON DELETE CASCADE,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','yes','no')),
    response_text text,
    responded_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (ask_id,sender_id) REFERENCES public.identity_quick_asks(id,sender_id) ON DELETE CASCADE,
    UNIQUE (ask_id,recipient_id),
    UNIQUE (ask_id,connection_id),
    CHECK (sender_id <> recipient_id),
    CHECK ((status = 'pending' AND response_text IS NULL AND responded_at IS NULL) OR
           (status = 'no' AND response_text IS NULL AND responded_at IS NOT NULL) OR
           (status = 'yes' AND response_text IS NOT NULL AND response_text = btrim(response_text)
            AND char_length(response_text) BETWEEN 1 AND 1000 AND responded_at IS NOT NULL)),
    CHECK (responded_at IS NULL OR responded_at >= created_at)
);
CREATE INDEX identity_quick_ask_recipient_inbox_idx ON public.identity_quick_ask_recipients(recipient_id,created_at DESC,id DESC);
CREATE INDEX identity_quick_ask_recipient_connection_idx ON public.identity_quick_ask_recipients(connection_id);

-- Validate both connection and, for shared-circle requests, accepted membership.
-- API must also authenticate the caller, check authorization, serialize concurrent
-- mutations with People/Circles, limit fan-out, and recheck access on reads/push.
CREATE FUNCTION public.validate_quick_ask_recipient() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    ask_row public.identity_quick_asks%ROWTYPE;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'pending' THEN
            RAISE EXCEPTION 'New Quick Ask recipient must begin pending' USING ERRCODE = '23514';
        END IF;
    ELSE
        IF (NEW.id,NEW.ask_id,NEW.sender_id,NEW.recipient_id,NEW.connection_id,NEW.created_at)
            IS DISTINCT FROM (OLD.id,OLD.ask_id,OLD.sender_id,OLD.recipient_id,OLD.connection_id,OLD.created_at) THEN
            RAISE EXCEPTION 'Quick Ask recipient identity cannot change' USING ERRCODE = '23514';
        END IF;
        IF OLD.status <> 'pending' OR NEW.status = 'pending' THEN
            RAISE EXCEPTION 'Quick Ask response must be a first response' USING ERRCODE = '23514';
        END IF;
    END IF;
    PERFORM 1 FROM public.identity_connections c
        WHERE c.id = NEW.connection_id AND c.status = 'accepted'
          AND ((c.requester_id = NEW.sender_id AND c.recipient_id = NEW.recipient_id)
            OR (c.recipient_id = NEW.sender_id AND c.requester_id = NEW.recipient_id))
        FOR SHARE OF c;
    IF NOT FOUND OR EXISTS (SELECT 1 FROM public.identity_blocks b
        WHERE (b.blocker_id = NEW.sender_id AND b.blocked_id = NEW.recipient_id)
           OR (b.blocker_id = NEW.recipient_id AND b.blocked_id = NEW.sender_id)) THEN
        RAISE EXCEPTION 'Accepted unblocked connection required' USING ERRCODE = '23514';
    END IF;
    SELECT * INTO ask_row FROM public.identity_quick_asks a
        WHERE a.id = NEW.ask_id AND a.sender_id = NEW.sender_id
          AND a.status = 'open' AND a.expires_at > clock_timestamp()
        FOR SHARE OF a;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Quick Ask is not open' USING ERRCODE = '23514';
    END IF;
    IF ask_row.target_kind = 'shared_circle' THEN
        IF EXISTS (
            SELECT 1 FROM (VALUES (NEW.sender_id), (NEW.recipient_id)) AS participants(person_id)
            WHERE NOT EXISTS (
                SELECT 1 FROM public.identity_shared_circles s
                WHERE s.id = ask_row.shared_circle_id AND (
                    s.owner_id = participants.person_id OR EXISTS (
                        SELECT 1 FROM public.identity_shared_circle_members m
                        JOIN public.identity_connections c ON c.id=m.connection_id AND c.status='accepted'
                        WHERE m.circle_id = s.id AND m.member_id = participants.person_id
                          AND m.status = 'accepted'
                          AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b
                              WHERE (b.blocker_id=m.owner_id AND b.blocked_id=m.member_id)
                                 OR (b.blocker_id=m.member_id AND b.blocked_id=m.owner_id))
                    )
                )
            )
        ) THEN
            RAISE EXCEPTION 'Accepted shared circle membership required' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER validate_quick_ask_recipient_row BEFORE INSERT OR UPDATE
    ON public.identity_quick_ask_recipients FOR EACH ROW
    EXECUTE FUNCTION public.validate_quick_ask_recipient();

CREATE FUNCTION public.remove_quick_ask_on_connection_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF OLD.status = 'accepted' AND NEW.status <> 'accepted' THEN
        DELETE FROM public.identity_quick_ask_recipients WHERE connection_id = NEW.id;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER quick_ask_connection_status AFTER UPDATE OF status ON public.identity_connections
    FOR EACH ROW EXECUTE FUNCTION public.remove_quick_ask_on_connection_change();

-- Leaving or being removed from a shared circle removes requests to/from that member
-- within that circle. Requests addressed directly are unaffected.
CREATE FUNCTION public.remove_quick_ask_on_shared_membership_delete() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF OLD.status = 'accepted' THEN
        DELETE FROM public.identity_quick_ask_recipients r USING public.identity_quick_asks a
            WHERE r.ask_id = a.id AND a.shared_circle_id = OLD.circle_id
              AND (r.sender_id = OLD.member_id OR r.recipient_id = OLD.member_id);
        DELETE FROM public.identity_quick_asks a
            WHERE a.shared_circle_id = OLD.circle_id AND a.sender_id = OLD.member_id;
    END IF;
    RETURN OLD;
END;
$$;
CREATE TRIGGER quick_ask_shared_membership_delete AFTER DELETE ON public.identity_shared_circle_members
    FOR EACH ROW EXECUTE FUNCTION public.remove_quick_ask_on_shared_membership_delete();

ALTER TABLE public.identity_quick_asks ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.identity_quick_ask_recipients ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.identity_quick_asks FROM PUBLIC;
REVOKE ALL ON public.identity_quick_ask_recipients FROM PUBLIC;
REVOKE ALL ON FUNCTION public.validate_quick_ask_recipient() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.remove_quick_ask_on_connection_change() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.remove_quick_ask_on_shared_membership_delete() FROM PUBLIC;
COMMIT;
