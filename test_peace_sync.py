import unittest
from copy import deepcopy
import peace_connector as p
import peace_sync as s
import test_peace_connector as fixtures

class SyncTests(unittest.TestCase):
    def setUp(self):
        t=fixtures.ConnectorTests();t.setUp();self.raw=t.r
        # Existing untagged project is allocated, and essay shares week 1.
        self.raw[10][76]=1
        self.raw[10][118]=1;self.raw[11][118]=139;self.raw[12][118]='P-ESS';self.raw[13][118]=110
        self.result=p.parse_scoresheet('12C',self.raw)
        self.weeks=s.build_weeks(self.result,16)
        self.data=self.weeks[0]
        self.current={'denominators':{k:str(v) for k,v in s.DEFAULTS.items()},'students':{}}
        for sid in self.result['known_ids']:
            self.current['students'][sid]={'name':'Test Student','key':sid,'marks':{f:'0.0' for f in s.DEFAULTS},'nonacademic':{f:'5' for f in s.NON_ACADEMIC}}
        self.current['students']['0013']['marks']['Classwork']='7'
        self.current['students']['0014']['marks']['Homework']='0.0'
        self.current['students']['0015']['marks']['Classwork']='7'
    def test_multiple_categories_and_denominators(self):
        self.assertEqual(self.data['allocated'],{'Homework','Project','Essay'})
        self.assertEqual(self.data['denominators']['Essay'],139)
        self.assertEqual(self.data['denominators']['Project'],60)
    def test_zero_blank_and_protected(self):
        expected, changes, warnings=s.plan_week(self.data,self.current)
        self.assertEqual(expected['students']['0013']['marks']['Classwork'],'0')
        self.assertEqual(expected['students']['0014']['marks']['Homework'],'0.0')
        self.assertEqual(expected['students']['0015'],self.current['students']['0015'])
        self.assertEqual(expected['students']['0016'],self.current['students']['0016'])
        self.assertTrue(any(c['kind']=='cleanup' for c in changes));self.assertTrue(warnings)
    def test_shared_denominator_conflict(self):
        self.current['students']['0015']['marks']['Project']='4'
        with self.assertRaisesRegex(RuntimeError,'protected'):s.plan_week(self.data,self.current)
    def test_blank_denominator_conflict(self):
        self.current['students']['0014']['marks']['Homework']='3'
        with self.assertRaisesRegex(RuntimeError,'blank-source'):s.plan_week(self.data,self.current)
    def test_blank_preserved_same_denominator(self):
        self.current['denominators']['Homework']='10';self.current['students']['0014']['marks']['Homework']='3'
        expected,_,_=s.plan_week(self.data,self.current)
        self.assertEqual(expected['students']['0014']['marks']['Homework'],'3')
    def test_empty_week_restores_defaults(self):
        d=self.weeks[15];self.current['denominators']['Classwork']='20'
        self.current['students']['0015']['marks']['Classwork']='0'
        expected,changes,_=s.plan_week(d,self.current)
        self.assertEqual(expected['denominators']['Classwork'],'8')
        self.assertEqual(expected['students']['0013']['nonacademic'][s.NON_ACADEMIC[0]],'0')
        self.assertEqual(expected['students']['0013']['marks']['Classwork'],'0')
    def test_untagged_assessment_with_scores_blocks(self):
        self.raw[10][76]=None
        with self.assertRaisesRegex(ValueError,'no week tag'):s.build_weeks(p.parse_scoresheet('12C',self.raw),16)
    def test_unknown_student_stops(self):
        self.current['students']['unknown']=deepcopy(self.current['students']['0013'])
        with self.assertRaisesRegex(RuntimeError,'Unexpected'):s.plan_week(self.data,self.current)
    def test_missing_student_stops(self):
        del self.current['students']['0013']
        with self.assertRaisesRegex(RuntimeError,'missing'):s.plan_week(self.data,self.current)
    def test_post_save_mismatch(self):
        expected,_,_=s.plan_week(self.data,self.current)
        changed=deepcopy(expected);changed['students']['0015']['marks']['Classwork']='0'
        with self.assertRaisesRegex(RuntimeError,'verification failed'):s.verify_state(changed,expected)
    def test_no_changes_when_already_correct(self):
        expected,_,_=s.plan_week(self.data,self.current)
        _,changes,_=s.plan_week(self.data,expected);self.assertFalse(changes)
    def test_week_scope_mismatch(self):
        with self.assertRaises(ValueError):s.build_weeks(self.result,17)
    def test_explicit_zero_overwrites_nonzero(self):
        self.current['students']['0013']['marks']['Homework']='4'
        expected,changes,_=s.plan_week(self.data,self.current)
        self.assertEqual(expected['students']['0013']['marks']['Homework'],'0')
        self.assertTrue(any(c['kind']=='score' and c['field']=='Homework' for c in changes))

if __name__=='__main__':unittest.main()
