BEGIN;
ALTER TABLE public.identity_notifications ADD COLUMN quick_ask_recipient_id uuid REFERENCES public.identity_quick_ask_recipients(id) ON DELETE CASCADE;
ALTER TABLE public.identity_notifications DROP CONSTRAINT identity_notifications_kind_check;
ALTER TABLE public.identity_notifications ADD CONSTRAINT identity_notifications_kind_check CHECK (
 (kind IN ('connection_request','connection_accepted') AND connection_id IS NOT NULL AND shared_invitation_id IS NULL AND list_invitation_id IS NULL AND quick_ask_recipient_id IS NULL)
 OR (kind IN ('circle_invitation','circle_accepted') AND connection_id IS NULL AND shared_invitation_id IS NOT NULL AND list_invitation_id IS NULL AND quick_ask_recipient_id IS NULL)
 OR (kind IN ('list_invitation','list_accepted') AND connection_id IS NULL AND shared_invitation_id IS NULL AND list_invitation_id IS NOT NULL AND quick_ask_recipient_id IS NULL)
 OR (kind IN ('quick_ask_request','quick_ask_response','quick_ask_completed') AND connection_id IS NULL AND shared_invitation_id IS NULL AND list_invitation_id IS NULL AND quick_ask_recipient_id IS NOT NULL)
);
CREATE UNIQUE INDEX identity_notifications_quick_ask_unique ON public.identity_notifications(recipient_id,quick_ask_recipient_id,kind) WHERE quick_ask_recipient_id IS NOT NULL;
COMMIT;
