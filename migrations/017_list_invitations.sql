BEGIN;
CREATE TABLE public.identity_list_invitations (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 list_id text NOT NULL REFERENCES public.lists(id) ON DELETE CASCADE,
 sender_id uuid NOT NULL REFERENCES public.identities(id) ON DELETE CASCADE,
 recipient_id uuid NOT NULL REFERENCES public.identities(id) ON DELETE CASCADE,
 connection_id uuid NOT NULL REFERENCES public.identity_connections(id) ON DELETE CASCADE,
 key_hash text NOT NULL CHECK (length(key_hash)=64),
 status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','accepted','declined')),
 created_at timestamptz NOT NULL DEFAULT now(),
 expires_at timestamptz NOT NULL DEFAULT (now()+interval '7 days'),
 responded_at timestamptz,
 CHECK (sender_id<>recipient_id),
 CHECK ((status='pending')=(responded_at IS NULL)),
 UNIQUE(list_id,sender_id,recipient_id)
);
CREATE INDEX identity_list_invites_recipient_idx ON public.identity_list_invitations(recipient_id,status);
CREATE INDEX identity_list_invites_connection_idx ON public.identity_list_invitations(connection_id);
ALTER TABLE public.identity_list_invitations ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.identity_list_invitations FROM PUBLIC;
ALTER TABLE public.identity_notifications ADD COLUMN list_invitation_id uuid REFERENCES public.identity_list_invitations(id) ON DELETE CASCADE;
ALTER TABLE public.identity_notifications DROP CONSTRAINT identity_notifications_kind_check;
ALTER TABLE public.identity_notifications ADD CONSTRAINT identity_notifications_kind_check CHECK (
 (kind IN ('connection_request','connection_accepted') AND connection_id IS NOT NULL AND shared_invitation_id IS NULL AND list_invitation_id IS NULL)
 OR (kind IN ('circle_invitation','circle_accepted') AND connection_id IS NULL AND shared_invitation_id IS NOT NULL AND list_invitation_id IS NULL)
 OR (kind IN ('list_invitation','list_accepted') AND connection_id IS NULL AND shared_invitation_id IS NULL AND list_invitation_id IS NOT NULL)
);
CREATE UNIQUE INDEX identity_notifications_list_invite_unique ON public.identity_notifications(recipient_id,list_invitation_id,kind) WHERE list_invitation_id IS NOT NULL;
COMMIT;
