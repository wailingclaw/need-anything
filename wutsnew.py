"""Optional private preview features. Leave pre-026 installations unchanged."""
import re
from datetime import datetime


def ready(db):
    return bool(db.execute("SELECT to_regclass('public.wn_inbox_lists') AS ready").fetchone()['ready'])


def record(db,lid,actor,kind,trip):
    if not ready(db):
        return
    db.execute("""WITH targets AS (
      SELECT account_id FROM public.wn_list_access WHERE list_id=%s AND account_id<>%s
      AND NOT EXISTS(SELECT FROM public.identity_blocks WHERE
         (blocker_id=account_id AND blocked_id=%s) OR (blocked_id=account_id AND blocker_id=%s))
    ), grouped AS (
      UPDATE public.wn_inbox_lists SET edits=edits+1,created_at=now()
      WHERE list_id=%s AND actor_id=%s AND kind='changes' AND %s='changes'
        AND trip IS NOT DISTINCT FROM %s AND created_at>now()-interval '5 minutes' AND dismissed_at IS NULL AND read_at IS NULL
        AND recipient_id IN (SELECT account_id FROM targets) RETURNING recipient_id
    )
    INSERT INTO public.wn_inbox_lists(list_id,recipient_id,actor_id,kind,trip)
      SELECT %s,account_id,%s,%s,%s FROM targets WHERE account_id NOT IN (SELECT recipient_id FROM grouped)
    """,(lid,actor,actor,actor,lid,actor,kind,trip,lid,actor,kind,trip))


def before_last_call(shop, answer):
    # For trips already open during this release, older replies have only a timestamp.
    return bool(shop.get('lastCall') and answer and (
        answer.get('beforeLastCall') or (
            shop.get('lastCallAt') and (answer.get('at') or 0) < shop['lastCallAt'])))


def activity(db,owner,identity):
    rows=db.execute("""SELECT i.*,e.id AS event_id,e.list_id,e.kind,e.edits,e.trip,e.created_at,e.read_at,
       l.data::jsonb->>'name' AS title,l.data::jsonb->'shopping' AS shop
       FROM public.wn_inbox_lists e JOIN public.identities i ON i.id=e.actor_id
       JOIN public.lists l ON l.id=e.list_id
       JOIN public.wn_list_access a ON a.list_id=e.list_id AND a.account_id=e.actor_id
       JOIN public.wn_list_access b ON b.list_id=e.list_id AND b.account_id=e.recipient_id
       WHERE e.recipient_id=%s AND e.dismissed_at IS NULL AND NOT EXISTS(
       SELECT FROM public.identity_blocks WHERE (blocker_id=e.actor_id AND blocked_id=e.recipient_id)
       OR (blocked_id=e.actor_id AND blocker_id=e.recipient_id)) ORDER BY e.created_at DESC,e.id""",(owner,)).fetchall()
    items=[]
    for r in rows:
        shop=r['shop'] or {}
        answer=(shop.get('lastCallResponses') or {}).get(str(owner))
        active=(r['kind']=='lastCall' and shop.get('id')==r['trip']
                and (not answer or before_last_call(shop,answer)))
        items.append(dict(id=str(r['event_id']),actor=identity(r),kind=r['kind'],listId=r['list_id'],
            listName=r['title'],trip=r['trip'],pending=active,edits=r['edits'],createdAt=r['created_at'].isoformat(),
            readAt=r['read_at'].isoformat() if r['read_at'] else None))
    return items


def group_edits(items):
    # The visibility query has already checked membership and blocks. Keep the
    # underlying records separate so later revocation removes only that person.
    visible, batches = [], {}
    for x in items:
        if x['kind'] != 'changes':
            visible.append(x)
            continue
        key = x['listId'], x['trip'], x['readAt']
        group = batches.get(key)
        stamp = datetime.fromisoformat(x['createdAt'])
        if not group or (group[0]-stamp).total_seconds()>300 or len(group[1]['editBatch'])>=50:
            group = batches[key] = (stamp, dict(x,editBatch=[],editors=[],edits=0))
            visible.append(group[1])
        card = group[1]
        card['editBatch'].append([x['id'], x['createdAt']])
        card['edits'] += x['edits']
        if x.get('shopAddition') and not card.get('shopAddition'):
            card['shopAddition'] = x['shopAddition']
            card['actor'] = x['actor']
        person = dict(id=x['actor']['id'],username=x['actor']['username'])
        if person not in card['editors']:
            card['editors'].append(person)
    return visible


def ack_edits(db,owner,nid,edits,dismiss):
    # A delayed dismissal or mark-read must not hide another person's later edit.
    if not isinstance(edits,list) or not 1 <= len(edits) <= 50:
        return None
    ids, times = [], []
    for pair in edits:
        if not isinstance(pair,list) or len(pair)!=2 or not all(isinstance(v,str) and len(v)<=64 for v in pair):
            return None
        try:
            stamp=datetime.fromisoformat(pair[1])
        except ValueError:
            return None
        if not stamp.tzinfo or not re.fullmatch(r'[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}',pair[0]):
            return None
        ids.append(pair[0])
        times.append(stamp)
    if nid!=ids[0]:
        return None
    return db.execute("""UPDATE public.wn_inbox_lists e SET read_at=coalesce(e.read_at,now()),
            dismissed_at=CASE WHEN %s THEN now() ELSE e.dismissed_at END
        FROM unnest(%s::uuid[],%s::timestamptz[]) AS batch(id,stamp), public.wn_inbox_lists first
        WHERE e.id=batch.id AND e.created_at=batch.stamp AND e.recipient_id=%s AND e.kind='changes'
            AND first.id=%s AND first.kind='changes' AND first.recipient_id=e.recipient_id
            AND first.list_id=e.list_id AND first.trip IS NOT DISTINCT FROM e.trip
        RETURNING first.id""",(dismiss,ids,times,owner,nid)).fetchone()


def options(db,owner,data):
    if 'quiet' in data:
        quiet=data.get('quiet')
        if not isinstance(quiet,str) or not re.fullmatch(r'(?:(?:[01]\d|2[0-3]):[0-5]\d-(?:[01]\d|2[0-3]):[0-5]\d)?',quiet):
            return None
        if not db.execute("SELECT 1 FROM pg_timezone_names WHERE name=%s",(str(data.get('zone')),)).fetchone():
            return None
        for k in ('people','lists'):
            if not isinstance(data.get(k),list) or len(data[k])>500 or not all(isinstance(x,str) and len(x)<=100 for x in data[k]):
                return None
        import json
        db.execute("""INSERT INTO public.wn_inbox_options(owner_id,options) VALUES(%s,%s::jsonb)
            ON CONFLICT(owner_id) DO UPDATE SET options=excluded.options""",(owner,json.dumps({k:data[k] for k in ('quiet','zone','people','lists')})))
    row=db.execute('SELECT options FROM public.wn_inbox_options WHERE owner_id=%s',(owner,)).fetchone()
    return row['options'] if row else {}


def muted(db,owner,person=None,lid=None):
    if not ready(db):
        return False
    row=db.execute("""SELECT options,to_char(now() AT TIME ZONE (options->>'zone'),'HH24:MI') AS local_time
        FROM public.wn_inbox_options WHERE owner_id=%s""",(owner,)).fetchone()
    if not row:
        return False
    opt=row['options']
    if str(person) in opt.get('people',[]) or lid in opt.get('lists',[]):
        return True
    if not opt.get('quiet'):
        return False
    start,end=opt['quiet'].split('-')
    t=row['local_time']
    return start<=t<end if start<=end else t>=start or t<end
