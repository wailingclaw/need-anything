BEGIN;
ALTER TABLE public.identities
  ADD COLUMN gesture_awards jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(gesture_awards)='object'),
  DROP CONSTRAINT identities_bounce_home_check,
  ADD CONSTRAINT identities_bounce_home_check CHECK (bounce_home IN ('original', 'eclipse', 'parallax', 'amore', 'aura', 'glacier', 'lumen', 'reign', 'orion', 'drift', 'evergreen', 'vesper', 'legacy', 'solstice', 'aureus')),
  DROP CONSTRAINT identities_personal_art_check,
  ADD CONSTRAINT identities_personal_art_check CHECK (personal_art IN ('personal/antlers','personal/artist','personal/bee','personal/books','personal/butterfly','personal/cactus','personal/chef','personal/coffee','personal/compass','personal/crystal','personal/dragonfly','personal/explorer','personal/fox','personal/galaxy','personal/gamer','personal/heart','personal/linked-hearts','personal/lotus','personal/maker','personal/moon-stars','personal/mountains','personal/music','personal/paw-print','personal/photography','personal/plant-lover','personal/rainbow','personal/sunflower','personal/sweet-treat','personal/turtle','personal/wave','wb/0','wb/1','wb/2','wb/3','wb/4','wb/5','wb/6','wb/7','wb/8','wb/9','wb/10','wb/11','wb/12','wb/13','wb/14','wb/15','wb/16','wb/17','wb/18','wb/19','wb/20','wb/21','wb/22','wb/23','wb/24','wb/25','wb/26'));
COMMIT;
