BEGIN;

CREATE TABLE public.identity_connections (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),

    requester_id uuid NOT NULL
        REFERENCES public.identities(id)
        ON DELETE CASCADE,

    recipient_id uuid NOT NULL
        REFERENCES public.identities(id)
        ON DELETE CASCADE,

    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'accepted', 'declined')),

    created_at timestamptz NOT NULL DEFAULT NOW(),
    responded_at timestamptz,

    CHECK (requester_id <> recipient_id),

    CHECK (
        (status = 'pending' AND responded_at IS NULL)
        OR
        (status IN ('accepted', 'declined')
         AND responded_at IS NOT NULL)
    )
);

CREATE UNIQUE INDEX identity_connections_unique_pair
ON public.identity_connections (
    LEAST(requester_id, recipient_id),
    GREATEST(requester_id, recipient_id)
);

CREATE INDEX identity_connections_requester_idx
ON public.identity_connections(requester_id);

CREATE INDEX identity_connections_recipient_idx
ON public.identity_connections(recipient_id);

CREATE TABLE public.identity_blocks (
    blocker_id uuid NOT NULL
        REFERENCES public.identities(id)
        ON DELETE CASCADE,

    blocked_id uuid NOT NULL
        REFERENCES public.identities(id)
        ON DELETE CASCADE,

    created_at timestamptz NOT NULL DEFAULT NOW(),

    PRIMARY KEY (blocker_id, blocked_id),

    CHECK (blocker_id <> blocked_id)
);

CREATE INDEX identity_blocks_blocked_idx
ON public.identity_blocks(blocked_id);

ALTER TABLE public.identity_connections
ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.identity_blocks
ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.identity_connections FROM PUBLIC;
REVOKE ALL ON public.identity_blocks FROM PUBLIC;

COMMIT;
