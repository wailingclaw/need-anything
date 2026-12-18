-- One atomic statement, also run by identity-enabled servers at startup.
-- Preserve the exact 027 check. Do not replace an unknown or unvalidated rule.
DO $migration$
DECLARE
    originals constant text[] := ARRAY[
        'personal/antlers', 'personal/artist', 'personal/bee',
        'personal/books', 'personal/butterfly', 'personal/cactus',
        'personal/chef', 'personal/coffee', 'personal/compass',
        'personal/crystal', 'personal/dragonfly', 'personal/explorer',
        'personal/fox', 'personal/galaxy', 'personal/gamer',
        'personal/heart', 'personal/linked-hearts', 'personal/lotus',
        'personal/maker', 'personal/moon-stars', 'personal/mountains',
        'personal/music', 'personal/paw-print', 'personal/photography',
        'personal/plant-lover', 'personal/rainbow', 'personal/sunflower',
        'personal/sweet-treat', 'personal/turtle', 'personal/wave'
    ] || ARRAY(SELECT 'wb/' || i FROM generate_series(0, 26) AS i ORDER BY i);
    additions constant text[] := ARRAY[
        'wn-signature-collector-signature', 'wn-signature-collector-cobalt',
        'wn-signature-collector-champagne', 'wn-signature-collector-obsidian',
        'wn-signature-collector-nacre', 'wn-signature-collector-aurora',
        'wn-signature-collector-rose', 'wn-signature-collector-crystal',
        'wn-signature-collector-orbit', 'wn-signature-collector-honey',
        'wn-signature-collector-velvet', 'wn-signature-collector-forged'
    ];
    original_check text;
    expanded_check text;
    existing_check text;
BEGIN
    -- Match the canonical expressions returned by pg_get_expr for text IN (...).
    SELECT '(personal_art = ANY (ARRAY[' ||
           string_agg(quote_literal(k) || '::text', ', ' ORDER BY n) || ']))'
      INTO original_check
      FROM unnest(originals) WITH ORDINALITY AS a(k,n);
    SELECT '(' || original_check || ' OR (personal_art = ANY (ARRAY[' ||
           string_agg(quote_literal(k) || '::text', ', ' ORDER BY n) || '])))'
      INTO expanded_check
      FROM unnest(additions) WITH ORDINALITY AS a(k,n);

    FOR attempt IN 1..2 LOOP
        SELECT pg_get_expr(conbin, conrelid) INTO existing_check
          FROM pg_catalog.pg_constraint
         WHERE conrelid = 'public.identities'::regclass
           AND conname = 'identities_personal_art_check'
           AND contype = 'c' AND convalidated AND NOT connoinherit;
        IF existing_check = expanded_check THEN RETURN; END IF;
        IF existing_check IS DISTINCT FROM original_check THEN
            RAISE EXCEPTION 'Unexpected personal emblem constraint. Verify migration 027 before applying 031.';
        END IF;
        IF attempt = 1 THEN
            -- Recheck under lock in case a second instance just migrated.
            SET LOCAL lock_timeout = '3s';
            LOCK TABLE public.identities IN ACCESS EXCLUSIVE MODE;
        END IF;
    END LOOP;

    EXECUTE 'ALTER TABLE public.identities
        DROP CONSTRAINT identities_personal_art_check,
        ADD CONSTRAINT identities_personal_art_check CHECK ' || expanded_check;
END
$migration$;
