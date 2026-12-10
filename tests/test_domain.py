from unittest import TestCase
from app.domain.contracts import RECORDS,POLICY,DEMOS
from app.domain.engine import evaluate
from app.domain.workflow import apply

CTX={'actor':'demo-viewer','role':'viewer','generation':1,'revision':1}
QUERY=DEMOS[0][0]
PASS={'learner':'learner-7','version':1,'exercise':'ASL-01','exercise_version':1,'assessment':'class-53','score':92}

class PracticeTests(TestCase):
    def result(self,query=QUERY,rows=RECORDS):
        return evaluate(query,rows,POLICY,CTX)

    def test_live_change_recomputes_result(self):
        self.assertEqual([row['id'] for row in self.result()['items']],['ASL-01','ASL-02','ASL-04'])
        update=apply('record_assessment',PASS,RECORDS,POLICY,CTX)['changes'][0]
        self.assertEqual([row['id'] for row in self.result(rows=[*RECORDS[:4],update])['items']],['ASL-02','ASL-04'])

    def test_budget_keeps_contiguous_prefix(self):
        result=self.result(dict(QUERY,minutes=9))
        self.assertEqual([row['skill'] for row in result['items']],['flat'])
        self.assertEqual(result['minutes_used'],4)

    def test_non_goal_prerequisite_is_planned(self):
        result=self.result(dict(QUERY,goals=['hook'],minutes=10))
        self.assertEqual([row['skill'] for row in result['items']],['flat','hook'])
        self.assertEqual(result['covered_goals'],['hook'])

    def test_wrong_side_is_not_suggested(self):
        query=dict(QUERY,goals=['thumb'])
        self.assertEqual(self.result(query)['items'],[])
        change=apply('change_preference',{'learner':'learner-7','version':1,'side':'right','request':'side-8'},RECORDS,POLICY,CTX)['changes'][0]
        self.assertEqual(self.result(query,[*RECORDS[:4],change])['items'][0]['id'],'ASL-03')

    def test_failed_attempt_preserves_prerequisites(self):
        updated=apply('record_assessment',dict(PASS,score=79),RECORDS,POLICY,CTX)['changes'][0]
        self.assertNotIn('flat',updated['mastered'])
        self.assertEqual(self.result(rows=[*RECORDS[:4],updated])['items'][0]['id'],'ASL-01')

    def test_cannot_assess_unmet_prerequisites(self):
        with self.assertRaises(ValueError):
            apply('record_assessment',dict(PASS,exercise='ASL-04'),RECORDS,POLICY,CTX)

    def test_stale_assessment_and_duplicate_receipt(self):
        updated=apply('record_assessment',PASS,RECORDS,POLICY,CTX)['changes'][0]
        state=[*RECORDS[:4],updated]
        for payload in (PASS,dict(PASS,version=2),dict(PASS,version=2,exercise_version=0)):
            with self.assertRaises(ValueError):
                apply('record_assessment',payload,state,POLICY,CTX)

    def test_dirty_side_and_duration(self):
        broken=dict(RECORDS[4],side='up')
        self.assertEqual(self.result(rows=[*RECORDS[:4],broken])['status'],'learner-needs-review')
        with self.assertRaises(ValueError):
            self.result(dict(QUERY,minutes=True))

    def test_invalid_exercise_does_not_poison_catalog(self):
        broken=dict(RECORDS[0],minutes=-1)
        result=self.result(rows=[broken,*RECORDS[1:]])
        self.assertEqual(result['ignored_exercises'],1)
        self.assertEqual(result['items'],[])
