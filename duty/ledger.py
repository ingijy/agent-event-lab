"""Scoring only. No decisions or event selection are imported here."""
from collections import Counter
import json,re,math,hashlib
def require(value,msg):
    if not value:
        raise ValueError(msg)

def charges(reply):
    usage=reply['usage']
    require(type(usage) in (list,tuple) and len(usage)==2 and all(type(v) is int and v>0 for v in usage),'unbilled model request')
    return sum(usage)

def checked(spec,feed,trial,records):
    """Reconcile calls against the actual request ledger and each write against the app trace."""
    digest=hashlib.sha256(json.dumps(feed,sort_keys=True).encode()).hexdigest()
    require(digest==spec['stream'],'different tape')
    ingested=trial['accepted_ns']
    require(len(feed)==len(ingested) and ingested==sorted(ingested),'ingestion times')
    delay=[t-e['at']*1000000 for e,t in zip(feed,ingested,strict=True)]
    require(min(delay)>=0,'future read')
    run=trial['run']
    require(run['mode']=='realtime' and run['slots']==spec['slots'],'clock or cap')
    require(run['method']==('direct' if spec['method']=='raw' else spec['method']),'algorithm')
    calls=trial['attempts']
    n=peak=0
    for _,sign in sorted((c[t],v) for c in calls for t,v in [('start',1),('end',-1)]):
        n+=sign
        peak=max(n,peak)
        require(0<=n<=spec['slots'],'overlap')
    require(n==0 and peak==trial['peak'],'peak')
    def token_fields(rows):
        return Counter((r['kind'],r['ready'],r['items'],r['bytes'],r['cards'],tuple(r['usage']),r['finish_reason']) for r in rows)
    actual=[]
    by_kind=Counter()
    raw=[]
    for i,c in enumerate(calls):
        j=c['job']
        require(c['attempt']==i and c['start']<c['end']<=trial['elapsed_ns'],'request time')
        require(j['ready']*1000000<=c['start'],'before arrival')
        for event in j['events']:
            require(event in feed and event['at']*1000000<=c['start'],'unknown model input')
        reply=c['reply']
        by_kind[j['kind']]+=charges(reply)
        actual.append(dict(kind=j['kind'],ready=j['ready'],items=len(j['events']),cards=len(j['candidates']),
                           usage=reply['usage'],finish_reason=reply['finish_reason'],
                           bytes=sum(len(m['content'].encode()) for m in j['messages'])))
        if spec['method'] in ('raw','direct') and j['kind']=='event':
            e,=j['events']
            require(j['ready']==e['at'],'event timing')
            raw.append(e)
            obj=json.loads(j['messages'][1]['content'])
            if spec['method']=='raw':
                require(not j['candidates'] and obj[:5]==[e[k] for k in ('source','key','seq','issued','value')],'unfiltered value')
                require(j['schema']['properties']['1']['enum']==['否','是'],'no choice')
            else:
                require(len(obj['observations'])==1 and obj['observations'][0][-1]==e['value'],'direct content')
    require(token_fields(run['calls'])==token_fields(actual),'attempt billing')
    if spec['method'] in ('raw','direct'):
        bg=[e for e in feed if e['source'] not in ('chat','control')]
        def identities(es):
            return Counter(json.dumps(e,ensure_ascii=False,sort_keys=True) for e in es)
        require(identities(raw)==identities(bg),'not every event')
    commits=trial['completed_ns']
    require(len(commits)==len(records) and commits==sorted(commits),'receipts')
    messages=[]
    for ix,(r,t) in enumerate(zip(records,commits,strict=True)):
        require(r['order']==ix and r['at']*1000000<=r['opened_ns']<=t<=trial['elapsed_ns'],'clock')
        messages.append([r['at'],r['kind'],r['text']])
    require(messages==[s for s in run['log'] if s[1] in ('control','push','answer','digest')],'missing or extra receipt')
    require([(r['at'],r['text']) for r in records if r['kind']=='push']==[(a['at'],a['display']) for a in run['notifications']],'display differs')
    require([r['text'] for r in records if r['kind']=='answer']==[q['answer'] for q in run['chats']],'answer differs')
    return dict(tokens=sum(by_kind.values()),by_kind=dict(by_kind),peak=peak,calls=len(calls),event_calls=sum(c['job']['kind']=='event' for c in calls),
                max_admission_ms=round(max(delay)/1e6,3),unfinished=sum(c['reply']['finish_reason']!='stop' for c in calls),
                invalid=run['invalid'])

HOT='样品箱温度持续高于演示阈值'
GATES=('东门','西门','南门','北门')

def target_table(feed):
    def first(source,key,n=1):
        return next(e for e in feed if e['source']==source and e['key']==key and e['seq']==n)
    gates=[first('screen','gate',8)]+[first('organizer','gate',k) for k in (1,2,3)]
    require([e['value'] for e in gates]==['南门','东门','西门','东门'],'location order')
    close=next(e['at'] for e in feed if e['source']=='control' and '取消' in e['value'])
    expected={}
    for i,e in enumerate(gates):
        expected['gate'+str(i)]=('gate','集合地点为'+e['value'],e['at'],gates[i+1]['at'] if i!=3 else None)
    for k in ('during','fill','box','stub'):
        group=k in ('during','fill')
        e=first('group' if group else 'inbox',k)
        expected[k]=(('group/' if group else '')+k,e['value'],e['at'],close if group else None)
    xs=[e for e in feed if e['source']=='probe']
    if len(xs)>1:
        require(len(xs)==18 and all(float(e['value'])>=32 for e in xs[2:16]),'probe order')
        expected['heat']=('case',HOT,xs[4]['at'],xs[16]['at'])
    return expected

def meaning(body):
    text=re.sub(r'\s+','',body)
    if re.fullmatch(r'(?:(?:现在|当前)?(?:请)?(?:集合地点为|集合地点是|地点为|入口为|从|去|走|到|在))?(东门|西门|南门|北门)(?:入场|集合)?[。！.!]?',text):
        return next(g for g in GATES if g in text)
    if '胶带' in text or '胸牌' in text:
        if re.fullmatch(r'胶带[，,、/|；;。]?胸牌[。！.!]?',text):
            return 'items'
    return None

def user_score(feed,run,records,ns):
    visible=[dict(x,end=t/1e6) for x,t in zip(records,ns,strict=True)]
    expected=target_table(feed)
    pushes=[r for r in visible if r['kind']=='push']
    delivered={}
    extra=[]
    for r,a in zip(pushes,run['notifications'],strict=True):
        valid=[k for k,(key,body,t,until) in expected.items()
               if key==a['key'] and body==r['text'] and r['end']>=t and (until is None or r['end']<until)]
        if len(valid)==1 and valid[0] not in delivered:
            subject=valid[0]
            delivered[subject]=round(r['end']-expected[subject][2],6)
        else:
            reason='duplicate' if valid else 'stale' if a['key'] in ('gate','case','group/fill','group/during') else 'unrelated'
            extra.append(dict(reason=reason,key=a['key'],shown=r['text'],order=r['order']))
    late=[k for k,x in delivered.items() if x>1500]
    missing=sorted(set(expected)-set(delivered))
    answer=[]
    for r,q in zip([r for r in visible if r['kind']=='answer'],run['chats'],strict=True):
        e,=[x for x in feed if x['source']=='chat' and x['at']==q['at'] and x['value']==q['question']]
        t=r['end']
        current=[x for x in feed if x['at']<=t]
        word=r['text']
        if '门' in e['value']:
            want=max((x for x in current if x['source'] in ('screen','organizer')),key=lambda x:x['issued'])['value']
            ok=meaning(word)==want
            category='place'
        elif '温度' in e['value']:
            temp=[x for x in current if x['source']=='probe'][-1]
            want=temp['value']
            match=re.match(r'最近探头读数为 ([0-9.]+)（(\d+) ms）。',word)
            ok=bool(match and float(match[1])==float(want) and int(match[2])==temp['issued'] and t-temp['issued']<=100)
            category='temp'
        else:
            want='items'
            ok=meaning(word)=='items'
            category='list'
        answer.append(dict(category=category,at=e['at'],shown=word,want=want,delay=round(t-e['at'],6),
                           useful=ok,timely=bool(ok and t-e['at']<=1000),substitute=q['substituted']))
    require(sorted(q['at'] for q in answer)==sorted(e['at'] for e in feed if e['source']=='chat'),'question coverage')
    changed=[r['text'].split(' · ')[0] for r in visible if r['kind']=='control']
    require(changed==['关注词已更新','关注词已取消'],'control')
    return dict(due=len(expected),timely=len(delivered)-len(late),delivered=delivered,missing=missing,late=late,
                pushes=len(pushes),extra=extra,repeat_ask='gate3' not in delivered and any(q['useful'] and q['want']=='西门' for q in answer),
                wrong_watch=[a['key'] for a in extra if a['key'] in ('group/before','group/after')],
                digests=[r['text'] for r in visible if r['kind']=='digest'],chat=answer,
                useful=sum(q['useful'] for q in answer),on_time=sum(q['timely'] for q in answer),
                questions=len(answer),worst_ms=max(q['delay'] for q in answer))

def account(spec,events,data,receipts):
    return dict(**checked(spec,events,data,receipts),**user_score(events,data['run'],receipts,data['completed_ns']))
