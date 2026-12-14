BEGIN;
-- Stage 1 (027) must already be present. Use original account order for existing members.
LOCK TABLE public.identities IN SHARE ROW EXCLUSIVE MODE;
ALTER TABLE public.identities
 ADD COLUMN gesture_member bigint,
 ADD COLUMN gesture_trips integer NOT NULL DEFAULT 0 CHECK (gesture_trips BETWEEN 0 AND 10),
 ADD COLUMN gesture_fragments integer NOT NULL DEFAULT 0 CHECK (gesture_fragments BETWEEN 0 AND 5),
 ADD COLUMN gesture_seen jsonb NOT NULL DEFAULT '{}'::jsonb;
WITH ranked AS (SELECT id,row_number() OVER(ORDER BY created_at,id) AS n FROM public.identities)
UPDATE public.identities i SET gesture_member=r.n FROM ranked r WHERE r.id=i.id;
ALTER TABLE public.identities ADD UNIQUE(gesture_member);
-- Allocate only after a real insert. A username conflict or rollback must not burn an edition.
CREATE TABLE public.wn_gesture_counter(singleton boolean PRIMARY KEY CHECK(singleton), last_member bigint NOT NULL);
ALTER TABLE public.wn_gesture_counter ENABLE ROW LEVEL SECURITY;
INSERT INTO public.wn_gesture_counter SELECT true,coalesce(max(gesture_member),0) FROM public.identities;
CREATE FUNCTION public.wn_gesture_member_number() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE n bigint;
BEGIN
 UPDATE public.wn_gesture_counter SET last_member=last_member+1 WHERE singleton RETURNING last_member INTO STRICT n;
 UPDATE public.identities SET gesture_member=n WHERE id=NEW.id;
 RETURN NEW;
END $$;
CREATE TRIGGER wn_member_number AFTER INSERT ON public.identities FOR EACH ROW EXECUTE FUNCTION public.wn_gesture_member_number();
-- Evaluate only committed actions associated with the authenticated account.
CREATE FUNCTION public.wn_gesture_refresh(who uuid) RETURNS void
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE
 u public.identities%ROWTYPE;
 gifts jsonb;
 today text := to_char(now() AT TIME ZONE 'UTC','YYYY-MM-DD');
BEGIN
 SELECT * INTO u FROM public.identities WHERE id=who FOR UPDATE;
 IF NOT FOUND THEN RETURN; END IF;
 gifts:=u.gesture_awards;
 IF NOT gifts ? 'amore' AND EXISTS(
   SELECT 1 FROM public.identity_quick_asks a WHERE a.sender_id=who
   AND NOT (a.category='other' AND a.message LIKE '[Quick Request] %')
   AND a.status<>'canceled'
   AND EXISTS (SELECT 1 FROM public.identity_quick_ask_recipients r WHERE r.ask_id=a.id)
 ) THEN gifts:=gifts||jsonb_build_object('amore',today); END IF;
 IF NOT gifts ? 'aura' AND EXISTS(
   SELECT 1 FROM public.identity_quick_asks a WHERE a.sender_id=who
   AND a.category='other' AND a.message LIKE '[Quick Request] %' AND a.status='completed'
   AND EXISTS (SELECT 1 FROM public.identity_quick_ask_recipients r WHERE r.ask_id=a.id AND r.status='yes')
 ) THEN gifts:=gifts||jsonb_build_object('aura',today); END IF;
 IF u.gesture_trips>=1 AND NOT gifts ? 'drift' THEN gifts:=gifts||jsonb_build_object('drift',today); END IF;
 IF u.gesture_trips>=10 AND NOT gifts ? 'evergreen' THEN gifts:=gifts||jsonb_build_object('evergreen',today); END IF;
 IF u.created_at<=now()-interval '30 days' AND NOT gifts ? 'orion' THEN gifts:=gifts||jsonb_build_object('orion',today); END IF;
 IF u.gesture_member<=1000 AND NOT gifts ? 'legacy' THEN gifts:=gifts||jsonb_build_object('legacy',today); END IF;
 IF u.gesture_fragments=5 AND NOT gifts ? 'vesper' THEN gifts:=gifts||jsonb_build_object('vesper',today); END IF;
 IF gifts<>u.gesture_awards THEN UPDATE public.identities SET gesture_awards=gifts WHERE id=who; END IF;
END $$;
REVOKE EXECUTE ON FUNCTION public.wn_gesture_refresh(uuid) FROM PUBLIC;
COMMIT;
