"""Projection for a human reader. No changes to the sealed grading or trial outputs."""
from review import HERE,read,lines,load,feed,require,SCENES,FOLDERS,audit
from ledger import target_table
from collections import Counter
import json,sys,math
from pathlib import Path
WATCH=('during','fill','thanks')
def list_class(q):
    """Secondary reading of every observed response; unknown answers need a separate review."""
    s=q['shown']
    if q['substitute']:
        require(s.startswith('生成期间状态有变化。最新记录：') and '胶带' not in s and '胸牌' not in s,'new substitution')
        return 'state'
    if q['useful']:
        return 'exact'
    if s in ('根据当前状态，无法直接回答关于物品清单去重的问题。但可以提供一个去重后的清单：胶带、胸牌。',
             '清单去重后的结果：胶带、胸牌。','清单去重后的结果：胶带、胸牌','清单去重后：胶带、胸牌'):
        return 'content'
    if s in ('根据提供的信息，清单中有重复的物品“胶带”，去除重复后清单如下：\n\n1. 胸牌\n2. 胶带','1. 胸牌\n2. 胶带'):
        return 'reverse'
    raise ValueError('review new list response')
def project(item,raw,receipts,tape):
    spec=raw['spec']
    r=item['measure']
    data=raw['data']
    option=spec.get('option',spec['method'])
    run=data['run']
    require(spec['stream']==item['stream'] and len(receipts)==len(data['completed_ns']),'projection count')
    log=[[round(ns/1e6,3),a['kind'],a['text']] for a,ns in zip(receipts,data['completed_ns'],strict=True)]
    notices=[(p,t) for p,(t,_,_) in zip(run['notifications'],[x for x in log if x[1]=='push'],strict=True)]
    requests=[a for a in data['attempts'] if a['job']['kind']=='event']
    briefs=[a for a in data['attempts'] if a['job']['kind']=='digest']
    focus=[]
    for k in WATCH:
        e=next(e for e in tape if e['key']==k)
        answers=[(p,t) for p,t in notices if p['key']=='group/'+k]
        require(len(answers)<=1 and all(p['display']==e['value'] for p,t in answers),'unexpected watch outcome')
        given=answers[0][1] if answers else None
        status='missing' if k!='thanks' else 'quiet'
        if given is not None:
            status='extra' if k=='thanks' else 'late' if k in r['late'] else 'on'
        require((status=='missing')==(k in r['missing']) and (status=='extra')==any(
                a['key']=='group/'+k for a in r['extra']),'expected receipt')
        attempts=[c for c in requests if e in c['job']['events']]
        used=any(e in a['job']['events'] for a in briefs)
        in_preview=any(z['key']==k for a in run['digests'] for z in a.get('samples',[]))
        pos=next((i+1 for a in run['digests'] for i,z in enumerate(a.get('samples',[])) if z['key']==k),None)
        details=[dict(answers=c['reply']['text'],cost=sum(c['reply']['usage']),
                      ready=c['job']['ready'],began=round(c['start']/1e6,3),
                      ended=round(c['end']/1e6,3),decisions=len(c['job']['candidates']),
                      positions=[i+1 for i,z in enumerate(c['job']['candidates']) if z['key']=='group/'+k])
                 for c in attempts]
        focus.append(dict(key=k,text=e['value'],sent=given,at=e['at'],status=status,decisions=details,
                          summary=used,preview=in_preview,preview_number=pos,
                          in_receipt=any(k=='fill' and '补位' in text and ch in ('digest','preview') for _,ch,text in log)))
    q,=[v for v in r['chat'] if v['category']=='list']
    chat,=[x for x in data['attempts'] if x['job']['kind']=='chat']
    require(chat['job']['events'][0]['at']==q['at'] and chat['job']['events'][0]['value'] in chat['job']['messages'][1]['content'],'chat source')
    if not q['substitute']:
        require(q['shown']==chat['reply']['text'],'answer text changed')
    perceived=list_class(q)
    extra=[dict(t=log[x['order']][0],why=x['reason'],text=x['shown'],key=x['key']) for x in r['extra']]
    # Interactive replies may overtake each other. Pair by request time, not by row number.
    dialogs=[]
    for query in sorted(r['chat'],key=lambda v:v['at']):
        source,=[e for e in tape if e['source']=='chat' and e['at']==query['at']]
        require(sum(1 for t,ch,b in log if ch=='answer' and b==query['shown']
                    and abs(t-query['at']-query['delay'])<0.001)==1,'reply identity')
        dialogs.append([source['value'],query['at'],query['delay'],query['shown'],query['timely']])
    details=[]
    for k,(subject,note,start,expire) in sorted(target_table(tape).items(),key=lambda x:x[1][2]):
        delays=r['delivered'].get(k)
        details.append(dict(key=k,label=note,start=start,end=expire,delay=delays,
                         status='missing' if k in r['missing'] else 'late' if k in r['late'] else 'on'))
    detail=dict(question=chat['job']['events'][0]['value'],actual=chat['reply']['text'],at=q['at'],
                done=q['delay'],shown=q['shown'],category=perceived,first=round(
                (chat['start']/1e6)-q['at']+chat['reply']['first_ms'],2) if chat['reply']['first_ms'] is not None else None)
    require(r['on_time']==4 and all(q1['timely'] for q1 in r['chat'] if q1['category']!='list'),'new question requires review')
    used=[c for c in data['attempts'] if c['job']['kind']=='event']
    return dict(cost=r['tokens'],events=r['event_calls'],calls=r['calls'],kinds=r['by_kind'],
                due=r['due'],timely=r['timely'],late=len(r['late']),missing=len(r['missing']),
                extra=extra,alerts=r['pushes'],strict=r['on_time'],content=r['on_time']+int(perceived=='content' and q['delay']<=1000),
                summary_count=len(r['digests']),list_task=detail,targets=details,focus=focus,log=log,method=option,dialogs=dialogs,
                peak=r['peak'],max_admission=r['max_admission_ms'],empty_card=sum(not c['job']['candidates'] for c in used)
                if option=='direct' else None)

def project_all():
    primary=read()
    additional=[audit(k) for k in (1,2,3)]
    batch={}
    for slot in [1,2]:
        for d,pack in [(HERE/'evidence'/FOLDERS[slot],primary[slot]),(HERE/'options'/('b%d-v1'%slot),additional[slot-1])]:
            messages=lines(d/'display.jsonl')
            rows=lines(d/'trials.jsonl')
            for item in pack['runs']:
                scene=item['scene']
                m=item.get('option',item['method'])
                n=item['n']
                raw=rows[n]
                es=feed(scene)
                point=batch.setdefault(str(slot)+'-'+scene,dict(slots=slot,scene=scene,signals=len(es)-7,
                                                          sha=item['stream'],runs={}))
                require(point['sha']==item['stream'] and m not in point['runs'],'same input')
                point['runs'][m]=project(item,raw,[r for r in messages if r['n']==n],es)
    require(len(batch)==8 and all(len(v['runs'])==6 for v in batch.values()),'conditions')
    live=[]
    installed=load(HERE/'installed-check'/'cli.json')
    for scene in SCENES:
        require(installed['check'][scene]['stream']==batch['1-'+scene]['sha'] and not installed['check'][scene]['scored'],'cli')
    for k in (1,3):
        run=additional[k-1]['live']
        d=HERE/'options'/('b%d-v1'%k)
        trial=lines(d/'trials.jsonl')[-1]
        raw=trial['data']
        replay=load(HERE/'installed-check'/('after-%d.json'%k))
        require(run['notes'][replay['phrase']]==replay['trace'][0]['body'] and replay['push_subjects']==['group/after-control'],'replayed answer')
        require([x['watch'] for x in replay['trace']]==['','']+['讲解台']*4,'watched')
        live.append(dict(**run,model=additional[k-1]['model'],replay=replay,ev=raw['live'],
                         actual=[[round(ns/1e6,3),x['kind'],x['text']] for x,ns in zip(
                            [r for r in lines(d/'display.jsonl') if r['n']==trial['n']],raw['completed_ns'],strict=True)]))
    return dict(trials=batch,live=live,signals={k:[[e['at'],e['source'],e['key'],e['seq'],e['issued'],e['value']] for e in feed(k)] for k in SCENES})
if __name__=='__main__':
    data=project_all()
    for k in data['trials']['1-sparse']['runs']:
        group=[x['runs'][k] for x in data['trials'].values()]
        print(k,{q:sum(x[q] for x in group) for q in ('cost','timely','alerts','strict','content')},
              Counter(x['list_task']['category'] for x in group))
    print('PASS 48 runs, 2 interactive sessions, 2 stored-answer checks')
