"""Authoritative WutBounce rules. Inputs are integer paddle positions and speed only."""
import math
import secrets

HZ = 120
ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'

def initial(seed=None):
    s=dict(seed=seed or secrets.randbits(31) or 1, tick=0, level=1, world=0,
           score=0, credit=0, lives=5, balls=[], secret=False, fragments=0, grants=[],
           slow=0, boost=0, wide=0, ghost=0, double=0, magnet=False)
    board(s)
    return s

def board(s):
    def rand():
        s['seed']=(1664525*s['seed']+1013904223)%4294967296
        return s['seed']/4294967296
    n,w=s['level'],s['world']
    dest=0 if w==6 else (w+1)%6
    portal=n>1 and w!=6 and rand()<.23
    if portal:
        dest=6 if rand()<.22 else 1+int(rand()*5)
    fragment=w!=0 and not portal and rand()<.45
    rare=w==6 and rand()<.08
    s.update(dest=dest,rare=rare,losses=0,damage=0,regrown=False,blasts=0,bricks={})
    for i in range(36):
        r,j=divmod(i,6)
        if (n%3==2 and abs(j-2.5)+abs(r-2.5)>4) or (n%3==0 and (j+r)%5==0):
            continue
        k=(i*13+n*7)%30
        t=(k+n*2)%10 if k<8 else -1
        if w==3 and i in (12,14,16): t=6
        if w==6 and i==8: t=-2
        if fragment and i==9: t=-3
        s['bricks'][str(i)]=[11+j*64,100+r*34,t]

def hit(s,i,p):
    bricks=s['bricks']
    a,b,t=bricks[i]
    if t==-2:
        s['damage']+=1
        if s['damage']<3:return
    if t==-3:s['fragments']+=1
    if s['world']==4 and t==-1 and not s['regrown'] and len(bricks)>6:
        s['regrown']=True
        return
    del bricks[i]
    s['score']+=1
    now=s['tick']
    if t==0 and len(s['balls'])<5:s['balls'].append(dict(p,u=-p['u']))
    if t in (1,2,4,8,9):
        name,seconds={1:('slow',7),2:('wide',10),4:('boost',5),8:('ghost',5),9:('double',10)}[t]
        s[name]=now+seconds*HZ
    if t==3:s['lives']=min(5,s['lives']+1)
    if t==5:s['magnet']=True
    if t==6:
        s['blasts']+=1
        for j,(x,y,_) in list(bricks.items()):
            if j in bricks and abs(a-x)<=64 and abs(b-y)<=34:hit(s,j,p)
    s['credit']+=1+int(s['double']>now)

def play(s,code):
    if s['lives']<1:raise ValueError('Game ended')
    mode,pos=divmod(code,401)
    if mode>2:raise ValueError('Bad input')
    width=176 if s['wide']>s['tick']+1 else [154,136,123][mode]
    x=max(width/2,min(400-width/2,pos))
    balls=s['balls']
    if not balls:
        balls.append(dict(x=x,y=602,u=.39,v=-.921))
        if mode==2:balls.append(dict(x=x,y=602,u=-.46,v=-.888))
        return
    s['tick']+=1
    t=s['tick']
    world=s['world']
    speed=min([335,435,515][mode],(253+s['level']*12+s['score']*.55)*[.84,1,1.26][mode]*(1+[.025,.09,.16][mode]*math.sin(t/HZ*.75)))*(1/HZ)*(.7 if s['slow']>t else 1)*(1.22 if s['boost']>t else 1)
    bricks=s['bricks']
    if world==2:
        for i,q in bricks.items():q[0]=11+(int(i)%6)*64+math.sin(t/HZ*1.7+q[1])*4
    for p in list(balls):
        if p.get('caught',0)>t:
            p.update(x=x,y=602)
            continue
        ox,oy=p['x'],p['y']
        if world in (1,5):
            u=max(-.88,min(.88,p['u']+1/HZ*(.32 if world==5 else .13)*math.sin(t/HZ*1.9)))
            p.update(u=u,v=math.copysign(math.sqrt(1-u*u),p['v']))
        p['x']+=p['u']*speed
        p['y']+=p['v']*speed
        if p['x']<8 or p['x']>392:p.update(u=-p['u'],x=max(8,min(392,p['x'])))
        if p['y']<85:p.update(y=85,v=abs(p['v']))
        if p['v']>0 and oy<=604<=p['y'] and abs(p['x']-x)<width/2+6:
            u=max(-.86,min(.86,(p['x']-x)*1.6/width))
            if abs(u)<.08:u=.08
            p.update(y=604,u=u,v=-math.sqrt(1-u*u))
            if s['magnet']:p['caught']=t+2*HZ;s['magnet']=False
        for i,(a,b,_) in bricks.items():
            if a-8<p['x']<a+66 and b-8<p['y']<b+36:
                if s['ghost']<=t:
                    if ox<=a-8 or ox>=a+66:p.update(u=-p['u'],x=ox)
                    else:p.update(v=-p['v'],y=oy)
                hit(s,i,p)
                break
        for field in ('x','y','u','v'):p[field]=math.floor(p[field]*1e8+.5)/1e8
        if p['y']>730:balls.pop(next(j for j,v in enumerate(balls) if v is p))
    if not bricks:
        if s['level']==1 and s['lives']==5:s['secret']=True
        if world==1 and not s['losses']:s['grants'].append('lumen')
        if world==3 and s['blasts']>=3:s['grants'].append('reign')
        if world==6:
            s['grants'].append('solstice')
            if s['rare']:s['grants'].append('aureus')
        s['world']=s['dest']
        if s['world']==2:s['grants'].append('glacier')
        s['level']+=1
        balls.clear()
        board(s)
    elif not balls:
        s['lives']-=1
        s['losses']+=1
    if not balls:s.update(wide=0,slow=0)

def replay(s,data):
    if not isinstance(data,str) or not 2<=len(data)<=3200 or len(data)%2:raise ValueError('Invalid timeline')
    # jsonb key ordering is not guaranteed. Resolve simultaneous explosions in grid order.
    s['bricks']=dict(sorted(s['bricks'].items(),key=lambda pair:int(pair[0])))
    for i in range(0,len(data),2):
        play(s,ALPHABET.index(data[i])*64+ALPHABET.index(data[i+1]))

def request(db,uid,data):
    import json
    user=db.execute('SELECT bounce_share,bounce_best FROM public.identities WHERE id=%s FOR UPDATE',(uid,)).fetchone()
    action=data.get('action')
    if action=='rank':
        if 'share' in data:
            if type(data['share']) is not bool:raise ValueError('Invalid setting')
            db.execute('UPDATE public.identities SET bounce_share=%s WHERE id=%s',(data['share'],uid))
            user['bounce_share']=data['share']
        rows=[]
        if user['bounce_share']:
            rows=db.execute("""SELECT username,bounce_best AS score FROM public.identities i
              WHERE i.bounce_share AND (i.id=%(id)s OR (EXISTS(
               SELECT 1 FROM public.identity_connections c WHERE c.status='accepted' AND
               ((c.requester_id=%(id)s AND c.recipient_id=i.id) OR (c.recipient_id=%(id)s AND c.requester_id=i.id)))
              AND NOT EXISTS(SELECT 1 FROM public.identity_blocks b WHERE
               (b.blocker_id=%(id)s AND b.blocked_id=i.id) OR (b.blocker_id=i.id AND b.blocked_id=%(id)s))))
              ORDER BY bounce_best DESC,username LIMIT 100""",{'id':uid}).fetchall()
        return dict(rows=rows,share=user['bounce_share'],best=user['bounce_best'])
    if action=='start':
        s=initial()
        row=db.execute("""INSERT INTO public.wn_bounce_run(owner_id,snapshot) VALUES(%s,%s)
          ON CONFLICT(owner_id) DO UPDATE SET snapshot=excluded.snapshot,position=0,
          token=gen_random_uuid(),started_at=clock_timestamp() RETURNING token""",(uid,json.dumps(s))).fetchone()
        return dict(token=str(row['token']),seed=s['seed'])
    if action!='play':raise ValueError('Unknown game action')
    row=db.execute("""SELECT token,position,snapshot,
        extract(epoch from clock_timestamp()-started_at) AS elapsed
        FROM public.wn_bounce_run WHERE owner_id=%s FOR UPDATE""",(uid,)).fetchone()
    if not row or data.get('token')!=str(row['token']):return dict(expired=True)
    pos=data.get('position')
    if type(pos)!=int or pos<0:raise ValueError('Bad offset')
    s=row['snapshot']
    if pos==row['position']:
        log=data.get('inputs')
        if not isinstance(log,str):raise ValueError('Missing inputs')
        if pos+len(log)//2>(float(row['elapsed'])+2)*HZ:return dict(retry=True)
        prev=s['credit']
        replay(s,log)
        grants=list(dict.fromkeys(s['grants']))
        s['grants']=[]
        fragments=s['fragments']
        s['fragments']=0
        db.execute("""UPDATE public.identities SET bounce_total=least(5000,bounce_total+%s),
           bounce_secret=bounce_secret OR %s,bounce_best=greatest(bounce_best,%s),
           gesture_fragments=least(5,gesture_fragments+%s) WHERE id=%s""",
           (s['credit']-prev,s['secret'],s['score'],fragments,uid))
        for key in grants:
            db.execute("""UPDATE public.identities SET gesture_awards=gesture_awards||
             jsonb_build_object(%s::text,to_char(now() AT TIME ZONE 'UTC','YYYY-MM-DD'))
             WHERE id=%s AND NOT (gesture_awards ? %s)""",(key,uid,key))
        if fragments:db.execute('SELECT public.wn_gesture_refresh(%s)',(uid,))
        row['position']+=len(log)//2
        db.execute('UPDATE public.wn_bounce_run SET position=%s,snapshot=%s WHERE owner_id=%s',
                   (row['position'],json.dumps(s),uid))
    elif pos>row['position']:return dict(expired=True)
    b=db.execute('SELECT bounce_total AS total,bounce_secret AS secret,gesture_awards AS awards,gesture_fragments AS fragments FROM public.identities WHERE id=%s',(uid,)).fetchone()
    return dict(position=row['position'],score=s['score'],**b)
