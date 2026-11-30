BEGIN;

CREATE TABLE public.identity_circles (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),

    owner_id uuid NOT NULL
        REFERENCES public.identities(id)
        ON DELETE CASCADE,

    name text NOT NULL
        CHECK (
            name = btrim(name)
            AND char_length(name) BETWEEN 1 AND 60
        ),

    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX identity_circles_owner_name_idx
    ON public.identity_circles (owner_id, lower(name));

CREATE TABLE public.identity_circle_members (
    circle_id uuid NOT NULL
        REFERENCES public.identity_circles(id)
        ON DELETE CASCADE,

    connection_id uuid NOT NULL
        REFERENCES public.identity_connections(id)
        ON DELETE CASCADE,

    created_at timestamptz NOT NULL DEFAULT now(),

    PRIMARY KEY (circle_id, connection_id)
);

CREATE INDEX identity_circle_members_connection_idx
    ON public.identity_circle_members(connection_id);

CREATE FUNCTION public.validate_identity_circle_member()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog
AS $$
BEGIN
    PERFORM 1
    FROM public.identity_circles AS circle
    JOIN public.identity_connections AS connection
        ON connection.id = NEW.connection_id
    WHERE circle.id = NEW.circle_id
        AND connection.status = 'accepted'
        AND (
            connection.requester_id = circle.owner_id
            OR connection.recipient_id = circle.owner_id
        )
        AND NOT EXISTS (
            SELECT 1
            FROM public.identity_blocks AS block
            WHERE
                (
                    block.blocker_id = connection.requester_id
                    AND block.blocked_id = connection.recipient_id
                )
                OR
                (
                    block.blocker_id = connection.recipient_id
                    AND block.blocked_id = connection.requester_id
                )
        )
    FOR SHARE OF circle, connection;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Circle member must be an accepted connection'
            USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER identity_circle_member_validation
    BEFORE INSERT OR UPDATE
    ON public.identity_circle_members
    FOR EACH ROW
    EXECUTE FUNCTION public.validate_identity_circle_member();

ALTER TABLE public.identity_circles
    ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.identity_circle_members
    ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.identity_circles FROM PUBLIC;

REVOKE ALL ON public.identity_circle_members FROM PUBLIC;

COMMIT;
