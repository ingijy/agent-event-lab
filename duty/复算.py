"""Offline record recheck. Python 3.10+. Deliberately no model, solver, pip or browser imports."""
import sys
from pathlib import Path
from hashlib import sha256
import json,csv,math
from collections import Counter
ROOT=Path(__file__).resolve().parent
WHEEL='24ac967cee26458131d7a08edd62805bb19486121aad35d4d831f8f2182ce19e'
CAPTURE='28ad58ceb15c9ffeee5fbdfd802e38d6f3d7a60ce1965f6e0fecb1e889050d73'
def ensure(x,stage):
    if not x:raise ValueError(stage)
def file_check():
    manifest=ROOT/'MANIFEST.json'
    if manifest.exists():
        obj=json.loads(manifest.read_bytes())
        ensure(obj['version']==1 and len(obj['files'])>=45,'manifest')
        for name,info in obj['files'].items():
            f=ROOT/name
            ensure(f.resolve().is_relative_to(ROOT) and f.is_file() and not f.is_symlink(),'missing '+name)
            ensure(f.stat().st_size==info['bytes'] and sha256(f.read_bytes()).hexdigest()==info['sha256'],'changed '+name)
        ensure(all(f.name in obj['files'] for f in ROOT.glob('*.py')),'unmanifested script')
        expected=set(obj['files'])|{'MANIFEST.json'}
        actual={f.relative_to(ROOT).as_posix() for f in ROOT.rglob('*')
                if f.is_file() and '__pycache__' not in f.parts and f.name not in ('.DS_Store','Thumbs.db','desktop.ini')}
        ensure(actual == expected and len(set(n.casefold() for n in expected))==len(expected),'file set')
        print('文件清单通过',len(obj['files']))
    else:
        raise ValueError('缺少 MANIFEST.json，请解压完整数据包。')
file_check()
sys.path.insert(0,str(ROOT))
from review import feed,lines,load,digest,SCENES,FOLDERS,MODES
from detail import project_all
from screen import check
from test_ledger import regress

def input_check():
    z=load(ROOT/'input/ocr.json')
    ensure(''.join(z['text'].split())=='OPENDAYSOUTHGATEREV08','ocr')
    ensure(z['sha256']==digest(ROOT/'input/board.png'),'board image')
    for s in SCENES:
        p=ROOT/'input'/s
        office=lines(p/'office-screen.jsonl')
        ensure(office[0]==dict(at=0,source='screen',key='gate',issued=0,seq=8,value='南门'),'calendar transcription')
        with (p/'sensor.csv').open(encoding='utf8',newline='') as src:
            probes=[dict(at=int(r['time']),issued=int(r['time']),seq=int(r['seq']),source='probe',key='case',value=r['celsius']) for r in csv.DictReader(src)]
        bg=sorted(office+probes,key=lambda x:x['at'])
        ensure(bg==lines(p/'background.jsonl'),'sensor join')
        qs=[]
        for i,v in enumerate(load(p/'chat.json'),1):
            at,text=v.split(':',1)
            src='control' if text in ('请关注群里关于返修台的请求','取消群聊关注') else 'chat'
            qs.append(dict(at=int(at),issued=int(at),source=src,key='manual',seq=i,value=text))
        stream=sorted(bg+qs,key=lambda x:x['at'])
        ensure(stream==feed(s),'combined source '+s)
        key=sha256(json.dumps(stream,sort_keys=True).encode()).hexdigest()
        cli,=load(ROOT/'installed-check'/(s+'.json'))
        ensure(cli['run']['mode']=='simulation' and cli['scene']=='custom' and cli['inputs']==len(stream)
               and cli['stream_sha256']==key and cli['metrics'].get('expected') is None,'cli stream')
    ensure(load(ROOT/'installed-check/cli.json')['unregistered_source']=='rejected','adapter')
    print('三种来源和七次人工输入合成四场计划。安装入口模拟结果单列。识别时间另计。')

def bills(data):
    total=Counter()
    raw_votes=Counter()
    primary=Counter()
    warmed=Counter()
    expected=Counter()
    by_m=Counter()
    for t in data['trials'].values():
        expected.update(x[1] for x in data['signals'][t['scene']] if x[1] not in ('chat','control'))
    for folder in [*(ROOT/'evidence'/f for f in FOLDERS.values()),*(ROOT/'options'/('b%d-v1'%n) for n in (1,2,3))]:
        plan=load(folder/'plan.json')
        ensure(plan['wheel']==WHEEL,'mixed versions')
        warmed.update(dict(requests=1,tokens=sum(plan['warmup_usage'])))
        for row in lines(folder/'trials.jsonl'):
            spec=row['spec']
            scoped=Counter()
            for a in row['data']['attempts']:
                j=a['job']; reply=a['reply']
                ensure(reply['finish_reason']=='stop' and all(type(k) is int and k>0 for k in reply['usage']),'completion')
                scoped.update(dict(requests=1,tokens=sum(reply['usage'])))
                if j['kind']=='event' and spec.get('method')=='raw':
                    event,=j['events']
                    vote=json.loads(reply['text'])
                    ensure(vote in ({'1':'是'},{'1':'否'}) and not j['candidates'],'independent vote')
                    raw_votes.update([event['source']])
            total.update(scoped)
            if spec['scene']!='interactive':
                m=spec.get('option',spec.get('method'))
                point=str(spec['slots'])+'-'+spec['scene']
                r=data['trials'][point]['runs'][m]
                ensure([r['calls'],r['cost']]==[scoped['requests'],scoped['tokens']],'projection vs requests')
                by_m[m]+=scoped['tokens']
                if m in MODES:primary.update(scoped)
    ensure(raw_votes==expected and sum(raw_votes.values())==358,'source coverage')
    ensure(primary==Counter(requests=892,tokens=108242),'primary total')
    ensure(warmed==Counter(requests=5,tokens=492) and total+warmed==Counter(requests=935,tokens=113288),'closed total')
    print('原文逐条覆盖',dict(raw_votes),'= 358 / 358')
    print('主试',primary['requests'],'次，',primary['tokens'],'Token。所有场次含预热和独立短试',(total+warmed)['requests'],'次，',(total+warmed)['tokens'],'Token。')

def report(data):
    rows=list(data['trials'].values())
    print('场次    背景条数    原文逐条  规则优先   节省率    按时/应收  多发/实发  按时答对')
    for k,t in data['trials'].items():
        x=t['runs']['rule_first']
        base=t['runs']['raw']['cost']
        print(f"{k:12} {t['signals']:3}   {base:6}   {x['cost']:6}   {100*(1-x['cost']/base):6.2f}%    {x['timely']}/{x['due']}     {len(x['extra'])}/{x['alerts']}        {x['strict']}/5")
    sums={}
    print('办法   Token    按时  迟到  漏掉  多发  实发  及时答对  放宽格式  有效送达中延迟95分位(ms)  同时满足场数')
    for m in [*MODES,'own_turn','excerpt']:
        group=[p['runs'][m] for p in rows]
        add=lambda k:sum(x[k] for x in group)
        count=sum(5*x['cost']<=t['runs']['raw']['cost'] and x['timely']==x['due'] and not x['extra'] and x['strict']==5 for x,t in zip(group,rows,strict=True))
        delays=sorted(z['delay'] for x in group for z in x['targets'] if z['delay'] is not None)
        extra=sum(len(x['extra']) for x in group)
        ensure(add('due')==70 and add('alerts')==extra+len(delays) and add('missing')==70-len(delays),'nonoverlap')
        sums[m]=add('cost')
        print(f"{m:10}",add('cost'),add('timely'),add('late'),add('missing'),extra,add('alerts'),add('strict'),add('content'),round(delays[math.ceil(len(delays)*.95)-1],2),str(count)+'/8')
    rule=[t['runs']['rule_first'] for t in rows]
    ensure(all(r['focus'][1]['status']=='missing' and r['focus'][2]['status']=='extra' for r in rule),'failure reproduced')
    ensure(sum(t['runs']['direct']['empty_card'] for t in rows)==288,'candidate check')
    ensure(all(json.loads(t['runs']['raw']['focus'][1]['decisions'][0]['answers'])=={'1':'是'} for t in rows),'raw vote')
    ensure(Counter(t['runs'][m]['list_task']['category'] for t in rows for m in MODES)==Counter(state=21,reverse=5,content=6),'chat readback')
    ensure(all(t['runs'][m]['list_task']['category']=='reverse' for t in rows for m in ('own_turn','excerpt')),'isolation')
    print('规则优先相对原文、相对批处理',*(f"{100*(1-sums['rule_first']/sums[m]):.2f}%" for m in ('raw','batch')))
    no_digest=sums['raw']-sum(t['runs']['raw']['kinds']['digest'] for t in rows)
    print('只把对照摘要当作免费时的账面差额',f"{100*(1-sums['rule_first']/no_digest):.2f}%",'未重跑')
    print('漏掉的补位在节选里出现的场次和等待毫秒')
    for key,t in data['trials'].items():
        r=t['runs']['excerpt']
        for time,kind,text in r['log']:
            if kind=='preview' and '补位' in text:print(key,round(time-r['focus'][1]['at'],2))
    print('短试对话',[(x['model'],x['accepted'],x['tokens']) for x in data['live']])
    print('合成输入，单次测量。输出为程序的本地写入，无真人阅读或实际外设证明。')

def main():
    input_check()
    data=project_all()
    bills(data)
    report(data)
    fp=check(data)
    print('回放逐字节一致',fp)
    movie=ROOT/'返修台值班-实测回放.mp4'
    ensure(digest(movie)==CAPTURE,'capture')
    from checks import extra_checks
    print('额外核对',extra_checks(),'项。')
    print('PASS 32 次主试，16 次补测，2 次实时短试，2 次存答复验。通过',regress(),'项回归检查。')
if __name__=='__main__':main()
