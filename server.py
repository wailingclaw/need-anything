
"""Need Anything? — collaborative shopping server with PostgreSQL storage."""
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs
import json, secrets, time, os, threading, logging
import hashlib
import re
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from argon2 import PasswordHasher
from argon2.exceptions import (
    VerifyMismatchError,
    VerificationError,
    InvalidHashError
)
import io
import base64
import requests
from PIL import Image, ImageOps
import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from concurrent.futures import ThreadPoolExecutor

PUSH_POOL = ThreadPoolExecutor(max_workers=3)
ROOT = Path(__file__).resolve().parent
LOCK = threading.RLock()


DB_POOL = None

# Stage 2: optional shared template metadata, stored in existing list JSON.
WN_TEMPLATES = {'groceries': {'title': ['Groceries', 'Compras'], 'art': 'market', 'category': ['Category', 'Categoría'], 'groups': [['Produce', 'Frutas y verduras'], ['Dairy', 'Lácteos'], ['Pantry', 'Despensa']], 'items': [['Fruit', 'Fruta', 0], ['Milk', 'Leche', 1], ['Rice', 'Arroz', 2]]}, 'dinner': {'title': ['Dinner', 'Cena'], 'art': 'dinner', 'category': ['Category', 'Categoría'], 'groups': [['Ingredients', 'Ingredientes'], ['Drinks', 'Bebidas'], ['Dessert', 'Postre']], 'items': [['Main ingredients', 'Ingredientes principales', 0], ['Drinks', 'Bebidas', 1], ['Dessert', 'Postre', 2]]}, 'gifts': {'title': ['Gifts', 'Regalos'], 'art': 'gift', 'category': ['Recipient', 'Destinatario'], 'groups': [], 'items': [['Gift ideas', 'Ideas de regalos', -1]], 'amount': True}, 'travel': {'title': ['Travel', 'Viajes'], 'art': 'getaway', 'category': ['Category', 'Categoría'], 'groups': [['Packing', 'Equipaje'], ['Reservations', 'Reservas'], ['Before leaving', 'Antes de salir']], 'items': [['Phone charger', 'Cargador de teléfono', 0], ['Toiletries', 'Artículos de aseo', 0], ['Confirm reservations', 'Confirmar reservas', 1]], 'date': True}, 'projects': {'title': ['Projects', 'Proyectos'], 'art': 'projects', 'category': ['Category', 'Categoría'], 'groups': [['Materials', 'Materiales'], ['Supplies', 'Suministros'], ['Tasks', 'Tareas']], 'items': [['Materials needed', 'Materiales necesarios', 0], ['Tools needed', 'Herramientas necesarias', 1], ['Prepare work area', 'Preparar el área de trabajo', 2]]}, 'bills': {'title': ['Bills', 'Facturas'], 'art': 'notes', 'items': [['Rent', 'Alquiler', -1], ['Electricity', 'Electricidad', -1], ['Internet', 'Internet', -1]], 'amount': True, 'date': True}, 'celebrations': {'title': ['Celebrations', 'Celebraciones'], 'art': 'groups/celebrations', 'category': ['Category', 'Categoría'], 'groups': [['Guests', 'Invitados'], ['Food', 'Comida'], ['Decorations', 'Decoraciones']], 'items': [['Send invitations', 'Enviar invitaciones', 0], ['Plan food', 'Planear la comida', 1], ['Decorations', 'Decoraciones', 2]]}, 'pets': {'title': ['Pets', 'Mascotas'], 'art': 'personal/paw-print', 'category': ['Category', 'Categoría'], 'groups': [['Supplies', 'Suministros'], ['Care', 'Cuidados']], 'items': [['Pet food', 'Comida para mascotas', 0], ['Treats', 'Premios', 0], ['Care appointment', 'Cita de cuidado', 1]], 'date': True}}

def wn_edit_values(item):
    return {
        'name': item['name'], 'qty': item.get('qty') or '',
        'category': item.get('category') or '', 'amountCents': item.get('amountCents'),
        'dueDate': item.get('dueDate') or '',
    }


def wn_merge_edit(item, original, draft):
    # The caller holds the list lock. Never partially apply a disputed edit.
    current = wn_edit_values(item)
    if (not isinstance(original, dict) or original.keys() != current.keys()
            or not all(isinstance(original[k], str) for k in ('name', 'qty', 'category', 'dueDate'))
            or (original['amountCents'] is not None and type(original['amountCents']) is not int)):
        raise ValueError('Invalid original item')
    conflicts = {}
    for key, value in wn_edit_values(draft).items():
        if value == original[key] or value == current[key]:
            continue
        if current[key] != original[key]:
            conflicts[key] = current[key]
        else:
            current[key] = value
    return current, conflicts


def wn_template_fields(kind, data):
    spec = WN_TEMPLATES.get(kind, {})
    out = {}
    if 'category' in spec:
        category = data.get('category', '')
        if not isinstance(category, str) or len(category) > 60:
            raise ValueError('Invalid category')
        if category.strip(): out['category'] = category.strip()
    if spec.get('amount'):
        cents = data.get('amountCents')
        if cents is not None:
            if type(cents) is not int or not 0 <= cents <= 999999999:
                raise ValueError('Invalid amount')
            out['amountCents'] = cents
    if spec.get('date'):
        due = data.get('dueDate', '')
        if not isinstance(due, str): raise ValueError('Invalid date')
        if due:
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', due): raise ValueError('Invalid date')
            datetime.strptime(due, '%Y-%m-%d')
            out['dueDate'] = due
    return out

def wn_template_items(kind, language):
    spec = WN_TEMPLATES[kind]
    idx = 1 if language == 'es' else 0
    items = []
    for en, es, group in spec['items']:
        item = {'id': token(), 'name': (en, es)[idx], 'qty': '', 'done': False, 'addedDuring': None}
        if group >= 0: item['category'] = spec['groups'][group][idx]
        items.append(item)
    return items

# Private identity configuration

IDENTITY_ENABLED = (
    os.environ.get('IDENTITY_ENABLED', 'false').lower()
    == 'true'
)

IDENTITY_COOKIE = '__Host-na_identity'

IDENTITY_SESSION_DAYS = 30
IDENTITY_MAX_SESSIONS = 10
# Server resource protection

REQUEST_TIMEOUT_SECONDS = 30
MAX_CONCURRENT_REQUESTS = 24

REQUEST_SLOTS = threading.BoundedSemaphore(
    MAX_CONCURRENT_REQUESTS
)
IDENTITY_ORIGIN = os.environ.get(
    'IDENTITY_ORIGIN',
    'https://need-anything.onrender.com'
).rstrip('/')
IDENTITY_USERNAME_PATTERN = re.compile(
    r'^[a-z0-9_]{3,24}$'
)

IDENTITY_PASSWORD_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=19456,
    parallelism=1,
    hash_len=32,
    salt_len=16
)

IDENTITY_HASH_SLOTS = threading.BoundedSemaphore(2)
# Dummy password hash for login timing protection

IDENTITY_DUMMY_HASH = (
    IDENTITY_PASSWORD_HASHER.hash(
        secrets.token_urlsafe(32)
    )
    if IDENTITY_ENABLED else None
)
IDENTITY_REGISTRATION_ENABLED = (
    os.environ.get(
        'IDENTITY_REGISTRATION_ENABLED', 'false'
    ).lower() == 'true'
)

IDENTITY_RATE_LOCK = threading.Lock()
IDENTITY_RATE_BUCKETS = {}
IDENTITY_RATE_MAX_BUCKETS = 5000
# Private identity emblem collections

IDENTITY_EMBLEMS = {
    'initials',

    # Nature and outdoors
    'mountain', 'trees', 'leaf', 'flower-2',
    'sprout', 'waves', 'tent', 'compass',

    # Sky and elements
    'sun', 'moon', 'star', 'cloud',
    'snowflake', 'flame', 'zap', 'rainbow',

    # Animals
    'paw-print', 'dog', 'cat', 'bird',
    'fish', 'rabbit', 'turtle', 'squirrel',

    # Food and culinary
    'chef-hat', 'cooking-pot', 'utensils',
    'sandwich', 'coffee', 'pizza', 'cherry',
    'ice-cream-cone', 'apple', 'cookie',
    'cupcake', 'croissant',

    # Creativity and entertainment
    'palette', 'music', 'headphones',
    'gamepad-2', 'camera', 'book-open',
    'guitar', 'pencil',

    # Adventure and movement
    'bike', 'footprints', 'sailboat', 'plane',
    'rocket', 'trophy', 'dumbbell', 'flag',

    # Meaning and personality
    'heart', 'peace', 'infinity', 'gem',
    'anchor', 'key', 'shield', 'sparkles',

    # Fun and quirky
    'smile', 'ghost', 'bot', 'crown',
    'glasses', 'umbrella', 'balloon', 'gift'
}


IDENTITY_EMBLEM_COLORS = {
    'nature': {
        'sand',
        'sunset',
        'meadow',
        'forest',
        'ocean',
        'glacier',
        'lavender',
        'stone'
    },

    'pastel': {
        'sunshine',
        'peach',
        'blush',
        'lilac',
        'periwinkle',
        'sky',
        'mint',
        'lime'
    },

    'metallic': {
        'gold',
        'copper',
        'rose-gold',
        'silver',
        'iron',
        'platinum'
    },

    'neon': {
        'acid-lime',
        'hot-pink',
        'neon-orange',
        'ultraviolet',
        'cyan-glow'
    }
}



def init_pool():
    global DB_POOL

    url = os.environ.get('DATABASE_URL', '')

    if not url:
        raise RuntimeError(
            'DATABASE_URL is missing from Render environment variables'
        )

    DB_POOL = ConnectionPool(
        conninfo=url,
        min_size=1,
        max_size=3,
        timeout=15,
        kwargs={
            'row_factory': dict_row,
            'connect_timeout': 15
        },
        open=False
    )

    DB_POOL.open()
    DB_POOL.wait(timeout=30)


def connect():
    return DB_POOL.connection()


def init():
    with connect() as db:
        if IDENTITY_ENABLED:
            migration = ROOT / 'migrations' / '031_free_signature_emblems.sql'
            db.execute(migration.read_text(encoding='utf-8'))
        db.execute('SELECT 1 FROM public.wn_managed_lists LIMIT 0')
        db.execute('SELECT 1 FROM public.wn_list_access LIMIT 0')
        db.execute('SELECT 1 FROM public.wn_list_join_tokens LIMIT 0')
        db.execute('SELECT 1 FROM public.lists LIMIT 1')
        db.execute('SELECT 1 FROM public.subscriptions LIMIT 1')
        db.execute('SELECT 1 FROM public.list_members LIMIT 1')
        if IDENTITY_ENABLED:
            db.execute('SELECT personal_art FROM public.identities LIMIT 0')
            if os.environ.get('SHARED_CIRCLES_ENABLED', 'false').lower() == 'true':
                db.execute('SELECT group_art FROM public.identity_shared_circles LIMIT 0')
            db.execute('SELECT 1 FROM public.identity_sessions LIMIT 1')
            db.execute('SELECT 1 FROM public.identity_recovery LIMIT 1')
            db.execute('SELECT 1 FROM public.identity_rate_limits LIMIT 1')
    if ACCOUNT_PUSH_ENABLED:
        with connect() as db: db.execute("SELECT 1 FROM public.identity_push_devices LIMIT 1")
    with connect() as db:
        db.execute('SELECT dismissed_at FROM public.identity_notifications LIMIT 0') if IDENTITY_ENABLED else None
        db.execute('SELECT 1 FROM public.wn_list_activity_push LIMIT 0')
    if ACCOUNT_PUSH_ENABLED: start_account_push()
    if os.environ.get('VAPID_PRIVATE_KEY') and os.environ.get('VAPID_CONTACT_EMAIL'):
        threading.Thread(target=wn95_activity_worker,daemon=True,name='list-activity-push').start()
# Stage 11B: authenticated, opt-in public recipe reader with isolated worker.
import subprocess as wn_subprocess
import sys as wn_sys
import importlib.util as wn_importlib
_wn_recipe_spec = wn_importlib.spec_from_file_location('wn_recipe_worker', ROOT/'recipe_worker.py')
_wn_recipe_module = wn_importlib.module_from_spec(_wn_recipe_spec)
_wn_recipe_spec.loader.exec_module(_wn_recipe_module)
_wn_recipe_module.WN_RECIPE_PUBLIC_TEST = IDENTITY_ORIGIN == 'http://localhost:8012' and os.environ.get('WN_RECIPE_PUBLIC_TEST') == 'true'
wn_recipe_url = _wn_recipe_module.wn_recipe_url
wn_recipe_text = _wn_recipe_module.wn_recipe_text
WN_RECIPE_SLOTS = threading.BoundedSemaphore(2)


def wn_recipe_items(raw):
    if not isinstance(raw,list) or not 1<=len(raw)<=40:raise ValueError('Select 1–40 ingredients')
    return [{'id':token(),'name':wn_recipe_text(x,100),'qty':'','done':False,'addedDuring':None} for x in raw]


def wn_recipe_enabled(handler):
    if not IDENTITY_ENABLED or os.environ.get('WN_RECIPE_ENABLED','').lower()!='true':return False
    # Only the explicitly configured HTTPS production origin, or the isolated local test.
    if IDENTITY_ORIGIN=='http://localhost:8012':return handler.client_address[0]=='127.0.0.1'
    u=urlparse(IDENTITY_ORIGIN)
    return u.scheme=='https' and bool(u.hostname) and not (u.username or u.password or u.path or u.query or u.fragment)


def wn_recipe_preview(url):
    host,path=wn_recipe_url(url)
    # Do not pass database credentials, proxy variables, cloud keys or push keys.
    env={k:os.environ[k] for k in ('SystemRoot','SYSTEMROOT','WINDIR','LANG','LC_ALL') if k in os.environ}
    if _wn_recipe_module.WN_RECIPE_PUBLIC_TEST:env['WN_RECIPE_PUBLIC_TEST']='true'
    p=wn_subprocess.run([wn_sys.executable,'-I','-B',str(ROOT/'recipe_worker.py')],
        input=json.dumps({'url':'https://'+host+path}).encode('ascii'),
        stdout=wn_subprocess.PIPE,stderr=wn_subprocess.DEVNULL,
        timeout=23,check=True,env=env,cwd=ROOT)
    if len(p.stdout)>32768:raise ValueError('recipe_page_unavailable')
    out=json.loads(p.stdout)
    if 'error' in out:raise ValueError(out['error'])
    r=out['result']
    if not isinstance(r['items'],list) or not 1<=len(r['items'])<=40 or r['source']!=host:raise ValueError('recipe_page_unavailable')
    return {'name':wn_recipe_text(r['name'],60),'items':[wn_recipe_text(x,100) for x in r['items']],'source':host}


def wn_recipe_api(handler):
    if not wn_recipe_enabled(handler):return handler.reply(404,{'error':'recipe_disabled'})
    if not handler.valid_identity_request():return handler.reply(403,{'error':'Invalid request origin or type'})
    with connect() as db:actor=handler.current_identity(db)
    if actor is None:return handler.reply(401,{'error':'recipe_signin'})
    if not identity_rate_allowed('recipe:global',12,60) or not identity_rate_allowed('recipe:'+str(actor['id']),4,60):return handler.reply(429,{'error':'recipe_busy'})
    try:
        data=handler.read_identity_json()
        if not isinstance(data,dict):raise ValueError('Invalid recipe URL')
        url=data.get('url');wn_recipe_url(url)
    except (ValueError,TypeError) as e:return handler.reply(400,{'error':'recipe_site_unsupported' if str(e)=='recipe_site_unsupported' else 'invalid_recipe_url'})
    if not WN_RECIPE_SLOTS.acquire(blocking=False):return handler.reply(429,{'error':'recipe_busy'})
    try:
        result=wn_recipe_preview(url)
        # Recheck session after the remote request; never return results to a revoked session.
        with connect() as db:verified=handler.current_identity(db)
        if verified is None or verified['id']!=actor['id']:return handler.reply(401,{'error':'recipe_signin'})
        return handler.reply(200,result)
    except (ValueError,TypeError,KeyError,OSError,wn_subprocess.SubprocessError,RecursionError) as e:
        code=str(e)
        return handler.reply(422,{'error':code if code in {'recipe_access_blocked','recipe_page_unavailable','recipe_no_data','recipe_multiple','recipe_site_unsupported'} else 'recipe_page_unavailable'})
    finally:WN_RECIPE_SLOTS.release()



def token():
    return secrets.token_urlsafe(24)
# Private identity helpers

def normalize_username(value):
    if not isinstance(value, str):
        raise ValueError('Invalid username')

    username = value.strip().lower()

    if username.startswith('@'):
        username = username[1:]

    if not IDENTITY_USERNAME_PATTERN.fullmatch(username):
        raise ValueError('Invalid username')

    return username


def validate_identity_password(password):
    if not isinstance(password, str):
        raise ValueError('Invalid password')

    if not 8 <= len(password) <= 128:
        raise ValueError(
            'Password must contain 8 to 128 characters'
        )

    try:
        encoded = password.encode('utf-8')
    except UnicodeEncodeError:
        raise ValueError('Invalid password characters')

    if len(encoded) > 512:
        raise ValueError('Password too large')

    if '\x00' in password:
        raise ValueError('Invalid password characters')

    return password

def validate_display_name(value):
    if not isinstance(value, str):
        raise ValueError('Invalid display name')

    name = value.strip()

    if not 1 <= len(name) <= 40:
        raise ValueError('Invalid display name')

    if any(not char.isprintable() for char in name):
        raise ValueError('Invalid display name')

    return name
def identity_secret():
    return secrets.token_urlsafe(32)


def identity_secret_hash(value):
    return hashlib.sha256(
        value.encode('utf-8')
    ).hexdigest()


class IdentityBusyError(Exception):
    pass


def hash_identity_password(password):
    if not IDENTITY_HASH_SLOTS.acquire(blocking=False):
        raise IdentityBusyError()

    try:
        return IDENTITY_PASSWORD_HASHER.hash(password)
    finally:
        IDENTITY_HASH_SLOTS.release()


def verify_identity_password(password_hash, password):
    if not IDENTITY_HASH_SLOTS.acquire(blocking=False):
        raise IdentityBusyError()

    try:
        return IDENTITY_PASSWORD_HASHER.verify(
            password_hash,
            password
        )
    except (
        VerifyMismatchError,
        VerificationError,
        InvalidHashError
    ):
        return False
    finally:
        IDENTITY_HASH_SLOTS.release()


STANDARD_PERSONAL_ART_IDS = frozenset(['personal/antlers', 'personal/artist', 'personal/bee', 'personal/books', 'personal/butterfly', 'personal/cactus', 'personal/chef', 'personal/coffee', 'personal/compass', 'personal/crystal', 'personal/dragonfly', 'personal/explorer', 'personal/fox', 'personal/galaxy', 'personal/gamer', 'personal/heart', 'personal/linked-hearts', 'personal/lotus', 'personal/maker', 'personal/moon-stars', 'personal/mountains', 'personal/music', 'personal/paw-print', 'personal/photography', 'personal/plant-lover', 'personal/rainbow', 'personal/sunflower', 'personal/sweet-treat', 'personal/turtle', 'personal/wave'])
# Free personal emblems. Keep profile IDs and public PNG routes on the same
# explicit list, separate from earned WutBounce badges and Home characters.
SIGNATURE_COLLECTOR_SLUGS = (
    'signature', 'cobalt', 'champagne', 'obsidian', 'nacre', 'aurora',
    'rose', 'crystal', 'orbit', 'honey', 'velvet', 'forged',
)
PERSONAL_ART_IDS = STANDARD_PERSONAL_ART_IDS.union(
    'wn-signature-collector-' + slug for slug in SIGNATURE_COLLECTOR_SLUGS
)
BOUNCE_LIMITS = (5, 15, 30, 50, 75, 100, 150, 200, 300, 500, 1000, 5000)
GESTURES = ('amore', 'aura', 'glacier', 'lumen', 'reign', 'orion', 'drift', 'evergreen', 'vesper', 'legacy', 'solstice', 'aureus')
BOUNCE_BADGES = frozenset(f'wb/{i}' for i in range(27))

def bounce_unlocked(row, index):
    if index == 26:
        return True
    if 14 <= index < 26:
        return GESTURES[index-14] in (row.get('gesture_awards') or {})
    if index in (12, 13):
        return row['bounce_secret']
    return row['bounce_total'] >= BOUNCE_LIMITS[index]

GROUP_ART_IDS = frozenset(['group-beach-life', 'group-books', 'group-care-support', 'group-celebrations', 'group-couples', 'group-crafts', 'group-family', 'group-fishing', 'group-fitness', 'group-friends', 'group-gaming', 'group-gardening', 'group-good-vibes', 'group-grill-cook', 'group-movie-night', 'group-music', 'group-neighborhood', 'group-outdoors', 'group-projects', 'group-rv-life', 'group-school', 'group-sports', 'group-volunteer-crew', 'group-work'])

def valid_art(value, allowed):
    return value is None or (isinstance(value, str) and value in allowed)

def public_identity(row, *, own=False):
    # Preserve stored legacy choices without serving the retired collection.
    retired = row['emblem_collection'] == 'artwork'
    return {
        'id': str(row['id']),
        'username': row['username'],
        'displayName': row['username'],  # Legacy response key; never expose the old display name.
        'emblem': 'initials' if retired else row['emblem'],
        'emblemColor': 'sand' if retired else row['emblem_color'],
        'emblemCollection': 'nature' if retired else row['emblem_collection'],
        'personalArt': row.get('personal_art') if row.get('personal_art') in PERSONAL_ART_IDS | BOUNCE_BADGES else None,
        **({'bounce': {'total': row['bounce_total'], 'secret': row['bounce_secret'], 'home': row['bounce_home'], 'awards': row.get('gesture_awards') or {}}} if own and 'bounce_total' in row else {})
    }

# Private identity rate limiting

def identity_rate_allowed(key, limit, window):
    now = time.monotonic()

    with IDENTITY_RATE_LOCK:
        expired = [
            bucket_key
            for bucket_key, bucket in IDENTITY_RATE_BUCKETS.items()
            if bucket['expires'] <= now
        ]

        for bucket_key in expired:
            del IDENTITY_RATE_BUCKETS[bucket_key]

        bucket = IDENTITY_RATE_BUCKETS.get(key)

        if bucket is None:
            if len(IDENTITY_RATE_BUCKETS) >= IDENTITY_RATE_MAX_BUCKETS:
                return False

            bucket = {
                'count': 0,
                'expires': now + window
            }

            IDENTITY_RATE_BUCKETS[key] = bucket

        if bucket['count'] >= limit:
            return False

        bucket['count'] += 1

        return True

# Persistent identity rate limiting

def persistent_identity_rate_allowed(
    key, limit, window
):
    with connect() as db:

        # Periodically remove expired rate-limit records.
        if secrets.randbelow(100) == 0:
            db.execute(
                '''
                DELETE FROM public.identity_rate_limits
                WHERE expires_at <= NOW()
                '''
            )

        row = db.execute(
            '''
            INSERT INTO public.identity_rate_limits
                (bucket_key, request_count, expires_at)
            VALUES (
                %s,
                1,
                NOW() + (%s * INTERVAL '1 second')
            )
            ON CONFLICT (bucket_key)
            DO UPDATE SET
                request_count = CASE
                    WHEN identity_rate_limits.expires_at <= NOW()
                    THEN 1
                    ELSE identity_rate_limits.request_count + 1
                END,
                expires_at = CASE
                    WHEN identity_rate_limits.expires_at <= NOW()
                    THEN EXCLUDED.expires_at
                    ELSE identity_rate_limits.expires_at
                END
            WHERE identity_rate_limits.expires_at <= NOW()
                OR identity_rate_limits.request_count < %s
            RETURNING request_count
            ''',
            (key, window, limit)
        ).fetchone()

    return row is not None
# Private identity action limits

def identity_action_allowed(action, username):
    username = normalize_username(username)
    account_key = identity_secret_hash(username)

    if action == 'register':
        return persistent_identity_rate_allowed(
            'identity:register:global', 10, 3600
        )

    if action == 'login':
        return persistent_identity_rate_allowed(
            'identity:login:' + account_key,
            10, 300
        )

    if action == 'recover':
        return persistent_identity_rate_allowed(
            'identity:recover:' + account_key,
            5, 900
        )

    return False
# Private identity registration

def register_identity(username, display_name, password, discoverable=True):
    if type(discoverable) is not bool:
        raise ValueError("Invalid discoverability preference")
    username = normalize_username(username)
    display_name = username
    password = validate_identity_password(password)

    password_hash = hash_identity_password(password)

    recovery_key = identity_secret()
    recovery_hash = identity_secret_hash(recovery_key)

    with connect() as db:
        identity = db.execute(
            '''
            INSERT INTO public.identities
                (username, display_name, password_hash, emblem, emblem_collection, emblem_color, discoverable, allow_requests)
            VALUES (%s, %s, %s, 'initials', 'nature', 'sand', %s, %s)
            ON CONFLICT (username) DO NOTHING
            RETURNING *
            ''',
            (username, display_name, password_hash, discoverable, discoverable)
        ).fetchone()

        if identity is None:
            return None

        db.execute(
            '''
            INSERT INTO public.identity_recovery
                (identity_id, recovery_hash)
            VALUES (%s, %s)
            ''',
            (identity['id'], recovery_hash)
        )

        raw_token = create_identity_session(
            db, identity['id']
        )

    return {
        'identity': public_identity(identity, own=True),
        'recoveryKey': recovery_key,
        'sessionToken': raw_token
    }
# Private identity sign-in

def authenticate_identity(username, password):
    username = normalize_username(username)
    password = validate_identity_password(password)

    with connect() as db:
        identity = db.execute(
            '''
            SELECT id, password_hash
            FROM public.identities
            WHERE username = %s
            ''',
            (username,)
        ).fetchone()

    if identity is None:
        verify_identity_password(
            IDENTITY_DUMMY_HASH,
            password
        )
        return None

    original_hash = identity['password_hash']

    if not verify_identity_password(
        original_hash, password
    ):
        return None

    with connect() as db:
        current = db.execute(
            '''
            SELECT *
            FROM public.identities
            WHERE id = %s
            FOR UPDATE
            ''',
            (identity['id'],)
        ).fetchone()

        if current is None:
            return None

        if not secrets.compare_digest(
            current['password_hash'],
            original_hash
        ):
            return None

        raw_token = create_identity_session(
            db, current['id']
        )

    return {
        'identity': public_identity(current, own=True),
        'sessionToken': raw_token
    }
# Private identity recovery

def recover_identity(username, recovery_key, new_password):
    username = normalize_username(username)
    new_password = validate_identity_password(new_password)

    if not isinstance(recovery_key, str):
        raise ValueError('Invalid recovery key')

    if not re.fullmatch(
        r'[A-Za-z0-9_-]{43}', recovery_key
    ):
        raise ValueError('Invalid recovery key')

    recovery_hash = identity_secret_hash(recovery_key)

    with connect() as db:
        identity = db.execute(
            '''
            SELECT i.id, r.recovery_hash
            FROM public.identities AS i
            JOIN public.identity_recovery AS r
                ON r.identity_id = i.id
            WHERE i.username = %s
            ''',
            (username,)
        ).fetchone()

    if identity is None:
        return None

    if not secrets.compare_digest(
        identity['recovery_hash'],
        recovery_hash
    ):
        return None

    password_hash = hash_identity_password(new_password)

    new_recovery_key = identity_secret()
    new_recovery_hash = identity_secret_hash(
        new_recovery_key
    )

    with connect() as db:
        current = db.execute(
            '''
            SELECT *
            FROM public.identities
            WHERE id = %s
            FOR UPDATE
            ''',
            (identity['id'],)
        ).fetchone()

        if current is None:
            return None

        recovery = db.execute(
            '''
            SELECT recovery_hash
            FROM public.identity_recovery
            WHERE identity_id = %s
            FOR UPDATE
            ''',
            (identity['id'],)
        ).fetchone()

        if recovery is None:
            return None

        if not secrets.compare_digest(
            recovery['recovery_hash'],
            recovery_hash
        ):
            return None

        updated = db.execute(
            '''
            UPDATE public.identities
            SET password_hash = %s,
                updated_at = NOW()
            WHERE id = %s
            RETURNING *
            ''',
            (password_hash, identity['id'])
        ).fetchone()

        db.execute(
            '''
            UPDATE public.identity_recovery
            SET recovery_hash = %s,
                created_at = NOW()
            WHERE identity_id = %s
            ''',
            (new_recovery_hash, identity['id'])
        )

        db.execute(
            '''
            UPDATE public.identity_sessions
            SET revoked_at = NOW()
            WHERE identity_id = %s
                AND revoked_at IS NULL
            ''',
            (identity['id'],)
        )

        raw_token = create_identity_session(
            db, identity['id']
        )

    return {
        'identity': public_identity(updated, own=True),
        'recoveryKey': new_recovery_key,
        'sessionToken': raw_token
    }

# Private identity personalization

def update_identity_profile(raw_token, data):
    fields = set(data)
    if fields in ({'accountId', 'personalArt'}, {'accountId', 'homeSkin'}):
        with connect() as db:
            identity = find_identity_session(db, raw_token)
            if identity is None or str(identity['id']) != data['accountId']:
                return None
            row = db.execute('SELECT * FROM public.identities WHERE id=%s FOR UPDATE',
                             (identity['id'],)).fetchone()
            if row is None or lock_identity_session(db, raw_token, row['id']) is None:
                return None
            if 'homeSkin' in data:
                skin = data['homeSkin']
                if skin not in ('original', 'eclipse', 'parallax', *GESTURES):
                    raise ValueError('Unknown Home character')
                index = 14 + GESTURES.index(skin) if skin in GESTURES else {'original':26, 'eclipse':10, 'parallax':13}[skin]
                if not bounce_unlocked(row, index):
                    raise ValueError('Home character is locked')
                sql, args = 'bounce_home=%s', (skin,)
            else:
                choice = data['personalArt']
                if not valid_art(choice, PERSONAL_ART_IDS | BOUNCE_BADGES):
                    raise ValueError('Unknown emblem')
                if choice in BOUNCE_BADGES and not bounce_unlocked(row, int(choice[3:])):
                    raise ValueError('Emblem is locked')
                sql, args = 'personal_art=%s', (choice,)
            updated = db.execute('UPDATE public.identities SET ' + sql +
                                 ', updated_at=NOW() WHERE id=%s RETURNING *',
                                 (*args, row['id'])).fetchone()
        return {'identity': public_identity(updated, own=True)}

    # An emblem-only update cannot overwrite privacy or legacy settings.
    if set(data) == {'personalArt'}:
        choice = data['personalArt']
        if not valid_art(choice, PERSONAL_ART_IDS):
            raise ValueError('Invalid personal emblem')
        with connect() as db:
            identity = find_identity_session(db, raw_token)
            if identity is None:
                return None
            current = db.execute('SELECT id FROM public.identities WHERE id=%s FOR UPDATE', (identity['id'],)).fetchone()
            if current is None or lock_identity_session(db, raw_token, identity['id']) is None:
                return None
            updated = db.execute('UPDATE public.identities SET personal_art=%s, updated_at=NOW() WHERE id=%s RETURNING *', (choice, identity['id'])).fetchone()
        return {'identity': public_identity(updated, own=True), 'metallicUnlocked': True,
                'discoverable': updated['discoverable'], 'allowRequests': updated['allow_requests']}
    # Privacy-only update cannot overwrite an emblem or other profile fields.
    if set(data) == {'discoverable', 'allowRequests'}:
        discoverable, allow_requests = data['discoverable'], data['allowRequests']
        if type(discoverable) is not bool or type(allow_requests) is not bool:
            raise ValueError('Invalid privacy preference')
        with connect() as db:
            identity = find_identity_session(db, raw_token)
            if identity is None:
                return None
            current = db.execute('SELECT id FROM public.identities WHERE id=%s FOR UPDATE', (identity['id'],)).fetchone()
            if current is None or lock_identity_session(db, raw_token, identity['id']) is None:
                return None
            updated = db.execute('UPDATE public.identities SET discoverable=%s, allow_requests=%s, updated_at=NOW() WHERE id=%s RETURNING *', (discoverable, allow_requests, identity['id'])).fetchone()
        return {'identity': public_identity(updated, own=True), 'metallicUnlocked': True,
                'discoverable': updated['discoverable'], 'allowRequests': updated['allow_requests']}
    # Public identity is the authenticated username, not a client-supplied name.
    emblem = data.get('emblem')
    collection = data.get('emblemCollection')
    color = data.get('emblemColor')

    discoverable = data.get('discoverable')
    allow_requests = data.get('allowRequests')
    personal_art = data.get('personalArt')
    if not valid_art(personal_art, PERSONAL_ART_IDS):
        raise ValueError('Invalid personal emblem')

    if not isinstance(emblem, str):
        raise ValueError('Invalid emblem')

    if emblem not in IDENTITY_EMBLEMS:
        raise ValueError('Invalid emblem')

    if not isinstance(collection, str):
        raise ValueError('Invalid emblem collection')

    if collection not in IDENTITY_EMBLEM_COLORS:
        raise ValueError('Invalid emblem collection')

    if not isinstance(color, str):
        raise ValueError('Invalid emblem color')

    if color not in IDENTITY_EMBLEM_COLORS[collection]:
        raise ValueError('Invalid emblem color')

    if type(discoverable) is not bool:
        raise ValueError('Invalid privacy preference')

    if type(allow_requests) is not bool:
        raise ValueError('Invalid request preference')

    with connect() as db:
        identity = find_identity_session(
            db, raw_token
        )

        if identity is None:
            return None

        current = db.execute(
            '''
            SELECT *
            FROM public.identities
            WHERE id = %s
            FOR UPDATE
            ''',
            (identity['id'],)
        ).fetchone()

        if current is None:
            return None

        session = lock_identity_session(
            db, raw_token, identity['id']
        )

        if session is None:
            return None



        updated = db.execute(
            '''
            UPDATE public.identities
            SET display_name = %s,
                emblem = %s,
                emblem_color = %s,
                emblem_collection = %s,
                personal_art = CASE WHEN %s THEN %s ELSE personal_art END,
                discoverable = %s,
                allow_requests = %s,
                updated_at = NOW()
            WHERE id = %s
            RETURNING *
            ''',
            (
                current['username'],
                emblem,
                color,
                collection,
                'personalArt' in data, personal_art,
                discoverable,
                allow_requests,
                identity['id']
            )
        ).fetchone()

    return {
        'identity': public_identity(updated, own=True),
        'metallicUnlocked': True,
        'discoverable': updated['discoverable'],
        'allowRequests': updated['allow_requests']
    }


# Private identity deletion

def wn_erase_locked_list(db, lid, raw):
    # Only called after permission checks and a list row lock.
    if not re.fullmatch(r'[A-Za-z0-9_-]{32}',lid):
        raise ValueError('Invalid managed list')
    obj=json.loads(raw) if isinstance(raw,str) else raw
    photos={item['photo'] for item in obj['items'] if isinstance(item,dict)
            and isinstance(item.get('photo'),str) and re.fullmatch(r'[A-Za-z0-9_-]{32}',item['photo'])}
    if photos:
        db.execute("""INSERT INTO public.wn_photo_cleanup(list_id,photo_id)
                      SELECT %s,unnest(%s::text[]) ON CONFLICT DO NOTHING""",(lid,sorted(photos)))
    db.execute('DELETE FROM public.wn_list_activity_push WHERE list_id=%s',(lid,))
    db.execute('DELETE FROM public.subscriptions WHERE list_id=%s',(lid,))
    db.execute('DELETE FROM public.list_members WHERE list_id=%s',(lid,))
    db.execute('DELETE FROM public.lists WHERE id=%s',(lid,))


def wn_remove_private_lists(db, owner):
    # Serialize against joins and list changes. Recheck access after taking the lock.
    owned=db.execute("""SELECT list_id FROM public.wn_managed_lists
                        WHERE owner_id=%s ORDER BY list_id""",(owner,)).fetchall()
    for row in owned:
        lid=row['list_id']
        locked=db.execute('SELECT data FROM public.lists WHERE id=%s FOR UPDATE',(lid,)).fetchone()
        if not locked:continue
        managed=db.execute('SELECT owner_id FROM public.wn_managed_lists WHERE list_id=%s FOR UPDATE',(lid,)).fetchone()
        if not managed or managed['owner_id']!=owner:continue
        if db.execute('SELECT 1 FROM public.wn_list_access WHERE list_id=%s AND account_id<>%s LIMIT 1',(lid,owner)).fetchone():
            continue
        wn_erase_locked_list(db,lid,locked['data'])


def wn_cleanup_batch():
    # Lease work, commit, then contact storage without holding any database locks.
    with connect() as db:
        jobs=db.execute("""WITH due AS (
            SELECT list_id,photo_id FROM public.wn_photo_cleanup
            WHERE retry_at<=now() ORDER BY retry_at LIMIT 100 FOR UPDATE SKIP LOCKED
        ) UPDATE public.wn_photo_cleanup q SET retry_at=now()+interval '5 minutes'
        FROM due WHERE q.list_id=due.list_id AND q.photo_id=due.photo_id
        RETURNING q.list_id,q.photo_id""").fetchall()
        if not jobs:return 0
        # A referenced ID must never be purged, even if an old queue entry
        # survived. Keep its lease so a concurrent final unlink cannot be lost.
        rows=db.execute('SELECT id,data FROM public.lists WHERE id=ANY(%s::text[])',
                        (list({j['list_id'] for j in jobs}),)).fetchall()
        protected=set()
        unreadable=set()
        for row in rows:
            try:
                data=json.loads(row['data']) if isinstance(row['data'],str) else row['data']
                if not isinstance(data['items'],list):raise ValueError('List items unavailable')
                protected.update((row['id'],item.get('photo')) for item in data['items'])
            except (KeyError,ValueError,TypeError,AttributeError):
                unreadable.add(row['id'])
                logging.warning('Photo cleanup deferred for unreadable list')
    count=len(jobs)
    jobs=[j for j in jobs if j['list_id'] not in unreadable
          and (j['list_id'],j['photo_id']) not in protected]
    if not jobs:return count
    paths=[photo_path(j['list_id'],j['photo_id']) for j in jobs]
    result=storage_request('DELETE',f'object/{PHOTO_BUCKET}',json={'prefixes':paths})
    if not 200<=result.status_code<300:raise RuntimeError('Photo deletion not confirmed')
    with connect() as db:
        db.execute("""DELETE FROM public.wn_photo_cleanup q USING unnest(%s::text[],%s::text[]) AS done(lid,pid)
                      WHERE q.list_id=done.lid AND q.photo_id=done.pid""",
                   ([j['list_id'] for j in jobs],[j['photo_id'] for j in jobs]))
    return count


def wn_cleanup_worker():
    while not DB_POOL.closed:
        try:
            if wn_cleanup_batch()==100:continue
        except Exception as exc:
            logging.warning('Photo cleanup pending: %s',type(exc).__name__)
        time.sleep(60)


def delete_identity(raw_token, password, expected_owner):
    password = validate_identity_password(password)

    with connect() as db:
        identity = find_identity_session(
            db, raw_token
        )

        if identity is None or str(identity['id'])!=expected_owner:
            return 'unauthorized'

        credentials = db.execute(
            '''
            SELECT password_hash
            FROM public.identities
            WHERE id = %s
            ''',
            (identity['id'],)
        ).fetchone()

    if credentials is None:
        return 'unauthorized'

    if not persistent_identity_rate_allowed(
        'identity:delete:account:'
        + str(identity['id']),
        5, 900
    ):
        return 'rate_limited'

    original_hash = credentials['password_hash']

    if not verify_identity_password(
        original_hash, password
    ):
        return 'invalid_password'

    with connect() as db:
        current = db.execute(
            '''
            SELECT password_hash
            FROM public.identities
            WHERE id = %s
            FOR UPDATE
            ''',
            (identity['id'],)
        ).fetchone()

        if current is None:
            return 'unauthorized'

        if not secrets.compare_digest(
            current['password_hash'],
            original_hash
        ):
            return 'invalid_password'

        session = lock_identity_session(
            db, raw_token, identity['id']
        )

        if session is None:
            return 'unauthorized'

        wn_remove_private_lists(db,identity['id'])
        for access in db.execute('SELECT list_id FROM public.wn_list_access WHERE account_id=%s ORDER BY list_id',(identity['id'],)).fetchall():
            # Match explicit departure. Foreign keys alone do not clear presence,
            # list push registrations or reusable invitation links.
            wn_remove_access(db,access['list_id'],identity['id'])
        db.execute(
            '''
            DELETE FROM public.identities
            WHERE id = %s
            ''',
            (identity['id'],)
        )

    return 'deleted'
# Private identity sessions

def create_identity_session(db, identity_id):
    # Remove expired and revoked sessions.
    db.execute(
        '''
        DELETE FROM public.identity_sessions
        WHERE identity_id = %s
            AND (
                expires_at <= NOW()
                OR revoked_at IS NOT NULL
            )
        ''',
        (identity_id,)
    )

    # Make room for the new session.
    db.execute(
        '''
        DELETE FROM public.identity_sessions
        WHERE id IN (
            SELECT id
            FROM public.identity_sessions
            WHERE identity_id = %s
            ORDER BY created_at DESC, id DESC
            OFFSET %s
        )
        ''',
        (
            identity_id,
            IDENTITY_MAX_SESSIONS - 1
        )
    )

    raw_token = identity_secret()
    token_hash = identity_secret_hash(raw_token)

    expires_at = (
        datetime.now(timezone.utc)
        + timedelta(days=IDENTITY_SESSION_DAYS)
    )

    db.execute(
        '''
        INSERT INTO public.identity_sessions
            (identity_id, token_hash, expires_at)
        VALUES (%s, %s, %s)
        ''',
        (identity_id, token_hash, expires_at)
    )

    return raw_token


def find_identity_session(db, raw_token):
    if not isinstance(raw_token, str):
        return None

    if not re.fullmatch(r'[A-Za-z0-9_-]{43}', raw_token):
        return None

    token_hash = identity_secret_hash(raw_token)

    return db.execute(
        '''
        SELECT
            i.id,
            i.username,
            i.display_name,
            i.emblem,
            i.emblem_color,
            i.emblem_collection, i.personal_art, i.bounce_total, i.bounce_secret, i.bounce_home, i.gesture_awards,
            i.metallic_unlocked,
            i.discoverable,
            i.allow_requests,
            s.id AS session_id
        FROM public.identity_sessions AS s
        JOIN public.identities AS i
            ON i.id = s.identity_id
        WHERE s.token_hash = %s
            AND s.revoked_at IS NULL
            AND s.expires_at > NOW()
        ''',
        (token_hash,)
    ).fetchone()

def lock_identity_session(db, raw_token, identity_id):
    if not isinstance(raw_token, str):
        return None

    if not re.fullmatch(r'[A-Za-z0-9_-]{43}', raw_token):
        return None

    return db.execute(
        '''
        SELECT id
        FROM public.identity_sessions
        WHERE token_hash = %s
            AND identity_id = %s
            AND revoked_at IS NULL
            AND expires_at > clock_timestamp()
        FOR UPDATE
        ''',
        (
            identity_secret_hash(raw_token),
            identity_id
        )
    ).fetchone()
def revoke_identity_session(db, raw_token):
    if not isinstance(raw_token, str):
        return

    if not re.fullmatch(r'[A-Za-z0-9_-]{43}', raw_token):
        return

    db.execute(
        '''
        UPDATE public.identity_sessions
        SET revoked_at = NOW()
        WHERE token_hash = %s
            AND revoked_at IS NULL
        ''',
        (identity_secret_hash(raw_token),)
    )


# Private identity session rotation

def rotate_previous_identity_session(
    previous_token, new_token
):
    if previous_token is None:
        return

    if secrets.compare_digest(
        previous_token, new_token
    ):
        return

    try:
        with connect() as db:
            revoke_identity_session(
                db, previous_token
            )

    except Exception:
        logging.error(
            'Previous identity session rotation failed'
        )
# Private identity cookies

def make_identity_cookie(raw_token):
    cookie = SimpleCookie()

    cookie[IDENTITY_COOKIE] = raw_token

    cookie[IDENTITY_COOKIE]['path'] = '/'
    cookie[IDENTITY_COOKIE]['secure'] = True
    cookie[IDENTITY_COOKIE]['httponly'] = True
    cookie[IDENTITY_COOKIE]['samesite'] = 'Strict'
    cookie[IDENTITY_COOKIE]['max-age'] = (
        IDENTITY_SESSION_DAYS * 86400
    )

    return cookie.output(header='').strip()


def clear_identity_cookie():
    cookie = SimpleCookie()

    cookie[IDENTITY_COOKIE] = ''

    cookie[IDENTITY_COOKIE]['path'] = '/'
    cookie[IDENTITY_COOKIE]['secure'] = True
    cookie[IDENTITY_COOKIE]['httponly'] = True
    cookie[IDENTITY_COOKIE]['samesite'] = 'Strict'
    cookie[IDENTITY_COOKIE]['max-age'] = 0

    return cookie.output(header='').strip()


# Trusted browser push service providers


TRUSTED_PUSH_HOSTS = {
    'fcm.googleapis.com',
    'web.push.apple.com',
    'updates.push.services.mozilla.com'
}


def valid_push_endpoint(endpoint):
    if not isinstance(endpoint, str):
        return False

    if not 1 <= len(endpoint) <= 4096:
        return False

    if any(
        char.isspace() or ord(char) < 32
        for char in endpoint
    ):
        return False

    if '\\' in endpoint:
        return False

    try:
        parsed = urlparse(endpoint)
        host = parsed.hostname

        if (
            parsed.scheme != 'https'
            or not host
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in (None, 443)
            or parsed.fragment
            or not parsed.path.startswith('/')
        ):
            return False

        if host in TRUSTED_PUSH_HOSTS:
            return True

        if host.endswith('.notify.windows.com'):
            return True

        return False

    except ValueError:
        return False


class PushRequestSession(requests.Session):
    def request(self, method, url, **kwargs):
        if not valid_push_endpoint(url):
            raise ValueError('Untrusted push endpoint')

        kwargs['allow_redirects'] = False
        kwargs['timeout'] = (5, 10)

        return super().request(method, url, **kwargs)

# Account device push: no user content or list keys in lock-screen payloads.
ACCOUNT_PUSH_ENABLED = os.environ.get('ACCOUNT_PUSH_ENABLED','false').lower()=='true'
# After acceptance the same inbox row carries later messages. Both sides
# use the reply preference, even when the original row was a request.
ACCOUNT_PUSH_VISIBILITY = """WITH visible AS (
  SELECT n.id, n.kind, n.connection_id, n.created_at, n.read_at,
         NULL::uuid AS shared_invitation_id, NULL::uuid AS circle_id, NULL::text AS circle_name,
         NULL::uuid AS list_invitation_id, NULL::text AS list_name, NULL::text AS list_status,
         i.id AS actor_id, i.username, i.display_name,
         i.emblem, i.emblem_color, i.emblem_collection, i.personal_art, NULL::uuid AS quick_ask_recipient_id
  FROM public.identity_notifications n
  JOIN public.identities i ON i.id = n.actor_id
  JOIN public.identity_connections c ON c.id = n.connection_id
  WHERE n.recipient_id = %s
    AND ((n.kind = 'connection_request' AND c.status = 'pending'
          AND c.recipient_id = n.recipient_id AND c.requester_id = n.actor_id)
      OR (n.kind = 'connection_accepted' AND c.status = 'accepted'
          AND c.requester_id = n.recipient_id AND c.recipient_id = n.actor_id))
    AND NOT EXISTS (
      SELECT 1 FROM public.identity_blocks b
      WHERE (b.blocker_id = n.recipient_id AND b.blocked_id = n.actor_id)
         OR (b.blocker_id = n.actor_id AND b.blocked_id = n.recipient_id)
    )
  UNION ALL
  SELECT n.id,n.kind,n.connection_id,n.created_at,n.read_at,
         m.id,c.id,c.name,NULL::uuid,NULL::text,NULL::text,i.id AS actor_id,i.username,i.display_name,
         i.emblem,i.emblem_color,i.emblem_collection, i.personal_art,NULL::uuid
  FROM public.identity_notifications n
  JOIN public.identity_shared_circle_members m ON m.id=n.shared_invitation_id
  JOIN public.identity_shared_circles c ON c.id=m.circle_id
  JOIN public.identity_connections k ON k.id=m.connection_id AND k.status='accepted'
  JOIN public.identities i ON i.id=n.actor_id
  WHERE %s AND n.recipient_id=%s
    AND ((n.kind='circle_invitation' AND m.status='pending' AND n.recipient_id=m.member_id AND n.actor_id=m.owner_id)
      OR (n.kind='circle_accepted' AND m.status='accepted' AND n.recipient_id=m.owner_id AND n.actor_id=m.member_id))
    AND ((k.requester_id=m.owner_id AND k.recipient_id=m.member_id)
      OR (k.recipient_id=m.owner_id AND k.requester_id=m.member_id))
    AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b
      WHERE (b.blocker_id=m.owner_id AND b.blocked_id=m.member_id)
         OR (b.blocker_id=m.member_id AND b.blocked_id=m.owner_id))
  UNION ALL
  SELECT n.id,n.kind,n.connection_id,n.created_at,n.read_at,
         NULL::uuid,NULL::uuid,NULL::text,v.id,l.data::jsonb->>'name',v.status,
         i.id,i.username,i.display_name,i.emblem,i.emblem_color,i.emblem_collection, i.personal_art,NULL::uuid
  FROM public.identity_notifications n
  JOIN public.identity_list_invitations v ON v.id=n.list_invitation_id
  JOIN public.lists l ON l.id=v.list_id
  JOIN public.identity_connections k ON k.id=v.connection_id AND k.status='accepted'
  JOIN public.identities i ON i.id=n.actor_id
  WHERE %s AND n.recipient_id=%s AND v.expires_at>now()
    AND ((n.kind='list_invitation' AND v.status IN ('pending','accepted') AND n.recipient_id=v.recipient_id AND n.actor_id=v.sender_id)
      OR (n.kind='list_accepted' AND v.status='accepted' AND n.recipient_id=v.sender_id AND n.actor_id=v.recipient_id))
    AND ((k.requester_id=v.sender_id AND k.recipient_id=v.recipient_id) OR (k.recipient_id=v.sender_id AND k.requester_id=v.recipient_id))
    AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b WHERE (b.blocker_id=v.sender_id AND b.blocked_id=v.recipient_id) OR (b.blocker_id=v.recipient_id AND b.blocked_id=v.sender_id))
  UNION ALL
  SELECT n.id,CASE WHEN n.kind='quick_ask_request' AND r.status='yes'
                   THEN 'quick_ask_response' ELSE n.kind END,n.connection_id,n.created_at,n.read_at,
         NULL::uuid,NULL::uuid,NULL::text,NULL::uuid,NULL::text,NULL::text,
         i.id,i.username,i.display_name,i.emblem,i.emblem_color,i.emblem_collection, i.personal_art,r.id
  FROM public.identity_notifications n
  JOIN public.identity_quick_ask_recipients r ON r.id=n.quick_ask_recipient_id
  JOIN public.identity_quick_asks a ON a.id=r.ask_id
  JOIN public.identity_connections k ON k.id=r.connection_id AND k.status='accepted'
  JOIN public.identities i ON i.id=n.actor_id
  WHERE %s AND n.recipient_id=%s
    AND ((n.kind='quick_ask_request' AND n.recipient_id=r.recipient_id AND n.actor_id=r.sender_id
          AND ((r.status='pending' AND a.status='open' AND a.expires_at>now())
               OR (r.status='yes' AND n.created_at>r.responded_at AND (a.status='open' OR n.created_at>a.closed_at))))
      OR (n.kind='quick_ask_response' AND n.recipient_id=r.sender_id AND n.actor_id=r.recipient_id AND r.status IN ('yes','no')
          AND (n.created_at<=r.responded_at OR (r.status='yes' AND (a.status='open' OR n.created_at>a.closed_at))))
      OR (n.kind='quick_ask_completed' AND n.recipient_id=r.recipient_id AND n.actor_id=r.sender_id AND a.status='completed'))
    AND ((k.requester_id=r.sender_id AND k.recipient_id=r.recipient_id) OR (k.recipient_id=r.sender_id AND k.requester_id=r.recipient_id))
    AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b WHERE (b.blocker_id=r.sender_id AND b.blocked_id=r.recipient_id) OR (b.blocker_id=r.recipient_id AND b.blocked_id=r.sender_id))
    AND (a.shared_circle_id IS NULL OR (EXISTS (SELECT 1 FROM public.identity_shared_circles sc WHERE sc.id=a.shared_circle_id AND (sc.owner_id=r.sender_id OR EXISTS (SELECT 1 FROM public.identity_shared_circle_members m JOIN public.identity_connections mc ON mc.id=m.connection_id AND mc.status='accepted' WHERE m.circle_id=sc.id AND m.member_id=r.sender_id AND m.status='accepted' AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b WHERE (b.blocker_id=sc.owner_id AND b.blocked_id=m.member_id) OR (b.blocker_id=m.member_id AND b.blocked_id=sc.owner_id)))) AND (sc.owner_id=r.recipient_id OR EXISTS (SELECT 1 FROM public.identity_shared_circle_members m JOIN public.identity_connections mc ON mc.id=m.connection_id AND mc.status='accepted' WHERE m.circle_id=sc.id AND m.member_id=r.recipient_id AND m.status='accepted' AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b WHERE (b.blocker_id=sc.owner_id AND b.blocked_id=m.member_id) OR (b.blocker_id=m.member_id AND b.blocked_id=sc.owner_id)))))))
) SELECT v.kind FROM visible v JOIN public.identity_notifications n ON n.id=v.id WHERE v.id=%s AND n.dismissed_at IS NULL"""
ACCOUNT_PUSH_PREFS = {'connection_request':'connection_requests','connection_accepted':'connection_accepted','circle_invitation':'circle_invitations','circle_accepted':'circle_accepted','quick_ask_request':'quick_ask_requests','quick_ask_response':'quick_ask_responses','quick_ask_completed':'quick_ask_completed','list_invitation':'list_invitations','list_accepted':'list_accepted'}
_account_push_thread = None

def account_push_ready():
    return ACCOUNT_PUSH_ENABLED and all(os.environ.get(k) for k in ('VAPID_PUBLIC_KEY','VAPID_PRIVATE_KEY','VAPID_CONTACT_EMAIL'))

def account_push_api(handler,action):
    if not ACCOUNT_PUSH_ENABLED or not IDENTITY_ENABLED:
        return handler.reply(404,{'error':'Not found'})
    raw=handler.identity_session_token()
    with connect() as db:
        viewer=find_identity_session(db,raw)
    if not viewer: return handler.reply(401,{'error':'Not signed in'})
    if not persistent_identity_rate_allowed('account-push:'+str(viewer['id']),30,60):
        return handler.reply(429,{'error':'Please try again later'})
    data=handler.read_identity_json()
    if data.get('accountId')!=str(viewer['id']): return handler.reply(409,{'error':'Account changed'})
    with connect() as db:
        session=lock_identity_session(db,raw,viewer['id'])
        if not session: return handler.reply(401,{'error':'Not signed in'})
        sid=session['id']
        if action=='enable':
            if not account_push_ready(): return handler.reply(503,{'error':'Device push is not configured'})
            sub=data.get('subscription'); lang=data.get('language')
            if not isinstance(sub,dict) or lang not in ('en','es') or not valid_push_endpoint(sub.get('endpoint')):
                return handler.reply(400,{'error':'Invalid subscription'})
            keys=sub.get('keys'); endpoint=sub['endpoint']
            if len(endpoint)>1500 or not isinstance(keys,dict): return handler.reply(400,{'error':'Invalid subscription'})
            for key,size in (('p256dh',65),('auth',16)):
                value=keys.get(key)
                if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_-]+={0,2}',value) or len(value)>100:
                    return handler.reply(400,{'error':'Invalid subscription key'})
                try: decoded=base64.urlsafe_b64decode(value+'='*((-len(value))%4))
                except Exception: return handler.reply(400,{'error':'Invalid subscription key'})
                if len(decoded)!=size or (key=='p256dh' and decoded[0]!=4): return handler.reply(400,{'error':'Invalid subscription key'})
            sub={'endpoint':endpoint,'keys':{'p256dh':keys['p256dh'],'auth':keys['auth']}}
            digest=hashlib.sha256(endpoint.encode()).hexdigest()
            # Only the holder of the original subscription keys can transfer its endpoint.
            row=db.execute("INSERT INTO public.identity_push_devices(endpoint_hash,session_id,subscription,language) VALUES(%s,%s,%s::jsonb,%s) ON CONFLICT(endpoint_hash) DO UPDATE SET session_id=excluded.session_id,language=excluded.language,enrolled_at=CASE WHEN identity_push_devices.session_id=excluded.session_id THEN identity_push_devices.enrolled_at ELSE clock_timestamp() END WHERE identity_push_devices.subscription=excluded.subscription RETURNING endpoint_hash",(digest,sid,json.dumps(sub),lang)).fetchone()
            if not row: return handler.reply(409,{'error':'Subscription conflict'})
            db.execute('DELETE FROM public.identity_push_devices WHERE session_id=%s AND endpoint_hash<>%s',(sid,digest))
        elif action=='disable':
            db.execute('DELETE FROM public.identity_push_devices WHERE session_id=%s',(sid,))
        elif action=='test':
            if not account_push_ready(): return handler.reply(503,{'error':'Push is not configured'})
            device=db.execute('SELECT subscription,language FROM public.identity_push_devices WHERE session_id=%s',(sid,)).fetchone()
            if not device: return handler.reply(409,{'error':'Register this device first'})
        elif action=='language':
            if data.get('language') not in ('en','es'): return handler.reply(400,{'error':'Invalid language'})
            db.execute('UPDATE public.identity_push_devices SET language=%s WHERE session_id=%s',(data['language'],sid))
        elif action!='status': return handler.reply(404,{'error':'Not found'})
        enrolled=db.execute('SELECT endpoint_hash FROM public.identity_push_devices WHERE session_id=%s LIMIT 1',(sid,)).fetchone()
        enabled=bool(enrolled)
        endpoint=data.get('endpoint')
        matched=bool(enrolled and valid_push_endpoint(endpoint) and secrets.compare_digest(enrolled['endpoint_hash'],hashlib.sha256(endpoint.encode()).hexdigest()))
    if action=='test':
        if not persistent_identity_rate_allowed('push-test:'+str(viewer['id']),3,300): return handler.reply(429,{'error':'Please wait before testing again'})
        if not matched: return handler.reply(409,{'error':'This browser subscription differs; repair device registration first'})
        try:
            deliver_wn95(device['subscription'],{'title':'WutNeed?','body':'Test notification' if device['language']=='en' else 'Notificación de prueba','url':'/#wnpush=inbox','tag':'wn95-test'},120)
            logging.info('Account push test accepted by provider')
            return handler.reply(200,{'accepted':True})
        except Exception as exc:
            code=getattr(getattr(exc,'response',None),'status_code',None)
            logging.warning('Account push test failed: %s HTTP %s',type(exc).__name__,code)
            if code in (404,410):
                with connect() as db: db.execute('DELETE FROM public.identity_push_devices WHERE session_id=%s AND endpoint_hash=%s',(sid,enrolled['endpoint_hash']))
            return handler.reply(502,{'error':'Push provider rejected test'+(' (HTTP '+str(code)+')' if code else '')})
    return handler.reply(200,{'enabled':enabled,'configured':bool(account_push_ready()),'matched':matched})

def deliver_wn95(sub,payload,ttl):
    from pywebpush import webpush, WebPushException
    if not valid_push_endpoint(sub.get('endpoint')): raise ValueError('Untrusted push endpoint')
    for attempt in range(2):
        try:
            with PushRequestSession() as session:
                return webpush(subscription_info=sub,data=json.dumps(payload),vapid_private_key=os.environ['VAPID_PRIVATE_KEY'],vapid_claims={'sub':'mailto:'+os.environ['VAPID_CONTACT_EMAIL']},ttl=ttl,timeout=10,requests_session=session)
        except WebPushException as exc:
            code=getattr(getattr(exc,'response',None),'status_code',None)
            if attempt or code not in (500,502,503,504): raise
            time.sleep(2)

import wutsnew
import account_pages


def account_push_batch():
    if not account_push_ready() or os.environ.get('NOTIFICATIONS_ENABLED','false').lower()!='true' or os.environ.get('PEOPLE_ENABLED','false').lower()!='true': return
    from pywebpush import webpush, WebPushException
    # Only new, unread events after opt-in. Claim before network I/O; no duplicate retries.
    with connect() as db:
        rows=db.execute("""SELECT n.id AS notification_id,n.kind,n.recipient_id,n.created_at,d.endpoint_hash,d.session_id
          FROM public.identity_notifications n JOIN public.identity_sessions s ON s.identity_id=n.recipient_id
          JOIN public.identity_push_devices d ON d.session_id=s.id
          WHERE s.revoked_at IS NULL AND s.expires_at>now() AND n.dismissed_at IS NULL
            AND n.created_at>=d.enrolled_at AND n.created_at>now()-interval '5 minutes'
            AND (n.kind NOT IN ('quick_ask_request','quick_ask_response') OR n.read_at IS NULL)
            AND NOT EXISTS(SELECT 1 FROM public.identity_push_attempts a
                WHERE a.notification_id=n.id AND a.endpoint_hash=d.endpoint_hash
                  AND a.attempted_at>=n.created_at)
          ORDER BY n.created_at LIMIT 30""").fetchall()
    for row in rows:
        with connect() as db:
            device=db.execute('SELECT d.subscription,d.language FROM public.identity_push_devices d JOIN public.identity_sessions s ON s.id=d.session_id WHERE d.endpoint_hash=%s AND d.session_id=%s AND s.identity_id=%s AND s.revoked_at IS NULL AND s.expires_at>now() FOR UPDATE OF d',(row['endpoint_hash'],row['session_id'],row['recipient_id'])).fetchone()
            if not device: continue
            # Serialize with a new message, dismissal or read on this inbox row.
            # A changed timestamp means a newer message will be picked up next pass.
            source=db.execute("""SELECT actor_id FROM public.identity_notifications
                WHERE id=%s AND created_at=%s AND dismissed_at IS NULL
                  AND (kind NOT IN ('quick_ask_request','quick_ask_response') OR read_at IS NULL)
                FOR UPDATE""",(row['notification_id'],row['created_at'])).fetchone()
            if not source: continue
            owner=row['recipient_id']
            flags=lambda *names: all(os.environ.get(n,'false').lower()=='true' for n in names)
            visible=db.execute(ACCOUNT_PUSH_VISIBILITY,(owner,flags('CIRCLES_ENABLED','SHARED_CIRCLES_ENABLED'),owner,os.environ.get('LIST_INVITATIONS_ENABLED','true').lower()=='true',owner,flags('QUICK_ASK_ENABLED','PEOPLE_ENABLED','CIRCLES_ENABLED','SHARED_CIRCLES_ENABLED'),owner,row['notification_id'])).fetchone()
            # One claim per device for the newest unread message. Repeated
            # polls or competing workers must never resend the same update.
            claim=db.execute("""INSERT INTO public.identity_push_attempts AS prev
                (notification_id,endpoint_hash,attempted_at) VALUES (%s,%s,clock_timestamp())
                ON CONFLICT (notification_id,endpoint_hash) DO UPDATE
                    SET attempted_at=EXCLUDED.attempted_at
                    WHERE prev.attempted_at < %s
                RETURNING notification_id""",(row['notification_id'],row['endpoint_hash'],row['created_at'])).fetchone()
            if not claim or not visible: continue
            if wutsnew.muted(db,owner,source['actor_id']): continue
            # Circle-specific mute applies to circle-originated Quick Ask and accepted circle notices.
            muted=db.execute("""SELECT 1 FROM public.identity_notifications n
                LEFT JOIN public.identity_quick_ask_recipients r ON r.id=n.quick_ask_recipient_id
                LEFT JOIN public.identity_quick_asks a ON a.id=r.ask_id
                LEFT JOIN public.identity_shared_circle_members invite ON invite.id=n.shared_invitation_id
                JOIN public.identity_shared_circles c ON c.id=COALESCE(a.shared_circle_id,invite.circle_id)
                WHERE n.id=%s AND ((c.owner_id=%s AND c.owner_muted) OR EXISTS(SELECT 1 FROM public.identity_shared_circle_members m WHERE m.circle_id=c.id AND m.member_id=%s AND m.status='accepted' AND m.muted))""",(row['notification_id'],owner,owner)).fetchone()
            if muted: continue
            pref=ACCOUNT_PUSH_PREFS.get(visible['kind'])
            if pref:
                # Column name is from the constant allowlist above, never user input.
                p=db.execute('SELECT '+pref+' AS enabled FROM public.identity_notification_preferences WHERE identity_id=%s',(owner,)).fetchone()
                if p and not p['enabled']: continue
        try:
            sub=device['subscription']
            if not valid_push_endpoint(sub.get('endpoint')): continue
            body='Tienes una nueva notificación.' if device['language']=='es' else 'You have a new notification.'
            deliver_wn95(sub,{'title':'WutNeed?','body':body,'url':'/#wnpush=note.'+str(row['notification_id']),'tag':'wn95-'+str(row['notification_id'])},120)
            logging.info('Account push accepted by provider: %s',visible['kind'])
        except WebPushException as exc:
            if getattr(getattr(exc,'response',None),'status_code',None) in (404,410):
                with connect() as db: db.execute('DELETE FROM public.identity_push_devices WHERE endpoint_hash=%s AND session_id=%s',(row['endpoint_hash'],row['session_id']))
            else: logging.warning('Account push delivery failed: %s HTTP %s',type(exc).__name__,getattr(getattr(exc,'response',None),'status_code',None))
        except Exception as exc: logging.warning('Account push error: %s',type(exc).__name__)

def account_push_worker():
    while True:
        try:
            if DB_POOL.closed: return
            account_push_batch()
            with connect() as db:
                db.execute("DELETE FROM public.identity_push_devices d USING public.identity_sessions s WHERE d.session_id=s.id AND (s.revoked_at IS NOT NULL OR s.expires_at<=now())")
                db.execute("DELETE FROM public.identity_push_attempts WHERE attempted_at<now()-interval '1 day'")
        except Exception as exc: logging.warning('Account push worker: %s',type(exc).__name__)
        time.sleep(8)

def start_account_push():
    global _account_push_thread
    if account_push_ready() and _account_push_thread is None:
        _account_push_thread=threading.Thread(target=account_push_worker,daemon=True,name='account-push')
        _account_push_thread.start()

def list_push_url(list_id,member_id,kind,trip_id=None):
    # This fragment selects an already accessible list. It never grants membership.
    if not member_id or kind not in ('start','lastCall','lastCallResponse','done','changes'):
        return '/#wnpush=inbox'
    digest=hashlib.sha256(f'wn1:{member_id}:{list_id}'.encode()).hexdigest()[:32]
    if kind=='changes':
        return f'/#wnpush=changes.{digest}'
    if not isinstance(trip_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{32}',trip_id):
        return '/#wnpush=inbox'
    return f'/#wnpush={kind}.{digest}.{trip_id}'


def send_push(
    list_id,
    initiator_endpoint,
    message,
    kind,
    trip_id,
    message_es=None,
    target_member_id=None,
    source_member_id=None
):
    private = os.environ.get('VAPID_PRIVATE_KEY', '')
    email = os.environ.get('VAPID_CONTACT_EMAIL', '')
    if not private or not email:
        return

    try:
        from pywebpush import webpush, WebPushException
    except ImportError:
        logging.warning('Install requirements.txt to enable push')
        return

    with connect() as db:
        rows = db.execute(
            'SELECT endpoint, subscription FROM subscriptions WHERE list_id=%s',
            (list_id,)
        ).fetchall()

    for row in rows:
        if row['endpoint'] == initiator_endpoint:
            continue
        try:
            subscription = json.loads(row['subscription'])

            if not isinstance(subscription, dict):
                continue
            if not valid_push_endpoint(subscription.get('endpoint')):
                logging.warning('Untrusted push endpoint skipped')
                continue

            if subscription.get('endpoint') != row['endpoint']:
                logging.warning('Mismatched push endpoint skipped')
                continue

            if target_member_id and subscription.get('memberId')!=target_member_id:
                continue
            with connect() as db:
                allowed,managed=wn_push_access(db,list_id,subscription)
                if allowed and source_member_id and kind!='changes':
                    recipient=subscription.get('memberId')
                    if source_member_id==recipient:continue
                    if managed and (wutsnew.muted(db,recipient,source_member_id,list_id) or db.execute(
                        'SELECT 1 FROM public.identity_blocks WHERE (blocker_id=%s AND blocked_id=%s) OR (blocked_id=%s AND blocker_id=%s)',
                        (recipient,source_member_id,source_member_id,recipient)).fetchone()):continue
                if allowed and kind=='changes':
                    if not managed or not subscription.get('listActivity',True):continue
                    if not wn_claim_trip_alert(db,list_id,trip_id,source_member_id,target_member_id,row['endpoint']):continue
            if not allowed:continue
            subscription.pop('wnSession',None)
            recipient_member_id = subscription.pop('memberId', '')

            if (
                target_member_id is not None
                and recipient_member_id != target_member_id
            ):
                continue

            recipient_language = subscription.pop('language', 'en')

            # Legacy lists and account lists both keep names and messages off the lock screen.
            body='Tienes una nueva notificación.' if recipient_language=='es' else 'You have a new notification.'
            target=list_push_url(list_id,recipient_member_id,kind,trip_id)
            tag='wn-list-'+hashlib.sha256(target.encode()).hexdigest()[:24]
            with PushRequestSession() as push_session:
                webpush(
                    subscription_info=subscription,
                    data=json.dumps({
                        'title': 'WutNeed?',
                        'body': body,
                        'url': target, 'tag': tag
                    }),
                    vapid_private_key=private,
                    vapid_claims={'sub': 'mailto:' + email},
                    ttl=300,
                    timeout=10,
                    requests_session=push_session
                )
        except WebPushException as exc:
            if getattr(getattr(exc, 'response', None), 'status_code', None) in (404, 410):
                with connect() as db:
                    db.execute(
                        'DELETE FROM subscriptions WHERE list_id=%s AND endpoint=%s',
                        (list_id, row['endpoint'])
                    )
            else:
                logging.warning('Push delivery failed: %s', type(exc).__name__)
        except Exception:
            logging.exception('Push delivery error')

# An addition on the current shopper's trip should not wait for the idle-list digest.
def wn_claim_trip_alert(db,lid,trip,actor,shopper,endpoint):
    if not shopper or not actor or actor==shopper or wutsnew.muted(db,shopper,actor,lid):return False
    # Recheck both participants, active shopper and current device before claiming a burst.
    return bool(db.execute('''INSERT INTO public.wn_list_activity_push(list_id,endpoint,pending,last_sent)
        SELECT l.id,s.endpoint,0,now() FROM public.lists l
          JOIN public.subscriptions s ON s.list_id=l.id AND s.endpoint=%s
          JOIN public.wn_list_access a ON a.list_id=l.id AND a.account_id=%s
          WHERE l.id=%s AND l.data::jsonb->'shopping'->>'id'=%s AND l.data::jsonb->'shopping'->>'memberId'=%s
          AND s.subscription::jsonb->>'memberId'=%s AND COALESCE(s.subscription::jsonb->>'listActivity','true')='true'
          AND NOT EXISTS(SELECT FROM public.identity_blocks WHERE
            (blocker_id=%s AND blocked_id=%s) OR (blocker_id=%s AND blocked_id=%s))
        ON CONFLICT(list_id,endpoint) DO UPDATE SET pending=0,last_sent=now(),last_at=now()
          WHERE wn_list_activity_push.last_sent IS NULL OR wn_list_activity_push.last_sent<now()-interval '30 seconds'
        RETURNING endpoint''',(endpoint,actor,lid,trip,shopper,shopper,actor,shopper,shopper,actor)).fetchone())

def wn_trip_inbox(db,owner,events):
    # Only annotate the newest visible unread batch for each person and list.
    recent={}
    for row in events:
        if row['kind']=='changes' and not row['readAt']:
            recent.setdefault((row['listId'],row['actor']['id']),row)
    if not recent:return
    for row in db.execute('''SELECT l.id,l.data::jsonb->'shopping'->>'id' AS trip,
              l.data::jsonb->'items' AS items,l.data::jsonb->'events' AS events
          FROM public.lists l JOIN public.wn_list_access a ON a.list_id=l.id
          WHERE a.account_id=%s AND l.id=ANY(%s::text[])
            AND l.data::jsonb->'shopping'->>'memberId'=%s''',
          (owner,list({k[0] for k in recent}),str(owner))).fetchall():
        remaining={item['id'] for item in row['items'] if item.get('addedDuring')==row['trip'] and not item.get('done')}
        for e in reversed(row['events'] or []):
            if e.get('type')!='add' or not e.get('addedItem'):continue
            x=recent.pop((row['id'],e.get('memberId')),None)
            if x and e['addedItem'] in remaining:
                # Restrict the addition to the current five-minute batch. A later
                # edit or checking an item off must not announce an older add.
                if abs(datetime.fromisoformat(x['createdAt']).timestamp()-e['at'])<=300:
                    x['shopAddition']=e['id']

# One routine alert for the first material edit after 30 minutes without item changes.
WN_LIST_ACTIVITY_IDLE_SECONDS = 30 * 60

def wn95_queue_activity(db,lid,member_id,endpoint,immediate=''):
    db.execute("""INSERT INTO public.wn_list_activity_push(list_id,endpoint,pending)
        SELECT list_id,endpoint,1 FROM public.subscriptions WHERE list_id=%s AND endpoint<>%s
        AND COALESCE(subscription::jsonb->>'memberId','') NOT IN (%s,%s)
        AND COALESCE(subscription::jsonb->>'memberId','')<>''
        AND COALESCE(subscription::jsonb->>'listActivity','true')='true'
        ON CONFLICT(list_id,endpoint) DO UPDATE SET pending=LEAST(1000,CASE WHEN wn_list_activity_push.pending=0 OR wn_list_activity_push.last_at<now()-interval '30 minutes' THEN 1 ELSE wn_list_activity_push.pending+1 END),
        first_at=CASE WHEN wn_list_activity_push.pending=0 OR wn_list_activity_push.last_at<now()-interval '30 minutes' THEN now() ELSE wn_list_activity_push.first_at END,last_at=now()""",(lid,endpoint,member_id,immediate))

def wn95_activity_batch():
    with connect() as db:
        db.execute("DELETE FROM public.wn_list_activity_push q WHERE q.last_at<now()-interval '30 minutes' OR NOT EXISTS (SELECT 1 FROM public.subscriptions s WHERE s.list_id=q.list_id AND s.endpoint=q.endpoint AND COALESCE(s.subscription::jsonb->>'listActivity','true')='true')")
        rows=db.execute("""SELECT q.list_id,q.endpoint,q.pending,s.subscription FROM public.wn_list_activity_push q JOIN public.subscriptions s ON s.list_id=q.list_id AND s.endpoint=q.endpoint
        WHERE q.pending>0 AND (q.last_at<=now()-interval '2 minutes' OR q.first_at<=now()-interval '5 minutes')
          AND (q.last_sent IS NULL OR q.last_sent<=now()-interval '15 minutes')
        ORDER BY q.first_at LIMIT 20 FOR UPDATE OF q SKIP LOCKED""").fetchall()
        for r in rows: db.execute('UPDATE public.wn_list_activity_push SET pending=0,last_sent=now() WHERE list_id=%s AND endpoint=%s',(r['list_id'],r['endpoint']))
    for r in rows:
        try:
            sub=json.loads(r['subscription']) if isinstance(r['subscription'],str) else r['subscription']
            if sub.get('endpoint')!=r['endpoint'] or not valid_push_endpoint(r['endpoint']): continue
            with connect() as db:
                allowed,managed=wn_push_access(db,r['list_id'],sub)
            if not allowed:continue
            sub.pop('wnSession',None)
            body='Tienes una nueva notificación.' if sub.get('language')=='es' else 'You have a new notification.'
            deliver_wn95(sub,{'title':'WutNeed?','body':body,'url':list_push_url(r['list_id'],sub.get('memberId'),'changes'),'tag':'wn95-list-'+hashlib.sha256(r['list_id'].encode()).hexdigest()[:16]},300)
            logging.info('List activity push accepted by provider')
        except Exception as exc:
            code=getattr(getattr(exc,'response',None),'status_code',None)
            logging.warning('List activity push failed: %s HTTP %s',type(exc).__name__,code)
            if code in (404,410):
                with connect() as db: db.execute('DELETE FROM public.subscriptions WHERE list_id=%s AND endpoint=%s',(r['list_id'],r['endpoint']))

def wn95_activity_worker():
    while True:
        try:
            if DB_POOL.closed:return
            wn95_activity_batch()
        except Exception as exc:logging.warning('List activity push worker: %s',type(exc).__name__)
        time.sleep(15)

# Item photo storage
PHOTO_BUCKET = 'item-photos'
MAX_PHOTO_BYTES = 200_000

def storage_request(method, path, **kwargs):
    url = os.environ['SUPABASE_URL'].rstrip('/')
    key = os.environ['SUPABASE_SERVICE_KEY']

    headers = {
        'apikey': key
    }

    if not key.startswith('sb_secret_'):
        headers['Authorization'] = 'Bearer ' + key

    headers.update(kwargs.pop('headers', {}))

    response = requests.request(
        method,
        url + '/storage/v1/' + path,
        headers=headers,
        timeout=(5, 20),
        allow_redirects=False,
        **kwargs
    )

    if not response.ok:
        raise RuntimeError('Photo storage request failed')

    return response


def prepare_photo(encoded):
    if not isinstance(encoded, str):
        raise ValueError('Invalid photo')

    if len(encoded) > 400_000:
        raise ValueError('Photo too large')

    raw = base64.b64decode(encoded, validate=True)

    try:
        with Image.open(io.BytesIO(raw)) as image:
            if image.width * image.height > 4_000_000:
                raise ValueError('Photo dimensions too large')

            image = ImageOps.exif_transpose(image)
            image.thumbnail((1200, 1200))
            image = image.convert('RGB')

            for quality in (85, 75, 65, 50, 35):
                output = io.BytesIO()

                image.save(
                    output,
                    format='JPEG',
                    quality=quality,
                    optimize=True
                )

                result = output.getvalue()

                if len(result) <= MAX_PHOTO_BYTES:
                    return result

    except (OSError, Image.DecompressionBombError):
        raise ValueError('Invalid image')

    raise ValueError('Photo could not be compressed')


def photo_path(lid, photo_id):
    return f'{lid}/{photo_id}.jpg'


def wn_retire_photo(db, lid, photo_id, items):
    # Commit the cleanup job with the edit that removed the last reference.
    if not photo_id or any(item.get('photo') == photo_id for item in items):
        return
    db.execute('''INSERT INTO public.wn_photo_cleanup(list_id,photo_id)
                  VALUES (%s,%s) ON CONFLICT DO NOTHING''',(lid,photo_id))


def upload_photo(db, lid, content):
    photo_id = token()
    # Register an orphan BEFORE writing storage. This connection is released
    # before upload. No bytes leave the server if the reservation fails.
    with connect() as reserve:
        job=reserve.execute('''INSERT INTO public.wn_photo_cleanup(list_id,photo_id,retry_at)
            VALUES (%s,%s,now()+interval '15 minutes') ON CONFLICT DO NOTHING
            RETURNING retry_at::text AS lease''',(lid,photo_id)).fetchone()

    # Deleting it inside the list transaction holds a row lock throughout the
    # upload. SKIP LOCKED skips it even if storage is slow. A rollback restores
    # the job. Only a successful list commit makes its removal permanent.
    if not job or not db.execute('''DELETE FROM public.wn_photo_cleanup
            WHERE list_id=%s AND photo_id=%s AND retry_at=%s::timestamptz
              AND retry_at>clock_timestamp() RETURNING photo_id''',
            (lid,photo_id,job['lease'])).fetchone():
        raise RuntimeError('Could not reserve photo storage')

    uploaded = storage_request(
        'POST',
        f'object/{PHOTO_BUCKET}/{photo_path(lid, photo_id)}',
        data=content,
        headers={
            'Content-Type': 'image/jpeg',
            'x-upsert': 'false'
        }
    )

    if not 200<=uploaded.status_code<300:
        raise RuntimeError('Photo upload not confirmed')
    return photo_id


# Protected HTTP server

class ProtectedHTTPServer(ThreadingHTTPServer):

    daemon_threads = True

    def process_request(
        self, request, client_address
    ):
        if not REQUEST_SLOTS.acquire(
            blocking=False
        ):
            self.shutdown_request(request)
            return

        try:
            request.settimeout(
                REQUEST_TIMEOUT_SECONDS
            )

            super().process_request(
                request, client_address
            )

        except BaseException:
            REQUEST_SLOTS.release()
            self.shutdown_request(request)
            raise

    def process_request_thread(
        self, request, client_address
    ):
        try:
            super().process_request_thread(
                request, client_address
            )

        finally:
            REQUEST_SLOTS.release()


# Quick Ask: all access is scoped to the signed-in identity.
def qa_uuid(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}', value):
        raise ValueError('Invalid Quick Ask ID')
    return value.lower()


def qa_text(value, limit):
    if not isinstance(value, str):
        raise ValueError('Invalid message')
    value = value.strip()
    if not 1 <= len(value) <= limit or any(not (c.isprintable() or c == '\n') for c in value):
        raise ValueError(f'Enter a message of 1 to {limit} characters')
    return value


def qa_circle_people(db, circle_id):
    circle = db.execute('SELECT id,owner_id FROM public.identity_shared_circles WHERE id=%s', (circle_id,)).fetchone()
    if circle is None:
        return None, set()
    rows = db.execute('''SELECT m.member_id FROM public.identity_shared_circle_members m
        JOIN public.identity_connections k ON k.id=m.connection_id AND k.status='accepted'
        WHERE m.circle_id=%s AND m.status='accepted'
          AND ((k.requester_id=m.owner_id AND k.recipient_id=m.member_id) OR (k.recipient_id=m.owner_id AND k.requester_id=m.member_id))
          AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b WHERE (b.blocker_id=m.owner_id AND b.blocked_id=m.member_id) OR (b.blocker_id=m.member_id AND b.blocked_id=m.owner_id))''', (circle_id,)).fetchall()
    return circle, {circle['owner_id'], *(r['member_id'] for r in rows)}


def qa_connections(db, actor):
    return db.execute('''SELECT c.id, CASE WHEN c.requester_id=%(actor)s THEN c.recipient_id ELSE c.requester_id END AS person_id
        FROM public.identity_connections c WHERE c.status='accepted' AND (c.requester_id=%(actor)s OR c.recipient_id=%(actor)s)
        AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b WHERE (b.blocker_id=c.requester_id AND b.blocked_id=c.recipient_id) OR (b.blocker_id=c.recipient_id AND b.blocked_id=c.requester_id))
        ORDER BY c.id''', {'actor':actor}).fetchall()


def qa_lock_accounts(db, ids, raw_token, actor):
    ids = sorted(set(ids), key=str)
    rows = db.execute('SELECT id FROM public.identities WHERE id=ANY(%s::uuid[]) ORDER BY id FOR UPDATE', ([str(i) for i in ids],)).fetchall()
    return len(rows)==len(ids) and lock_identity_session(db, raw_token, actor) is not None


def qa_notify(db, recipient_row_id, kind):
    # Called inside the transaction for the corresponding Quick Ask action.
    if os.environ.get('NOTIFICATIONS_ENABLED','false').lower()!='true': return
    pref = {'quick_ask_request':'quick_ask_requests','quick_ask_response':'quick_ask_responses','quick_ask_completed':'quick_ask_completed'}[kind]
    # Column interpolation is limited to the fixed mapping above.
    response = kind == 'quick_ask_response'
    db.execute(f"""INSERT INTO public.identity_notifications(recipient_id,actor_id,kind,quick_ask_recipient_id)
      SELECT CASE WHEN %(response)s THEN r.sender_id ELSE r.recipient_id END,
             CASE WHEN %(response)s THEN r.recipient_id ELSE r.sender_id END,%(kind)s,r.id
      FROM public.identity_quick_ask_recipients r
      JOIN public.identity_connections c ON c.id=r.connection_id AND c.status='accepted'
      LEFT JOIN public.identity_notification_preferences p ON p.identity_id=CASE WHEN %(response)s THEN r.sender_id ELSE r.recipient_id END
      WHERE r.id=%(rid)s AND COALESCE(p.{pref},true)
      AND ((c.requester_id=r.sender_id AND c.recipient_id=r.recipient_id) OR (c.recipient_id=r.sender_id AND c.requester_id=r.recipient_id))
      AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b WHERE (b.blocker_id=r.sender_id AND b.blocked_id=r.recipient_id) OR (b.blocker_id=r.recipient_id AND b.blocked_id=r.sender_id))
      ON CONFLICT DO NOTHING""", {'response':response,'kind':kind,'rid':recipient_row_id})


class QASelectionError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def qa_connected_plan(db, actor, ids, circle_ids):
    """Resolve only accepted, unblocked connections; retain original group scope."""
    connections = qa_connections(db, actor)
    direct = [c for c in connections if str(c['id']) in ids]
    if len(direct) != len(ids):
        raise QASelectionError(409, 'A connection is no longer available')
    scopes = [(None, direct)] if direct else []
    owners = []
    for cid in sorted(circle_ids):
        circle, members = qa_circle_people(db, cid)
        if circle is None or actor not in members:
            raise QASelectionError(404, 'Group unavailable')
        eligible = [c for c in connections if c['person_id'] in members]
        if not eligible:
            raise QASelectionError(409, 'A selected group has no eligible connected people')
        owners.append(circle['owner_id'])
        scopes.append((cid, eligible))
    # Explicitly selected people take precedence; otherwise assign to the first
    # sorted group. Each recipient keeps one valid scope and receives one message.
    seen = set()
    batches = []
    for cid, rows in scopes:
        unique = []
        for row in rows:
            if row['person_id'] not in seen:
                seen.add(row['person_id'])
                unique.append(row)
        if unique:
            batches.append((cid, unique))
    if not seen or len(seen) > 50:
        raise QASelectionError(409, 'Choose between 1 and 50 eligible recipients')
    return scopes, owners, batches


def wn_pickup_key(rid, shopper):
    # Reserved id for one explicit pickup per recipient. A plain chat message is never proof of pickup.
    import uuid
    return str(uuid.uuid5(uuid.NAMESPACE_URL, 'wn:pickup:v1:'+str(rid)+':'+str(shopper)))


def wn_pickup_owner(category, message, sender, recipient):
    return recipient if category=='other' and message.startswith('[Quick Request] ') else sender


def wn_pickup_event(rid, shopper, revision):
    # Existing v1 confirmations are event one. Correction never erases history.
    import uuid
    key=wn_pickup_key(rid,shopper)
    return key if revision==1 else str(uuid.uuid5(uuid.UUID(key),str(revision)))


def wn_pickup_snapshot(revision):
    return {'pickupRevision':revision,'pickupConfirmed':bool(revision%2),'pickupCorrected':bool(revision and revision%2==0)}


def wn_can_fulfill(status, response, replacement):
    # Only a new reply has a timer. Explicit closure and withdrawal still end a favor.
    return (status in ('open','expired') and response=='yes'
            and (replacement or {}).get('status')!='withdrawn')


def wn_replacement_decision(action, previous, shopper, revision, name, es=False):
    # The requester's decision is tied to precisely the offer they saw.
    old=(previous or {}).get('status')
    if type(revision) is not int or revision!=(previous or {}).get('revision',0):return None
    if old=='withdrawn':return None
    if action in ('approved','declined'):
        if shopper or old!='pending':return None
        name=previous['name']
    elif not shopper:return None
    elif action=='pending':
        if old=='pending' or not isinstance(name,str):return None
        name=name.strip()
        if not 1<=len(name)<=100 or not name.isprintable():return None
    elif action=='withdrawn':name=''
    elif action=='unavailable' and old!='unavailable':name=''
    elif action=='original' and old in ('pending','declined','unavailable'):name=''
    else:return None
    en,spanish={
        'pending':('Suggested replacement: ','Sustitución propuesta: '),
        'withdrawn':('I can’t pick this up after all.','Al final no podré recogerlo.'),
        'unavailable':('I couldn’t find it.','No lo encontré.'),
        'approved':('Replacement approved: ','Sustitución aceptada: '),
        'declined':('Replacement declined: ','Sustitución rechazada: '),
        'original':('I found the original item.','Encontré el artículo original.')
    }[action]
    return {'status':action,'name':name,'revision':revision+1}, (spanish if es else en)+name


def wn_replacement_key(rid, revision, status):
    # Ordinary messages cannot use a reserved v5 ID, regardless of their text.
    import uuid
    return str(uuid.uuid5(uuid.NAMESPACE_URL,'wn:choice:v1:'+str(rid)+':'+str(revision)+':'+status))


def wn_favor_states(db, shoppers):
    # Replay structured events in one consistent snapshot. Plain messages, including
    # text that resembles a confirmation, never count as a decision or a pickup.
    if not shoppers:return {}
    states={rid:dict(wn_pickup_snapshot(0), replacement=None, replacementUpdatedAfterPickup=False)
            for rid in shoppers}
    for row in db.execute("""SELECT pair_id,author,client_id,body FROM public.wn_thread_messages
                 WHERE pair_id=ANY(%s::uuid[]) AND substr(client_id::text,15,1)='5' ORDER BY pair_id,id""",
                 (list(shoppers),)).fetchall():
        rid=str(row['pair_id'])
        state=states[rid]
        client=str(row['client_id'])
        mine=str(row['author'])==str(shoppers[rid])
        pickup_rev=state['pickupRevision']+1
        if mine and client==wn_pickup_event(rid,shoppers[rid],pickup_rev):
            state.update(wn_pickup_snapshot(pickup_rev), replacementUpdatedAfterPickup=False)
            continue
        revision=(state['replacement'] or {}).get('revision',0)+1
        for choice in (('pending','unavailable','original','withdrawn') if mine else ('approved','declined')):
            if client!=wn_replacement_key(rid,revision,choice):continue
            name=row['body'].partition(': ')[2] if choice in ('pending','approved','declined') else ''
            state['replacement']={'status':choice,'name':name,'revision':revision}
            state['replacementUpdatedAfterPickup']=state['pickupCorrected']
            break
    return states


def wn_favor_view(rid, shopper, viewer, status, response, states):
    result=dict(states.get(rid) or wn_pickup_snapshot(0))
    result.setdefault('replacement',None)
    result['canFulfill']=rid in states and wn_can_fulfill(status,response,result['replacement'])
    if shopper and str(shopper)==str(viewer):
        # The digest lets the shopper find a linked row already loaded on this device.
        result['pickupMark']=wn_request_mark(rid,viewer)
    return result


def wn_pickup_states(db, items, rows, viewer):
    if not items: return
    if not db.execute("SELECT to_regclass('public.wn_thread_messages') AS ready").fetchone()['ready']: return
    shoppers={str(r['recipient_row']):wn_pickup_owner(r['category'],r['message'],r['sender_id'],r['recipient_id']) for r in rows if r['response']=='yes'}
    states=wn_favor_states(db,shoppers)
    for item in items:
        rid=item['recipientId']
        item.update(wn_favor_view(rid, shoppers.get(rid), viewer, item['status'], item['response'],states))


def wn_trip_proof(marker):
    # Retain no conversation or person identifiers in the checkout snapshot.
    import hashlib
    return hashlib.sha256(('wn:trip:v1:'+marker).encode()).hexdigest()


def wn_trip_product(item):
    product = {'id':item['id'], 'name':item['name'], 'qty':item.get('qty','')}
    if item.get('wnPickup'):
        product['pickupProof'] = wn_trip_proof(item['wnPickup'])
    elif item.get('wnRequested'):
        # A reply can be confirmed after checkout. Match only this purchase, even
        # if the same list row is checked off again in a later trip.
        item['wnPendingTrip']=token()
        product['pendingPickupProof']=wn_trip_proof(item['wnPendingTrip'])
    return product


def wn_confirm_history(obj,item,marker):
    pending=item.pop('wnPendingTrip',None)
    if not pending:return
    proof=wn_trip_proof(pending)
    for trip in [obj.get('lastTrip'), *(obj.get('tripHistory') or [])]:
        for product in (trip or {}).get('collectedProducts') or []:
            if product.get('pendingPickupProof')==proof:
                product.pop('pendingPickupProof')
                product.update(pickupProof=wn_trip_proof(marker),name=item['name'])


def wn_correct_history(obj,proof):
    # The same list item may have been purchased again. Never match by item ID alone.
    changed = False
    for trip in [obj.get('lastTrip'), *(obj.get('tripHistory') or [])]:
        if not trip or not trip.get('itemCountAccurate'): continue
        products = trip.get('collectedProducts') or []
        product = next((p for p in products if p.get('pickupProof')==proof),None)
        if not product: continue
        products.remove(product)
        trip['collectedItemIds'] = [p['id'] for p in products]
        trip['itemsCollected'] = len(products)
        trip['itemsRemaining'] = trip.get('itemsRemaining',0)+1
        trip['pickupCorrections'] = trip.get('pickupCorrections',0)+1
        changed = True
    return changed


def wn_request_mark(rid, actor):
    # Resolve a newly added item across the shopper's devices without sharing
    # a conversation id, recipient or message in the list.
    import hashlib
    return hashlib.sha256(('wn:request:v1:'+str(rid)+':'+str(actor)).encode()).hexdigest()


def wn_review_item(item,link,requested,approved):
    # Compare with the row under the same transaction lock as the checkmark.
    if not item or item.get('wnPickup') or not isinstance(link,dict):return False
    if item.get('done') is not link.get('wasChecked'):return False
    if item.get('name')!=link.get('seenName') or (item.get('qty') or '')!=link.get('seenQty'):return False
    def key(s):return ' '.join((s or '').lower().split())
    if not key(requested) or not key(item.get('name')):return False
    if key(item['name'])==key(approved or requested):return True
    if not approved or key(item['name'])!=key(requested) or link.get('renameTo')!=approved:return False
    # The shopper explicitly agreed to use the approved name. Never rewrite a
    # different edit or carry an old product photo into the replacement.
    if item.get('photo'):return False
    item['name']=approved
    return True


def wn_can_link_favor(db,rid,actor):
    # List writes already hold the list lock. Fail fast if a concurrent pickup
    # holds the conversation lock, rather than waiting for locks in reverse order.
    try:
        row=db.execute("""SELECT r.*,a.category,a.message,a.shared_circle_id
            FROM public.identity_quick_ask_recipients r JOIN public.identity_quick_asks a ON a.id=r.ask_id
            WHERE r.id=%s AND %s IN (r.sender_id,r.recipient_id) AND r.status='yes' AND a.status='open'
            FOR UPDATE OF a,r NOWAIT""",(rid,actor)).fetchone()
    except psycopg.errors.LockNotAvailable:
        db.rollback()
        return False
    if not row or wn_pickup_owner(row['category'],row['message'],row['sender_id'],row['recipient_id'])!=actor:
        return False
    if not any(c['id']==row['connection_id'] for c in qa_connections(db,actor)):return False
    if row['shared_circle_id']:
        _,members=qa_circle_people(db,row['shared_circle_id'])
        if not {row['sender_id'],row['recipient_id']}<=members:return False
    if not db.execute("SELECT to_regclass('public.wn_thread_messages') AS ready").fetchone()['ready']:return False
    state=wn_favor_states(db,{rid:actor})[rid]
    return not state['pickupConfirmed'] and (state['replacement'] or {}).get('status')!='withdrawn'


def wn_pending_link(db,rid,actor):
    mark=wn_request_mark(rid,actor)
    rows=db.execute('''SELECT l.id,l.data FROM lists l JOIN public.wn_list_access a ON a.list_id=l.id
        WHERE a.account_id=%s AND strpos(l.data::text,%s)>0''',(actor,mark)).fetchall()
    for row in rows:
        obj=json.loads(row['data'])
        item=next((x for x in obj['items'] if x.get('wnRequested')==mark),None)
        if item:return dict(list=row['id'],item=item['id'],name=obj.get('name'),seenName=item['name'],
                            seenQty=item.get('qty') or '',wasChecked=bool(item.get('done')),marker=item.get('wnPickup'))


def wn_sync_pickup_item(db,actor,rid,revision,link,requested='',approved=None):
    # No conversation IDs, names or messages go into a shared list. A marker
    # identifies only the checkout being corrected, even from another device.
    correcting=bool(revision%2)
    marker=wn_pickup_event(rid,actor,revision if correcting else revision+1)
    if correcting:
        proof=wn_trip_proof(marker)
        row=db.execute("""SELECT l.id,l.data FROM lists l
            JOIN public.wn_list_access a ON a.list_id=l.id
            WHERE a.account_id=%s AND (strpos(l.data::text,%s)>0 OR strpos(l.data::text,%s)>0)
            FOR UPDATE OF l""",(actor,marker,proof)).fetchone()
        if row:
            lid=row['id']
            obj=json.loads(row['data'])
            item=next((x for x in obj['items'] if x.get('wnPickup')==marker),None)
            if not wn_correct_history(obj,proof) and not item:return None
        elif not isinstance(link,dict) or not link.get('legacy') or revision!=1:
            return None
        else:
            # Legacy v1 receipts were linked only on the device.
            row=None
    else:
        row=None
        pending=wn_pending_link(db,rid,actor)
        if pending and (not isinstance(link,dict) or any(link.get(k)!=pending[k] for k in ('list','item'))):return False
    if not row:
        if not link:return None
        if not isinstance(link,dict) or not isinstance(link.get('list'),str): raise ValueError('Invalid item')
        lid=link['list']
        row=db.execute("""SELECT l.data FROM lists l JOIN public.wn_list_access a ON a.list_id=l.id
            WHERE a.account_id=%s AND l.id=%s FOR UPDATE OF l""",(actor,lid)).fetchone()
        if not row:return None if correcting else False
        obj=json.loads(row['data'])
        item=next((x for x in obj['items'] if x['id']==link.get('item')),None)
        if not item or item.get('wnPickup') or obj.get('template')=='bills':return None if correcting else False
        if not item.get('done') and correcting:return None
        if item.get('wnRequested') and item['wnRequested']!=wn_request_mark(rid,actor):
            return None if correcting else False
        if not correcting:
            if not wn_review_item(item,link,requested,approved):return False
    if not db.execute('SELECT 1 FROM public.wn_list_access WHERE list_id=%s AND account_id=%s',(lid,actor)).fetchone():
        return None if correcting else False
    now=time.time()
    if not item:
        # A deleted or repurchased item is no longer linked. Only update its old trip.
        db.execute('UPDATE lists SET data=%s,updated=%s WHERE id=%s',(json.dumps(obj),now,lid))
        return dict(id=lid,item=None,version=now,marker=None)
    shop=obj.get('shopping')
    if shop:shop['checkoutVersion']=token()
    if correcting:
        item.pop('wnPickup',None)
        item['wnPickupCorrected']=True
        item.pop('pendingCart',None)
        item['done']=False
        if shop and 'previouslyDone' in shop:shop['previouslyDone']=[i for i in shop['previouslyDone'] if i!=item['id']]
    else:
        wn_confirm_history(obj,item,marker)
        item['wnPickup']=marker
        item['wnRequested']=wn_request_mark(rid,actor)
        item.pop('wnPickupCorrected',None)
        if not item.get('done') and not shop and link.get('cartCheck') is True:item['pendingCart']=True
        item['done']=True
    user=db.execute('SELECT username FROM public.identities WHERE id=%s',(actor,)).fetchone()
    obj['events']=(obj.get('events',[])+[dict(id=token(),type='check',memberId=str(actor),by='@'+user['username'],at=now)])[-100:]
    obj['lastItemEditAt']=now
    db.execute('UPDATE lists SET data=%s,updated=%s WHERE id=%s',(json.dumps(obj),now,lid))
    wutsnew.record(db,lid,actor,'changes',(shop or {}).get('id'))
    return dict(id=lid,item=item['id'],version=now,marker=item.get('wnPickup'),itemName=item['name'],pickupCorrected=correcting)


def wn_thread(db, actor, token, data):
    rid = qa_uuid(data.get('recipientId'))
    row = db.execute("SELECT sender_id,recipient_id FROM public.identity_quick_ask_recipients WHERE id=%s AND %s IN(sender_id,recipient_id)", (rid,actor)).fetchone()
    unavailable = (404, {'error':'Conversation unavailable'})
    if not row:
        return unavailable
    pair = {row['sender_id'],row['recipient_id']}
    if not qa_lock_accounts(db,pair,token,actor):
        return unavailable
    r = db.execute("""SELECT r.*,a.category AS topic,a.message AS prompt,a.shared_circle_id,
        CASE WHEN a.status='open' AND a.expires_at<=clock_timestamp() THEN 'expired' ELSE a.status END AS offer_state
        FROM public.identity_quick_ask_recipients r JOIN public.identity_quick_asks a ON a.id=r.ask_id
        WHERE r.id=%s AND a.sender_id=r.sender_id FOR UPDATE OF a,r""",(rid,)).fetchone()
    peer = next(iter(pair-{actor}))
    if not r or not any(c['id']==r['connection_id'] and c['person_id']==peer for c in qa_connections(db,actor)):
        return unavailable
    if r['shared_circle_id']:
        circle,members = qa_circle_people(db,r['shared_circle_id'])
        if not circle or not pair<=members:
            return unavailable
    if not db.execute("SELECT to_regclass('public.wn_thread_messages') AS ready").fetchone()['ready']:
        return 503, {'error':'Thread storage is not configured'}
    shopper=wn_pickup_owner(r['topic'],r['prompt'],r['sender_id'],r['recipient_id'])
    state=wn_favor_states(db,{rid:shopper})[rid]
    if actor==shopper and r['status']=='yes':
        state['pickupMark']=wn_request_mark(rid,actor)
    revision=state['pickupRevision']
    replacement=state['replacement']
    allowed=wn_can_fulfill(r['offer_state'],r['status'],replacement)
    if data.get('preview') is True:
        requested=r['prompt'][16:] if r['topic']=='other' and r['prompt'].startswith('[Quick Request] ') else r.get('response_text')
        return 200,dict(state,offerStatus=r['offer_state'],
                        requested=requested,linked=wn_pending_link(db,rid,actor) if 'pickupMark' in state else None,
                        active=allowed,canFulfill=allowed)
    can_discuss = r['offer_state']=='open' and r['status']=='pending' and shopper==r['recipient_id']
    if 'body' in data:
        client=qa_uuid(data.get('clientId'))
        body=qa_text(data['body'],1000)
        pickup=data.get('pickup') is True
        correcting=data.get('correctPickup') is True
        if not pickup and client[14]=='5':
            return 409, {'error':'Choose another message ID'}
        if r['status']!='yes' and (pickup or not can_discuss):
            return 409, {'error':'Conversation closed'}
        if pickup:
            if actor!=shopper:return 403, {'error':'Pickup unavailable'}
            previous=data.get('pickupRevision',0)
            if type(previous) is not int or previous<0 or bool(previous%2)!=correcting:
                return 409, {'error':'Refresh pickup'}
            if previous+1==revision:
                return 200,dict(wn_pickup_snapshot(revision),confirmedClientId=client)
            if previous!=revision:
                return 409, {'error':'Refresh pickup'}
            if not correcting and replacement and (
                    replacement['status'] not in ('approved','original') or
                    data.get('replacementRevision')!=replacement['revision']):
                return 409,{'error':'Check the replacement before confirming pickup'}
            key=wn_pickup_event(rid,shopper,revision+1)
            spanish=data.get('language')=='es' or body=='Recogido ✓'
            body=(('Corrección: aún no lo recogí.' if spanish else 'Correction: I haven’t picked it up.') if correcting
                else ('Recogido ✓' if spanish else 'Picked up ✓'))
        elif 'replacementAction' in data:
            if (r['status']!='yes' or revision%2 or type(data.get('pickupRevision')) is not int
                    or data['pickupRevision']!=revision):
                return 409,{'error':'Check pickup status'}
            action=data['replacementAction']
            if action=='withdrawn' and shopper!=r['recipient_id']:
                return 409,{'error':'This is not an accepted request'}
            decision=wn_replacement_decision(action,replacement,actor==shopper,
                         data.get('replacementRevision'),data.get('replacementName'),data.get('language')=='es')
            if not decision:return 409,{'error':'Check the current suggestion'}
            replacement,body=decision
            state.update(replacement=replacement,replacementUpdatedAfterPickup=state['pickupCorrected'])
            key=wn_replacement_key(rid,replacement['revision'],action)
        else:key=client
        if not (allowed or can_discuss or (pickup and correcting)):
            return 409, {'error':'Conversation closed'}
        sent=db.execute("""INSERT INTO public.wn_thread_messages(pair_id,author,client_id,body)
            VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",(rid,actor,key,body)).fetchone()
        if not sent and not db.execute("""SELECT 1 FROM public.wn_thread_messages
            WHERE pair_id=%s AND author=%s AND client_id=%s AND body=%s""",(rid,actor,key,body)).fetchone():
            return 409, {'error':'Message not confirmed'}
        if sent:
            if pickup:
                requested=r['prompt'][16:] if r['topic']=='other' and r['prompt'].startswith('[Quick Request] ') else r.get('response_text')
                approved=replacement['name'] if replacement and replacement['status']=='approved' else None
                change=wn_sync_pickup_item(db,actor,rid,revision,data.get('pickupLink'),requested,approved)
                if change is False:
                    db.rollback()
                    return 409, {'error':'Refresh pickup'}
            db.execute("""UPDATE public.identity_notifications n SET read_at=NULL,created_at=clock_timestamp(),dismissed_at=NULL
                WHERE n.recipient_id=%s AND n.actor_id=%s AND n.quick_ask_recipient_id=%s
                AND n.kind IN ('quick_ask_request','quick_ask_response')
                AND COALESCE((SELECT quick_ask_responses FROM public.identity_notification_preferences WHERE identity_id=n.recipient_id),true)""",(peer,actor,rid))
        if pickup:
            # Sending from an activity card must not mark the conversation read.
            return 200, dict(wn_pickup_snapshot(revision+1),confirmedClientId=client,changedItem=change if sent else None,replacement=replacement)
    db.execute("UPDATE public.wn_thread_messages SET read_at=now() WHERE pair_id=%s AND author=%s AND read_at IS NULL",(rid,peer))
    db.execute("UPDATE public.identity_notifications SET read_at=now() WHERE quick_ask_recipient_id=%s AND recipient_id=%s AND read_at IS NULL",(rid,actor))
    messages=db.execute("SELECT id,body,author=%s AS mine,client_id FROM public.wn_thread_messages WHERE pair_id=%s ORDER BY id",(actor,rid)).fetchall()
    counter=0
    replacement_key = (wn_replacement_key(rid,replacement['revision'],replacement['status'])
                       if replacement else None)
    for m in messages:
        key_id=str(m.pop('client_id'))
        if key_id == replacement_key:
            m['replacementEvent'] = replacement['status']
        if m['mine']==(actor==shopper) and key_id==wn_pickup_event(rid,shopper,counter+1):
            counter+=1
            m['pickupEvent']='confirm' if counter%2 else 'correct'
    allowed=wn_can_fulfill(r['offer_state'],r['status'],replacement)
    return 200, dict(state,response=r['status'],responseText=r.get('response_text'),offerStatus=r['offer_state'],
                     messages=messages,canDiscuss=can_discuss,confirmedClientId=client if 'body' in data else None,
                     active=allowed,canFulfill=allowed,pending=r['offer_state']=='open' and r['status']=='pending' and r['recipient_id']==actor,
                     linked=wn_pending_link(db,rid,actor) if 'pickupMark' in state else None)


def wn_submission(owner, action, data):
    nonce=data.get('submissionId')
    if nonce is None:
        return None
    if not isinstance(nonce,str) or not re.fullmatch('[0-9a-f]{32}',nonce):
        raise ValueError('Invalid submission')
    if action=='recipe':
        fields=[data.get('name'),data.get('recipeItems')]
    elif action=='create':
        # Only starter lists use the selected language to generate their contents.
        fields=[data.get('name'),data.get('template',''),data.get('starter',False),
                data.get('language') if data.get('starter') else None]
    elif action in ('add','editTemplateItem'):
        fields=[data.get(k) for k in ('id','name','qty','category','amountCents','dueDate')]
        fields.append(data.get('itemId' if action=='editTemplateItem' else 'image'))
    else:
        fields=[data.get(k) for k in ('category','message','replyMinutes','circleId')]
        fields.extend(sorted(data.get(k,[])) for k in ('connectionIds','circleIds'))
    seed=json.dumps([str(owner),action,nonce,fields],separators=(',',':')).encode()
    return hashlib.sha256(seed).hexdigest()

def wn_record_item_write(obj, action, member_id, data):
    # The list is locked. Check the receipt before any mutation or side effects.
    receipt=wn_submission(member_id,action,data)
    if not receipt:return True
    key='recentAdds' if action=='add' else 'recentEdits'
    recent=obj.get(key,[])
    if receipt in recent:return False
    # If the last receipt the author saw has rolled off, an earlier attempt
    # may have rolled off too. Require review instead of creating a duplicate.
    marker=data.get('receiptSince')
    if marker is not None and len(recent)>=64 and marker not in recent:
        raise OverflowError('Retry window changed')
    obj[key]=recent[-63:]+[receipt]
    return True

def wn_batch_ids(seed):
    import uuid
    # At most five groups plus direct recipients. Older clients get fresh IDs.
    return [str(uuid.UUID(bytes=hashlib.sha256((seed+str(i)).encode()).digest()[:16],version=4)
                if seed else uuid.uuid4()) for i in range(6)]

def wn_prior_send(db,actor,ids):
    # Called after the account locks and permission checks, before any notifications.
    rows=db.execute("""SELECT a.id,a.expires_at,count(r.id) AS n
        FROM public.identity_quick_asks a LEFT JOIN public.identity_quick_ask_recipients r ON r.ask_id=a.id
        WHERE a.sender_id=%s AND a.id=ANY(%s::uuid[]) GROUP BY a.id,a.expires_at""",(actor,ids)).fetchall()
    if not rows:return None
    found={str(r['id']):r for r in rows}
    sent=[i for i in ids if i in found]
    return dict(askId=sent[0],askIds=sent,batchCount=len(sent),recipientCount=sum(r['n'] for r in rows),
                expiresAt=found[sent[-1]]['expires_at'].isoformat(),alreadySent=True)


def qa_api(handler, action):
    if not all(os.environ.get(f,'false').lower()=='true' for f in ('QUICK_ASK_ENABLED','PEOPLE_ENABLED','CIRCLES_ENABLED','SHARED_CIRCLES_ENABLED')):
        return handler.reply(404, {'error':'Not found'})
    raw_token=handler.identity_session_token()
    with connect() as db:
        viewer=find_identity_session(db,raw_token)
    if viewer is None:
        return handler.reply(401,{'error':'Not signed in'})
    actor=viewer['id']
    if action in ('thread','send','send-connected','list','respond','close') and handler.headers.get('X-WutNeed-Account',str(actor))!=str(actor):
        return handler.reply(409,{'error':'Account changed. Reopen the conversation.'})
    rate_action = 'send' if action == 'send-connected' else action
    if not persistent_identity_rate_allowed('quick-ask:'+rate_action+':'+str(actor), 10 if rate_action=='send' else 60, 3600 if rate_action=='send' else 60):
        return handler.reply(429,{'error':'Please try again later'})
    data=handler.read_identity_json()
    code=200
    try:
        with connect() as db:
            current=find_identity_session(db,raw_token)
            if current is None or current['id']!=actor:
                return handler.reply(401,{'error':'Not signed in'})
            if action=='thread':
                code,result=wn_thread(db,actor,raw_token,data)
            elif action=='send':
                minutes=data.get('replyMinutes')
                if minutes is not None and (type(minutes) is not int or minutes not in (5,15,30)):
                    raise ValueError('Choose 5, 15 or 30 minutes')
                category=data.get('category')
                if category not in ('groceries','food_drinks','shopping','errands','other'):
                    raise ValueError('Choose a category')
                message=qa_text(data.get('message'),500)
                circle_id=data.get('circleId')
                ids=data.get('connectionIds',[])
                if not isinstance(ids,list) or len(ids)>20:
                    raise ValueError('Select up to 20 people')
                ids={qa_uuid(i) for i in ids}
                if circle_id is not None:
                    circle_id=qa_uuid(circle_id)
                    if ids: raise ValueError('Choose people or one circle')
                elif not ids: raise ValueError('Choose people to ask')
                connections=qa_connections(db,actor)
                circle=None
                if circle_id:
                    circle,members=qa_circle_people(db,circle_id)
                    if circle is None or actor not in members:
                        return handler.reply(404,{'error':'Circle unavailable'})
                    targets=[c for c in connections if c['person_id'] in members]
                else:
                    targets=[c for c in connections if str(c['id']) in ids]
                    if len(targets)!=len(ids): return handler.reply(409,{'error':'A connection is no longer available'})
                if not targets: return handler.reply(409,{'error':'No eligible connected people to ask'})
                if len(targets)>50: return handler.reply(409,{'error':'This circle exceeds the 50-recipient request limit'})
                lock_ids=[actor]+[c['person_id'] for c in targets]+([circle['owner_id']] if circle else [])
                if not qa_lock_accounts(db,lock_ids,raw_token,actor): return handler.reply(401,{'error':'Account unavailable'})
                if circle_id:
                    if db.execute('SELECT id FROM public.identity_shared_circles WHERE id=%s FOR UPDATE',(circle_id,)).fetchone() is None:
                        return handler.reply(404,{'error':'Circle unavailable'})
                    circle,members=qa_circle_people(db,circle_id)
                    if circle is None or actor not in members: return handler.reply(404,{'error':'Circle unavailable'})
                latest=qa_connections(db,actor)
                eligible=[c for c in latest if (c['person_id'] in members if circle_id else str(c['id']) in ids)]
                if {c['id'] for c in targets}!={c['id'] for c in eligible}:
                    return handler.reply(409,{'error':'Recipients changed. Please try again.'})
                # Bound outstanding requests; expiry is enforced by reads and writes.
                try:
                    seed=wn_submission(actor,action,data)
                except ValueError:
                    return handler.reply(400,{'error':'Invalid submission'})
                batch_ids=wn_batch_ids(seed)
                if seed:
                    prior=wn_prior_send(db,actor,batch_ids)
                    if prior:return handler.reply(200,prior)
                count=db.execute("SELECT count(*) AS n FROM public.identity_quick_asks WHERE sender_id=%s AND status='open' AND expires_at>now()",(actor,)).fetchone()['n']
                if count>=20: return handler.reply(409,{'error':'Complete or cancel an open Quick Ask first'})
                ask=db.execute('''INSERT INTO public.identity_quick_asks(id,sender_id,category,message,target_kind,shared_circle_id)
                    VALUES(%s,%s,%s,%s,%s,%s) RETURNING id,expires_at''',(batch_ids[0],actor,category,message,'shared_circle' if circle_id else 'people',circle_id)).fetchone()
                if minutes is not None:
                    ask=db.execute("UPDATE public.identity_quick_asks SET expires_at=clock_timestamp()+(%s * interval '1 minute') WHERE id=%s RETURNING id,expires_at",(minutes,ask['id'])).fetchone()
                for c in eligible:
                    recipient=db.execute('INSERT INTO public.identity_quick_ask_recipients(ask_id,sender_id,recipient_id,connection_id) VALUES(%s,%s,%s,%s) RETURNING id',(ask['id'],actor,c['person_id'],c['id'])).fetchone()
                    qa_notify(db,recipient['id'],'quick_ask_request')
                result={'askId':str(ask['id']),'recipientCount':len(eligible),'expiresAt':ask['expires_at'].isoformat()};code=201
            elif action=='send-connected':
                minutes=data.get('replyMinutes')
                if minutes is not None and (type(minutes) is not int or minutes not in (5,15,30)):
                    raise ValueError('Choose 5, 15 or 30 minutes')
                category=data.get('category')
                if category not in ('groceries','food_drinks','shopping','errands','other'):
                    raise ValueError('Choose a category')
                message=qa_text(data.get('message'),500)
                raw_ids=data.get('connectionIds',[])
                raw_groups=data.get('circleIds',[])
                if not isinstance(raw_ids,list) or len(raw_ids)>20:
                    raise ValueError('Select up to 20 people')
                if not isinstance(raw_groups,list) or len(raw_groups)>5:
                    raise ValueError('Select up to 5 groups')
                if data.get('circleId') is not None:
                    raise ValueError('Invalid group selection')
                ids={qa_uuid(i) for i in raw_ids}
                circle_ids={qa_uuid(i) for i in raw_groups}
                if not ids and not circle_ids:
                    raise ValueError('Choose people or groups')
                scopes, owners, batches = qa_connected_plan(db,actor,ids,circle_ids)
                lock_ids=[actor]+owners+[c['person_id'] for _, rows in scopes for c in rows]
                if not qa_lock_accounts(db,lock_ids,raw_token,actor):
                    return handler.reply(401,{'error':'Account unavailable'})
                for cid in sorted(circle_ids):
                    if db.execute('SELECT id FROM public.identity_shared_circles WHERE id=%s FOR UPDATE',(cid,)).fetchone() is None:
                        return handler.reply(404,{'error':'Group unavailable'})
                latest_scopes,latest_owners,latest_batches=qa_connected_plan(db,actor,ids,circle_ids)
                if scopes!=latest_scopes or owners!=latest_owners:
                    return handler.reply(409,{'error':'Recipients changed. Please try again.'})
                try:
                    seed=wn_submission(actor,action,data)
                except ValueError:
                    return handler.reply(400,{'error':'Invalid submission'})
                batch_ids=wn_batch_ids(seed)
                if seed:
                    prior=wn_prior_send(db,actor,batch_ids)
                    if prior:return handler.reply(200,prior)
                count=db.execute("SELECT count(*) AS n FROM public.identity_quick_asks WHERE sender_id=%s AND status='open' AND expires_at>now()",(actor,)).fetchone()['n']
                if count+len(latest_batches)>20:
                    return handler.reply(409,{'error':'Complete or cancel an open request first'})
                ask_ids=[]
                recipient_count=0
                # Every batch and notification commits together or rolls back together.
                # Existing database constraints, triggers and read/response checks remain in force.
                for cid,eligible in latest_batches:
                    ask=db.execute("""INSERT INTO public.identity_quick_asks(id,sender_id,category,message,target_kind,shared_circle_id)
                        VALUES(%s,%s,%s,%s,%s,%s) RETURNING id,expires_at""",(batch_ids[len(ask_ids)],actor,category,message,'shared_circle' if cid else 'people',cid)).fetchone()
                    if minutes is not None:
                        ask=db.execute("UPDATE public.identity_quick_asks SET expires_at=now()+(%s * interval '1 minute') WHERE id=%s RETURNING id,expires_at",(minutes,ask['id'])).fetchone()
                    for c in eligible:
                        recipient=db.execute('INSERT INTO public.identity_quick_ask_recipients(ask_id,sender_id,recipient_id,connection_id) VALUES(%s,%s,%s,%s) RETURNING id',(ask['id'],actor,c['person_id'],c['id'])).fetchone()
                        qa_notify(db,recipient['id'],'quick_ask_request')
                        recipient_count+=1
                    ask_ids.append(str(ask['id']))
                result={'askId':ask_ids[0],'askIds':ask_ids,'recipientCount':recipient_count,'batchCount':len(ask_ids),'expiresAt':ask['expires_at'].isoformat()};code=201
            elif action=='list':
                direction=data.get('direction')
                offset=data.get('offset',0)
                if direction not in ('received','sent') or type(offset) is not int or not 0<=offset<=100000:
                    raise ValueError('Invalid request list')
                rid=qa_uuid(data['recipientId']) if data.get('recipientId') is not None else None
                rows=db.execute('''SELECT a.id,a.sender_id,a.category,a.message,a.status,a.expires_at,a.created_at,a.shared_circle_id,i.username AS sender,
                    r.id AS recipient_row,r.status AS response,r.response_text,r.recipient_id,j.username AS recipient,
                    (a.expires_at<=now()) AS expired
                    FROM public.identity_quick_asks a JOIN public.identity_quick_ask_recipients r ON r.ask_id=a.id
                    JOIN public.identities i ON i.id=a.sender_id JOIN public.identities j ON j.id=r.recipient_id
                    JOIN public.identity_connections c ON c.id=r.connection_id AND c.status='accepted'
                    WHERE ((%(direction)s='received' AND r.recipient_id=%(actor)s) OR (%(direction)s='sent' AND a.sender_id=%(actor)s))
                    AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b WHERE (b.blocker_id=a.sender_id AND b.blocked_id=r.recipient_id) OR (b.blocker_id=r.recipient_id AND b.blocked_id=a.sender_id))
                    AND (%(rid)s::uuid IS NULL OR r.id=%(rid)s::uuid)
                    AND (NOT %(offers)s OR NOT (a.category='other' AND left(a.message,16)='[Quick Request] '))
                    AND (NOT %(requests)s OR (a.category='other' AND left(a.message,16)='[Quick Request] '))
                    AND (NOT %(waiting)s OR (a.status='open' AND a.expires_at>now() AND r.status='pending'))
                    ORDER BY a.created_at DESC,a.id DESC,r.id LIMIT 51 OFFSET %(offset)s''',{'direction':direction,'actor':actor,'offset':offset,'rid':rid,
                        'waiting':data.get('waitingOnly') is True and (direction=='sent' or data.get('offersOnly') is True or data.get('requestsOnly') is True),
                        'offers':data.get('offersOnly') is True,'requests':data.get('requestsOnly') is True}).fetchall()
                items=[]; circles={}
                for r in rows[:50]:
                    if r['shared_circle_id']:
                        cid=r['shared_circle_id']
                        if cid not in circles: circles[cid]=qa_circle_people(db,cid)[1]
                        if not {r['sender_id'],r['recipient_id']} <= circles[cid]: continue
                    items.append({'askId':str(r['id']),'recipientId':str(r['recipient_row']),'category':r['category'],'message':r['message'],'status':'expired' if r['status']=='open' and r['expired'] else r['status'],'response':r['response'],'responseText':r['response_text'],'username':r['sender'] if direction=='received' else r['recipient'],'createdAt':r['created_at'].isoformat(),'expiresAt':r['expires_at'].isoformat()})
                wn_pickup_states(db,items,rows[:50],actor)
                result={'items':items,'nextOffset':offset+50 if len(rows)>50 else None,'serverNow':datetime.now(timezone.utc).isoformat()}
            elif action=='respond':
                rid=qa_uuid(data.get('recipientId')); decision=data.get('decision')
                if decision not in ('yes','no'): raise ValueError('Invalid response')
                message=qa_text(data.get('responseText'),1000) if decision=='yes' else None
                r=db.execute('''SELECT r.*,a.shared_circle_id FROM public.identity_quick_ask_recipients r JOIN public.identity_quick_asks a ON a.id=r.ask_id WHERE r.id=%s AND r.recipient_id=%s''',(rid,actor)).fetchone()
                if r is None: return handler.reply(404,{'error':'Request unavailable'})
                ids=[actor,r['sender_id']]
                if r['shared_circle_id']:
                    circle,members=qa_circle_people(db,r['shared_circle_id'])
                    if not circle or not set(ids)<=members: return handler.reply(404,{'error':'Request unavailable'})
                    ids.append(circle['owner_id'])
                if not qa_lock_accounts(db,ids,raw_token,actor): return handler.reply(401,{'error':'Account unavailable'})
                if r['shared_circle_id']:
                    if db.execute('SELECT id FROM public.identity_shared_circles WHERE id=%s FOR UPDATE',(r['shared_circle_id'],)).fetchone() is None: return handler.reply(404,{'error':'Request unavailable'})
                    _,members=qa_circle_people(db,r['shared_circle_id'])
                    if not {actor,r['sender_id']}<=members: return handler.reply(404,{'error':'Request unavailable'})
                if not any(c['id']==r['connection_id'] for c in qa_connections(db,actor)): return handler.reply(404,{'error':'Request unavailable'})
                ask=db.execute("SELECT id FROM public.identity_quick_asks WHERE id=%s AND status='open' AND expires_at>clock_timestamp() FOR UPDATE",(r['ask_id'],)).fetchone()
                if ask is None: return handler.reply(409,{'error':'Request is closed or expired'})
                updated=db.execute("UPDATE public.identity_quick_ask_recipients SET status=%s,response_text=%s,responded_at=now() WHERE id=%s AND recipient_id=%s AND status='pending' RETURNING id",(decision,message,rid,actor)).fetchone()
                if updated is None: return handler.reply(409,{'error':'Already responded or request unavailable'})
                if os.environ.get('NOTIFICATIONS_ENABLED','false').lower()=='true':
                    db.execute("UPDATE public.identity_notifications SET read_at=COALESCE(read_at,now()) WHERE quick_ask_recipient_id=%s AND recipient_id=%s AND kind='quick_ask_request'",(rid,actor))
                qa_notify(db,rid,'quick_ask_response')
                result={'status':decision}
            elif action=='close':
                aid=qa_uuid(data.get('askId')); decision=data.get('decision')
                if decision not in ('completed','canceled'): raise ValueError('Invalid status')
                if not qa_lock_accounts(db,[actor],raw_token,actor): return handler.reply(401,{'error':'Not signed in'})
                row=db.execute('''UPDATE public.identity_quick_asks a SET status=%s,closed_at=now()
                    WHERE a.id=%s AND a.sender_id=%s AND a.status='open'
                      AND (a.expires_at>clock_timestamp() OR EXISTS (
                          SELECT 1 FROM public.identity_quick_ask_recipients r WHERE r.ask_id=a.id AND r.status='yes'))
                    RETURNING a.id''',(decision,aid,actor)).fetchone()
                if row is None: return handler.reply(404,{'error':'Open request unavailable'})
                if os.environ.get('NOTIFICATIONS_ENABLED','false').lower()=='true':
                    db.execute("UPDATE public.identity_notifications n SET read_at=COALESCE(n.read_at,now()) FROM public.identity_quick_ask_recipients r WHERE r.ask_id=%s AND n.quick_ask_recipient_id=r.id AND n.kind='quick_ask_request'",(aid,))
                    if decision=='completed':
                        for recipient in db.execute('SELECT id FROM public.identity_quick_ask_recipients WHERE ask_id=%s',(aid,)).fetchall():
                            qa_notify(db,recipient['id'],'quick_ask_completed')
                result={'status':decision}
            else: return handler.reply(404,{'error':'Not found'})
    except QASelectionError as exc:
        return handler.reply(exc.status,{'error':exc.message})
    except (psycopg.errors.CheckViolation,psycopg.errors.ForeignKeyViolation,psycopg.errors.SerializationFailure,psycopg.errors.DeadlockDetected):
        return handler.reply(409,{'error':'Request changed. Refresh and try again.'})
    return handler.reply(code,result)


def wn_create_connection_request(db, requester, recipient):
    """Caller holds both identity locks, validates session and checks privacy/blocks.
    Replace only a declined pair. The former recipient may initiate immediately;
    the former requester waits 24 hours. New ID prevents stale actions.
    """
    db.execute("""
        DELETE FROM public.identity_connections
        WHERE status='declined'
          AND ((requester_id=%s AND recipient_id=%s
                AND responded_at <= now()-interval '24 hours')
               OR (requester_id=%s AND recipient_id=%s))
        """, (requester, recipient, recipient, requester))
    return db.execute("""
        INSERT INTO public.identity_connections(requester_id, recipient_id)
        VALUES (%s,%s) ON CONFLICT DO NOTHING RETURNING id
        """, (requester,recipient)).fetchone()


# Stage 11C: list credentials alone never authorize a managed list.
def wn_managed(db, lid):
    return db.execute('SELECT owner_id FROM public.wn_managed_lists WHERE list_id=%s',(lid,)).fetchone()


def wn_access(db, handler, lid, row, key, write=False):
    if not row or not isinstance(key,str) or not secrets.compare_digest(row['secret'],key):
        return False, None, None
    managed=wn_managed(db,lid)
    if managed is None:
        return True,None,None
    if write and not handler.valid_identity_request():
        return False,None,managed
    actor=handler.current_identity(db)
    if write and (not actor or handler.headers.get('X-WutNeed-Account')!=str(actor['id'])):return False,None,managed
    if not actor or not db.execute('SELECT 1 FROM public.wn_list_access WHERE list_id=%s AND account_id=%s',(lid,actor['id'])).fetchone():
        return False,None,managed
    return True,actor,managed


def wn_trip_guard(shop, member, data):
    if not shop or not member or not shop.get('id') or data.get('tripId')!=shop['id']:
        return 409, {'error':'Trip changed'}
    if shop.get('memberId')!=member:
        return 403, {'error':'Shopper only'}
    if data.get('checkoutVersion')!=shop.get('checkoutVersion'):
        return 409, {'error':'Shopping list changed'}

def wn_checkout_review(shop, members, data, paused=False):
    # Bind the shopper's decision to the locked list and its current participants.
    responses=shop.get('lastCallResponses') or {}
    groups={'adding':[], 'waiting':[], 'earlier':[]}
    for member in sorted(set(members)-{shop['memberId']}):
        answer=responses.get(member) or {}
        if answer.get('response')=='adding':
            groups['adding'].append(member)
        elif shop.get('lastCall'):
            if answer.get('response')!='good':
                groups['waiting'].append(member)
            elif wutsnew.before_last_call(shop,answer):
                groups['earlier'].append(member)
    if not paused and not any(groups.values()):
        if data.get('review') is not None:return {'error':'Shopping list changed'}
        return
    snapshot=json.dumps([shop['id'],shop.get('checkoutVersion'),paused,groups])
    key=hashlib.sha256(snapshot.encode()).hexdigest()
    if data.get('review')!=key:
        counts={k:len(ids) for k,ids in groups.items()}
        names={k:[members[mid] for mid in ids] for k,ids in groups.items()}
        return {'error':'Last Call pending',**counts,'names':names,'paused':paused,'review':key}

def wn_drop_trip_member(db,lid,account):
    # Caller holds the list lock. Losing access must not leave an unfinishable trip.
    row=db.execute('SELECT data FROM public.lists WHERE id=%s FOR UPDATE',(lid,)).fetchone()
    if not row:return
    obj=json.loads(row['data'])
    shop=obj.get('shopping')
    if not shop:return
    if shop.get('memberId')==str(account):
        # Abandon the session, preserving items. Never record completion or award credit.
        obj['shopping']=None
    elif (shop.get('lastCallResponses') or {}).pop(str(account),None):
        shop['checkoutVersion']=token()
    else:return
    db.execute('UPDATE public.lists SET data=%s,updated=%s WHERE id=%s',(json.dumps(obj),time.time(),lid))

def wn_remove_access(db,lid,account):
    # Caller holds the list row lock. Invalidate old links and invitations too.
    wn_drop_trip_member(db,lid,account)
    db.execute('DELETE FROM public.wn_list_access WHERE list_id=%s AND account_id=%s',(lid,account))
    db.execute('DELETE FROM public.list_members WHERE list_id=%s AND member_id=%s',(lid,str(account)))
    db.execute("DELETE FROM public.wn_list_activity_push q USING public.subscriptions s WHERE q.list_id=s.list_id AND q.endpoint=s.endpoint AND s.list_id=%s AND s.subscription::jsonb->>'memberId'=%s",(lid,str(account)))
    db.execute("DELETE FROM public.subscriptions WHERE list_id=%s AND subscription::jsonb->>'memberId'=%s",(lid,str(account)))
    db.execute('DELETE FROM public.identity_list_invitations WHERE list_id=%s AND (recipient_id=%s OR sender_id=%s)',(lid,account,account))
    db.execute('DELETE FROM public.wn_list_join_tokens WHERE list_id=%s',(lid,))


def wn_sharing_review(db, actor, target, connected):
    # Both identities are already locked in ID order. Only show memberships
    # visible to this viewer. A third party's private groups are never queried.
    common=""" FROM public.lists l
        JOIN public.wn_managed_lists m ON m.list_id=l.id
        JOIN public.wn_list_access a ON a.list_id=l.id AND a.account_id=%s
        JOIN public.wn_list_access b ON b.list_id=l.id AND b.account_id=%s
        ORDER BY l.id"""
    db.execute('SELECT l.id'+common+' FOR UPDATE OF l',(actor,target)).fetchall()
    entries=[]
    for row in db.execute('SELECT l.id,l.data,m.owner_id'+common,(actor,target)).fetchall():
        obj=json.loads(row['data'])
        shop=obj.get('shopping') or {}
        mine=row['owner_id']==actor
        closing=shop.get('memberId')==str(target if mine else actor)
        entries.append(dict(kind='list',id=row['id'],name=obj.get('name') or '',
            role='mine' if mine else 'theirs' if row['owner_id']==target else 'other',
            closing=closing,trip=shop.get('id') if closing else None))
    if connected and os.environ.get('SHARED_CIRCLES_ENABLED','false').lower()=='true':
        # The member directory exposes shared groups only to connected people.
        # Include a group only if both people still have accepted access.
        rows=db.execute("""WITH members AS (
            SELECT m.circle_id,m.member_id,m.id FROM public.identity_shared_circle_members m
            JOIN public.identity_connections k ON k.id=m.connection_id AND k.status='accepted'
            WHERE m.status='accepted' AND m.member_id IN (%s,%s)
            AND ((k.requester_id=m.owner_id AND k.recipient_id=m.member_id)
                OR (k.recipient_id=m.owner_id AND k.requester_id=m.member_id))
            AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b
              WHERE (b.blocker_id=m.owner_id AND b.blocked_id=m.member_id)
                 OR (b.blocker_id=m.member_id AND b.blocked_id=m.owner_id)))
            SELECT c.id,c.owner_id,c.name,a.id AS mine,b.id AS theirs
            FROM public.identity_shared_circles c
            LEFT JOIN members a ON a.circle_id=c.id AND a.member_id=%s
            LEFT JOIN members b ON b.circle_id=c.id AND b.member_id=%s
            WHERE (c.owner_id=%s OR a.id IS NOT NULL) AND (c.owner_id=%s OR b.id IS NOT NULL)
            ORDER BY c.id FOR UPDATE OF c""",(actor,target,actor,target,actor,target)).fetchall()
        for group in rows:
            role='mine' if group['owner_id']==actor else 'theirs' if group['owner_id']==target else 'other'
            entries.append(dict(kind='group',id=str(group['id']),name=group['name'],role=role,
                membership=str(group['theirs'] if role=='mine' else group['mine'])))
    signature=json.dumps([str(actor),str(target),entries],sort_keys=True)
    return entries,hashlib.sha256(signature.encode()).hexdigest()


def wn_stop_sharing(db, actor, target, entries):
    # Do not trust client-supplied IDs or roles. Remove only the target on
    # lists that the blocker owns. Everywhere else the blocker leaves.
    for entry in entries:
        member=target if entry['role']=='mine' else actor
        if entry['kind']=='list':
            wn_remove_access(db,entry['id'],member)
        else:
            removed=db.execute("""DELETE FROM public.identity_shared_circle_members
                WHERE id=CAST(%s AS uuid) AND circle_id=CAST(%s AS uuid)
                AND member_id=%s AND status='accepted' RETURNING id""",
                (entry['membership'],entry['id'],member)).fetchone()
            if removed is None:raise ValueError('Shared group changed')


def wn_managed_link(row, managed, actor):
    return {'id':row['id'],'key':row['secret'],'name':json.loads(row['data']).get('name','Shared list'),'managed':True,'owner':managed['owner_id']==actor}


def wn_delete_managed_list(handler, data):
    if not handler.valid_identity_request():
        return handler.reply(403, {'error':'Invalid request origin or type'})
    lid=data.get('id')
    if not isinstance(lid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{32}',lid) or data.get('confirmDelete') is not True:
        return handler.reply(400, {'error':'Explicit list deletion confirmation required'})
    with LOCK, connect() as db:
        actor=handler.current_identity(db)
        if not actor:return handler.reply(401,{'error':'Sign in to manage lists'})
        aid=actor['id']
        if data.get('accountId')!=str(aid) or handler.headers.get('X-WutNeed-Account')!=str(aid):
            return handler.reply(409,{'error':'Account changed'})
        if not identity_rate_allowed('managed-list:delete:'+str(aid),10,60):
            return handler.reply(429,{'error':'Please try again later'})
        row=db.execute('SELECT id,secret,data FROM public.lists WHERE id=%s FOR UPDATE',(lid,)).fetchone()
        allowed,actor,managed=wn_access(db,handler,lid,row,data.get('key'),True)
        if not allowed or managed is None:return handler.reply(404,{'error':'List unavailable'})
        if managed['owner_id']!=aid:return handler.reply(403,{'error':'Only the list owner can delete this list'})
        if not lock_identity_session(db,handler.identity_session_token(),aid):return handler.reply(401,{'error':'Sign in to manage lists'})
        wn_erase_locked_list(db,lid,row['data'])
    return handler.reply(200,{'ok':True})


def wn_managed_api(handler, action):
    data=handler.read_identity_json()
    if action=='delete':return wn_delete_managed_list(handler,data)
    with connect() as db:
        actor=handler.current_identity(db)
        if not actor: return handler.reply(401,{'error':'Sign in to use shared lists'})
        aid=actor['id']
        if data.get('accountId')!=str(aid):return handler.reply(409,{'error':'Account changed'})
        if action=='catalog':
            rows=db.execute('''SELECT l.id,l.secret,l.data,m.owner_id FROM public.wn_list_access a
                JOIN public.wn_managed_lists m ON m.list_id=a.list_id JOIN public.lists l ON l.id=a.list_id
                WHERE a.account_id=%s ORDER BY l.updated DESC''',(aid,)).fetchall()
            return handler.reply(200,{'accountId':str(aid),'links':[wn_managed_link(r,r,aid) for r in rows]})
        if not identity_rate_allowed('managed-list:'+action+':'+str(aid),30,60):return handler.reply(429,{'error':'Please try again later'})
        if action=='join':
            # Serialize new memberships with a block and stop sharing review.
            if not db.execute('SELECT id FROM public.identities WHERE id=%s FOR UPDATE',(aid,)).fetchone():
                return handler.reply(401,{'error':'Sign in to use shared lists'})
        lid=data.get('id')
        if not isinstance(lid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{32}',lid):return handler.reply(400,{'error':'Invalid list'})
        row=db.execute('SELECT id,secret,data FROM public.lists WHERE id=%s FOR UPDATE',(lid,)).fetchone()
        managed=wn_managed(db,lid) if row else None
        if not managed:return handler.reply(404,{'error':'List unavailable'})
        if action in ('join','preview-invite'):
            invite=data.get('invite')
            if not isinstance(invite,str) or not re.fullmatch(r'[A-Za-z0-9_-]{32}',invite):return handler.reply(400,{'error':'Invalid link'})
            if managed['owner_id'] is None:return handler.reply(404,{'error':'Invitation unavailable'})
            if db.execute('SELECT 1 FROM public.identity_blocks WHERE (blocker_id=%s AND blocked_id=%s) OR (blocker_id=%s AND blocked_id=%s)',(aid,managed['owner_id'],managed['owner_id'],aid)).fetchone():return handler.reply(404,{'error':'Invitation unavailable'})
            # A separate read-only endpoint keeps a preview from joining on an older server.
            if action=='preview-invite':
                member=db.execute('SELECT 1 FROM public.wn_list_access WHERE list_id=%s AND account_id=%s',(lid,aid)).fetchone()
                if member:
                    return handler.reply(200,{'accountId':str(aid),'link':wn_managed_link(row,managed,aid)})
                if not db.execute('SELECT 1 FROM public.wn_list_join_tokens WHERE list_id=%s AND token_hash=%s AND expires_at>now()',(lid,identity_secret_hash(invite))).fetchone():
                    return handler.reply(404,{'error':'Invitation expired or already used'})
                owner=db.execute('SELECT username FROM public.identities WHERE id=%s',(managed['owner_id'],)).fetchone()
                if not owner:return handler.reply(404,{'error':'Invitation unavailable'})
                return handler.reply(200,{'accountId':str(aid),'ownerName':owner['username'],'name':json.loads(row['data']).get('name','Shared list')})
            used=db.execute('DELETE FROM public.wn_list_join_tokens WHERE list_id=%s AND token_hash=%s AND expires_at>now() RETURNING list_id',(lid,identity_secret_hash(invite))).fetchone()
            if not used:return handler.reply(404,{'error':'Invitation expired or already used'})
            db.execute('INSERT INTO public.wn_list_access(list_id,account_id) VALUES(%s,%s) ON CONFLICT DO NOTHING',(lid,aid))
            return handler.reply(200,{'accountId':str(aid),'link':wn_managed_link(row,managed,aid)})
        if managed['owner_id']!=aid:return handler.reply(403,{'error':'Only the list owner can manage access'})
        if action=='share':
            db.execute('DELETE FROM public.wn_list_join_tokens WHERE list_id=%s AND expires_at<=now()',(lid,))
            invite=token()
            db.execute("INSERT INTO public.wn_list_join_tokens(token_hash,list_id,expires_at) VALUES(%s,%s,now()+interval '24 hours')",(identity_secret_hash(invite),lid))
            return handler.reply(200,{'invite':invite})
        if action=='revoke':
            if data.get('cancelLinks') is not True:
                return handler.reply(400,{'error':'Confirmation required'})
            rows=db.execute('DELETE FROM public.wn_list_join_tokens WHERE list_id=%s RETURNING list_id',(lid,)).fetchall()
            return handler.reply(200,{'ok':True,'count':len(rows)})
        if action=='remove':
            target=data.get('memberId')
            if not isinstance(target,str) or not re.fullmatch(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}',target) or target.lower()==str(aid):return handler.reply(400,{'error':'Invalid member'})
            wn_remove_access(db,lid,target.lower())
            return handler.reply(200,{'ok':True})
        return handler.reply(404,{'error':'Unknown list action'})


def wn_push_access(db,lid,sub):
    if wn_managed(db,lid) is None:
        # A formerly managed subscription must never fall back to legacy after deletion.
        if sub.get('wnSession') or not db.execute('SELECT 1 FROM public.lists WHERE id=%s',(lid,)).fetchone():return False,True
        return True,False
    # Match both the account and the still-active session used at enrollment.
    member=sub.get('memberId',''); session=sub.get('wnSession','')
    allowed=db.execute('''SELECT 1 FROM public.wn_list_access a JOIN public.identity_sessions s ON s.identity_id=a.account_id
        WHERE a.list_id=%s AND a.account_id::text=%s AND s.id::text=%s AND s.revoked_at IS NULL AND s.expires_at>now()''',(lid,member,session)).fetchone()
    return bool(allowed) and not wutsnew.muted(db,member,lid=lid),True


class Handler(SimpleHTTPRequestHandler):
    BRAND_FILES = frozenset({
        '/manifest.webmanifest', '/favicon.ico', '/favicon-16.png', '/favicon-32.png',
        '/whatneed-180.png', '/whatneed-192.png', '/whatneed-512.png',
        '/whatneed-maskable-512.png', '/icon.svg',
    })
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        '.webmanifest': 'application/manifest+json',
        '.ico': 'image/x-icon',
    }

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT), **kw)

    def end_headers(self):
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Content-Type-Options','nosniff')
        super().end_headers()

    def log_message(self, format, *args):
        pass  # Do not log private invitation tokens.

    def reply(self, status, data, cookie=None):
        body = json.dumps(data).encode()

        self.send_response(status)

        self.send_header(
            'Content-Type',
            'application/json; charset=utf-8'
        )

        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')

        if cookie is not None:
            self.send_header('Set-Cookie', cookie)

        self.send_header(
            'Content-Length',
            str(len(body))
        )

        self.end_headers()
        self.wfile.write(body)
    def identity_session_token(self):
        raw_cookie = self.headers.get('Cookie', '')

        if not raw_cookie or len(raw_cookie) > 8192:
            return None

        try:
            cookie = SimpleCookie()
            cookie.load(raw_cookie)

            session = cookie.get(IDENTITY_COOKIE)

            if session is None:
                return None

            raw_token = session.value

            if not re.fullmatch(
                r'[A-Za-z0-9_-]{43}',
                raw_token
            ):
                return None

            return raw_token

        except Exception:
            return None


    def current_identity(self, db):
        raw_token = self.identity_session_token()

        if raw_token is None:
            return None

        return find_identity_session(db, raw_token)

    def valid_identity_request(self):
        origin = self.headers.get('Origin', '')

        if origin != IDENTITY_ORIGIN:
            return False

        content_type = (
            self.headers.get('Content-Type', '')
            .split(';', 1)[0]
            .strip()
            .lower()
        )

        return content_type == 'application/json'

    def read_identity_json(self):
        if self.headers.get('Transfer-Encoding'):
            raise ValueError('Invalid request encoding')

        lengths = self.headers.get_all('Content-Length') or []

        if len(lengths) != 1:
            raise ValueError('Invalid request length')

        length = int(lengths[0])

        if not 1 <= length <= 4096:
            raise ValueError('Invalid identity request size')

        raw = self.rfile.read(length)

        if len(raw) != length:
            raise ValueError('Incomplete request')

        data = json.loads(raw.decode('utf-8'))

        if not isinstance(data, dict):
            raise ValueError('Invalid identity request')

        return data
    def read_json(self):
        n = int(self.headers.get('Content-Length', '0'))
        if n <= 0 or n > 10000:
            raise ValueError('Invalid request size')
        return json.loads(self.rfile.read(n))
    def do_HEAD(self):
        path = urlparse(self.path).path
        if path in ('/', '/index.html') or path in self.BRAND_FILES:
            self.path = '/index.html' if path == '/' else path
            return super().do_HEAD()
        self.send_response(405)
        self.send_header('Allow', 'GET, POST')
        self.send_header('Content-Length', '0')
        self.end_headers()
    def do_GET(self):
        u = urlparse(self.path)
        if u.path in account_pages.PAGES:
            # No sign-in, analytics, script, remote font, cookie or database needed.
            body=account_pages.render_page(u.path,parse_qs(u.query).get('lang',['en'])[0]=='es')
            self.send_response(200)
            self.send_header('Content-Type','text/html; charset=utf-8')
            self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-cache')
            self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(body)
            return

        if u.path.startswith('/api/identity/'):
            if not IDENTITY_ENABLED:
                return self.reply(404, {
                    'error': 'Not found'
                })

            if u.path != '/api/identity/me':
                return self.reply(404, {
                    'error': 'Unknown identity action'
                })

            if not identity_rate_allowed(
                'identity:read:global', 300, 60
            ):
                return self.reply(429, {
                    'error': 'Too many requests'
                })

            if self.identity_session_token() is None:
                return self.reply(401, {
                    'error': 'Not signed in'
                })

            try:
                with connect() as db:
                    identity = self.current_identity(db)

                if identity is None:
                    return self.reply(
                        401,
                        {'error': 'Not signed in'},
                        cookie=clear_identity_cookie()
                    )

                return self.reply(200, {
                    'identity': public_identity(identity, own=True),
                    'metallicUnlocked': True,
                    'discoverable': identity['discoverable'],
                    'allowRequests': identity['allow_requests']
                })

            except Exception:
                logging.error('Identity lookup failed')

                return self.reply(500, {
                    'error': 'Server error'
                })
        if u.path == '/api/photo':
            q = parse_qs(u.query)

            lid = q.get('id', [''])[0]
            key = q.get('key', [''])[0]
            item_id = q.get('itemId', [''])[0]
            photo_id = q.get('photo', [''])[0]

            with connect() as db:
                row = db.execute(
                    'SELECT secret, data FROM lists WHERE id=%s FOR SHARE',
                    (lid,)
                ).fetchone()

                allowed,actor,managed=wn_access(db,self,lid,row,key)
                if not allowed:return self.reply(404,{'error':'Invalid invitation'})

            obj = json.loads(row['data'])

            item = next(
                (
                    x for x in obj['items']
                    if x['id'] == item_id
                ),
                None
            )

            if (
                not item
                or not photo_id
                or item.get('photo') != photo_id
            ):
                return self.reply(404, {
                    'error': 'Photo not found'
                })

            try:
                response = storage_request(
                    'GET',
                    f'object/authenticated/{PHOTO_BUCKET}/'
                    + photo_path(lid, photo_id)
                )

                content = response.content

                self.send_response(200)
                self.send_header('Content-Type', 'image/jpeg')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Referrer-Policy', 'no-referrer')
                self.send_header(
                    'Content-Length',
                    str(len(content))
                )
                self.end_headers()
                self.wfile.write(content)
                return

            except Exception:
                return self.reply(502, {
                    'error': 'Could not load photo'
                })
        if u.path == '/api/list':
            q = parse_qs(u.query)
            lid = q.get('id', [''])[0]
            key = q.get('key', [''])[0]

            with LOCK, connect() as db:
                row = db.execute(
                    'SELECT secret, data, updated FROM lists WHERE id=%s FOR SHARE',
                    (lid,)
                ).fetchone()

                allowed,actor,managed=wn_access(db,self,lid,row,key)
                if not allowed:return self.reply(404,{'error':'List not found or invitation invalid'})

            return self.reply(200, {
                'list': json.loads(row['data']),
                'version': row['updated'], 'managed':managed is not None, 'owner':bool(managed and actor and managed['owner_id']==actor['id'])
            })
        if u.path == '/api/members':
            q = parse_qs(u.query)
            lid = q.get('id', [''])[0]
            key = q.get('key', [''])[0]

            with LOCK, connect() as db:
                row = db.execute(
                    'SELECT secret FROM lists WHERE id=%s FOR UPDATE',
                    (lid,)
                ).fetchone()

                allowed,actor,managed=wn_access(db,self,lid,row,key)
                if not allowed:return self.reply(404,{'error':'Invalid invitation'})
                if managed is not None:
                    members=db.execute('''SELECT a.account_id::text AS member_id, '@'||i.username AS name, COALESCE(m.last_active,0) AS last_active FROM public.wn_list_access a JOIN public.identities i ON i.id=a.account_id LEFT JOIN public.list_members m ON m.list_id=a.list_id AND m.member_id=a.account_id::text WHERE a.list_id=%s ORDER BY i.username''',(lid,)).fetchall()
                else:
                    members = db.execute(
                    '''SELECT member_id, name, last_active
                       FROM list_members
                       WHERE list_id=%s
                       ORDER BY name''',
                    (lid,)
                ).fetchall()

            now = time.time()

            return self.reply(200, {
                'managed':managed is not None, 'owner':bool(managed and actor and managed['owner_id']==actor['id']),
                'members': [
                    {
                        'id': m['member_id'],
                        'name': m['name'],
                        'lastActive': m['last_active'],
                        'online': now - m['last_active'] < 45
                    }
                    for m in members
                ]
            })
        if u.path == '/api/health':
            return self.reply(200, {'ok': True})

        if u.path == '/api/push-config':
            return self.reply(200, {
                'publicKey': os.environ.get('VAPID_PUBLIC_KEY', ''),
                'accountPushConfigured': bool(account_push_ready()),
                'accountPushWorkerRunning': bool(_account_push_thread and _account_push_thread.is_alive())
            })

       

        public_files = {
'/emblem-artwork.webp',

            '/', '/index.html', '/sw.js',
            *self.BRAND_FILES, '/assets/wutneed-share-purple-gold.png',
            '/needanything-logo.png',
            '/whatneed-pearl.png',
            '/whatneed-gold.png',
        }
        public_files.update({
            '/assets/artwork/04a9f9a59c0a0dbcc89920a0.webp',
            '/assets/artwork/10b61012670267dee6788320.webp',
            '/assets/artwork/13dddf576c380f027458c437.png',
            '/assets/artwork/16e347eae120dd4d16fe7923.webp',
            '/assets/artwork/2bede3e4760cbeebbcfaf459.webp',
            '/assets/artwork/2fba19fd837a93d06fb6ad2d.webp',
            '/assets/artwork/3ec2cf5dcccd29713650f4f1.webp',
            '/assets/artwork/4401abe47b9b5a562ff12b43.webp',
            '/assets/artwork/452c8c0f3494bc55415eab99.png',
            '/assets/artwork/45aed8fe8dfb2c8a44463c98.webp',
            '/assets/artwork/4ef6dc37b464c5a363115f7f.webp',
            '/assets/artwork/4f298114671ca0af09cfedbb.webp',
            '/assets/artwork/546882c4c2591037f9b91d1d.webp',
            '/assets/artwork/551bcf4ef86a91f768d40986.webp',
            '/assets/artwork/5ab505ab3613c50555dcd61c.webp',
            '/assets/artwork/635506313b36bd4a3a9fed5a.png',
            '/assets/artwork/6589ad2273bce9590ccf67df.webp',
            '/assets/artwork/6a2f14e249621795ec903650.png',
            '/assets/artwork/6dc58219465f447183f370bf.webp',
            '/assets/artwork/7493b0e0c2b5daa9865f1c26.webp',
            '/assets/artwork/7b71b3678ea6e2ccd4e11693.webp',
            '/assets/artwork/9aa3967e92fe4925f68b6e65.png',
            '/assets/artwork/9c30af686c116d82eafa7e26.webp',
            '/assets/artwork/9c317760abb451b8781ab48a.webp',
            '/assets/artwork/9e465f18734bb390fd6bfb30.png',
            '/assets/artwork/9e701cccb4f2433f7d797f40.webp',
            '/assets/artwork/a09958df737dd4fc9eb53d73.webp',
            '/assets/artwork/a49e15f5bef1271783412224.webp',
            '/assets/artwork/a71344f7c3bd5d4e584c5517.webp',
            '/assets/artwork/a900e402462cddc8f9b5618b.webp',
            '/assets/artwork/a956c6d7e50011b88586b2bd.webp',
            '/assets/artwork/ad51e1e225576a5c1cf2ac2c.webp',
            '/assets/artwork/ae1cc3f414b1048a8799796e.webp',
            '/assets/artwork/af594adfa76f6e9b3aabc736.webp',
            '/assets/artwork/beace1c6300f0d7fa26f2179.webp',
            '/assets/artwork/c6537a8e23feb59dd6bfb93a.webp',
            '/assets/artwork/cc21ae43204f6532879f61d5.webp',
            '/assets/artwork/d2bdd5647ff658cde29e6e37.webp',
            '/assets/artwork/d2be50daac78079ac0eb29aa.webp',
            '/assets/artwork/d53c80a96d6fcbe7d48cbbc6.webp',
            '/assets/artwork/e1058b854e1410264d483e36.webp',
            '/assets/artwork/e3177dbd8aac895d08497229.webp',
            '/assets/artwork/e39681c8e1b1e0718c4319be.png',
            '/assets/artwork/e729688b46d8235a5b196ec9.webp',
            '/assets/artwork/e883ca614ef92eb0f8ff1f8a.webp',
            '/assets/artwork/eead91d9b484d96c71426551.webp',
            '/assets/artwork/f0c8d8002e4b8fb344d96c53.webp',
            '/assets/artwork/f376911130206847ed4ac869.png',
            '/assets/artwork/f405f3e1be9d307237c03af1.png',
            '/assets/artwork/fb3ad17764ee701d281e0bad.webp',
            '/assets/artwork/fc1cfef02d02f66ef1879df4.webp',
            '/assets/artwork/fd9580417f09ef0afad32c57.webp',
            '/assets/fonts/28aa3569ad95f7f7b3638900.ttf',
            '/assets/fonts/413e7357809ddd12fd80a96a.ttf',
            '/assets/fonts/84ff7096ae3ec6c8be47d906.ttf',
            '/assets/fonts/8a08d13f8a6c0d51be379a60.ttf',
            '/assets/fonts/acad6de1fc93436f5c0f1f41.ttf',
            '/assets/fonts/fc7287273e66929776e2ba54.ttf',
            '/assets/logos/0d9671709a4affc1e946746d.webp',
            '/assets/logos/1440eebc4eae5aefaf16c742.webp',
            '/assets/logos/157b974b3fbc395d73b8678c.webp',
            '/assets/logos/6b753f6e8e6b50e6f8ddcfdf.webp',
            '/assets/logos/77be1576519d5bc477b55864.webp',
            '/assets/logos/78c95bde5ec56d4cccb15487.webp',
            '/assets/logos/8e25dc491928fe65156ae2d2.webp',
            '/assets/logos/a563f89173f435f083c4979a.webp',
            '/assets/logos/af2d3f8051d12ae82f46c42c.webp',
            '/assets/logos/af3a32544f655e69330d8032.webp',
            '/assets/logos/d015c339a07d4d3ca13189d5.webp',
            '/assets/logos/e3e8d93fe6d8794a5876a5cc.webp',
        })
        public_files.update({
            '/assets/notifications/blue.webp',
            '/assets/notifications/gold.webp',
        })
        public_files.update(['/assets/wutbounce/eclipse-home.webp', '/assets/wutbounce/parallax-home.webp', '/assets/wutbounce/crew.png', '/assets/wutbounce/dragon.png', '/assets/wutbounce/index.html', '/assets/wutbounce/metal.png', '/assets/wutbounce/original.png', '/assets/wutbounce/trio.png'])
        public_files.update({
            '/assets/approved-screens.css',
            '/assets/get-started-character.png',
            '/assets/entry/entry.js', '/assets/entry/entry.css',
            '/assets/entry/portraits.webp', '/assets/entry/fist.webp',
            '/assets/quick-offers-approved.png',
            '/assets/quick-request-recipient.png',
            '/assets/quick-request-sender.png',
        })
        public_files.update({
            '/assets/quick-pair/quick.css',
            '/assets/quick-pair/quick.js',
            '/assets/quick-pair/integration.css',
            '/assets/quick-pair/integration.js',
            '/assets/quick-pair/art/ask.png',
            '/assets/quick-pair/art/offers.png',
        })
        public_files.update({
            '/assets/quick-pair/art/offer-character.png',
            '/assets/wutsnew.js','/assets/wutsnew.css','/assets/envelope-surfer.png','/assets/quick-offers-jersey.svg','/assets/wutsnew-crossed.svg',
        })
        public_files.update({'/assets/wutbounce/worlds.png','/assets/wutbounce/gamekeeper.png'})
        public_files.add('/assets/wutbounce/gallery.css')
        public_files.add('/assets/signature-collection/signature-collection.json')
        public_files.update('/assets/signature-collection/' + slug + '.png'
                            for slug in SIGNATURE_COLLECTOR_SLUGS)
        public_files.update('/assets/wutbounce/' + name + '.webp' for name in GESTURES)
        if u.path not in public_files:
            return self.reply(404, {'error': 'Not found'})

        self.path = '/index.html' if u.path == '/' else u.path
        return super().do_GET()


    def do_POST(self):
        u = urlparse(self.path)
        try:
            if u.path.startswith('/api/identity/'):
                if not IDENTITY_ENABLED:
                    return self.reply(404, {
                        'error': 'Not found'
                    })

                if not self.valid_identity_request():
                    return self.reply(403, {
                        'error': 'Invalid request origin or type'
                    })

                if not identity_rate_allowed(
                    'identity:global', 120, 60
                ):
                    return self.reply(429, {
                        'error': 'Too many requests. Try again shortly.'
                    })


                if u.path == '/api/identity/bounce':
                    import bounce_replay
                    data=self.read_identity_json()
                    with connect() as db:
                        user=self.current_identity(db)
                        if not user or str(user['id'])!=data.get('accountId'):
                            return self.reply(401,{'error':'Sign in again'})
                        try:
                            result=bounce_replay.request(db,user['id'],data)
                        except ValueError:
                            db.rollback()
                            return self.reply(400,{'error':'Invalid game input'})
                    return self.reply(200,result)

                if u.path == '/api/identity/gestures':
                    data = self.read_identity_json()
                    if not isinstance(data, dict) or set(data) - {'accountId', 'seen'}:
                        return self.reply(400, {'error':'Invalid discovery request'})
                    seen = data.get('seen')
                    if seen is not None and seen not in GESTURES:
                        return self.reply(400, {'error':'Unknown Gesture'})
                    with connect() as db:
                        user = self.current_identity(db)
                        if not user or str(user['id']) != data.get('accountId'):
                            return self.reply(401, {'error':'Sign in again'})
                        uid = user['id']
                        db.execute('SELECT public.wn_gesture_refresh(%s)', (uid,))
                        if seen:
                            db.execute("""UPDATE public.identities SET gesture_seen=gesture_seen||jsonb_build_object(%s::text,true)
                              WHERE id=%s AND gesture_awards ? %s""",(seen,uid,seen))
                        record = db.execute("""SELECT gesture_awards,gesture_seen,gesture_member,gesture_fragments
                            FROM public.identities WHERE id=%s""",(uid,)).fetchone()
                        pending = [k for k in GESTURES if k in record['gesture_awards'] and k not in record['gesture_seen']]
                        shares = {}
                        if pending:
                            stats = db.execute("""SELECT key AS name, count(*) AS owners,
                                (SELECT count(*) FROM public.identities) AS population
                                FROM public.identities CROSS JOIN LATERAL jsonb_object_keys(gesture_awards) AS t(key)
                                GROUP BY key""").fetchall()
                            shares = {r['name']:round(100*r['owners']/r['population'],1) for r in stats if r['name'] in pending}
                    return self.reply(200,dict(awards=record['gesture_awards'],pending=pending,shares=shares,
                        edition=record['gesture_member'] if record['gesture_member']<=1000 else None,fragments=record['gesture_fragments']))

                if u.path in tuple('/api/identity/account-push/'+a for a in ('status','enable','disable','language','test')):
                    return account_push_api(self,u.path.rsplit('/',1)[-1])

                if u.path in tuple("/api/identity/quick-ask/"+a for a in ("send","send-connected","list","respond","close","thread")):
                    return qa_api(self,u.path.rsplit("/",1)[-1])

                if u.path == "/api/identity/recipe/preview":
                    return wn_recipe_api(self)

                if u.path in tuple('/api/identity/managed-lists/'+a for a in ('catalog','join','preview-invite','share','revoke','remove','delete')):
                    return wn_managed_api(self,u.path.rsplit('/',1)[-1])

                # People - Private Username Search

                if u.path == '/api/identity/people/search':

                    if os.environ.get('PEOPLE_ENABLED', 'false').lower() != 'true':
                        return self.reply(404, {
                            'error': 'Not found'
                        })

                    raw_token = self.identity_session_token()

                    with connect() as db:
                        viewer = find_identity_session(db, raw_token)

                    if viewer is None:
                        return self.reply(401, {
                            'error': 'Not signed in'
                        })

                    viewer_id = str(viewer['id'])

                    if not persistent_identity_rate_allowed(
                        'people:search:' + viewer_id, 20, 60
                    ):
                        return self.reply(429, {
                            'error': 'Please try again later'
                        })

                    if not persistent_identity_rate_allowed(
                        'people:search:daily:' + viewer_id, 100, 86400
                    ):
                        return self.reply(429, {
                            'error': 'Daily search limit reached'
                        })

                    data = self.read_identity_json()
                    username = normalize_username(data.get('username'))

                    with connect() as db:
                        viewer = find_identity_session(db, raw_token)

                        if viewer is None:
                            return self.reply(401, {
                                'error': 'Not signed in'
                            })

                        person = db.execute(
                            """
                            SELECT
                                i.id,
                                i.username,
                                i.display_name,
                                i.emblem,
                                i.emblem_color,
                                i.emblem_collection, i.personal_art,
                                i.allow_requests,
                                (SELECT CASE WHEN c.status='accepted' THEN 'connected'
                                         WHEN c.requester_id=i.id THEN 'incoming' ELSE 'outgoing' END
                                 FROM public.identity_connections c
                                 WHERE c.status IN ('accepted','pending') AND
                                 ((c.requester_id=i.id AND c.recipient_id=%s)
                                   OR (c.recipient_id=i.id AND c.requester_id=%s))
                                 ORDER BY (c.status='accepted') DESC LIMIT 1) AS relationship
                            FROM public.identities AS i
                            WHERE i.username = %s
                                AND i.discoverable = TRUE
                                AND i.id <> %s
                                AND NOT EXISTS (
                                    SELECT 1
                                    FROM public.identity_blocks AS b
                                    WHERE
                                        (b.blocker_id = %s
                                         AND b.blocked_id = i.id)
                                        OR
                                        (b.blocker_id = i.id
                                         AND b.blocked_id = %s)
                                )
                            """,
                            (
                                viewer['id'], viewer['id'], username,
                                viewer['id'],
                                viewer['id'],
                                viewer['id']
                            )
                        ).fetchone()

                    if person is None:
                        return self.reply(200, {
                            'person': None
                        })

                    return self.reply(200, {
                        'person': public_identity(person),
                        'relationship':person['relationship'] or 'none',
                        'allowRequests': person['allow_requests']
                    })

                # End People - Private Username Search


                # People - Send Connection Request

                if u.path == '/api/identity/people/request':

                    if os.environ.get('PEOPLE_ENABLED', 'false').lower() != 'true':
                        return self.reply(404, {
                            'error': 'Not found'
                        })

                    raw_token = self.identity_session_token()

                    with connect() as db:
                        viewer = find_identity_session(db, raw_token)

                    if viewer is None:
                        return self.reply(401, {
                            'error': 'Not signed in'
                        })

                    if not persistent_identity_rate_allowed(
                        'people:request:' + str(viewer['id']),
                        15, 3600
                    ):
                        return self.reply(429, {
                            'error': 'Request limit reached'
                        })

                    data = self.read_identity_json()
                    username = normalize_username(data.get('username'))

                    with connect() as db:
                        target = db.execute(
                            """
                            SELECT id
                            FROM public.identities
                            WHERE username = %s
                            """,
                            (username,)
                        ).fetchone()

                        if target is None or target['id'] == viewer['id']:
                            return self.reply(404, {
                                'error': 'Connection unavailable'
                            })

                        locked = db.execute(
                            """
                            SELECT id, discoverable, allow_requests
                            FROM public.identities
                            WHERE id IN (%s, %s)
                            ORDER BY id
                            FOR UPDATE
                            """,
                            (viewer['id'], target['id'])
                        ).fetchall()

                        if len(locked) != 2:
                            return self.reply(404, {
                                'error': 'Connection unavailable'
                            })

                        if lock_identity_session(
                            db, raw_token, viewer['id']
                        ) is None:
                            return self.reply(401, {
                                'error': 'Not signed in'
                            })

                        recipient = next(
                            row for row in locked
                            if row['id'] == target['id']
                        )

                        blocked = db.execute(
                            """
                            SELECT 1
                            FROM public.identity_blocks
                            WHERE
                                (blocker_id = %s AND blocked_id = %s)
                                OR
                                (blocker_id = %s AND blocked_id = %s)
                            """,
                            (
                                viewer['id'], target['id'],
                                target['id'], viewer['id']
                            )
                        ).fetchone()

                        if (
                            blocked
                            or not recipient['discoverable']
                            or not recipient['allow_requests']
                        ):
                            return self.reply(404, {
                                'error': 'Connection unavailable'
                            })

                        connection = wn_create_connection_request(db, viewer['id'], target['id'])

                        if connection is None:
                            return self.reply(409, {
                                'error': 'Connection unavailable or already exists'
                            })

                    return self.reply(201, {
                        'connectionId': str(connection['id']),
                        'status': 'pending'
                    })

                # End People - Send Connection Request


                # People - Accept or Decline Request

                if u.path == '/api/identity/people/respond':

                    if os.environ.get('PEOPLE_ENABLED', 'false').lower() != 'true':
                        return self.reply(404, {
                            'error': 'Not found'
                        })

                    raw_token = self.identity_session_token()

                    with connect() as db:
                        viewer = find_identity_session(db, raw_token)

                    if viewer is None:
                        return self.reply(401, {
                            'error': 'Not signed in'
                        })

                    if not persistent_identity_rate_allowed(
                        'people:respond:' + str(viewer['id']),
                        60, 3600
                    ):
                        return self.reply(429, {
                            'error': 'Please try again later'
                        })

                    data = self.read_identity_json()

                    connection_id = data.get('connectionId')
                    decision = data.get('decision')

                    if not isinstance(connection_id, str) or not re.fullmatch(
                        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}',
                        connection_id
                    ):
                        return self.reply(400, {
                            'error': 'Invalid connection ID'
                        })

                    if decision not in ('accept', 'decline'):
                        return self.reply(400, {
                            'error': 'Invalid decision'
                        })

                    with connect() as db:
                        connection = db.execute(
                            """
                            SELECT requester_id, recipient_id
                            FROM public.identity_connections
                            WHERE id = CAST(%s AS uuid)
                                AND recipient_id = %s
                                AND status = 'pending'
                            """,
                            (connection_id, viewer['id'])
                        ).fetchone()

                        if connection is None:
                            return self.reply(404, {
                                'error': 'Request unavailable'
                            })

                        requester_id = connection['requester_id']

                        locked = db.execute(
                            """
                            SELECT id
                            FROM public.identities
                            WHERE id IN (%s, %s)
                            ORDER BY id
                            FOR UPDATE
                            """,
                            (viewer['id'], requester_id)
                        ).fetchall()

                        if len(locked) != 2:
                            return self.reply(404, {
                                'error': 'Request unavailable'
                            })

                        if lock_identity_session(
                            db, raw_token, viewer['id']
                        ) is None:
                            return self.reply(401, {
                                'error': 'Not signed in'
                            })

                        blocked = db.execute(
                            """
                            SELECT 1
                            FROM public.identity_blocks
                            WHERE
                                (blocker_id = %s AND blocked_id = %s)
                                OR
                                (blocker_id = %s AND blocked_id = %s)
                            """,
                            (
                                viewer['id'], requester_id,
                                requester_id, viewer['id']
                            )
                        ).fetchone()

                        if blocked:
                            return self.reply(404, {
                                'error': 'Request unavailable'
                            })

                        status = (
                            'accepted' if decision == 'accept'
                            else 'declined'
                        )

                        updated = db.execute(
                            """
                            UPDATE public.identity_connections
                            SET status = %s,
                                responded_at = NOW()
                            WHERE id = CAST(%s AS uuid)
                                AND recipient_id = %s
                                AND status = 'pending'
                            RETURNING id
                            """,
                            (
                                status,
                                connection_id,
                                viewer['id']
                            )
                        ).fetchone()

                        if updated is None:
                            return self.reply(404, {
                                'error': 'Request unavailable'
                            })

                    return self.reply(200, {
                        'connectionId': str(updated['id']),
                        'status': status
                    })

                # End People - Accept or Decline Request


                # People - Retrieve Connections and Requests

                if u.path == '/api/identity/people/list':

                    if os.environ.get('PEOPLE_ENABLED', 'false').lower() != 'true':
                        return self.reply(404, {
                            'error': 'Not found'
                        })

                    raw_token = self.identity_session_token()

                    with connect() as db:
                        viewer = find_identity_session(db, raw_token)

                    if viewer is None:
                        return self.reply(401, {
                            'error': 'Not signed in'
                        })

                    if not persistent_identity_rate_allowed(
                        'people:list:' + str(viewer['id']),
                        120, 60
                    ):
                        return self.reply(429, {
                            'error': 'Please try again later'
                        })

                    data = self.read_identity_json()

                    category = data.get('category', 'connected')
                    offset = data.get('offset', 0)

                    if category not in (
                        'connected', 'incoming', 'outgoing'
                    ):
                        return self.reply(400, {
                            'error': 'Invalid category'
                        })

                    if type(offset) is not int or not 0 <= offset <= 1000000:
                        return self.reply(400, {
                            'error': 'Invalid offset'
                        })

                    with connect() as db:
                        viewer = find_identity_session(db, raw_token)

                        if viewer is None:
                            return self.reply(401, {
                                'error': 'Not signed in'
                            })

                        rows = db.execute(
                            """
                            WITH viewer AS (
                                SELECT CAST(%s AS uuid) AS id
                            )
                            SELECT
                                c.id AS connection_id,
                                c.status,
                                c.created_at,
                                c.responded_at,
                                i.id,
                                i.username,
                                i.display_name,
                                i.emblem,
                                i.emblem_color,
                                i.emblem_collection, i.personal_art
                            FROM public.identity_connections AS c
                            CROSS JOIN viewer AS v
                            JOIN public.identities AS i
                                ON i.id = CASE
                                    WHEN c.requester_id = v.id
                                    THEN c.recipient_id
                                    ELSE c.requester_id
                                END
                            WHERE (
                                c.requester_id = v.id
                                OR c.recipient_id = v.id
                            )
                            AND (
                                (%s = 'connected'
                                    AND c.status = 'accepted')
                                OR
                                (%s = 'incoming'
                                    AND c.status = 'pending'
                                    AND c.recipient_id = v.id)
                                OR
                                (%s = 'outgoing'
                                    AND c.status = 'pending'
                                    AND c.requester_id = v.id)
                            )
                            AND NOT EXISTS (
                                SELECT 1
                                FROM public.identity_blocks AS b
                                WHERE
                                    (b.blocker_id = v.id
                                        AND b.blocked_id = i.id)
                                    OR
                                    (b.blocker_id = i.id
                                        AND b.blocked_id = v.id)
                            )
                            ORDER BY
                                COALESCE(
                                    c.responded_at, c.created_at
                                ) DESC,
                                c.id DESC
                            LIMIT 51 OFFSET %s
                            """,
                            (
                                viewer['id'],
                                category,
                                category,
                                category,
                                offset
                            )
                        ).fetchall()

                    items = []

                    for row in rows[:50]:
                        items.append({
                            'connectionId': str(row['connection_id']),
                            'status': row['status'],
                            'person': public_identity(row),
                            'createdAt': row['created_at'].isoformat(),
                            'respondedAt': (
                                row['responded_at'].isoformat()
                                if row['responded_at']
                                else None
                            )
                        })

                    return self.reply(200, {
                        'category': category,
                        'items': items,
                        'hasMore': len(rows) > 50,
                        'nextOffset': (
                            offset + 50 if len(rows) > 50
                            else None
                        )
                    })

                # End People - Retrieve Connections and Requests


                # People - Cancel Request or Remove Connection

                if u.path in (
                    '/api/identity/people/cancel',
                    '/api/identity/people/remove'
                ):

                    if os.environ.get('PEOPLE_ENABLED', 'false').lower() != 'true':
                        return self.reply(404, {
                            'error': 'Not found'
                        })

                    raw_token = self.identity_session_token()

                    with connect() as db:
                        viewer = find_identity_session(db, raw_token)

                    if viewer is None:
                        return self.reply(401, {
                            'error': 'Not signed in'
                        })

                    if not persistent_identity_rate_allowed(
                        'people:remove:' + str(viewer['id']),
                        60, 3600
                    ):
                        return self.reply(429, {
                            'error': 'Please try again later'
                        })

                    data = self.read_identity_json()
                    connection_id = data.get('connectionId')

                    if data.get('accountId',str(viewer['id']))!=str(viewer['id']):
                        return self.reply(409,{'error':'Account changed'})
                    if not isinstance(connection_id, str) or not re.fullmatch(
                        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}',
                        connection_id
                    ):
                        return self.reply(400, {
                            'error': 'Invalid connection ID'
                        })

                    cancelling = (
                        u.path == '/api/identity/people/cancel'
                    )

                    required_status = (
                        'pending' if cancelling else 'accepted'
                    )

                    with connect() as db:
                        connection = db.execute(
                            """
                            SELECT requester_id, recipient_id
                            FROM public.identity_connections
                            WHERE id = CAST(%s AS uuid)
                                AND status = %s
                                AND (
                                    requester_id = %s
                                    OR recipient_id = %s
                                )
                            """,
                            (
                                connection_id,
                                required_status,
                                viewer['id'],
                                viewer['id']
                            )
                        ).fetchone()

                        if connection is None:
                            return self.reply(404, {
                                'error': 'Connection unavailable'
                            })

                        if cancelling and (
                            connection['requester_id'] != viewer['id']
                        ):
                            return self.reply(404, {
                                'error': 'Connection unavailable'
                            })

                        locked = db.execute(
                            """
                            SELECT id
                            FROM public.identities
                            WHERE id IN (%s, %s)
                            ORDER BY id
                            FOR UPDATE
                            """,
                            (
                                connection['requester_id'],
                                connection['recipient_id']
                            )
                        ).fetchall()

                        if len(locked) != 2:
                            return self.reply(404, {
                                'error': 'Connection unavailable'
                            })

                        if lock_identity_session(
                            db, raw_token, viewer['id']
                        ) is None:
                            return self.reply(401, {
                                'error': 'Not signed in'
                            })

                        deleted = db.execute(
                            """
                            DELETE FROM public.identity_connections
                            WHERE id = CAST(%s AS uuid)
                                AND status = %s
                                AND (
                                    requester_id = %s
                                    OR (
                                        %s = FALSE
                                        AND recipient_id = %s
                                    )
                                )
                            RETURNING id
                            """,
                            (
                                connection_id,
                                required_status,
                                viewer['id'],
                                cancelling,
                                viewer['id']
                            )
                        ).fetchone()

                        if deleted is None:
                            return self.reply(404, {
                                'error': 'Connection unavailable'
                            })

                    return self.reply(200, {
                        'connectionId': str(deleted['id']),
                        'status': (
                            'cancelled' if cancelling
                            else 'removed'
                        )
                    })

                # End People - Cancel or Remove


                # People - Block and Unblock

                if u.path in (
                    '/api/identity/people/block-preview',
                    '/api/identity/people/block-checked',
                    '/api/identity/people/block',
                    '/api/identity/people/unblock'
                ):

                    if os.environ.get('PEOPLE_ENABLED', 'false').lower() != 'true':
                        return self.reply(404, {
                            'error': 'Not found'
                        })

                    raw_token = self.identity_session_token()

                    with connect() as db:
                        viewer = find_identity_session(db, raw_token)

                    if viewer is None:
                        return self.reply(401, {
                            'error': 'Not signed in'
                        })

                    if not persistent_identity_rate_allowed(
                        'people:block:' + str(viewer['id']),
                        60, 3600
                    ):
                        return self.reply(429, {
                            'error': 'Please try again later'
                        })

                    data = self.read_identity_json()
                    person_id = data.get('personId')

                    if not isinstance(person_id, str) or not re.fullmatch(
                        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}',
                        person_id
                    ):
                        return self.reply(400, {
                            'error': 'Invalid person ID'
                        })

                    person_id = person_id.lower()

                    if person_id == str(viewer['id']):
                        return self.reply(400, {
                            'error': 'Invalid person'
                        })

                    blocking = u.path!='/api/identity/people/unblock'
                    checking = u.path in ('/api/identity/people/block-preview','/api/identity/people/block-checked')
                    if checking and data.get('accountId')!=str(viewer['id']):
                        return self.reply(409,{'error':'Account changed'})
                    left=[]

                    with connect() as db:
                        locked = db.execute(
                            """
                            SELECT id, discoverable
                            FROM public.identities
                            WHERE id IN (
                                %s, CAST(%s AS uuid)
                            )
                            ORDER BY id
                            FOR UPDATE
                            """,
                            (viewer['id'], person_id)
                        ).fetchall()

                        if len(locked) != 2:
                            return self.reply(404, {
                                'error': 'Person unavailable'
                            })

                        if lock_identity_session(
                            db, raw_token, viewer['id']
                        ) is None:
                            return self.reply(401, {
                                'error': 'Not signed in'
                            })

                        target = next(
                            row for row in locked
                            if str(row['id']) == person_id
                        )

                        target_id = target['id']

                        if blocking:

                            own_block = db.execute(
                                """
                                SELECT 1
                                FROM public.identity_blocks
                                WHERE blocker_id = %s
                                    AND blocked_id = %s
                                """,
                                (viewer['id'], target_id)
                            ).fetchone()

                            known_connection = db.execute(
                                """
                                SELECT 1
                                FROM public.identity_connections
                                WHERE
                                    (requester_id = %s
                                        AND recipient_id = %s)
                                    OR
                                    (requester_id = %s
                                        AND recipient_id = %s)
                                """,
                                (
                                    viewer['id'], target_id,
                                    target_id, viewer['id']
                                )
                            ).fetchone()

                            reverse_block = db.execute(
                                """
                                SELECT 1
                                FROM public.identity_blocks
                                WHERE blocker_id = %s
                                    AND blocked_id = %s
                                """,
                                (target_id, viewer['id'])
                            ).fetchone()

                            if not (
                                own_block
                                or known_connection
                                or (
                                    target['discoverable']
                                    and not reverse_block
                                )
                            ):
                                return self.reply(404, {
                                    'error': 'Person unavailable'
                                })

                            if checking:
                                connected=db.execute("""SELECT 1 FROM public.identity_connections
                                    WHERE status='accepted' AND ((requester_id=%s AND recipient_id=%s)
                                      OR (requester_id=%s AND recipient_id=%s))""",
                                    (viewer['id'],target_id,target_id,viewer['id'])).fetchone()
                                entries,review=wn_sharing_review(db,viewer['id'],target_id,
                                    bool(connected and not own_block and not reverse_block))
                                if u.path.endswith('/block-preview'):
                                    items=[{k:v for k,v in e.items() if k in ('name','kind','role','closing')} for e in entries]
                                    return self.reply(200,{'items':items,'review':review})
                                if data.get('review')!=review:
                                    return self.reply(409,{'error':'Sharing changed'})
                                if data.get('choice') not in ('only','stop'):
                                    return self.reply(400,{'error':'Choose a sharing option'})
                                if data['choice']=='stop':
                                    wn_stop_sharing(db,viewer['id'],target_id,entries)
                                    left=[e['id'] for e in entries if e['kind']=='list' and e['role']!='mine']

                            db.execute(
                                """
                                INSERT INTO public.identity_blocks
                                    (blocker_id, blocked_id)
                                VALUES (%s, %s)
                                ON CONFLICT DO NOTHING
                                """,
                                (viewer['id'], target_id)
                            )

                            db.execute(
                                """
                                DELETE FROM public.identity_connections
                                WHERE status IN (
                                    'pending', 'accepted'
                                )
                                AND (
                                    (requester_id = %s
                                        AND recipient_id = %s)
                                    OR
                                    (requester_id = %s
                                        AND recipient_id = %s)
                                )
                                """,
                                (
                                    viewer['id'], target_id,
                                    target_id, viewer['id']
                                )
                            )

                        else:

                            removed = db.execute(
                                """
                                DELETE FROM public.identity_blocks
                                WHERE blocker_id = %s
                                    AND blocked_id = %s
                                RETURNING blocked_id
                                """,
                                (viewer['id'], target_id)
                            ).fetchone()

                            if removed is None:
                                return self.reply(404, {
                                    'error': 'Person unavailable'
                                })

                    return self.reply(200, {
                        'personId': person_id,
                        'left':left,
                        'status': (
                            'blocked' if blocking
                            else 'unblocked'
                        )
                    })

                # People - Retrieve Private Blocked List

                if u.path == '/api/identity/people/blocked':

                    if os.environ.get('PEOPLE_ENABLED', 'false').lower() != 'true':
                        return self.reply(404, {
                            'error': 'Not found'
                        })

                    raw_token = self.identity_session_token()

                    with connect() as db:
                        viewer = find_identity_session(db, raw_token)

                    if viewer is None:
                        return self.reply(401, {
                            'error': 'Not signed in'
                        })

                    if not persistent_identity_rate_allowed(
                        'people:blocked:' + str(viewer['id']),
                        120, 60
                    ):
                        return self.reply(429, {
                            'error': 'Please try again later'
                        })

                    data = self.read_identity_json()
                    offset = data.get('offset', 0)

                    if type(offset) is not int or not 0 <= offset <= 1000000:
                        return self.reply(400, {
                            'error': 'Invalid offset'
                        })

                    with connect() as db:
                        viewer = find_identity_session(db, raw_token)

                        if viewer is None:
                            return self.reply(401, {
                                'error': 'Not signed in'
                            })

                        rows = db.execute(
                            """
                            SELECT
                                i.id,
                                i.username,
                                i.display_name,
                                i.emblem,
                                i.emblem_color,
                                i.emblem_collection, i.personal_art,
                                b.created_at AS blocked_at
                            FROM public.identity_blocks AS b
                            JOIN public.identities AS i
                                ON i.id = b.blocked_id
                            WHERE b.blocker_id = %s
                            ORDER BY
                                b.created_at DESC,
                                b.blocked_id DESC
                            LIMIT 51 OFFSET %s
                            """,
                            (viewer['id'], offset)
                        ).fetchall()

                    return self.reply(200, {
                        'items': [
                            {
                                'person': public_identity(row),
                                'blockedAt': row['blocked_at'].isoformat()
                            }
                            for row in rows[:50]
                        ],
                        'hasMore': len(rows) > 50,
                        'nextOffset': (
                            offset + 50 if len(rows) > 50
                            else None
                        )
                    })

                # End People - Blocking


                if u.path.startswith('/api/identity/circles/') and os.environ.get('LEGACY_PRIVATE_CIRCLES_ENABLED', 'false').lower() != 'true':
                    return self.reply(404, {'error': 'Not found'})
                # Circles - Private management
                if u.path in (
                    '/api/identity/circles/list',
                    '/api/identity/circles/create',
                    '/api/identity/circles/rename',
                    '/api/identity/circles/delete'
                ):
                    if (os.environ.get('PEOPLE_ENABLED', 'false').lower() != 'true'
                        or os.environ.get('CIRCLES_ENABLED', 'false').lower() != 'true'):
                        return self.reply(404, {'error': 'Not found'})

                    raw_token = self.identity_session_token()
                    with connect() as db:
                        viewer = find_identity_session(db, raw_token)
                    if viewer is None:
                        return self.reply(401, {'error': 'Not signed in'})

                    if not persistent_identity_rate_allowed(
                        'circles:manage:' + str(viewer['id']), 60, 60
                    ):
                        return self.reply(429, {'error': 'Please try again later'})

                    data = self.read_identity_json()
                    action = u.path.rsplit('/', 1)[-1]
                    owner = viewer['id']
                    name = None
                    circle_id = None
                    if action in ('create', 'rename'):
                        name = data.get('name')
                        if not isinstance(name, str):
                            return self.reply(400, {'error': 'Invalid circle name'})
                        name = name.strip()
                        if not 1 <= len(name) <= 60 or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 or 0xD800 <= ord(ch) <= 0xDFFF for ch in name):
                            return self.reply(400, {'error': 'Invalid circle name'})
                    if action in ('rename', 'delete'):
                        circle_id = data.get('circleId')
                        if not isinstance(circle_id, str) or not re.fullmatch(
                            r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}', circle_id
                        ):
                            return self.reply(400, {'error': 'Invalid circle ID'})

                    with connect() as db:
                        # Serialize circle changes by owner, before session and circle locks.
                        if action != 'list':
                            locked = db.execute(
                                'SELECT id FROM public.identities WHERE id = %s FOR UPDATE',
                                (owner,)
                            ).fetchone()
                            if locked is None or lock_identity_session(db, raw_token, owner) is None:
                                return self.reply(401, {'error': 'Not signed in'})
                        else:
                            current = find_identity_session(db, raw_token)
                            if current is None or current['id'] != owner:
                                return self.reply(401, {'error': 'Not signed in'})

                        if action == 'list':
                            rows = db.execute(
                                """
                                SELECT c.id, c.name, c.created_at, c.updated_at,
                                    (SELECT count(*) FROM public.identity_circle_members m
                                     JOIN public.identity_connections k ON k.id = m.connection_id
                                     WHERE m.circle_id = c.id AND k.status = 'accepted'
                                       AND (k.requester_id = c.owner_id OR k.recipient_id = c.owner_id)
                                       AND NOT EXISTS (
                                           SELECT 1 FROM public.identity_blocks b
                                           WHERE (b.blocker_id = k.requester_id AND b.blocked_id = k.recipient_id)
                                              OR (b.blocker_id = k.recipient_id AND b.blocked_id = k.requester_id)
                                       )) AS member_count
                                FROM public.identity_circles c
                                WHERE c.owner_id = %s
                                ORDER BY lower(c.name), c.id
                                """, (owner,)
                            ).fetchall()
                            result = {'items': [
                                {'id': str(row['id']), 'name': row['name'],
                                 'memberCount': row['member_count'],
                                 'createdAt': row['created_at'].isoformat(),
                                 'updatedAt': row['updated_at'].isoformat()}
                                for row in rows
                            ]}
                            code = 200
                        elif action == 'create':
                            count = db.execute(
                                'SELECT count(*) AS n FROM public.identity_circles WHERE owner_id = %s',
                                (owner,)
                            ).fetchone()['n']
                            if count >= 50:
                                return self.reply(409, {'error': 'Circle limit reached'})
                            row = db.execute(
                                """INSERT INTO public.identity_circles (owner_id, name)
                                   VALUES (%s, %s) ON CONFLICT DO NOTHING RETURNING id, name""",
                                (owner, name)
                            ).fetchone()
                            if row is None:
                                return self.reply(409, {'error': 'A circle with that name already exists'})
                            result = {'circle': {'id': str(row['id']), 'name': row['name'], 'memberCount': 0}}
                            code = 201
                        else:
                            row = db.execute(
                                """SELECT id FROM public.identity_circles
                                   WHERE id = CAST(%s AS uuid) AND owner_id = %s FOR UPDATE""",
                                (circle_id, owner)
                            ).fetchone()
                            if row is None:
                                return self.reply(404, {'error': 'Circle unavailable'})
                            if action == 'rename':
                                duplicate = db.execute(
                                    """SELECT 1 FROM public.identity_circles
                                       WHERE owner_id = %s AND lower(name) = lower(%s)
                                         AND id <> CAST(%s AS uuid)""",
                                    (owner, name, circle_id)
                                ).fetchone()
                                if duplicate:
                                    return self.reply(409, {'error': 'A circle with that name already exists'})
                                row = db.execute(
                                    """UPDATE public.identity_circles SET name = %s, updated_at = now()
                                       WHERE id = CAST(%s AS uuid) AND owner_id = %s RETURNING id, name""",
                                    (name, circle_id, owner)
                                ).fetchone()
                                result = {'circle': {'id': str(row['id']), 'name': row['name']}}
                            else:
                                db.execute(
                                    'DELETE FROM public.identity_circles WHERE id = CAST(%s AS uuid) AND owner_id = %s',
                                    (circle_id, owner)
                                )
                                result = {'circleId': str(row['id']), 'status': 'deleted'}
                            code = 200
                    return self.reply(code, result)

                # End Circles - Private management


                # Circles - Private membership management
                if u.path in (
                    '/api/identity/circles/members',
                    '/api/identity/circles/add',
                    '/api/identity/circles/remove'
                ):
                    if (os.environ.get('PEOPLE_ENABLED', 'false').lower() != 'true'
                        or os.environ.get('CIRCLES_ENABLED', 'false').lower() != 'true'):
                        return self.reply(404, {'error': 'Not found'})

                    raw_token = self.identity_session_token()
                    with connect() as db:
                        viewer = find_identity_session(db, raw_token)
                    if viewer is None:
                        return self.reply(401, {'error': 'Not signed in'})
                    owner = viewer['id']

                    if not persistent_identity_rate_allowed(
                        'circles:members:' + str(owner), 120, 60
                    ):
                        return self.reply(429, {'error': 'Please try again later'})

                    data = self.read_identity_json()
                    action = u.path.rsplit('/', 1)[-1]
                    circle_id = data.get('circleId')
                    connection_id = data.get('connectionId')
                    uuid_pattern = r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
                    if not isinstance(circle_id, str) or not re.fullmatch(uuid_pattern, circle_id):
                        return self.reply(400, {'error': 'Invalid circle ID'})
                    if action != 'members' and (
                        not isinstance(connection_id, str) or not re.fullmatch(uuid_pattern, connection_id)
                    ):
                        return self.reply(400, {'error': 'Invalid connection ID'})

                    with connect() as db:
                        if action == 'members':
                            current = find_identity_session(db, raw_token)
                            if current is None or current['id'] != owner:
                                return self.reply(401, {'error': 'Not signed in'})
                        elif action == 'add':
                            # Check ownership before looking up a connection. Lock both identities
                            # in the same order as People block/remove and then recheck eligibility.
                            owned = db.execute(
                                'SELECT id FROM public.identity_circles WHERE id = CAST(%s AS uuid) AND owner_id = %s',
                                (circle_id, owner)
                            ).fetchone()
                            if owned is None:
                                return self.reply(404, {'error': 'Circle unavailable'})
                            pair = db.execute(
                                """SELECT requester_id, recipient_id FROM public.identity_connections
                                   WHERE id = CAST(%s AS uuid) AND status = 'accepted'
                                     AND (requester_id = %s OR recipient_id = %s)""",
                                (connection_id, owner, owner)
                            ).fetchone()
                            if pair is None:
                                return self.reply(404, {'error': 'Connection unavailable'})
                            locked = db.execute(
                                'SELECT id FROM public.identities WHERE id IN (%s, %s) ORDER BY id FOR UPDATE',
                                (pair['requester_id'], pair['recipient_id'])
                            ).fetchall()
                            if len(locked) != 2:
                                return self.reply(404, {'error': 'Connection unavailable'})
                            if lock_identity_session(db, raw_token, owner) is None:
                                return self.reply(401, {'error': 'Not signed in'})
                        else:
                            locked = db.execute(
                                'SELECT id FROM public.identities WHERE id = %s FOR UPDATE', (owner,)
                            ).fetchone()
                            if locked is None or lock_identity_session(db, raw_token, owner) is None:
                                return self.reply(401, {'error': 'Not signed in'})

                        circle_sql = 'SELECT id FROM public.identity_circles WHERE id = CAST(%s AS uuid) AND owner_id = %s'
                        if action != 'members':
                            circle_sql += ' FOR UPDATE'
                        circle = db.execute(circle_sql, (circle_id, owner)).fetchone()
                        if circle is None:
                            return self.reply(404, {'error': 'Circle unavailable'})

                        if action == 'members':
                            rows = db.execute(
                                """
                                SELECT k.id AS connection_id, i.id, i.username,
                                       i.display_name, i.emblem, i.emblem_color, i.emblem_collection, i.personal_art
                                FROM public.identity_circles c
                                JOIN public.identity_circle_members m ON m.circle_id = c.id
                                JOIN public.identity_connections k ON k.id = m.connection_id
                                JOIN public.identities i ON i.id = CASE
                                    WHEN k.requester_id = c.owner_id THEN k.recipient_id
                                    ELSE k.requester_id END
                                WHERE c.id = CAST(%s AS uuid) AND c.owner_id = %s
                                  AND k.status = 'accepted'
                                  AND (k.requester_id = c.owner_id OR k.recipient_id = c.owner_id)
                                  AND NOT EXISTS (
                                      SELECT 1 FROM public.identity_blocks b
                                      WHERE (b.blocker_id = k.requester_id AND b.blocked_id = k.recipient_id)
                                         OR (b.blocker_id = k.recipient_id AND b.blocked_id = k.requester_id)
                                  )
                                ORDER BY lower(i.display_name), i.id
                                """, (circle_id, owner)
                            ).fetchall()
                            result = {'circleId': str(circle['id']), 'items': [
                                {'connectionId': str(row['connection_id']), 'person': public_identity(row)}
                                for row in rows
                            ]}
                        elif action == 'add':
                            eligible = db.execute(
                                """
                                SELECT k.id FROM public.identity_connections k
                                WHERE k.id = CAST(%s AS uuid) AND k.status = 'accepted'
                                  AND (k.requester_id = %s OR k.recipient_id = %s)
                                  AND NOT EXISTS (
                                      SELECT 1 FROM public.identity_blocks b
                                      WHERE (b.blocker_id = k.requester_id AND b.blocked_id = k.recipient_id)
                                         OR (b.blocker_id = k.recipient_id AND b.blocked_id = k.requester_id)
                                  )
                                """, (connection_id, owner, owner)
                            ).fetchone()
                            if eligible is None:
                                return self.reply(404, {'error': 'Connection unavailable'})
                            exists = db.execute(
                                'SELECT 1 FROM public.identity_circle_members WHERE circle_id = %s AND connection_id = %s',
                                (circle['id'], eligible['id'])
                            ).fetchone()
                            if exists is None:
                                count = db.execute(
                                    'SELECT count(*) AS n FROM public.identity_circle_members WHERE circle_id = %s',
                                    (circle['id'],)
                                ).fetchone()['n']
                                if count >= 100:
                                    return self.reply(409, {'error': 'Circle member limit reached'})
                                db.execute(
                                    'INSERT INTO public.identity_circle_members (circle_id, connection_id) VALUES (%s, %s)',
                                    (circle['id'], eligible['id'])
                                )
                                db.execute('UPDATE public.identity_circles SET updated_at = now() WHERE id = %s', (circle['id'],))
                            result = {'circleId': str(circle['id']), 'connectionId': str(eligible['id']), 'status': 'added'}
                        else:
                            removed = db.execute(
                                """DELETE FROM public.identity_circle_members
                                   WHERE circle_id = %s AND connection_id = CAST(%s AS uuid)
                                   RETURNING connection_id""", (circle['id'], connection_id)
                            ).fetchone()
                            if removed is None:
                                return self.reply(404, {'error': 'Circle member unavailable'})
                            db.execute('UPDATE public.identity_circles SET updated_at = now() WHERE id = %s', (circle['id'],))
                            result = {'circleId': str(circle['id']), 'connectionId': str(removed['connection_id']), 'status': 'removed'}
                    return self.reply(200, result)

                # End Circles - Private membership management


                # List invitations - account-scoped consent, existing list access model.
                if u.path in ('/api/identity/list-invitations/search', '/api/identity/list-invitations/send', '/api/identity/list-invitations/respond', '/api/identity/list-invitations/cancel'):
                    if not all(os.environ.get(flag,'false').lower()=='true' for flag in ('PEOPLE_ENABLED','NOTIFICATIONS_ENABLED')) or os.environ.get('LIST_INVITATIONS_ENABLED','true').lower()!='true':
                        return self.reply(404, {'error':'List invitations unavailable'})
                    raw_token = self.identity_session_token()
                    with connect() as db:
                        viewer = find_identity_session(db, raw_token)
                    if viewer is None:
                        return self.reply(401, {'error':'Not signed in'})
                    actor = viewer['id']
                    action = u.path.rsplit('/',1)[-1]
                    data = self.read_identity_json()
                    if data.get('accountId') != str(actor):
                        return self.reply(403, {'error':'Account changed. Reopen invitations.'})
                    if not persistent_identity_rate_allowed('list-invitations:'+action+':'+str(actor), 60 if action=='search' else 30, 60 if action=='search' else 3600):
                        return self.reply(429, {'error':'Please try again later'})
                    uuid_pattern = r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
                    with connect() as db:
                        if action=='search':
                            query=data.get('query','')
                            if not isinstance(query,str) or not re.fullmatch(r'[a-z0-9_]{0,24}',query):
                                return self.reply(400, {'error':'Invalid username search'})
                            current=find_identity_session(db,raw_token)
                            if current is None or current['id']!=actor:
                                return self.reply(401, {'error':'Not signed in'})
                            lid=data.get('listId')
                            if lid is not None:
                                key=data.get('key')
                                if not all(isinstance(v,str) and re.fullmatch(r'[a-zA-Z0-9_-]{32}',v) for v in (lid,key)):
                                    return self.reply(400,{'error':'Invalid list details'})
                                row=db.execute("SELECT secret FROM public.lists WHERE id=%s FOR SHARE",(lid,)).fetchone()
                                managed=wn_managed(db,lid)
                                if not row or not secrets.compare_digest(row['secret'],key) or (managed and managed['owner_id']!=actor):
                                    return self.reply(404,{'error':'List unavailable'})
                            rows=db.execute("""SELECT c.id AS connection_id,i.id,i.username,i.display_name,i.emblem,i.emblem_color,i.emblem_collection, i.personal_art,
                                CASE WHEN EXISTS (SELECT 1 FROM public.wn_list_access m
                                    WHERE m.list_id=%s AND m.account_id=i.id) THEN 'member'
                                WHEN EXISTS (SELECT 1 FROM public.identity_list_invitations v
                                    WHERE v.list_id=%s AND v.sender_id=%s AND v.recipient_id=i.id
                                    AND v.connection_id=c.id AND v.status='pending' AND v.expires_at>now()
                                    AND v.key_hash=%s) THEN 'invited' ELSE 'available' END AS invite_state
                                FROM public.identity_connections c JOIN public.identities i ON i.id=CASE WHEN c.requester_id=%s THEN c.recipient_id ELSE c.requester_id END
                                WHERE c.status='accepted' AND (c.requester_id=%s OR c.recipient_id=%s)
                                AND left(i.username,length(%s))=%s
                                AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b WHERE (b.blocker_id=%s AND b.blocked_id=i.id) OR (b.blocker_id=i.id AND b.blocked_id=%s))
                                ORDER BY i.username LIMIT 31""",(lid,lid,actor,identity_secret_hash(key) if lid else None,actor,actor,actor,query,query,actor,actor)).fetchall()
                            pending=[]
                            if lid and managed and not query:
                                invites=db.execute("""SELECT v.id,i.username,v.expires_at
                                    FROM public.identity_list_invitations v
                                    JOIN public.identities i ON i.id=v.recipient_id
                                    JOIN public.identity_connections c ON c.id=v.connection_id AND c.status='accepted'
                                    WHERE v.list_id=%s AND v.sender_id=%s AND v.key_hash=%s
                                    AND v.status='pending' AND v.expires_at>now()
                                    AND ((c.requester_id=v.sender_id AND c.recipient_id=v.recipient_id)
                                      OR (c.recipient_id=v.sender_id AND c.requester_id=v.recipient_id))
                                    AND NOT EXISTS (SELECT 1 FROM public.wn_list_access l WHERE l.list_id=v.list_id AND l.account_id=v.recipient_id)
                                    AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b WHERE (b.blocker_id=v.sender_id AND b.blocked_id=v.recipient_id) OR (b.blocker_id=v.recipient_id AND b.blocked_id=v.sender_id))
                                    ORDER BY v.expires_at,i.username""",(lid,actor,identity_secret_hash(key))).fetchall()
                                pending=[dict(id=str(v['id']),username=v['username'],expiresAt=v['expires_at'].isoformat()) for v in invites]
                            return self.reply(200, {'pending':pending,'items':[{'connectionId':str(r['connection_id']),'inviteState':r['invite_state'],'person':public_identity(r)} for r in rows[:30]],'hasMore':len(rows)>30})
                        if action=='send':
                            cid=data.get('connectionId'); lid=data.get('listId'); key=data.get('key')
                            if not isinstance(cid,str) or not re.fullmatch(uuid_pattern,cid) or not all(isinstance(v,str) and re.fullmatch(r'[A-Za-z0-9_-]{32}',v) for v in (lid,key)):
                                return self.reply(400, {'error':'Invalid invitation details'})
                            c=db.execute("""SELECT id,requester_id,recipient_id FROM public.identity_connections WHERE id=CAST(%s AS uuid) AND status='accepted' AND (requester_id=%s OR recipient_id=%s)""",(cid,actor,actor)).fetchone()
                            if c is None:
                                return self.reply(404, {'error':'Connection unavailable'})
                            sender=actor; recipient=c['recipient_id'] if c['requester_id']==actor else c['requester_id']; connection_id=c['id']
                        elif action=='cancel':
                            iid=data.get('invitationId'); key=data.get('key'); lid=data.get('listId')
                            if not isinstance(iid,str) or not re.fullmatch(uuid_pattern,iid) or not all(isinstance(v,str) and re.fullmatch(r'[a-zA-Z0-9_-]{32}',v) for v in (key,lid)):
                                return self.reply(400,{'error':'Invalid invitation details'})
                            inv=db.execute("SELECT sender_id,recipient_id,connection_id FROM public.identity_list_invitations WHERE id=%s AND sender_id=%s AND list_id=%s AND status='pending'",(iid,actor,lid)).fetchone()
                            if not inv: return self.reply(409,{'error':'Invitation changed'})
                            sender,recipient,connection_id=(inv[k] for k in ('sender_id','recipient_id','connection_id'))
                        else:
                            iid=data.get('invitationId'); decision=data.get('decision')
                            if not isinstance(iid,str) or not re.fullmatch(uuid_pattern,iid) or decision not in ('accept','decline','open'):
                                return self.reply(400, {'error':'Invalid invitation response'})
                            inv=db.execute("""SELECT * FROM public.identity_list_invitations WHERE id=CAST(%s AS uuid) AND recipient_id=%s AND expires_at>now()""",(iid,actor)).fetchone()
                            if inv is None:
                                return self.reply(404, {'error':'Invitation unavailable'})
                            sender,recipient,connection_id,lid=(inv[k] for k in ('sender_id','recipient_id','connection_id','list_id'))
                        # Use the same identity lock order as People blocking and removal.
                        locked=db.execute('SELECT id FROM public.identities WHERE id IN (%s,%s) ORDER BY id FOR UPDATE',(sender,recipient)).fetchall()
                        if len(locked)!=2 or lock_identity_session(db,raw_token,actor) is None:
                            return self.reply(401, {'error':'Not signed in'})
                        conn=db.execute("""SELECT id FROM public.identity_connections c WHERE c.id=%s AND c.status='accepted'
                            AND ((c.requester_id=%s AND c.recipient_id=%s) OR (c.requester_id=%s AND c.recipient_id=%s))
                            AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b WHERE (b.blocker_id=%s AND b.blocked_id=%s) OR (b.blocker_id=%s AND b.blocked_id=%s)) FOR UPDATE OF c""",(connection_id,sender,recipient,recipient,sender,sender,recipient,recipient,sender)).fetchone()
                        if conn is None:
                            return self.reply(404, {'error':'Invitation unavailable'})
                        row=db.execute('SELECT secret,data FROM public.lists WHERE id=%s FOR UPDATE',(lid,)).fetchone()
                        if row is None:
                            return self.reply(404, {'error':'List unavailable'})
                        managed=wn_managed(db,lid)
                        if managed is not None and managed['owner_id']!=sender:return self.reply(404,{'error':'Invitation unavailable'})
                        if action=='cancel':
                            if not managed or managed['owner_id']!=actor or not secrets.compare_digest(row['secret'],key):
                                return self.reply(404,{'error':'Invitation unavailable'})
                            target=db.execute("""SELECT id FROM public.identity_list_invitations v WHERE id=%s AND list_id=%s
                                AND sender_id=%s AND recipient_id=%s AND connection_id=%s AND key_hash=%s
                                AND status='pending' AND expires_at>clock_timestamp()
                                AND NOT EXISTS (SELECT 1 FROM public.wn_list_access l WHERE l.list_id=v.list_id AND l.account_id=v.recipient_id)
                                FOR UPDATE OF v""",(iid,lid,actor,recipient,connection_id,identity_secret_hash(key))).fetchone()
                            if not target: return self.reply(409,{'error':'Invitation changed'})
                            db.execute("DELETE FROM public.identity_notifications WHERE list_invitation_id=%s AND kind='list_invitation'",(iid,))
                            db.execute("DELETE FROM public.identity_list_invitations WHERE id=%s AND sender_id=%s AND status='pending'",(iid,actor))
                            result={'status':'canceled'}; code=200
                        elif action=='send':
                            if not secrets.compare_digest(row['secret'],key):
                                return self.reply(404, {'error':'List unavailable'})
                            if managed and db.execute('SELECT 1 FROM public.wn_list_access WHERE list_id=%s AND account_id=%s',(lid,recipient)).fetchone():
                                return self.reply(200,{'status':'member'})
                            existing=db.execute("""SELECT id FROM public.identity_list_invitations
                                WHERE list_id=%s AND sender_id=%s AND recipient_id=%s AND connection_id=%s
                                AND status='pending' AND expires_at>now() AND key_hash=%s""",(lid,sender,recipient,connection_id,identity_secret_hash(key))).fetchone()
                            if existing:
                                return self.reply(200,{'status':'pending','invitationId':str(existing['id']),'alreadySent':True})
                            # An expired pending invite may be replaced; declined/accepted invitations are not spammed.
                            db.execute("DELETE FROM public.identity_list_invitations WHERE list_id=%s AND sender_id=%s AND recipient_id=%s AND status='pending' AND expires_at<=now()",(lid,sender,recipient))
                            inv=db.execute("""INSERT INTO public.identity_list_invitations(list_id,sender_id,recipient_id,connection_id,key_hash)
                                VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",(lid,sender,recipient,connection_id,identity_secret_hash(key))).fetchone()
                            if inv is None:
                                return self.reply(409, {'error':'An invitation already exists for this person and list.'})
                            db.execute("INSERT INTO public.identity_notifications(recipient_id,actor_id,kind,list_invitation_id) VALUES(%s,%s,'list_invitation',%s)",(recipient,sender,inv['id']))
                            result={'status':'pending','invitationId':str(inv['id'])}; code=201
                        else:
                            inv=db.execute("SELECT * FROM public.identity_list_invitations WHERE id=CAST(%s AS uuid) AND recipient_id=%s AND expires_at>now() FOR UPDATE",(iid,actor)).fetchone()
                            if inv is None or not secrets.compare_digest(inv['key_hash'],identity_secret_hash(row['secret'])):
                                return self.reply(404, {'error':'Invitation unavailable'})
                            if decision=='decline' and inv['status']=='pending':
                                db.execute("UPDATE public.identity_list_invitations SET status='declined',responded_at=now() WHERE id=%s",(inv['id'],))
                                db.execute('DELETE FROM public.identity_notifications WHERE list_invitation_id=%s',(inv['id'],))
                                result={'status':'declined'}; code=200
                            elif (decision=='accept' and inv['status'] in ('pending','accepted')) or (decision=='open' and inv['status']=='accepted'):
                                if managed is not None:
                                    if inv['status']=='pending':
                                        db.execute('INSERT INTO public.wn_list_access(list_id,account_id) VALUES(%s,%s) ON CONFLICT DO NOTHING',(lid,actor))
                                    elif not db.execute('SELECT 1 FROM public.wn_list_access WHERE list_id=%s AND account_id=%s',(lid,actor)).fetchone():return self.reply(404,{'error':'Invitation unavailable'})
                                if inv['status']=='pending':
                                    db.execute("UPDATE public.identity_list_invitations SET status='accepted',responded_at=now() WHERE id=%s",(inv['id'],))
                                    db.execute("UPDATE public.identity_notifications SET read_at=now() WHERE list_invitation_id=%s AND recipient_id=%s",(inv['id'],recipient))
                                    db.execute("INSERT INTO public.identity_notifications(recipient_id,actor_id,kind,list_invitation_id) VALUES(%s,%s,'list_accepted',%s)",(sender,recipient,inv['id']))
                                obj=json.loads(row['data'])
                                result={'status':'accepted','accountId':str(actor),'link':{'id':lid,'key':row['secret'],'name':obj.get('name','Shared list'),'managed':managed is not None,'owner':False}}; code=200
                            else:
                                return self.reply(404, {'error':'Invitation unavailable'})
                    return self.reply(code,result)

                # Notifications - account inbox and future push preferences
                if u.path in (
                    '/api/identity/notifications/list',
                    '/api/identity/notifications/options',
                    '/api/identity/notifications/read',
                    '/api/identity/notifications/read-all',
                    '/api/identity/notifications/dismiss',
                    '/api/identity/notifications/preferences',
                    '/api/identity/notifications/preferences/save'
                ):
                    if (os.environ.get('NOTIFICATIONS_ENABLED', 'false').lower() != 'true'
                        or os.environ.get('PEOPLE_ENABLED', 'false').lower() != 'true'):
                        return self.reply(404, {'error': 'Not found'})
                    raw_token = self.identity_session_token()
                    with connect() as db:
                        viewer = find_identity_session(db, raw_token)
                    if viewer is None:
                        return self.reply(401, {'error': 'Not signed in'})
                    if not persistent_identity_rate_allowed(
                        'notifications:' + str(viewer['id']), 60, 60
                    ):
                        return self.reply(429, {'error': 'Please try again later'})
                    data = self.read_identity_json()
                    action = u.path.split('/notifications/', 1)[1]
                    owner = viewer['id']
                    fields = {
                        'connectionRequests': 'connection_requests',
                        'connectionAccepted': 'connection_accepted',
                        'circleInvitations': 'circle_invitations',
                        'circleAccepted': 'circle_accepted',
                        'quickAskRequests': 'quick_ask_requests',
                        'quickAskResponses': 'quick_ask_responses',
                        'quickAskCompleted': 'quick_ask_completed',
                        'showPreviews': 'show_previews', 'listInvitations': 'list_invitations', 'listAccepted': 'list_accepted'
                    }
                    with connect() as db:
                        if action in ('read', 'read-all', 'dismiss', 'preferences/save','options'):
                            locked = db.execute(
                                'SELECT id FROM public.identities WHERE id = %s FOR UPDATE',
                                (owner,)
                            ).fetchone()
                            if locked is None or lock_identity_session(db, raw_token, owner) is None:
                                return self.reply(401, {'error': 'Not signed in'})
                        else:
                            current = find_identity_session(db, raw_token)
                            if current is None or current['id'] != owner:
                                return self.reply(401, {'error': 'Not signed in'})
                        if action == 'options':
                            if not wutsnew.ready(db):
                                return self.reply(503,{'error':'Preview storage unavailable'})
                            result=wutsnew.options(db,owner,data)
                            if result is None:return self.reply(400,{'error':'Invalid options'})
                        elif action == 'list':
                            offset = data.get('offset', 0)
                            if type(offset) is not int or not 0 <= offset <= 1000000:
                                return self.reply(400, {'error': 'Invalid offset'})
                            # Never return notifications between blocked users, even if
                            # a block was created outside the normal People endpoint.
                            rows = db.execute(
                                """
                                WITH visible AS (
                                  SELECT n.id, n.kind, n.connection_id, n.created_at, n.read_at,
                                         NULL::uuid AS shared_invitation_id, NULL::uuid AS circle_id, NULL::text AS circle_name,
                                         NULL::uuid AS list_invitation_id, NULL::text AS list_name, NULL::text AS list_status,
                                         i.id AS actor_id, i.username, i.display_name,
                                         i.emblem, i.emblem_color, i.emblem_collection, i.personal_art, NULL::uuid AS quick_ask_recipient_id
                                  FROM public.identity_notifications n
                                  JOIN public.identities i ON i.id = n.actor_id
                                  JOIN public.identity_connections c ON c.id = n.connection_id
                                  WHERE n.recipient_id = %s
                                    AND ((n.kind = 'connection_request' AND c.status = 'pending'
                                          AND c.recipient_id = n.recipient_id AND c.requester_id = n.actor_id)
                                      OR (n.kind = 'connection_accepted' AND c.status = 'accepted'
                                          AND c.requester_id = n.recipient_id AND c.recipient_id = n.actor_id))
                                    AND NOT EXISTS (
                                      SELECT 1 FROM public.identity_blocks b
                                      WHERE (b.blocker_id = n.recipient_id AND b.blocked_id = n.actor_id)
                                         OR (b.blocker_id = n.actor_id AND b.blocked_id = n.recipient_id)
                                    )
                                  UNION ALL
                                  SELECT n.id,n.kind,n.connection_id,n.created_at,n.read_at,
                                         m.id,c.id,c.name,NULL::uuid,NULL::text,NULL::text,i.id AS actor_id,i.username,i.display_name,
                                         i.emblem,i.emblem_color,i.emblem_collection, i.personal_art,NULL::uuid
                                  FROM public.identity_notifications n
                                  JOIN public.identity_shared_circle_members m ON m.id=n.shared_invitation_id
                                  JOIN public.identity_shared_circles c ON c.id=m.circle_id
                                  JOIN public.identity_connections k ON k.id=m.connection_id AND k.status='accepted'
                                  JOIN public.identities i ON i.id=n.actor_id
                                  WHERE %s AND n.recipient_id=%s
                                    AND ((n.kind='circle_invitation' AND m.status='pending' AND n.recipient_id=m.member_id AND n.actor_id=m.owner_id)
                                      OR (n.kind='circle_accepted' AND m.status='accepted' AND n.recipient_id=m.owner_id AND n.actor_id=m.member_id))
                                    AND ((k.requester_id=m.owner_id AND k.recipient_id=m.member_id)
                                      OR (k.recipient_id=m.owner_id AND k.requester_id=m.member_id))
                                    AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b
                                      WHERE (b.blocker_id=m.owner_id AND b.blocked_id=m.member_id)
                                         OR (b.blocker_id=m.member_id AND b.blocked_id=m.owner_id))
                                  UNION ALL
                                  SELECT n.id,n.kind,n.connection_id,n.created_at,n.read_at,
                                         NULL::uuid,NULL::uuid,NULL::text,v.id,l.data::jsonb->>'name',v.status,
                                         i.id,i.username,i.display_name,i.emblem,i.emblem_color,i.emblem_collection, i.personal_art,NULL::uuid
                                  FROM public.identity_notifications n
                                  JOIN public.identity_list_invitations v ON v.id=n.list_invitation_id
                                  JOIN public.lists l ON l.id=v.list_id
                                  JOIN public.identity_connections k ON k.id=v.connection_id AND k.status='accepted'
                                  JOIN public.identities i ON i.id=n.actor_id
                                  WHERE %s AND n.recipient_id=%s AND v.expires_at>now()
                                    AND ((n.kind='list_invitation' AND v.status IN ('pending','accepted') AND n.recipient_id=v.recipient_id AND n.actor_id=v.sender_id)
                                      OR (n.kind='list_accepted' AND v.status='accepted' AND n.recipient_id=v.sender_id AND n.actor_id=v.recipient_id))
                                    AND ((k.requester_id=v.sender_id AND k.recipient_id=v.recipient_id) OR (k.recipient_id=v.sender_id AND k.requester_id=v.recipient_id))
                                    AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b WHERE (b.blocker_id=v.sender_id AND b.blocked_id=v.recipient_id) OR (b.blocker_id=v.recipient_id AND b.blocked_id=v.sender_id))
                                  UNION ALL
                                  SELECT n.id,n.kind,n.connection_id,n.created_at,n.read_at,
                                         NULL::uuid,NULL::uuid,NULL::text,NULL::uuid,NULL::text,NULL::text,
                                         i.id,i.username,i.display_name,i.emblem,i.emblem_color,i.emblem_collection, i.personal_art,r.id
                                  FROM public.identity_notifications n
                                  JOIN public.identity_quick_ask_recipients r ON r.id=n.quick_ask_recipient_id
                                  JOIN public.identity_quick_asks a ON a.id=r.ask_id
                                  JOIN public.identity_connections k ON k.id=r.connection_id AND k.status='accepted'
                                  JOIN public.identities i ON i.id=n.actor_id
                                  WHERE %s AND n.recipient_id=%s
                                    AND ((n.kind='quick_ask_request' AND n.recipient_id=r.recipient_id AND n.actor_id=r.sender_id)
                                      OR (n.kind='quick_ask_response' AND n.recipient_id=r.sender_id AND n.actor_id=r.recipient_id AND r.status IN ('yes','no'))
                                      OR (n.kind='quick_ask_completed' AND n.recipient_id=r.recipient_id AND n.actor_id=r.sender_id AND a.status='completed'))
                                    AND ((k.requester_id=r.sender_id AND k.recipient_id=r.recipient_id) OR (k.recipient_id=r.sender_id AND k.requester_id=r.recipient_id))
                                    AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b WHERE (b.blocker_id=r.sender_id AND b.blocked_id=r.recipient_id) OR (b.blocker_id=r.recipient_id AND b.blocked_id=r.sender_id))
                                    AND (a.shared_circle_id IS NULL OR (EXISTS (SELECT 1 FROM public.identity_shared_circles sc WHERE sc.id=a.shared_circle_id AND (sc.owner_id=r.sender_id OR EXISTS (SELECT 1 FROM public.identity_shared_circle_members m JOIN public.identity_connections mc ON mc.id=m.connection_id AND mc.status='accepted' WHERE m.circle_id=sc.id AND m.member_id=r.sender_id AND m.status='accepted' AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b WHERE (b.blocker_id=sc.owner_id AND b.blocked_id=m.member_id) OR (b.blocker_id=m.member_id AND b.blocked_id=sc.owner_id)))) AND (sc.owner_id=r.recipient_id OR EXISTS (SELECT 1 FROM public.identity_shared_circle_members m JOIN public.identity_connections mc ON mc.id=m.connection_id AND mc.status='accepted' WHERE m.circle_id=sc.id AND m.member_id=r.recipient_id AND m.status='accepted' AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b WHERE (b.blocker_id=sc.owner_id AND b.blocked_id=m.member_id) OR (b.blocker_id=m.member_id AND b.blocked_id=sc.owner_id)))))))
                                ), ranked AS (
                                  SELECT v.*,a.message,a.category,a.sender_id,r.recipient_id AS recipient_for_pickup,a.expires_at,
                                    CASE WHEN a.status='open' AND a.expires_at<=now() THEN 'expired' ELSE a.status END AS offer_status,
                                    r.status AS decision,r.response_text,inv.list_id AS joined_list,
                                    COALESCE(a.shared_circle_id,v.circle_id) AS source_circle,n.recipient_id AS viewer_id,
                                    array_agg(v.id) OVER (PARTITION BY coalesce(v.quick_ask_recipient_id,v.id)) AS notice_ids,
                                    row_number() OVER (PARTITION BY coalesce(v.quick_ask_recipient_id,v.id) ORDER BY v.created_at DESC,v.id DESC) AS pos
                                  FROM visible v JOIN public.identity_notifications n ON n.id=v.id
                                  LEFT JOIN public.identity_list_invitations inv ON inv.id=v.list_invitation_id AND v.kind='list_accepted'
                                  LEFT JOIN public.identity_quick_ask_recipients r ON r.id=v.quick_ask_recipient_id
                                  LEFT JOIN public.identity_quick_asks a ON a.id=r.ask_id
                                ), filtered AS (SELECT ranked.* FROM ranked JOIN public.identity_notifications nn ON nn.id=ranked.id WHERE pos=1 AND nn.dismissed_at IS NULL), page AS (
                                  SELECT f.*,EXISTS(
                                    SELECT 1 FROM public.identity_shared_circles c
                                    WHERE c.id=f.source_circle AND ((c.owner_id=f.viewer_id AND c.owner_muted)
                                      OR EXISTS(SELECT 1 FROM public.identity_shared_circle_members m
                                        WHERE m.circle_id=c.id AND m.member_id=f.viewer_id AND m.status='accepted' AND m.muted))
                                  ) AS banner_muted
                                  FROM filtered f ORDER BY created_at DESC, id DESC LIMIT 51 OFFSET %s
                                )
                                SELECT (SELECT count(*) FROM filtered WHERE read_at IS NULL) AS unread_count,
                                  (SELECT jsonb_build_object(
                                    'request',max(expires_at) FILTER (WHERE kind='quick_ask_request' AND decision='pending' AND offer_status='open' AND left(message,16)='[Quick Request] '),
                                    'offers',max(expires_at) FILTER (WHERE kind='quick_ask_request' AND decision='pending' AND offer_status='open' AND left(message,16)<>'[Quick Request] '),
                                    'people',count(*) FILTER (WHERE kind='connection_request')>0,
                                    'groups',count(*) FILTER (WHERE kind='circle_invitation')>0,
                                    'lists',count(*) FILTER (WHERE kind='list_invitation' AND list_status='pending')>0
                                  ) FROM filtered) AS attention,
                                  COALESCE((SELECT jsonb_agg(to_jsonb(p) ORDER BY p.created_at DESC, p.id DESC)
                                            FROM page p), '[]'::jsonb) AS items
                                """, (owner, all(os.environ.get(flag,'false').lower()=='true' for flag in ('CIRCLES_ENABLED','SHARED_CIRCLES_ENABLED')), owner, os.environ.get('LIST_INVITATIONS_ENABLED','true').lower()=='true', owner, all(os.environ.get(f,'false').lower()=='true' for f in ('QUICK_ASK_ENABLED','PEOPLE_ENABLED','CIRCLES_ENABLED','SHARED_CIRCLES_ENABLED')), owner, offset)
                            ).fetchone()
                            items = []
                            pairs=[v['quick_ask_recipient_id'] for v in rows['items'][:50] if v['quick_ask_recipient_id']]
                            latest={}
                            shopping_actors={}
                            favor_states={}
                            if pairs and db.execute("SELECT to_regclass('public.wn_thread_messages') AS ready").fetchone()['ready']:
                                shopping_actors={r['quick_ask_recipient_id']:wn_pickup_owner(r['category'],r['message'],r['sender_id'],r['recipient_for_pickup']) for r in rows['items'][:50] if r['quick_ask_recipient_id'] and r['decision']=='yes'}
                                favor_states=wn_favor_states(db,shopping_actors)
                                latest={str(m['pair_id']):m for m in db.execute("""SELECT DISTINCT ON (pair_id) pair_id,body,author,client_id
                                    FROM public.wn_thread_messages WHERE pair_id=ANY(%s::uuid[]) ORDER BY pair_id,id DESC""",(pairs,)).fetchall()}
                            for row in rows['items'][:50]:
                                person = dict(row, id=row['actor_id'])
                                rid = row['quick_ask_recipient_id']
                                last = latest.get(rid) or {}
                                favor=wn_favor_view(rid,shopping_actors.get(rid),owner,row['offer_status'],row['decision'],favor_states)
                                revision=favor['pickupRevision']
                                # Use the structured event ID, never a phrase typed into a conversation.
                                is_pickup = bool(revision and last and str(last['author'])==str(row['actor_id'])
                                    and str(last['client_id'])==wn_pickup_event(rid,row['actor_id'],revision))
                                items.append({
                                    'id': str(row['id']), 'kind': row['kind'],
                                    'connectionId': str(row['connection_id']) if row['connection_id'] is not None else None,
                                    'invitationId': row['shared_invitation_id'], 'circleId': row['circle_id'], 'circleName': row['circle_name'],
                                    'listInvitationId': row['list_invitation_id'], 'listName': row['list_name'], 'listStatus': row['list_status'],
                                    'quickAskRecipientId': row['quick_ask_recipient_id'],
                                    'listId':row['joined_list'],
                                    'message':row['message'],'response':row['decision'],'responseText':row['response_text'],
                                    **favor,
                                    'quickAskNoticeIds':row['notice_ids'] if rid else [],
                                    'latest':last.get('body'),'latestMine':bool(last and str(last['author'])==str(owner)),
                                    'bannerMuted':row['banner_muted'],'latestPickup':is_pickup,
                                    'offerStatus':row['offer_status'],'expiresAt':row['expires_at'],
                                    'actor': public_identity(person),
                                    'createdAt': row['created_at'], 'readAt': row['read_at']
                                })
                            result = {'items': items, 'attention':rows['attention'], 'ownerId': str(owner), 'unreadCount': rows['unread_count'],
                                      'hasMore': len(rows['items']) > 50,
                                      'nextOffset': offset + 50 if len(rows['items']) > 50 else None}
                            if offset==0 and wutsnew.ready(db):
                                extra=wutsnew.activity(db,owner,public_identity)
                                wn_trip_inbox(db,owner,extra)
                                extra=wutsnew.group_edits(extra)
                                result['unreadCount']+=sum(not x['readAt'] for x in extra)
                                items.extend(extra)
                        elif action in ('read','dismiss'):
                            nid = data.get('notificationId')
                            if not isinstance(nid, str) or not re.fullmatch(
                                r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}', nid
                            ):
                                return self.reply(400, {'error': 'Invalid notification ID'})
                            # A visible card can outlive membership. Verify it again before
                            # the client navigates, in the existing mark-read round trip.
                            if action=='read' and 'openingList' in data:
                                lid=data['openingList']
                                if not isinstance(lid,str) or not db.execute(
                                    'SELECT 1 FROM public.wn_list_access WHERE list_id=%s AND account_id=%s',
                                    (lid,owner)).fetchone():
                                    return self.reply(200,{'status':'unavailable'})
                            row = db.execute(
                                """UPDATE public.identity_notifications
                                   SET read_at = COALESCE(read_at, now()), dismissed_at=CASE WHEN %s THEN COALESCE(dismissed_at,now()) ELSE dismissed_at END
                                   WHERE id = CAST(%s AS uuid) AND recipient_id = %s
                                   RETURNING id""", (action=='dismiss', nid, owner)
                            ).fetchone()
                            if row is None and wutsnew.ready(db):
                                if 'editBatch' in data:
                                    row=wutsnew.ack_edits(db,owner,nid,data['editBatch'],action=='dismiss')
                                else:
                                    row=db.execute("""UPDATE public.wn_inbox_lists SET read_at=coalesce(read_at,now()),
                                        dismissed_at=CASE WHEN %s THEN now() ELSE dismissed_at END
                                        WHERE id=%s AND recipient_id=%s RETURNING id""",(action=='dismiss',nid,owner)).fetchone()
                            if row is None:
                                return self.reply(404, {'error': 'Notification unavailable'})
                            result = {'status': 'read', 'notificationId': str(row['id'])}
                        elif action == 'read-all':
                            if wutsnew.ready(db):
                                db.execute("UPDATE public.wn_inbox_lists SET read_at=now() WHERE recipient_id=%s AND read_at IS NULL",(owner,))
                            db.execute(
                                """UPDATE public.identity_notifications SET read_at = now()
                                   WHERE recipient_id = %s AND read_at IS NULL""", (owner,)
                            )
                            result = {'status': 'read'}
                        else:
                            if action == 'preferences/save':
                                # Require a complete, strictly boolean settings object.
                                if set(data) != set(fields) or any(type(data[k]) is not bool for k in fields):
                                    return self.reply(400, {'error': 'Invalid notification preferences'})
                                db.execute(
                                    """INSERT INTO public.identity_notification_preferences
                                       (identity_id, connection_requests, connection_accepted,
                                        circle_invitations, circle_accepted, quick_ask_requests,
                                        quick_ask_responses, quick_ask_completed, show_previews, list_invitations, list_accepted)
                                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                                       ON CONFLICT (identity_id) DO UPDATE SET
                                         connection_requests = EXCLUDED.connection_requests,
                                         connection_accepted = EXCLUDED.connection_accepted,
                                         circle_invitations = EXCLUDED.circle_invitations,
                                         circle_accepted = EXCLUDED.circle_accepted,
                                         quick_ask_requests = EXCLUDED.quick_ask_requests,
                                         quick_ask_responses = EXCLUDED.quick_ask_responses,
                                         quick_ask_completed = EXCLUDED.quick_ask_completed,
                                         show_previews = EXCLUDED.show_previews,
                                         list_invitations = EXCLUDED.list_invitations, list_accepted = EXCLUDED.list_accepted,
                                         updated_at = now()""",
                                    (owner, *(data[k] for k in fields))
                                )
                            row = db.execute(
                                'SELECT * FROM public.identity_notification_preferences WHERE identity_id = %s',
                                (owner,)
                            ).fetchone()
                            result = {'preferences': {
                                k: row[col] if row is not None else k != 'showPreviews'
                                for k, col in fields.items()
                            }}
                    return self.reply(200, result)
                # End Notifications - account inbox and future push preferences


                # Shared Circles - management v1
                if u.path in (
                    '/api/identity/shared-circles/list',
                    '/api/identity/shared-circles/create',
                    '/api/identity/shared-circles/rename',
                    '/api/identity/shared-circles/emblem',
                    '/api/identity/shared-circles/delete'
                ):
                    if not all(os.environ.get(flag, 'false').lower() == 'true'
                               for flag in ('PEOPLE_ENABLED', 'CIRCLES_ENABLED', 'SHARED_CIRCLES_ENABLED')):
                        return self.reply(404, {'error': 'Not found'})
                    raw_token = self.identity_session_token()
                    with connect() as db:
                        viewer = find_identity_session(db, raw_token)
                    if viewer is None:
                        return self.reply(401, {'error': 'Not signed in'})
                    actor = viewer['id']
                    if not persistent_identity_rate_allowed('shared-circles:manage:' + str(actor), 60, 60):
                        return self.reply(429, {'error': 'Please try again later'})
                    data = self.read_identity_json()
                    action = u.path.rsplit('/', 1)[-1]
                    name = None
                    circle_id = None
                    offset = 0
                    if action in ('create', 'rename'):
                        name = data.get('name')
                        if not isinstance(name, str):
                            return self.reply(400, {'error': 'Invalid circle name'})
                        name = name.strip()
                        if not 1 <= len(name) <= 60 or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 or 0xD800 <= ord(ch) <= 0xDFFF for ch in name):
                            return self.reply(400, {'error': 'Invalid circle name'})
                    icon = data.get('icon', 'users' if action == 'create' else None)
                    color = data.get('color', 'lime' if action == 'create' else None)
                    if action in ('create', 'rename') and ((icon is not None and icon not in ('users', 'house', 'heart', 'coffee', 'briefcase', 'paw', 'music', 'sun')) or (color is not None and color not in ('lime', 'ocean', 'lavender', 'sunshine', 'peach', 'slate')) or (action == 'create' and (icon is None or color is None))):
                        return self.reply(400, {'error': 'Invalid circle appearance'})
                    group_art = data.get('groupArt')
                    if action in ('create', 'emblem') and not valid_art(group_art, GROUP_ART_IDS):
                        return self.reply(400, {'error': 'Invalid group emblem'})
                    if action == 'emblem' and 'groupArt' not in data:
                        return self.reply(400, {'error': 'Missing group emblem'})
                    if action in ('rename', 'delete', 'emblem'):
                        circle_id = data.get('circleId')
                        if not isinstance(circle_id, str) or not re.fullmatch(
                            r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}', circle_id
                        ):
                            return self.reply(400, {'error': 'Invalid circle ID'})
                    if action == 'list':
                        offset = data.get('offset', 0)
                        if type(offset) is not int or not 0 <= offset <= 1000000:
                            return self.reply(400, {'error': 'Invalid offset'})
                    with connect() as db:
                        if action == 'list':
                            current = find_identity_session(db, raw_token)
                            if current is None or current['id'] != actor:
                                return self.reply(401, {'error': 'Not signed in'})
                            rows = db.execute(
                                """SELECT c.id, c.name, c.created_at, c.updated_at, c.appearance_icon, c.appearance_color, c.group_art,
                                      CASE WHEN c.owner_id = %(actor)s THEN 'owner' ELSE 'member' END AS role,
                                      CASE WHEN c.owner_id = %(actor)s THEN c.owner_muted ELSE COALESCE(m.muted, false) END AS muted,
                                      CASE WHEN c.owner_id = %(actor)s THEN 1 + (
                                        SELECT count(*) FROM public.identity_shared_circle_members v
                                        JOIN public.identity_connections k ON k.id = v.connection_id
                                        WHERE v.circle_id = c.id AND v.status = 'accepted'
                                          AND k.status = 'accepted'
                                          AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b
                                            WHERE (b.blocker_id = v.owner_id AND b.blocked_id = v.member_id)
                                               OR (b.blocker_id = v.member_id AND b.blocked_id = v.owner_id))
                                      ) ELSE NULL END AS member_count
                                   FROM public.identity_shared_circles c
                                   LEFT JOIN public.identity_shared_circle_members m
                                     ON m.circle_id = c.id AND m.member_id = %(actor)s AND m.status = 'accepted'
                                   LEFT JOIN public.identity_connections k ON k.id = m.connection_id
                                   WHERE c.owner_id = %(actor)s OR (
                                     m.id IS NOT NULL AND k.status = 'accepted'
                                     AND ((k.requester_id = c.owner_id AND k.recipient_id = %(actor)s)
                                       OR (k.recipient_id = c.owner_id AND k.requester_id = %(actor)s))
                                     AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b
                                       WHERE (b.blocker_id = c.owner_id AND b.blocked_id = %(actor)s)
                                          OR (b.blocker_id = %(actor)s AND b.blocked_id = c.owner_id))
                                   ) ORDER BY lower(c.name), c.id LIMIT 51 OFFSET %(offset)s""",
                                {'actor': actor, 'offset': offset}
                            ).fetchall()
                            result = {'items': [
                                {'id': str(row['id']), 'name': row['name'], 'type': 'shared',
                                 'role': row['role'], 'muted': row['muted'], 'memberCount': row['member_count'], 'icon': row['appearance_icon'], 'color': row['appearance_color'], 'groupArt': row['group_art'],
                                 'createdAt': row['created_at'].isoformat(), 'updatedAt': row['updated_at'].isoformat()}
                                for row in rows[:50]], 'hasMore': len(rows) > 50,
                                'nextOffset': offset + 50 if len(rows) > 50 else None}
                            code = 200
                        else:
                            # Same owner/session lock order as private circles. Serialize limits and names.
                            locked = db.execute('SELECT id FROM public.identities WHERE id = %s FOR UPDATE', (actor,)).fetchone()
                            if locked is None or lock_identity_session(db, raw_token, actor) is None:
                                return self.reply(401, {'error': 'Not signed in'})
                            if action == 'create':
                                count = db.execute('SELECT count(*) AS n FROM public.identity_shared_circles WHERE owner_id = %s', (actor,)).fetchone()['n']
                                if count >= 50:
                                    return self.reply(409, {'error': 'Shared circle limit reached'})
                                row = db.execute(
                                    """INSERT INTO public.identity_shared_circles (owner_id, name, appearance_icon, appearance_color, group_art)
                                       VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING id, name, group_art""", (actor, name, icon, color, group_art)
                                ).fetchone()
                                if row is None:
                                    return self.reply(409, {'error': 'A shared circle with that name already exists'})
                                result = {'circle': {'id': str(row['id']), 'name': row['name'], 'type': 'shared', 'role': 'owner', 'memberCount': 1, 'muted': False, 'groupArt': row['group_art']}}
                                code = 201
                            else:
                                row = db.execute('SELECT id FROM public.identity_shared_circles WHERE id = CAST(%s AS uuid) AND owner_id = %s FOR UPDATE', (circle_id, actor)).fetchone()
                                if row is None:
                                    return self.reply(404, {'error': 'Circle unavailable'})
                                if action == 'emblem':
                                    row = db.execute('UPDATE public.identity_shared_circles SET group_art=%s, updated_at=now() WHERE id=CAST(%s AS uuid) AND owner_id=%s RETURNING id, group_art', (group_art, circle_id, actor)).fetchone()
                                    result = {'circle': {'id': str(row['id']), 'groupArt': row['group_art']}}
                                elif action == 'rename':
                                    duplicate = db.execute(
                                        """SELECT 1 FROM public.identity_shared_circles WHERE owner_id = %s
                                           AND lower(name) = lower(%s) AND id <> CAST(%s AS uuid)""", (actor, name, circle_id)
                                    ).fetchone()
                                    if duplicate:
                                        return self.reply(409, {'error': 'A shared circle with that name already exists'})
                                    row = db.execute('UPDATE public.identity_shared_circles SET name = %s, appearance_icon = COALESCE(%s, appearance_icon), appearance_color = COALESCE(%s, appearance_color), updated_at = now() WHERE id = CAST(%s AS uuid) AND owner_id = %s RETURNING id, name', (name, icon, color, circle_id, actor)).fetchone()
                                    result = {'circle': {'id': str(row['id']), 'name': row['name'], 'type': 'shared', 'role': 'owner'}}
                                else:
                                    db.execute('DELETE FROM public.identity_shared_circles WHERE id = CAST(%s AS uuid) AND owner_id = %s', (circle_id, actor))
                                    result = {'circleId': str(row['id']), 'status': 'deleted'}
                                code = 200
                    return self.reply(code, result)
                # End Shared Circles - management v1

                # Shared Circles - invitations v1
                if u.path in (
                    '/api/identity/shared-circles/invite',
                    '/api/identity/shared-circles/invitations',
                    '/api/identity/shared-circles/respond',
                    '/api/identity/shared-circles/cancel-invitation'
                ):
                    if not all(os.environ.get(flag, 'false').lower() == 'true'
                               for flag in ('PEOPLE_ENABLED', 'CIRCLES_ENABLED', 'SHARED_CIRCLES_ENABLED', 'NOTIFICATIONS_ENABLED')):
                        return self.reply(404, {'error': 'Not found'})
                    raw_token = self.identity_session_token()
                    with connect() as db:
                        viewer = find_identity_session(db, raw_token)
                    if viewer is None:
                        return self.reply(401, {'error': 'Not signed in'})
                    actor = viewer['id']
                    action = u.path.rsplit('/', 1)[-1]
                    limit = 60 if action == 'invitations' else 30
                    if not persistent_identity_rate_allowed('shared-circles:invite:' + action + ':' + str(actor), limit, 60 if action == 'invitations' else 3600):
                        return self.reply(429, {'error': 'Please try again later'})
                    data = self.read_identity_json()
                    uuid_pattern = r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
                    if action == 'invitations':
                        category = data.get('category', 'incoming')
                        offset = data.get('offset', 0)
                        if category not in ('incoming', 'outgoing') or type(offset) is not int or not 0 <= offset <= 1000000:
                            return self.reply(400, {'error': 'Invalid invitation filter'})
                        with connect() as db:
                            current = find_identity_session(db, raw_token)
                            if current is None or current['id'] != actor:
                                return self.reply(401, {'error': 'Not signed in'})
                            rows = db.execute(
                                """SELECT m.id AS invitation_id,m.circle_id,c.name,m.invited_at,
                                          i.id,i.username,i.display_name,i.emblem,i.emblem_color,i.emblem_collection, i.personal_art
                                   FROM public.identity_shared_circle_members m
                                   JOIN public.identity_shared_circles c ON c.id=m.circle_id
                                   JOIN public.identity_connections k ON k.id=m.connection_id AND k.status='accepted'
                                   JOIN public.identities i ON i.id=CASE WHEN %(category)s='incoming' THEN m.owner_id ELSE m.member_id END
                                   WHERE m.status='pending'
                                     AND ((%(category)s='incoming' AND m.member_id=%(actor)s)
                                       OR (%(category)s='outgoing' AND m.owner_id=%(actor)s))
                                     AND ((k.requester_id=m.owner_id AND k.recipient_id=m.member_id)
                                       OR (k.recipient_id=m.owner_id AND k.requester_id=m.member_id))
                                     AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b
                                       WHERE (b.blocker_id=m.owner_id AND b.blocked_id=m.member_id)
                                          OR (b.blocker_id=m.member_id AND b.blocked_id=m.owner_id))
                                   ORDER BY m.invited_at DESC,m.id DESC LIMIT 51 OFFSET %(offset)s""",
                                {'actor':actor,'category':category,'offset':offset}).fetchall()
                            result = {'category':category,'items':[{'invitationId':str(r['invitation_id']),
                                'circleId':str(r['circle_id']),'circleName':r['name'],'person':public_identity(r),
                                'invitedAt':r['invited_at'].isoformat()} for r in rows[:50]],
                                'hasMore':len(rows)>50,'nextOffset':offset+50 if len(rows)>50 else None}
                        return self.reply(200,result)
                    keys = ('circleId','connectionId') if action == 'invite' else ('invitationId',)
                    if any(not isinstance(data.get(k),str) or not re.fullmatch(uuid_pattern,data[k]) for k in keys):
                        return self.reply(400, {'error':'Invalid invitation details'})
                    if action == 'respond' and data.get('decision') not in ('accept','decline'):
                        return self.reply(400, {'error':'Invalid decision'})
                    with connect() as db:
                        # Discover only a connection or invitation the caller is entitled to address.
                        if action == 'invite':
                            row = db.execute("""SELECT id,requester_id,recipient_id FROM public.identity_connections
                                WHERE id=CAST(%s AS uuid) AND status='accepted' AND (requester_id=%s OR recipient_id=%s)""",
                                (data['connectionId'],actor,actor)).fetchone()
                            if row is None:
                                return self.reply(404, {'error':'Invitation unavailable'})
                            owner = actor
                            member = row['recipient_id'] if row['requester_id']==actor else row['requester_id']
                            circle_id = data['circleId']
                            connection_id = row['id']
                        else:
                            row = db.execute("""SELECT id,owner_id,member_id,circle_id,connection_id FROM public.identity_shared_circle_members
                                WHERE id=CAST(%s AS uuid) AND status='pending'
                                  AND ((%s='respond' AND member_id=%s) OR (%s='cancel-invitation' AND owner_id=%s))""",
                                (data['invitationId'],action,actor,action,actor)).fetchone()
                            if row is None:
                                return self.reply(404, {'error':'Invitation unavailable'})
                            owner,member,circle_id,connection_id = (row[k] for k in ('owner_id','member_id','circle_id','connection_id'))
                        # Consistent lock order with People; owner lock serializes circle management.
                        locked = db.execute('SELECT id FROM public.identities WHERE id IN (%s,%s) ORDER BY id FOR UPDATE',(owner,member)).fetchall()
                        if len(locked)!=2 or lock_identity_session(db,raw_token,actor) is None:
                            return self.reply(401, {'error':'Not signed in'})
                        circle = db.execute('SELECT id FROM public.identity_shared_circles WHERE id=CAST(%s AS uuid) AND owner_id=%s FOR UPDATE',(circle_id,owner)).fetchone()
                        connection = db.execute("""SELECT k.id FROM public.identity_connections k
                            WHERE k.id=%s AND k.status='accepted'
                              AND ((k.requester_id=%s AND k.recipient_id=%s) OR (k.requester_id=%s AND k.recipient_id=%s))
                              AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b
                                WHERE (b.blocker_id=%s AND b.blocked_id=%s) OR (b.blocker_id=%s AND b.blocked_id=%s)) FOR UPDATE OF k""",
                            (connection_id,owner,member,member,owner,owner,member,member,owner)).fetchone()
                        if circle is None or connection is None:
                            return self.reply(404, {'error':'Invitation unavailable'})
                        if action == 'invite':
                            count = db.execute('SELECT count(*) AS n FROM public.identity_shared_circle_members WHERE circle_id=CAST(%s AS uuid)',(circle_id,)).fetchone()['n']
                            if count>=100:
                                return self.reply(409, {'error':'Circle invitation/member limit reached'})
                            invitation = db.execute("""INSERT INTO public.identity_shared_circle_members(circle_id,owner_id,member_id,connection_id)
                                VALUES (CAST(%s AS uuid),%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",(circle_id,owner,member,connection_id)).fetchone()
                            if invitation is None:
                                return self.reply(409, {'error':'Invitation unavailable'})
                            result={'invitationId':str(invitation['id']),'circleId':str(circle_id),'status':'pending'}
                            code=201
                        else:
                            if action == 'respond':
                                status='accepted' if data['decision']=='accept' else 'declined'
                                invitation=db.execute("""UPDATE public.identity_shared_circle_members SET status=%s,responded_at=now()
                                    WHERE id=CAST(%s AS uuid) AND member_id=%s AND status='pending' RETURNING id""",(status,data['invitationId'],actor)).fetchone()
                            else:
                                status='canceled'
                                invitation=db.execute("""DELETE FROM public.identity_shared_circle_members WHERE id=CAST(%s AS uuid)
                                    AND owner_id=%s AND status='pending' RETURNING id""",(data['invitationId'],actor)).fetchone()
                            if invitation is None:
                                return self.reply(404, {'error':'Invitation unavailable'})
                            result={'invitationId':str(invitation['id']),'circleId':str(circle_id),'status':status}
                            code=200
                    return self.reply(code,result)
                # End Shared Circles - invitations v1

                # Shared Circles - membership v1
                if u.path in (
                    '/api/identity/shared-circles/members',
                    '/api/identity/shared-circles/leave',
                    '/api/identity/shared-circles/remove-member'
                ):
                    if not all(os.environ.get(flag, 'false').lower() == 'true'
                               for flag in ('PEOPLE_ENABLED', 'CIRCLES_ENABLED', 'SHARED_CIRCLES_ENABLED', 'NOTIFICATIONS_ENABLED')):
                        return self.reply(404, {'error': 'Not found'})
                    raw_token = self.identity_session_token()
                    with connect() as db:
                        viewer = find_identity_session(db, raw_token)
                    if viewer is None:
                        return self.reply(401, {'error': 'Not signed in'})
                    actor = viewer['id']
                    action = u.path.rsplit('/', 1)[-1]
                    if not persistent_identity_rate_allowed('shared-circles:members:' + ('list:' if action == 'members' else 'write:') + str(actor), 120 if action == 'members' else 60, 60 if action == 'members' else 3600):
                        return self.reply(429, {'error': 'Please try again later'})
                    data = self.read_identity_json()
                    keys = ('circleId', 'membershipId') if action == 'remove-member' else ('circleId',)
                    if any(not isinstance(data.get(k), str) or not re.fullmatch(
                        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}', data[k]) for k in keys):
                        return self.reply(400, {'error': 'Invalid circle membership details'})
                    circle_id = data['circleId']
                    with connect() as db:
                        if action == 'members':
                            offset = data.get('offset', 0)
                            if type(offset) is not int or not 0 <= offset <= 1000000:
                                return self.reply(400, {'error': 'Invalid offset'})
                            current = find_identity_session(db, raw_token)
                            if current is None or current['id'] != actor:
                                return self.reply(401, {'error': 'Not signed in'})
                            # One snapshot for authorization, roster and visible count.
                            result_row = db.execute(
                                """WITH valid_members AS (
                                    SELECT m.id, m.member_id, m.owner_id, m.circle_id, m.muted
                                    FROM public.identity_shared_circle_members m
                                    JOIN public.identity_connections k ON k.id=m.connection_id AND k.status='accepted'
                                    WHERE m.circle_id=CAST(%(circle)s AS uuid) AND m.status='accepted'
                                      AND ((k.requester_id=m.owner_id AND k.recipient_id=m.member_id)
                                        OR (k.recipient_id=m.owner_id AND k.requester_id=m.member_id))
                                      AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b
                                        WHERE (b.blocker_id=m.owner_id AND b.blocked_id=m.member_id)
                                           OR (b.blocker_id=m.member_id AND b.blocked_id=m.owner_id))
                                ), authorized AS (
                                    SELECT c.id,c.owner_id,c.name,c.appearance_icon,c.appearance_color,c.group_art,
                                           CASE WHEN c.owner_id=%(actor)s THEN 'owner' ELSE 'member' END AS role,
                                           CASE WHEN c.owner_id=%(actor)s THEN c.owner_muted ELSE COALESCE((SELECT v.muted FROM valid_members v WHERE v.member_id=%(actor)s AND v.owner_id=c.owner_id),false) END AS muted
                                    FROM public.identity_shared_circles c
                                    WHERE c.id=CAST(%(circle)s AS uuid)
                                      AND (c.owner_id=%(actor)s OR EXISTS (
                                        SELECT 1 FROM valid_members v WHERE v.member_id=%(actor)s AND v.owner_id=c.owner_id))
                                ), candidates AS (
                                    SELECT a.owner_id AS person_id,NULL::uuid AS membership_id,'owner' AS role
                                    FROM authorized a
                                    UNION ALL
                                    SELECT v.member_id,v.id,'member' FROM valid_members v JOIN authorized a ON a.id=v.circle_id
                                ), visible AS (
                                    SELECT i.id,i.username,i.display_name,i.emblem,i.emblem_color,i.emblem_collection, i.personal_art,
                                           p.role, CASE WHEN a.role='owner' THEN p.membership_id ELSE NULL END AS membership_id,
                                           k.id AS connection_id, (p.person_id=%(actor)s) AS is_self
                                    FROM candidates p CROSS JOIN authorized a
                                    JOIN public.identities i ON i.id=p.person_id
                                    LEFT JOIN public.identity_connections k ON k.status='accepted'
                                      AND ((k.requester_id=%(actor)s AND k.recipient_id=p.person_id)
                                        OR (k.recipient_id=%(actor)s AND k.requester_id=p.person_id))
                                    WHERE (p.person_id=%(actor)s OR k.id IS NOT NULL)
                                      AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b
                                        WHERE (b.blocker_id=%(actor)s AND b.blocked_id=p.person_id)
                                           OR (b.blocker_id=p.person_id AND b.blocked_id=%(actor)s))
                                ), page AS (
                                    SELECT * FROM visible ORDER BY (role='owner') DESC, lower(display_name),id LIMIT 51 OFFSET %(offset)s
                                ) SELECT a.id,a.name,a.role,a.muted,a.appearance_icon,a.appearance_color,a.group_art,(SELECT count(*) FROM visible) AS visible_count,
                                  COALESCE((SELECT jsonb_agg(to_jsonb(p) ORDER BY (p.role='owner') DESC,lower(p.display_name),p.id) FROM page p),'[]'::jsonb) AS items
                                FROM authorized a""", {'circle':circle_id,'actor':actor,'offset':offset}).fetchone()
                            if result_row is None:
                                return self.reply(404, {'error': 'Circle unavailable'})
                            rows = result_row['items']
                            result = {'circleId':str(result_row['id']), 'circleName':result_row['name'], 'role':result_row['role'],
                                      'visibleMemberCount':result_row['visible_count'], 'muted':result_row['muted'], 'icon':result_row['appearance_icon'], 'color':result_row['appearance_color'], 'groupArt':result_row['group_art'],
                                      'items':[{'person':public_identity(row),'role':row['role'], 'isSelf':row['is_self'],
                                                'membershipId':row['membership_id'], 'connectionId':row['connection_id']}
                                               for row in rows[:50]], 'hasMore':len(rows)>50,
                                      'nextOffset':offset+50 if len(rows)>50 else None}
                        else:
                            # Only a member may leave their own accepted membership. Only the owner may remove another.
                            if action == 'leave':
                                row = db.execute("""SELECT id,owner_id,member_id,connection_id FROM public.identity_shared_circle_members
                                    WHERE circle_id=CAST(%s AS uuid) AND member_id=%s AND status='accepted'""", (circle_id,actor)).fetchone()
                            else:
                                row = db.execute("""SELECT id,owner_id,member_id,connection_id FROM public.identity_shared_circle_members
                                    WHERE circle_id=CAST(%s AS uuid) AND id=CAST(%s AS uuid) AND owner_id=%s AND status='accepted'""",
                                    (circle_id,data['membershipId'],actor)).fetchone()
                            if row is None:
                                return self.reply(404, {'error': 'Membership unavailable'})
                            owner,member = row['owner_id'],row['member_id']
                            locked = db.execute('SELECT id FROM public.identities WHERE id IN (%s,%s) ORDER BY id FOR UPDATE', (owner,member)).fetchall()
                            if len(locked)!=2 or lock_identity_session(db,raw_token,actor) is None:
                                return self.reply(401, {'error': 'Not signed in'})
                            circle = db.execute('SELECT id FROM public.identity_shared_circles WHERE id=CAST(%s AS uuid) AND owner_id=%s FOR UPDATE',(circle_id,owner)).fetchone()
                            if circle is None:
                                return self.reply(404, {'error': 'Membership unavailable'})
                            # Recheck the original row after locking; never delete a later reinvitation.
                            removed = db.execute("""DELETE FROM public.identity_shared_circle_members
                                WHERE id=%s AND circle_id=CAST(%s AS uuid) AND owner_id=%s AND member_id=%s
                                  AND connection_id=%s AND status='accepted' RETURNING id""",
                                (row['id'],circle_id,owner,member,row['connection_id'])).fetchone()
                            if removed is None:
                                return self.reply(404, {'error':'Membership unavailable'})
                            result = {'circleId':str(circle['id']), 'status':'left' if action=='leave' else 'removed'}
                    return self.reply(200,result)
                # End Shared Circles - membership v1

                # Shared Circles - personal mute v1
                if u.path == '/api/identity/shared-circles/mute':
                    if not all(os.environ.get(flag, 'false').lower() == 'true'
                               for flag in ('PEOPLE_ENABLED','CIRCLES_ENABLED','SHARED_CIRCLES_ENABLED','NOTIFICATIONS_ENABLED')):
                        return self.reply(404, {'error':'Not found'})
                    raw_token = self.identity_session_token()
                    with connect() as db:
                        viewer = find_identity_session(db,raw_token)
                    if viewer is None:
                        return self.reply(401, {'error':'Not signed in'})
                    actor = viewer['id']
                    if not persistent_identity_rate_allowed('shared-circles:mute:'+str(actor),60,60):
                        return self.reply(429, {'error':'Please try again later'})
                    data = self.read_identity_json()
                    circle_id, muted = data.get('circleId'), data.get('muted')
                    if type(muted) is not bool or not isinstance(circle_id,str) or not re.fullmatch(
                        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}',circle_id):
                        return self.reply(400, {'error':'Invalid mute preference'})
                    with connect() as db:
                        # Discover a circle only if the caller is its owner or accepted member.
                        row = db.execute("""SELECT c.owner_id FROM public.identity_shared_circles c
                            WHERE c.id=CAST(%s AS uuid) AND (c.owner_id=%s OR EXISTS (
                                SELECT 1 FROM public.identity_shared_circle_members m
                                WHERE m.circle_id=c.id AND m.member_id=%s AND m.status='accepted'))""",(circle_id,actor,actor)).fetchone()
                        if row is None:
                            return self.reply(404, {'error':'Circle unavailable'})
                        owner = row['owner_id']
                        # Match invitation and removal lock ordering, then recheck access.
                        locked = db.execute('SELECT id FROM public.identities WHERE id IN (%s,%s) ORDER BY id FOR UPDATE',(owner,actor)).fetchall()
                        if len(locked)!=(1 if owner==actor else 2) or lock_identity_session(db,raw_token,actor) is None:
                            return self.reply(401, {'error':'Not signed in'})
                        circle = db.execute('SELECT id FROM public.identity_shared_circles WHERE id=CAST(%s AS uuid) AND owner_id=%s FOR UPDATE',(circle_id,owner)).fetchone()
                        if circle is None:
                            return self.reply(404, {'error':'Circle unavailable'})
                        if actor==owner:
                            row = db.execute('UPDATE public.identity_shared_circles SET owner_muted=%s WHERE id=%s AND owner_id=%s RETURNING owner_muted AS muted',(muted,circle['id'],actor)).fetchone()
                        else:
                            row = db.execute("""UPDATE public.identity_shared_circle_members m SET muted=%s
                                FROM public.identity_connections k
                                WHERE m.circle_id=%s AND m.owner_id=%s AND m.member_id=%s AND m.status='accepted'
                                  AND k.id=m.connection_id AND k.status='accepted'
                                  AND ((k.requester_id=m.owner_id AND k.recipient_id=m.member_id)
                                    OR (k.recipient_id=m.owner_id AND k.requester_id=m.member_id))
                                  AND NOT EXISTS (SELECT 1 FROM public.identity_blocks b
                                    WHERE (b.blocker_id=m.owner_id AND b.blocked_id=m.member_id)
                                       OR (b.blocker_id=m.member_id AND b.blocked_id=m.owner_id))
                                RETURNING m.muted""",(muted,circle['id'],owner,actor)).fetchone()
                        if row is None:
                            return self.reply(404, {'error':'Circle unavailable'})
                        result = {'circleId':str(circle['id']),'muted':row['muted']}
                    return self.reply(200,result)
                # End Shared Circles - personal mute v1






                if u.path == '/api/identity/register':
                    if not IDENTITY_REGISTRATION_ENABLED:
                        return self.reply(403, {
                            'error': 'Registration is currently unavailable'
                        })

                    data = self.read_identity_json()
                    if data.get('rulesVersion')!=account_pages.RULES_VERSION:
                        return self.reply(400, {'error':'Refresh and agree to the community rules before creating your account.'})

                    username = normalize_username(
                        data.get('username')
                    )

                    if not identity_action_allowed(
                        'register', username
                    ):
                        return self.reply(429, {
                            'error': 'Please try again later'
                        })

                    result = register_identity(
                        username,
                        data.get('displayName'),
                        data.get('password'),
                        data.get('discoverable', True)
                    )

                    if result is None:
                        return self.reply(409, {
                            'error': 'Username unavailable'
                        })
                    rotate_previous_identity_session(
                        self.identity_session_token(),
                        result['sessionToken']
                    )
                    return self.reply(
                        201,
                        {
                            'identity': result['identity'],
                            'recoveryKey': result['recoveryKey']
                        },
                        cookie=make_identity_cookie(
                            result['sessionToken']
                        )
                    )

                if u.path == '/api/identity/login':
                    data = self.read_identity_json()

                    username = normalize_username(
                        data.get('username')
                    )

                    if not identity_action_allowed(
                        'login', username
                    ):
                        return self.reply(429, {
                            'error': 'Please try again later'
                        })

                    result = authenticate_identity(
                        username,
                        data.get('password')
                    )

                    if result is None:
                        return self.reply(401, {
                            'error': 'Invalid username or password'
                        })
                    rotate_previous_identity_session(
                        self.identity_session_token(),
                        result['sessionToken']
                    )
                    return self.reply(
                        200,
                        {
                            'identity': result['identity']
                        },
                        cookie=make_identity_cookie(
                            result['sessionToken']
                        )
                    )
                if u.path == '/api/identity/recover':
                    data = self.read_identity_json()

                    username = normalize_username(
                        data.get('username')
                    )

                    if not identity_action_allowed(
                        'recover', username
                    ):
                        return self.reply(429, {
                            'error': 'Please try again later'
                        })

                    result = recover_identity(
                        username,
                        data.get('recoveryKey'),
                        data.get('newPassword')
                    )

                    if result is None:
                        return self.reply(401, {
                            'error': 'Invalid recovery credentials'
                        })
                    rotate_previous_identity_session(
                        self.identity_session_token(),
                        result['sessionToken']
                    )
                    return self.reply(
                        200,
                        {
                            'identity': result['identity'],
                            'recoveryKey': result['recoveryKey']
                        },
                        cookie=make_identity_cookie(
                            result['sessionToken']
                        )
                    )

                if u.path == '/api/identity/profile':
                    raw_token = self.identity_session_token()

                    if raw_token is None:
                        return self.reply(401, {
                            'error': 'Not signed in'
                        })

                    if not identity_rate_allowed(
                        'identity:profile:'
                        + identity_secret_hash(raw_token),
                        20, 60
                    ):
                        return self.reply(429, {
                            'error': 'Please try again later'
                        })

                    data = self.read_identity_json()

                    try:
                        result = update_identity_profile(
                            raw_token, data
                        )

                    except PermissionError:
                        return self.reply(403, {
                            'error': 'Metallic collection is locked'
                        })

                    if result is None:
                        return self.reply(
                            401,
                            {'error': 'Not signed in'},
                            cookie=clear_identity_cookie()
                        )

                    return self.reply(200, result)

                if u.path == '/api/identity/delete':
                    raw_token = self.identity_session_token()

                    if raw_token is None:
                        return self.reply(401, {
                            'error': 'Not signed in'
                        })

                    if not identity_rate_allowed(
                        'identity:delete:'
                        + identity_secret_hash(raw_token),
                        5, 900
                    ):
                        return self.reply(429, {
                            'error': 'Please try again later'
                        })

                    data = self.read_identity_json()

                    if data.get('confirm') is not True:
                        return self.reply(400, {
                            'error': 'Deletion confirmation required'
                        })

                    if data.get('privateListsConfirmed') is not True:
                        return self.reply(409,{'error':'Refresh WutNeed to review the updated deletion notice.'})
                    result = delete_identity(
                        raw_token,
                        data.get('password'),
                        data.get('accountId')
                    )

                    if result == 'unauthorized':
                        return self.reply(
                            401,
                            {'error': 'Not signed in'},
                            cookie=clear_identity_cookie()
                        )
                    if result == 'rate_limited':
                        return self.reply(429, {
                            'error': 'Please try again later'
                        })
                    if result == 'invalid_password':
                        return self.reply(403, {
                            'error': 'Incorrect password'
                        })

                    return self.reply(
                        200,
                        {'ok': True},
                        cookie=clear_identity_cookie()
                    )
                if u.path == '/api/identity/logout':
                    self.read_identity_json()

                    raw_token = self.identity_session_token()

                    if raw_token is not None:
                        with connect() as db:
                            revoke_identity_session(
                                db, raw_token
                            )

                    return self.reply(
                        200,
                        {'ok': True},
                        cookie=clear_identity_cookie()
                    )

                return self.reply(404, {
                    'error': 'Unknown identity action'
                })

            if u.path == '/api/photo':
                n = int(
                    self.headers.get('Content-Length', '0')
                )

                if n <= 0 or n > 410_000:
                    return self.reply(413, {
                        'error': 'Photo request too large'
                    })

                data = json.loads(self.rfile.read(n))

                lid = str(data.get('id', ''))
                key = str(data.get('key', ''))
                item_id = str(data.get('itemId', ''))
                encoded = data.get('image')

                new_photo = None
                old_photo = None

                with LOCK, connect() as db:
                    row = db.execute(
                        'SELECT secret, data FROM lists '
                        'WHERE id=%s FOR UPDATE',
                        (lid,)
                    ).fetchone()

                    allowed,actor,managed=wn_access(db,self,lid,row,key,True)
                    if not allowed:return self.reply(404,{'error':'Invalid invitation'})
                    if actor:
                        data['memberId']=str(actor['id']);data['person']='@'+actor['username']

                    obj = json.loads(row['data'])

                    item = next(
                        (
                            x for x in obj['items']
                            if x['id'] == item_id
                        ),
                        None
                    )

                    if not item:
                        return self.reply(404, {
                            'error': 'Item not found'
                        })

                    old_photo = item.get('photo')

                    if encoded is not None:
                        photo_count = sum(
                            bool(x.get('photo'))
                            for x in obj['items']
                        )

                        if not old_photo and photo_count >= 50:
                            return self.reply(400, {
                                'error': 'List photo limit reached'
                            })

                        content = prepare_photo(encoded)

                        new_photo = upload_photo(db, lid, content)

                    item['photo'] = new_photo
                    wn_retire_photo(db,lid,old_photo,obj['items'])

                    now = time.time()

                    obj['events'].append({
                        'id': token(),
                        'type': 'photo',
                        'by': str(
                            data.get('person', 'Someone')
                        )[:40],
                        'memberId': str(
                            data.get('memberId', '')
                        )[:100],
                        'at': now
                    })

                    obj['events'] = obj['events'][-100:]

                    db.execute(
                        'UPDATE lists SET data=%s, '
                        'updated=%s WHERE id=%s',
                        (json.dumps(obj), now, lid)
                    )

                return self.reply(200, {
                    'list': obj,
                    'version': now
                })
            if u.path == '/api/action':
                n = int(
                    self.headers.get('Content-Length', '0')
                )

                if n <= 0 or n > 410_000:
                    return self.reply(413, {
                        'error': 'Request too large'
                    })

                data = json.loads(self.rfile.read(n))

                if not isinstance(data, dict):
                    return self.reply(400, {
                        'error': 'Invalid request'
                    })

                if n > 10000 and not (
                    data.get('action') == 'add'
                    and isinstance(data.get('image'), str)
                ):
                    return self.reply(413, {
                        'error': 'Request too large'
                    })
            else:
                data = self.read_json()
            if u.path == '/api/member':
                lid = str(data.get('id', ''))
                key = str(data.get('key', ''))
                member_id = str(data.get('memberId', ''))[:100]
                name = str(data.get('name', '')).strip()[:40]

                if not member_id or not name:
                    return self.reply(400, {'error': 'Member details required'})

                with LOCK, connect() as db:
                    row = db.execute(
                        'SELECT secret FROM lists WHERE id=%s FOR UPDATE',
                        (lid,)
                    ).fetchone()

                    allowed,actor,managed=wn_access(db,self,lid,row,key,True)
                    if not allowed:return self.reply(404,{'error':'Invalid invitation'})

                    if actor:member_id=str(actor['id']);name='@'+actor['username']
                    db.execute(
                        '''INSERT INTO list_members
                           (list_id, member_id, name, last_active)
                           VALUES (%s, %s, %s, %s)
                           ON CONFLICT (list_id, member_id)
                           DO UPDATE SET
                           name=EXCLUDED.name,
                           last_active=EXCLUDED.last_active''',
                        (lid, member_id, name, time.time())
                    )

                return self.reply(200, {'ok': True})
            if u.path == '/api/create':
                name = str(data.get('name', '')).strip()[:60]
                if not name:
                    return self.reply(400, {'error': 'List name required'})

                kind = data.get('template', '')
                if not isinstance(kind, str) or (kind and kind not in WN_TEMPLATES):
                    return self.reply(400, {'error': 'Invalid template'})
                if type(data.get('starter', False)) is not bool:
                    return self.reply(400, {'error': 'Invalid starter choice'})
                recipe_items = None
                if 'recipeItems' in data:
                    if not wn_recipe_enabled(self) or not self.valid_identity_request() or kind or data.get('starter',False):
                        return self.reply(403, {'error':'Invalid recipe creation'})
                    try:recipe_items=wn_recipe_items(data['recipeItems'])
                    except ValueError:return self.reply(400, {'error':'Invalid ingredients'})
                lid = token()
                key = token()
                obj = {
                    'id': lid,
                    'name': name,
                    'items': [],
                    'shopping': None,
                    'lastTrip': None,
                    'tripHistory': [],
                    'events': []
                }
                if kind:
                    obj['template'] = kind
                    if data.get('starter', False):
                        obj['items'] = wn_template_items(kind, data.get('language'))

                if not self.valid_identity_request():return self.reply(403,{'error':'Invalid request origin or type'})
                with LOCK, connect() as db:
                    actor=self.current_identity(db)
                    if actor is None or self.headers.get('X-WutNeed-Account')!=str(actor['id']) or lock_identity_session(db,self.identity_session_token(),actor['id']) is None:
                        return self.reply(401,{'error':'Sign in to create a list'})
                    if recipe_items is not None:
                        obj['items']=recipe_items
                        obj['recipeOrder']=[row['id'] for row in recipe_items]
                    try:seed=wn_submission(actor['id'],'recipe' if recipe_items is not None else 'create',data)
                    except ValueError:return self.reply(400,{'error':'Invalid list request'})
                    if seed:
                        lid=obj['id']=seed[:32]
                        prior=db.execute('''SELECT l.secret,l.data FROM lists l
                            JOIN public.wn_managed_lists m ON m.list_id=l.id
                            WHERE l.id=%s AND m.owner_id=%s FOR SHARE OF l,m''',(lid,actor['id'])).fetchone()
                        if prior:
                            return self.reply(200,{'id':lid,'key':prior['secret'],'managed':True,'owner':True,
                                'accountId':str(actor['id']),'list':json.loads(prior['data']),'alreadySaved':True})
                    db.execute(
                        'INSERT INTO lists (id, secret, data, updated) VALUES (%s,%s,%s,%s)',
                        (lid, key, json.dumps(obj), time.time())
                    )
                    db.execute('INSERT INTO public.wn_managed_lists(list_id,owner_id) VALUES(%s,%s)',(lid,actor['id']))
                    db.execute('INSERT INTO public.wn_list_access(list_id,account_id) VALUES(%s,%s)',(lid,actor['id']))

                return self.reply(200, {
                    'id': lid,
                    'key': key, 'managed':True, 'owner':True, 'accountId':str(actor['id']),
                    'list': obj
                })

            if u.path == '/api/subscribe':
                lid = str(data.get('id', ''))
                key = str(data.get('key', ''))
                sub = data.get('subscription')

                valid = (
                    isinstance(sub, dict)
                    and valid_push_endpoint(sub.get('endpoint'))
                    and len(json.dumps(sub)) <= 8000
                    and isinstance(sub.get('keys'), dict)
                    and all(
                        isinstance(sub['keys'].get(k), str)
                        for k in ('auth', 'p256dh')
                    )
                )
                if not valid:
                    return self.reply(400, {'error': 'Invalid subscription'})
                sub = dict(sub)

                sub['listActivity'] = data.get('listActivity',True) is True
                sub['language'] = (
                    'es' if data.get('language') == 'es'
                    else 'en'
                )

                sub['memberId'] = str(
                    data.get('memberId', '')
                )[:100]
                with LOCK, connect() as db:
                    row = db.execute(
                        'SELECT secret FROM lists WHERE id=%s FOR UPDATE',
                        (lid,)
                    ).fetchone()

                    allowed,actor,managed=wn_access(db,self,lid,row,key,True)
                    if not allowed:return self.reply(404,{'error':'Invalid invitation'})

                    sub.pop('wnSession',None)
                    if actor:
                        sub['memberId']=str(actor['id']);sub['wnSession']=str(actor['session_id'])
                    db.execute(
                        '''INSERT INTO subscriptions
                           (list_id, endpoint, subscription)
                           VALUES (%s,%s,%s)
                           ON CONFLICT (list_id, endpoint)
                           DO UPDATE SET subscription=EXCLUDED.subscription''',
                        (lid, sub['endpoint'], json.dumps(sub))
                    )

                return self.reply(200, {'ok': True})
            if u.path == '/api/leave':
                lid = str(data.get('id', ''))
                key = str(data.get('key', ''))
                member_id = str(data.get('memberId', ''))[:100]
                endpoint = str(data.get('endpoint', ''))

                if not member_id:
                    return self.reply(400, {
                        'error': 'Member ID required'
                    })

                with LOCK, connect() as db:
                    row = db.execute(
                        'SELECT secret FROM lists WHERE id=%s FOR UPDATE',
                        (lid,)
                    ).fetchone()

                    allowed,actor,managed=wn_access(db,self,lid,row,key,True)
                    if not allowed:return self.reply(404,{'error':'Invalid invitation'})
                    if managed is not None:
                        if managed['owner_id']==actor['id']:return self.reply(409,{'error':'The owner cannot leave this list'})
                        wn_remove_access(db,lid,actor['id'])
                        return self.reply(200,{'ok':True})

                    db.execute(
                        '''DELETE FROM list_members
                           WHERE list_id=%s AND member_id=%s''',
                        (lid, member_id)
                    )

                    if endpoint:
                        db.execute(
                            '''DELETE FROM subscriptions
                               WHERE list_id=%s AND endpoint=%s''',
                            (lid, endpoint)
                        )

                return self.reply(200, {'ok': True})
            if u.path == '/api/unsubscribe':
                lid = str(data.get('id', ''))
                key = str(data.get('key', ''))
                endpoint = str(data.get('endpoint', ''))

                with LOCK, connect() as db:
                    row = db.execute(
                        'SELECT secret FROM lists WHERE id=%s FOR UPDATE',
                        (lid,)
                    ).fetchone()

                    allowed,actor,managed=wn_access(db,self,lid,row,key,True)
                    if not allowed:return self.reply(404,{'error':'Invalid invitation'})

                    if actor:
                        db.execute("DELETE FROM subscriptions WHERE list_id=%s AND endpoint=%s AND subscription::jsonb->>'memberId'=%s",(lid,endpoint,str(actor['id'])))
                    else:
                        db.execute('DELETE FROM subscriptions WHERE list_id=%s AND endpoint=%s',(lid,endpoint))

                return self.reply(200, {'ok': True})

            if u.path == '/api/action':
                lid = str(data.get('id', ''))
                key = str(data.get('key', ''))
                action = data.get('action')
                removed_photo = None
                added_photo = None
                person = str(data.get('person', 'Someone')).strip()[:40] or 'Someone'
                member_id = str(data.get('memberId', ''))[:100]
                with LOCK, connect() as db:
                    row = db.execute(
                        'SELECT secret, data, updated FROM lists WHERE id=%s FOR UPDATE',
                        (lid,)
                    ).fetchone()

                    allowed,actor,managed=wn_access(db,self,lid,row,key,True)
                    if not allowed:return self.reply(404,{'error':'Invalid invitation'})

                    if actor:member_id=str(actor['id']);person='@'+actor['username']
                    obj = json.loads(row['data'])
                    items = obj['items']
                    shop = obj['shopping']
                    if action=='start' and not member_id:
                        return self.reply(400,{'error':'Member ID required'})
                    if action in ('done','lastCall','resumeShopping'):
                        blocked=wn_trip_guard(shop,member_id,data)
                        if blocked:return self.reply(*blocked)
                    # Older device-link lists have no managed membership. Bind new trips
                    # to the signed-in starter too, without exposing an account ID there.
                    if not managed and action in ('start','done','lastCall','resumeShopping'):
                        active=self.current_identity(db) if self.valid_identity_request() else None
                        if not active or self.headers.get('X-WutNeed-Account')!=str(active['id']):
                            return self.reply(403,{'error':'Shopper only'})
                        if action!='start' and shop.get('shopperTag') and shop['shopperTag']!=hashlib.sha256((shop['id']+str(active['id'])).encode()).hexdigest():
                            return self.reply(403,{'error':'Shopper only'})
                    now = time.time()
                    kind = obj.get('template', '')
                    if kind == 'bills' and action in ('start', 'lastCall', 'lastCallResponse', 'done'):
                        return self.reply(400, {'error': 'Bills are not shopping trips'})
                    wn95_before=json.dumps(obj['items'],sort_keys=True) if action in ('add','check','remove','editTemplateItem') else None

                    if action in ('add','editTemplateItem'):
                        try:
                            if not wn_record_item_write(obj,action,member_id,data):
                                return self.reply(200,{'list':obj,'version':row['updated'],'alreadySaved':True})
                        except ValueError:
                            return self.reply(400,{'error':'Invalid submission'})
                        except OverflowError:
                            return self.reply(409,{'error':'Retry window changed'})

                    if action == 'add':
                        name = str(
                            data.get('name', '')
                        ).strip()[:100]

                        qty = str(
                            data.get('qty', '')
                        ).strip()[:20]

                        existing=data.get('linkExistingItem')
                        if existing is not None and (not data.get('pickupFor') or data.get('image') is not None):
                            return self.reply(400,{'error':'Invalid item link'})
                        if not name or (existing is None and len(items) >= 300):
                            return self.reply(400, {
                                'error': 'Item missing or list full'
                            })

                        try:
                            fields = wn_template_fields(kind, data)
                        except ValueError:
                            return self.reply(400, {'error': 'Invalid item details'})
                        tag=None
                        if data.get('pickupFor') is not None:
                            if not actor or not managed:return self.reply(403,{'error':'Sign in to link the item'})
                            try:request_row=qa_uuid(data['pickupFor'])
                            except ValueError:return self.reply(400,{'error':'Invalid item link'})
                            if not wn_can_link_favor(db,request_row,actor['id']):
                                return self.reply(409,{'error':'Check the latest pickup status'})
                            # The locked recipient row serializes duplicate adds across lists.
                            tag=wn_request_mark(request_row,actor['id'])
                            if wn_pending_link(db,request_row,actor['id']):
                                return self.reply(409,{'error':'Already on a list'})
                        encoded = data.get('image')

                        if encoded is not None:
                            photo_count = sum(
                                bool(x.get('photo'))
                                for x in items
                            )

                            if photo_count >= 50:
                                return self.reply(400, {
                                    'error': 'List photo limit reached'
                                })

                            content = prepare_photo(encoded)

                            added_photo = upload_photo(db, lid, content)

                        new_item = {
                            'id': token(),
                            'name': name,
                            'qty': qty,
                            'done': False,
                            'addedDuring': shop['id'] if shop else None
                        }

                        if tag is not None:
                            if existing is not None:
                                new_item=next((i for i in items if i['id']==existing),None)
                                if (not new_item or new_item.get('done') or new_item.get('wnPickup')
                                        or new_item.get('wnRequested') or new_item['name'].strip().lower()!=name.lower()):
                                    return self.reply(409,{'error':'Review the existing item before linking'})
                            new_item['wnRequested']=tag
                        if existing is None:
                            new_item.update(fields)
                            if added_photo:new_item['photo'] = added_photo
                            items.insert(0, new_item)

                        obj['events'].append({
                            'id': token(),
                            'type': 'add',
                            'by': person,
                            'at': now
                        })
                    elif action == 'editTemplateItem':
                        if kind not in WN_TEMPLATES:
                            return self.reply(400, {'error': 'Not a template list'})
                        item = next((x for x in items if x['id'] == data.get('itemId')), None)
                        if item is None:
                            return self.reply(404, {'error': 'Item not found'})
                        if 'editGuard' not in data:
                            return self.reply(409, {'error': 'Refresh WutNeed before editing this item.'})
                        name, qty = data.get('name'), data.get('qty', '')
                        if not isinstance(name, str) or not name.strip() or len(name) > 100 or not isinstance(qty, str) or len(qty) > 20:
                            return self.reply(400, {'error': 'Invalid item name or quantity'})
                        try:
                            fields = wn_template_fields(kind, data)
                        except ValueError:
                            return self.reply(400, {'error': 'Invalid item details'})
                        try:
                            merged, conflicts = wn_merge_edit(item, data['editGuard'],
                                dict(name=name.strip(), qty=qty.strip(), **fields))
                            if conflicts:
                                return self.reply(409, {'error': 'Item changed', 'conflicts': conflicts})
                            fields = wn_template_fields(kind, merged)
                        except ValueError:
                            return self.reply(400, {'error': 'Invalid item details'})
                        if item.get('wnPickup') and (merged['name']!=item['name'] or merged['qty']!=(item.get('qty') or '')):
                            return self.reply(409,{'error':'Undo pickup before changing the purchased item.'})
                        item.update(name=merged['name'], qty=merged['qty'])
                        for field in ('category', 'amountCents', 'dueDate'):
                            item.pop(field, None)
                        item.update(fields)

                    elif action == 'reorder':
                        if 'reorderGuard' in data and data['reorderGuard'] != [x['id'] for x in items if not x.get('done')]:
                            return self.reply(409, {'error': 'List order changed'})
                        order = data.get('order')

                        if (
                            not isinstance(order, list)
                            or len(order) != len(items)
                            or not all(isinstance(x, str) for x in order)
                            or len(set(order)) != len(order)
                            or set(order) != {x['id'] for x in items}
                        ):
                            return self.reply(400, {'error': 'Invalid item order'})

                        by_id = {x['id']: x for x in items}
                        obj['items'] = [by_id[item_id] for item_id in order]


                    elif action == 'check':
                        item = next(
                            (x for x in items if x['id'] == data.get('itemId')),
                            None
                        )
                        if not item:
                            return self.reply(404, {'error': 'Item not found'})

                        if item.get('wnPickup') and not data.get('done'):
                            if data.get('separateFromPickup')!=item['wnPickup']:
                                return self.reply(409,{'error':'Pickup linked'})
                            item.pop('wnPickup')
                            item.pop('wnRequested',None)
                        was_done = bool(item.get('done'))
                        item['done'] = bool(data.get('done'))
                        if not item['done']:item.pop('wnPendingTrip',None)
                        # A repeated check must never reopen a completed purchase.
                        if not item['done'] or shop:
                            item.pop('pendingCart', None)
                        elif not was_done and kind != 'bills' and data.get('cartCheck') is True:
                            item['pendingCart'] = True

                        # Allow previously checked items to
                        # count when collected again during a trip.
                        if shop and not item['done']:
                            if isinstance(shop.get('previouslyDone'), list):
                                shop['previouslyDone'] = [
                                    item_id
                                    for item_id in shop['previouslyDone']
                                    if item_id != item['id']
                                ]

                    elif action == 'remove':
                        removed_item = next(
                            (
                                x for x in items
                                if x['id'] == data.get('itemId')
                            ),
                            None
                        )

                        # Compare under the list lock, before deleting a row or its photo.
                        if 'removeGuard' in data:
                            guard = data['removeGuard']
                            if (not removed_item or not isinstance(guard, dict)
                                    or guard.get('item') != removed_item
                                    or guard.get('trip') != (shop or {}).get('id')):
                                return self.reply(409, {'error': 'Item changed'})

                        if removed_item:
                            removed_photo = removed_item.get('photo')

                        obj['items'] = [
                            x for x in items
                            if x['id'] != data.get('itemId')
                        ]

                    elif action == 'resumeShopping':
                        if not shop or not member_id or shop.get('memberId')!=member_id or data.get('tripId')!=shop.get('id'):
                            return self.reply(409, {'error':'Trip changed'})
                        shop['activeAt']=now
                        shop['checkoutVersion']=token()

                    elif action == 'start':
                        if shop:
                            return self.reply(409, {'error': 'Someone is already shopping'})

                        obj['shopping'] = {
                            'id': token(),
                            'by': person,
                            'memberId': member_id,
                            'lastCall': False,
                            'checkoutVersion': token(),
                            'startedAt': now,
                            'previouslyDone': [
                                item['id']
                                for item in items
                                if item.get('done') and not item.get('pendingCart')
                            ]
                        }
                        if not managed:
                            trip=obj['shopping']
                            trip['shopperTag']=hashlib.sha256((trip['id']+str(active['id'])).encode()).hexdigest()
                        obj['events'].append({
                            'id': token(),
                            'type': 'start',
                            'by': person,
                            'at': now
                        })

                    elif action == 'lastCall':
                        if not shop:
                            return self.reply(409, {'error': 'No active shopping trip'})
                        if shop['lastCall']:
                            return self.reply(409, {'error': 'Last Call already sent'})

                        shop['lastCall'] = True
                        shop['lastCallAt'] = now
                        for answer in shop.setdefault('lastCallResponses', {}).values():
                            answer['beforeLastCall']=True
                        shop['checkoutVersion']=token()
                        obj['events'].append({
                            'id': token(),
                            'type': 'lastCall',
                            'by': person,
                            'at': now
                        })
                    elif action == 'lastCallResponse':
                        if not shop or (not shop.get('lastCall') and not data.get('participantChoice')):
                            return self.reply(409, {
                                'error': 'No active Last Call'
                            })

                        if data.get('tripId') != shop['id']:
                            return self.reply(409, {
                                'error': 'Shopping trip has changed'
                            })

                        if not member_id:
                            return self.reply(400, {
                                'error': 'Member ID required'
                            })

                        if member_id == shop.get('memberId'):
                            return self.reply(400, {
                                'error': 'Shopper cannot respond to own Last Call'
                            })

                        member = {'name':person} if actor else db.execute(
                            'SELECT name FROM list_members '
                            'WHERE list_id=%s AND member_id=%s',
                            (lid, member_id)
                        ).fetchone()

                        if not member:
                            return self.reply(403, {
                                'error': 'List member not found'
                            })

                        response = data.get('response')

                        if response not in ('good', 'adding'):
                            return self.reply(400, {
                                'error': 'Invalid Last Call response'
                            })

                        responses = shop.setdefault(
                            'lastCallResponses', {}
                        )

                        previous = responses.get(member_id, {})

                        finished=response=='good' and data.get('finishedAdding') is True
                        expected=data.get('answerAt')
                        if 'answerAt' in data and expected!=previous.get('at'):
                            return self.reply(409,{'error':'Trip changed'})
                        # A delayed pre-call tap cannot silently answer a newer Last Call.
                        if 'callAt' in data and data['callAt']!=shop.get('lastCallAt'):
                            return self.reply(409,{'error':'Shopping list changed'})
                        if (not wutsnew.before_last_call(shop,previous)
                                and previous.get('response')==response and bool(previous.get('finishedAdding'))==finished):
                            return self.reply(200, {
                                'list': obj,
                                'version': now
                            })

                        shop['checkoutVersion']=token()
                        responses[member_id] = {
                            'finishedAdding':finished,
                            'name': member['name'],
                            'response': response,
                            'at': now
                        }
                    elif action == 'done':
                        if not shop:
                            return self.reply(409, {'error': 'No active shopping trip'})

                        paused=now-(shop.get('activeAt') or shop.get('startedAt') or now)>=5400
                        if paused or shop.get('lastCall') or shop.get('lastCallResponses') or data.get('review') is not None:
                            sql=("""SELECT a.account_id::text AS member_id, '@'||i.username AS name
                                    FROM public.wn_list_access a JOIN public.identities i ON i.id=a.account_id
                                    WHERE a.list_id=%s""" if managed else
                                 'SELECT member_id,name FROM public.list_members WHERE list_id=%s')
                            members={r['member_id']:r['name'] for r in db.execute(sql,(lid,)).fetchall()}
                            pending=wn_checkout_review(shop,members,data,paused)
                            if pending:return self.reply(409,pending)
                        started_at = shop.get('startedAt')

                        # Calculate shopping duration
                        duration = None

                        if isinstance(started_at, (int, float)):
                            duration = max(
                                0,
                                int(now - started_at)
                            )
                        # Calculate items collected during this trip
                        previously_done = set(
                            shop.get('previouslyDone', [])
                        )

                        collected_products = [
                            wn_trip_product(item)
                            for item in items
                            if item.get('done')
                            and item['id'] not in previously_done
                        ]

                        collected_items = [
                            item['id']
                            for item in collected_products
                        ]

                        remaining_items = sum(
                            1 for item in items
                            if not item.get('done')
                        )
                        # Remember the previous completed trip
                        previous_trip = obj.get('lastTrip')

                        # Preserve the completed shopping trip
                        obj['lastTrip'] = {
                            'id': shop['id'],
                            'by': shop.get('by', person),
                            'memberId': shop.get('memberId', ''),
                            'startedAt': started_at,
                            'finishedAt': now,
                            'durationSeconds': duration,
                            'itemsCollected': len(collected_items),
                            'collectedItemIds': collected_items,
                            'collectedProducts': (
                                collected_products
                                if 'previouslyDone' in shop
                                else None
                            ),
                            'itemsRemaining': remaining_items,
                            'itemCountAccurate': 'previouslyDone' in shop,
                            'finishedBy': person,
                            'finishedByMemberId': member_id
                        }
                        # Only the originating browser can match a private checkout estimate.
                        checkout_ref = data.get('checkoutRef')
                        if isinstance(checkout_ref, str) and re.fullmatch(r'[a-f0-9]{32}', checkout_ref):
                            obj['lastTrip']['checkoutRef'] = checkout_ref
                        # Preserve shopping history
                        history = obj.get('tripHistory', [])

                        if not isinstance(history, list):
                            history = []
                        # Preserve the latest trip from Stage 4B
                        if previous_trip and not any(
                            trip.get('id') == previous_trip.get('id')
                            for trip in history
                        ):
                            history.insert(0, previous_trip)
                        # Prevent duplicate trip records
                        history = [
                            trip for trip in history
                            if trip.get('id') != obj['lastTrip']['id']
                        ]

                        # Store the newest trip first
                        history.insert(0, obj['lastTrip'])

                        # Retain the 100 most recent trips
                        obj['tripHistory'] = history[:100]
                        for item in items:
                            item.pop('pendingCart', None)
                        # Close the active shopping session
                        obj['shopping'] = None

                        obj['events'].append({
                            'id': token(),
                            'type': 'done',
                            'by': person,
                            'at': now
                        })

                    elif action == 'rename':
                        name = str(data.get('name', '')).strip()[:60]
                        if not name:
                            return self.reply(400, {'error': 'Name required'})
                        obj['name'] = name

                    else:
                        return self.reply(400, {'error': 'Unknown action'})

                    if action in ('check', 'remove', 'reorder', 'rename', 'editTemplateItem'):
                        obj['events'].append({
                            'id': token(),
                            'type': action,
                            'by': person,
                            'at': now
                        })

                    if obj['events']:
                        latest_event = obj['events'][-1]

                        if latest_event.get('at') == now:
                            latest_event['memberId'] = member_id

                    obj['events'] = obj['events'][-100:]

                    changed_items = wn95_before is not None and wn95_before != json.dumps(obj['items'], sort_keys=True)
                    if shop and member_id and shop.get('memberId')==member_id and (changed_items or action=='lastCall') and now-(shop.get('activeAt') or shop.get('startedAt') or 0)<3600:
                        shop['activeAt']=now
                    last_item_edit = obj.get('lastItemEditAt', row['updated'])
                    if not isinstance(last_item_edit, (int, float)) or not 0 <= last_item_edit <= now:
                        last_item_edit = now
                    immediate=''
                    if changed_items:
                        obj['lastItemEditAt'] = now
                        if shop:
                            shop['checkoutVersion']=token()
                            if action=='add' and member_id and member_id!=shop.get('memberId'):
                                if actor and managed and shop.get('memberId'):
                                    immediate=shop['memberId']
                                    obj['events'][-1]['addedItem']=new_item['id']
                                replies=shop.get('lastCallResponses') or {}
                                if member_id in replies or (actor and shop.get('lastCall')):
                                    shop.setdefault('lastCallResponses',{})[member_id]={
                                        'name':person,'response':'adding','finishedAdding':False,'at':now
                                    }

                    wn_retire_photo(db,lid,removed_photo,obj['items'])
                    db.execute(
                        'UPDATE lists SET data=%s, updated=%s WHERE id=%s',
                        (json.dumps(obj), now, lid)
                    )

                    if actor and managed and (changed_items or action in ('start','lastCall','done')):
                        wutsnew.record(db,lid,actor['id'],action if action in ('start','lastCall','done') else 'changes',(obj.get('shopping') or {}).get('id'))
                    if actor and managed and action=='done':
                        db.execute('''UPDATE public.identities SET gesture_trips=least(10,gesture_trips+1)
                            WHERE id=%s AND gesture_trips<10 AND EXISTS (
                              SELECT 1 FROM public.wn_list_access WHERE list_id=%s AND account_id<>%s)''',
                            (actor['id'],lid,actor['id']))
                    if changed_items and member_id and now - last_item_edit >= WN_LIST_ACTIVITY_IDLE_SECONDS:
                        wn95_queue_activity(db,lid,member_id,str(data.get('senderEndpoint','')),immediate)
                if immediate:
                    PUSH_POOL.submit(send_push,lid,str(data.get('senderEndpoint','')),
                                     'You have a new notification.','changes',shop['id'],
                                     'Tienes una nueva notificación.',immediate,member_id)
                if action in ('start', 'lastCall','done'):
                    message = (
                        f'{person} is shopping! Need anything?'
                        if action == 'start'
                        else (f'{person} finished shopping.' if action=='done' else f'{person} is almost finished! Anything else?')
                    )

                    message_es = (
                        f'¡{person} está de compras! ¿Necesitas algo?'
                        if action == 'start'
                        else (f'{person} terminó las compras.' if action=='done' else f'¡{person} está por terminar! ¿Algo más?')
                    )

                    PUSH_POOL.submit(
                        send_push,
                        lid,
                        str(data.get('senderEndpoint', '')),
                        message,
                        action,
                        (obj['lastTrip'] if action=='done' else obj['shopping'])['id'],
                        message_es,
                        source_member_id=member_id
                    )

                if action == 'lastCallResponse' and shop.get('lastCall'):
                    shopper_id = shop.get('memberId')

                    if shopper_id:
                        responder = responses[member_id]['name']

                        message = (
                            f'{responder} is done adding.' if finished else
                            f"{responder}: I'm good, thank you!"
                            if response == 'good'
                            else f'{responder} is adding something!'
                        )

                        message_es = (
                            f'{responder} terminó de agregar artículos.' if finished else
                            f'{responder}: ¡No necesito nada más, gracias!'
                            if response == 'good'
                            else f'¡{responder} está agregando algo!'
                        )

                        PUSH_POOL.submit(
                            send_push,
                            lid,
                            str(data.get('senderEndpoint', '')),
                            message,
                            action,
                            shop['id'],
                            message_es,
                            shopper_id,
                            member_id
                        )

                return self.reply(200, {'list': obj, 'version': now})

            return self.reply(404, {'error': 'Not found'})
        except IdentityBusyError:
            return self.reply(503, {
                'error': 'Server busy. Please try again shortly.'
            })
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            logging.warning(
                'Invalid request on %s: %s',
                u.path,
                type(exc).__name__
            )
            return self.reply(400, {'error': 'Invalid request'})
        except Exception:
            logging.exception('Request failed')
            return self.reply(500, {'error': 'Server error'})


if __name__ == '__main__':
    init_pool()
    init()
    threading.Thread(target=wn_cleanup_worker,daemon=True,name='photo-cleanup').start()
    port = int(os.environ.get('PORT', '8000'))
    print(f'Need Anything? running on port {port}', flush=True)
    ProtectedHTTPServer(('0.0.0.0', port), Handler).serve_forever()
