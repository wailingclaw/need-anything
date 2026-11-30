BEGIN;
ALTER TABLE public.identity_notifications
    ALTER COLUMN connection_id DROP NOT NULL,
    ADD COLUMN shared_invitation_id uuid REFERENCES public.identity_shared_circle_members(id) ON DELETE CASCADE;
ALTER TABLE public.identity_notifications DROP CONSTRAINT identity_notifications_kind_check;
ALTER TABLE public.identity_notifications ADD CONSTRAINT identity_notifications_kind_check CHECK (
  (kind IN ('connection_request','connection_accepted') AND connection_id IS NOT NULL AND shared_invitation_id IS NULL)
  OR (kind IN ('circle_invitation','circle_accepted') AND connection_id IS NULL AND shared_invitation_id IS NOT NULL)
);
CREATE UNIQUE INDEX identity_notifications_shared_invitation_unique
 ON public.identity_notifications(recipient_id, shared_invitation_id, kind) WHERE shared_invitation_id IS NOT NULL;
CREATE INDEX identity_notifications_shared_invitation_idx ON public.identity_notifications(shared_invitation_id);
CREATE FUNCTION public.record_shared_circle_notification() RETURNS trigger
 LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    INSERT INTO public.identity_notifications(recipient_id,actor_id,shared_invitation_id,kind)
      VALUES (NEW.member_id,NEW.owner_id,NEW.id,'circle_invitation');
  ELSIF OLD.status <> NEW.status THEN
    DELETE FROM public.identity_notifications WHERE shared_invitation_id=NEW.id AND kind='circle_invitation';
    IF NEW.status='accepted' THEN
      INSERT INTO public.identity_notifications(recipient_id,actor_id,shared_invitation_id,kind)
        VALUES (NEW.owner_id,NEW.member_id,NEW.id,'circle_accepted');
    END IF;
  END IF;
  RETURN NEW;
END; $$;
CREATE TRIGGER shared_circle_notification_event AFTER INSERT OR UPDATE OF status
 ON public.identity_shared_circle_members FOR EACH ROW EXECUTE FUNCTION public.record_shared_circle_notification();
REVOKE ALL ON FUNCTION public.record_shared_circle_notification() FROM PUBLIC;
COMMIT;
