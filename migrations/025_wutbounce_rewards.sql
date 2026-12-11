BEGIN;
ALTER TABLE public.identities
  ADD COLUMN bounce_total integer NOT NULL DEFAULT 0 CHECK (bounce_total BETWEEN 0 AND 5000),
  ADD COLUMN bounce_secret boolean NOT NULL DEFAULT false,
  ADD COLUMN bounce_home text NOT NULL DEFAULT 'original' CHECK (bounce_home IN ('original','eclipse','parallax')),
  DROP CONSTRAINT identities_personal_art_check,
  ADD CONSTRAINT identities_personal_art_check CHECK (personal_art IN ('personal/antlers','personal/artist','personal/bee','personal/books','personal/butterfly','personal/cactus','personal/chef','personal/coffee','personal/compass','personal/crystal','personal/dragonfly','personal/explorer','personal/fox','personal/galaxy','personal/gamer','personal/heart','personal/linked-hearts','personal/lotus','personal/maker','personal/moon-stars','personal/mountains','personal/music','personal/paw-print','personal/photography','personal/plant-lover','personal/rainbow','personal/sunflower','personal/sweet-treat','personal/turtle','personal/wave','wb/0','wb/1','wb/2','wb/3','wb/4','wb/5','wb/6','wb/7','wb/8','wb/9','wb/10','wb/11','wb/12','wb/13'));
COMMIT;
