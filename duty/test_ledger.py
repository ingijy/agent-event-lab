"""Deliberately damage copies of trial records in memory. No file is modified."""
import unittest, sys
from pathlib import Path
from copy import deepcopy


if __name__ == '__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from ledger import account, user_score, meaning
from review import HERE, feed, lines, FOLDERS
from detail import list_class

class Receipts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d=HERE/'evidence'/FOLDERS[1]
        rows=lines(d/'trials.jsonl')
        logs=lines(d/'display.jsonl')
        cls.saved={}
        for m in ('raw','rule_first'):
            run,=[x for x in rows if x['spec']['scene']=='sparse' and x['spec']['method']==m]
            cls.saved[m]=[run['spec'],feed('sparse'),run['data'],[x for x in logs if x['n']==run['n']]]
    def setUp(self):
        self.spec,self.feed,self.data,self.received=deepcopy(self.saved['raw'])
    def score(self):
        return account(self.spec,self.feed,self.data,self.received)
    def test_control(self):
        x=self.score()
        self.assertEqual((x['tokens'],x['event_calls'],x['timely'],x['pushes']),(1657,13,8,12))
        r=account(*deepcopy(self.saved['rule_first']))
        self.assertEqual((r['due'],r['pushes'],r['missing'],[v['key'] for v in r['extra']]),(8,8,['fill'],['group/thanks']))
    def test_missing_receipt(self):
        self.received.pop()
        with self.assertRaisesRegex(ValueError,'receipts'):self.score()
    def test_forged_receipt(self):
        next(z for z in self.received if z['kind']=='push')['text']='集合地点为西门'
        with self.assertRaisesRegex(ValueError,'missing or extra'):self.score()
    def test_reordered_clock(self):
        self.data['completed_ns'][0]=0
        with self.assertRaisesRegex(ValueError,'clock'):self.score()
    def test_early_read(self):
        self.data['accepted_ns'][0]=-1
        with self.assertRaisesRegex(ValueError,'future read'):self.score()
    def test_unbilled_attempt(self):
        self.data['attempts'][0]['reply']['usage'][0]=None
        with self.assertRaisesRegex(ValueError,'unbilled'):self.score()
    def test_disagreeing_ledger(self):
        self.data['attempts'][0]['reply']['usage'][0]+=1
        with self.assertRaisesRegex(ValueError,'attempt billing'):self.score()
    def test_changed_input(self):
        self.feed[0]['value']='北门'
        with self.assertRaisesRegex(ValueError,'different tape'):self.score()
    def test_filtered_vote(self):
        a=self.data['attempts'][0]['job']
        a['candidates']=[{'display':'事先给了一个候选'}]
        with self.assertRaisesRegex(ValueError,'unfiltered'):self.score()
    def test_omitted_background_even_when_bills_agree(self):
        self.data['attempts'].pop(0)
        self.data['run']['calls'].pop(0)
        for i,a in enumerate(self.data['attempts']):a['attempt']=i
        with self.assertRaisesRegex(ValueError,'not every event'):self.score()
    def test_concurrency(self):
        u,v=self.data['attempts'][:2]
        u['end']=v['start']+1
        with self.assertRaisesRegex(ValueError,'overlap'):self.score()
    def switched(self,target,new_at=None,change_key=False):
        spec,e,data,receipts=deepcopy(self.saved['rule_first'])
        r=next(x for x in receipts if x['text']==target and x['kind']=='push')
        n=r['order']
        if new_at is not None:data['completed_ns'][n]=new_at
        if change_key:
            next(x for x in data['run']['notifications'] if x['display']==target)['key']='group/other'
        return user_score(e,data['run'],receipts,data['completed_ns'])
    def test_deadline(self):
        on=self.switched('集合地点为南门',1500*10**6)
        late=self.switched('集合地点为南门',1500*10**6+1000)
        self.assertEqual(on['late'],[])
        self.assertEqual(late['late'],['gate0'])
    def test_superseded_before_timeout(self):
        # Unit-level time injection. A stale push cannot be credited at a revision boundary.
        x=self.switched('集合地点为西门',10200*10**6)
        self.assertIn('gate2',x['missing'])
        self.assertEqual(x['extra'][-1]['reason'],'stale')
    def test_message_identity(self):
        x=self.switched('请帮返修台拿一卷黄胶带。',change_key=True)
        self.assertIn('during',x['missing'])
        self.assertEqual(len(x['extra']),2)
    def test_equal_meaning_and_review_needed(self):
        self.assertEqual(meaning('当前从东门入场。'),meaning('去东门'))
        self.assertEqual(meaning('胶带 / 胸牌'),'items')
        self.assertIsNone(meaning('胸牌、胶带'))
        with self.assertRaisesRegex(ValueError,'review new'):
            list_class(dict(shown='胶带排在胸牌前面',substitute=False,useful=False))

def regress():
    result=unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(Receipts).run(result)
    if not result.wasSuccessful() or result.testsRun!=15:raise AssertionError(result.failures+result.errors)
    return result.testsRun

if __name__=='__main__':
    unittest.main()
