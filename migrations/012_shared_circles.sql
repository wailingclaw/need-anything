-- 012_shared_circles.sql
BEGIN;

-- Separate from personal organizing circles: existing private rows stay untouched.
CREATE TABLE public.identity_shared_circles (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL REFERENCES public.identities(id) ON DELETE CASCADE,
    name text NOT NULL CHECK (name = btrim(name) AND char_length(name) BETWEEN 1 AND 60),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, owner_id)
);
CREATE UNIQUE INDEX identity_shared_circle_owner_name_idx
    ON public.identity_shared_circles (owner_id, lower(name));

-- The owner is implicitly a member. All other participants must accept.
CREATE TABLE public.identity_shared_circle_members (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    circle_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    member_id uuid NOT NULL REFERENCES public.identities(id) ON DELETE CASCADE,
    connection_id uuid NOT NULL REFERENCES public.identity_connections(id) ON DELETE CASCADE,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'declined')),
    invited_at timestamptz NOT NULL DEFAULT now(),
    responded_at timestamptz,
    muted boolean NOT NULL DEFAULT false,
    FOREIGN KEY (circle_id, owner_id) REFERENCES public.identity_shared_circles(id, owner_id) ON DELETE CASCADE,
    CHECK (owner_id <> member_id),
    CHECK ((status = 'pending' AND responded_at IS NULL) OR
           (status IN ('accepted', 'declined') AND responded_at IS NOT NULL)),
    CHECK (status = 'accepted' OR NOT muted),
    UNIQUE (circle_id, member_id),
    UNIQUE (circle_id, connection_id)
);
CREATE INDEX identity_shared_circle_member_status_idx
    ON public.identity_shared_circle_members(member_id, status, invited_at DESC);
CREATE INDEX identity_shared_circle_member_connection_idx
    ON public.identity_shared_circle_members(connection_id);

CREATE FUNCTION public.validate_shared_circle_member()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'pending' THEN
            RAISE EXCEPTION 'Invitation must begin pending' USING ERRCODE = '23514';
        END IF;
    ELSE
        IF (NEW.id, NEW.circle_id, NEW.owner_id, NEW.member_id, NEW.connection_id, NEW.invited_at)
           IS DISTINCT FROM
           (OLD.id, OLD.circle_id, OLD.owner_id, OLD.member_id, OLD.connection_id, OLD.invited_at) THEN
            RAISE EXCEPTION 'Invitation identity cannot change' USING ERRCODE = '23514';
        END IF;
        IF OLD.status <> NEW.status AND OLD.status <> 'pending' THEN
            RAISE EXCEPTION 'Invitation already answered' USING ERRCODE = '23514';
        END IF;
        IF OLD.status <> 'pending' AND NEW.responded_at IS DISTINCT FROM OLD.responded_at THEN
            RAISE EXCEPTION 'Invitation response cannot change' USING ERRCODE = '23514';
        END IF;
    END IF;
    PERFORM 1 FROM public.identity_connections c
    WHERE c.id = NEW.connection_id AND c.status = 'accepted'
      AND ((c.requester_id = NEW.owner_id AND c.recipient_id = NEW.member_id)
        OR (c.requester_id = NEW.member_id AND c.recipient_id = NEW.owner_id))
      AND NOT EXISTS (
          SELECT 1 FROM public.identity_blocks b
          WHERE (b.blocker_id = NEW.owner_id AND b.blocked_id = NEW.member_id)
             OR (b.blocker_id = NEW.member_id AND b.blocked_id = NEW.owner_id)
      ) FOR SHARE OF c;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Accepted unblocked connection required' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER validate_shared_circle_member_row
    BEFORE INSERT OR UPDATE ON public.identity_shared_circle_members
    FOR EACH ROW EXECUTE FUNCTION public.validate_shared_circle_member();

-- Disconnecting removes membership through the FK. Also handle status changes.
CREATE FUNCTION public.remove_shared_members_on_connection_change()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF OLD.status = 'accepted' AND NEW.status <> 'accepted' THEN
        DELETE FROM public.identity_shared_circle_members WHERE connection_id = NEW.id;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER shared_circle_connection_status
    AFTER UPDATE OF status ON public.identity_connections
    FOR EACH ROW EXECUTE FUNCTION public.remove_shared_members_on_connection_change();

ALTER TABLE public.identity_shared_circles ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.identity_shared_circle_members ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.identity_shared_circles FROM PUBLIC;
REVOKE ALL ON public.identity_shared_circle_members FROM PUBLIC;
REVOKE ALL ON FUNCTION public.validate_shared_circle_member() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.remove_shared_members_on_connection_change() FROM PUBLIC;
COMMIT;
