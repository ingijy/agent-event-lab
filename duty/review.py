"""Read a minimal plan and per-call, per-write records without machine or account logs."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import hashlib
import json

from ledger import account, charges, require


HERE = Path(__file__).resolve().parent
FOLDERS = {1: 's1-v2', 2: 's2-v1'}
MODES = ('raw', 'rule_first', 'direct', 'batch')
SCENES = ('sparse', 'burst', 'retry', 'priority')
OPTIONS = ('own_turn', 'excerpt')
MODELS = {
    'llama3.1:8b': '46e0c10c039e019119339687c3c1757cc81b9da49709a3b3924863ba87ca666e',
    'llama3.2:latest': 'a80c4f17acd55265feec403c7aef86be0c25983ab279d83f3bcd3abbcb5b8b72',
}


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load(p):
    return json.loads(p.read_bytes())


def lines(p):
    return [json.loads(b) for b in p.read_bytes().splitlines()]


def feed(scene):
    require(scene in SCENES, 'unknown schedule')
    return lines(HERE / 'input' / scene / 'stream.jsonl')


# The original checks for the two live runs are kept separate from the paired schedules.
def interactive(spec,raw,msgs,app):
    feed=raw['live']
    require(spec['scene']=='interactive' and len(feed)==14 and app['ingress']['complete']
            and app['ingress']['accepted']==app['ingress']['consumed']==14 and not app['ingress']['rejected'],'live flow')
    require([x['source'] for x in feed]==['screen','group','chat','control','group','group','organizer','probe','chat','control','group','chat','group','chat'],'live lanes')
    require([m['text'] for m in msgs if m['kind']=='control']==
            ['关注词已更新 · 请关注群里关于讲解台的请求','关注词已取消 · 取消群聊关注'],'observed controls')
    require(feed[1]['value']==feed[4]['value']==feed[10]['value'],'same text')
    require([a['key'] for a in app['notifications'] if a['key'].startswith('group/')]==['group/desk-2'],'changed behavior')
    clocked=[(m['kind'],m['text'],ns) for m,ns in zip(msgs,raw['completed_ns'],strict=True)]
    first=next(t for k,s,t in clocked if k=='answer')
    note=next(t for k,s,t in clocked if k=='push' and s==feed[4]['value'])
    require(first<=raw['accepted_ns'][3] and note<=raw['accepted_ns'][9],'interaction order')
    require(len(app['chats'])==4 and len(raw['attempts'])==len(app['calls'])==2,'trial structure')
    require([x['text'] for x in msgs if x['kind']=='answer']==[x['answer'] for x in app['chats']],'chat receipts')
    require([(x['text'],x['at']) for x in msgs if x['kind']=='push']==[(x['display'],x['at']) for x in app['notifications']],'live notifications')
    spoken={m['question']:m['answer'] for m in app['chats']}
    require(len([q for q in app['chats'] if q['answer']=='集合地点为北门。'])==2,'real-time gate')
    return dict(inputs=len(feed),watch_pushes=1,before=feed[1]['at'],enable=feed[3]['at'],inside=feed[4]['at'],
                revoke=feed[9]['at'],after=feed[10]['at'],notes=spoken,controls=2,accepted=app['ingress']['accepted'],
                peak=raw['peak'],turns=len(app['chats']),tokens=sum(charges(c['reply']) for c in raw['attempts']))


def settings(plan, slot, option):
    model = 'llama3.2:latest' if option == 3 else 'llama3.1:8b'
    require(plan['model'] == model and plan['weights'] == MODELS[model], 'different model')
    require((plan['slots'], plan['context'], plan['temperature'], plan['output_cap'],
             plan['window_ms'], plan['local_facts'], plan['structured_events'])
            == (slot, 4096, 0, 256, 400, True, True), 'different settings')
    require(plan['version'] == '1aa7505ccaaabd876ec195be81a909413d02d87a', 'package version')
    require(plan['wheel'] == '24ac967cee26458131d7a08edd62805bb19486121aad35d4d831f8f2182ce19e',
            'distribution identity')
    methods = OPTIONS if option else MODES
    wanted = [(s, m) for s in SCENES for m in methods] if option != 3 else []
    if option in (1, 3):
        wanted.append(('interactive', 'excerpt'))
    actual = [(row['scene'], row.get('option', row['method'])) for row in plan['order']]
    require(Counter(actual) == Counter(wanted), 'missing or repeated trial')


def receipts(spec, data, msgs, n):
    app = data['run']
    require(app['slots'] == spec['slots'] and app['mode'] == 'realtime' and
            app['window'] == 400 and app['invalid'] == 0, 'mode, slot or invalid vote')
    ticks = data['completed_ns']
    require(len(ticks) == len(msgs) and ticks == sorted(ticks), 'receipt count/order')
    for index, (msg, ns) in enumerate(zip(msgs, ticks, strict=True)):
        require((msg['n'], msg['order']) == (n, index) and
                msg['at'] * 1_000_000 <= msg['opened_ns'] <= ns <= data['elapsed_ns'], 'write time')
    kinds = ('push', 'control', 'answer', 'digest', 'preview')
    require([[m['at'], m['kind'], m['text']] for m in msgs] ==
            [s for s in app['log'] if s[1] in kinds], 'missing or changed receipt')
    require([(m['at'], m['text']) for m in msgs if m['kind'] in ('preview', 'digest')] ==
            [(s['at'], s['text']) for s in app['digests']], 'summary record')
    current = 'preview' if spec.get('option') == 'excerpt' else 'digest'
    require(all(m['kind'] == current for m in msgs if m['kind'] in ('preview', 'digest')),
            'different passive channel')


def attempts(spec, data, events):
    times = data['accepted_ns']
    require(len(times) == len(events) and times == sorted(times) and
            all(e['at'] * 1_000_000 <= t <= data['elapsed_ns']
                for e, t in zip(events, times, strict=True)), 'admission')
    calls = data['attempts']
    require(len(calls) == len(data['run']['calls']) <= 96, 'attempt count')
    paid = 0
    for i, req in enumerate(calls):
        job, reply = req['job'], req['reply']
        require(req['attempt'] == i and job['ready'] * 1_000_000 <= req['start'] <
                req['end'] <= data['elapsed_ns'], 'call time')
        require(all(any(x == event and admit <= req['start']
                        for x, admit in zip(events, times, strict=True))
                    for event in job['events']), 'event not yet admitted')
        require(reply['finish_reason'] == 'stop', 'unfinished call')
        if 'option' in spec:
            require(spec['method'] == 'rule_first', 'different notification method')
            if job['kind'] == 'chat':
                require(len(job['messages']) == 2 and
                        job['messages'][1]['content'] == job['events'][0]['value'], 'chat isolation')
            else:
                require(spec['option'] == 'own_turn' and job['kind'] == 'digest', 'unexpected call')
        paid += charges(reply)
    require(Counter(tuple(c['reply']['usage']) for c in calls) ==
            Counter(tuple(c['usage']) for c in data['run']['calls']), 'usage records')
    active = peak = 0
    for _, change in sorted((a[k], v) for a in calls for k, v in [('start', 1), ('end', -1)]):
        active += change
        peak = max(peak, active)
        require(0 <= active <= spec['slots'], 'overlap')
    require(active == 0 and peak == data['peak'], 'peak')
    return len(calls), paid


def score(spec, events, data, msgs):
    if spec.get('option') == 'excerpt':
        for doc in data['run']['digests']:
            require(doc['route'] == 'preview' and len(doc['samples']) <= 8 and
                    doc['omitted'] == doc['size'] - len(doc['samples']) >= 0, 'preview count')
            for y in doc['samples']:
                require(any((y['key'], y['seq'], y['issued']) == (e['key'], e['seq'], e['issued'])
                            and e['source'] == 'group' and y['quote'] == '「' + e['value'] + '」'
                            and y['quote'] in doc['text'] and e['at'] <= doc['at']
                            for e in events), 'unattributed preview')
        # The historical checker expects one passive channel. Alias it in copies only.
        data, msgs = deepcopy(data), deepcopy(msgs)
        for msg in msgs:
            if msg['kind'] == 'preview':
                msg['kind'] = 'digest'
        for entry in data['run']['log']:
            if entry[1] == 'preview':
                entry[1] = 'digest'
    return account(spec, events, data, msgs)


def session(directory, slot, option=None):
    plan = load(directory / 'plan.json')
    settings(plan, slot, option)
    messages, rows = lines(directory / 'display.jsonl'), lines(directory / 'trials.jsonl')
    count, cost = 1, charges({'usage': plan['warmup_usage']})
    runs, offset, live = [], 0, None
    for n, (spec, row) in enumerate(zip(plan['order'], rows, strict=True)):
        require(spec == row['spec'] and spec['slots'] == slot and row['n'] == n, 'plan/order')
        data = row['data']
        observed = messages[offset:offset + len(data['completed_ns'])]
        receipts(spec, data, observed, n)
        offset += len(observed)
        events = data['live'] if spec['scene'] == 'interactive' else feed(spec['scene'])
        length, paid = attempts(spec, data, events)
        count += length
        cost += paid
        if spec['scene'] == 'interactive':
            require(n == len(rows) - 1 and live is None, 'unexpected interactive trial')
            live = interactive(spec, data, observed, data['run'])
            require(live['tokens'] == paid, 'live bill')
        else:
            value = score(spec, events, data, observed)
            require(value['tokens'] == paid, 'run bill')
            runs.append(dict(**spec, n=n, measure=value))
    require(offset == len(messages), 'orphan receipt')
    require((count, cost) == (plan['requests_with_warmup'], plan['tokens_with_warmup']), 'closing bill')
    return dict(runs=runs, live=live, model=plan['model'])


def read():
    return {s: session(HERE / 'evidence' / name, s) for s, name in FOLDERS.items()}


def audit(option):
    return session(HERE / 'options' / ('b%d-v1' % option), 2 if option == 2 else 1, option)
