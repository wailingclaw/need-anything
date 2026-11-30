BEGIN;
ALTER TABLE public.identity_shared_circles ADD COLUMN appearance_icon text NOT NULL DEFAULT 'users' CHECK (appearance_icon IN ('users','house','heart','coffee','briefcase','paw','music','sun'));
ALTER TABLE public.identity_shared_circles ADD COLUMN appearance_color text NOT NULL DEFAULT 'lime' CHECK (appearance_color IN ('lime','ocean','lavender','sunshine','peach','slate'));
COMMIT;
