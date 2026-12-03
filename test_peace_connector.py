import unittest
import peace_connector as p

class ConnectorTests(unittest.TestCase):
    def setUp(self):
        self.r = [[None]*178 for _ in range(18)]
        for i,v in [(0,'12C'),(1,'Information Technology'),(3,'2026/27'),(4,1)]: self.r[i][9]=v
        self.r[12][:10]=p.HEADERS
        self.r[10][10]=1;self.r[11][10]=10;self.r[12][10]='HW'
        self.r[11][76]=60;self.r[12][76]='PW'
        for i,active,assigned,mark in [(13,'Active',True,0),(14,'Active',True,None),(15,'Withdrawn',True,5),(16,'Active',False,8),(17,'Active',True,10)]:
            self.r[i][:10]=[i,1,'IT-AL','12C',assigned,active,'X',f'00{i}','Test','Student'];self.r[i][10]=mark
        self.r[13][76]=45
    def test_filtering_blank_zero_and_missing_tag(self):
        x=p.parse_scoresheet('12C',self.r)
        self.assertEqual((x['eligible'],x['excluded'],x['record_count']),(3,2,2))
        self.assertEqual(x['records'][0]['score'],0)
        self.assertEqual(x['records'][0]['student_id'],'0013')
        self.assertEqual(x['assessments'][0]['blank'],1)
        self.assertTrue(x['warnings']);self.assertFalse(x['issues'])
    def test_decimal_term(self):
        for term in (1.0, '1.0', '1'):
            self.r[4][9]=term
            for row in self.r[13:]: row[1]=term
            x=p.parse_scoresheet('12C',self.r)
            self.assertEqual(x['eligible'],3); self.assertFalse(x['issues'])
    def test_wrong_term_still_rejected(self):
        for term in (1.5, True, None, 4):
            self.r[4][9]=term
            with self.assertRaises(ValueError): p.parse_scoresheet('12C',self.r)
        self.r[4][9]=2
        x=p.parse_scoresheet('12C',self.r); self.assertTrue(x['issues'])
        self.r[4][9]=1
        self.r[13][1]=2.0
        x=p.parse_scoresheet('12C',self.r); self.assertTrue(x['issues']); self.assertFalse(x['records'])
    def test_duplicate(self):
        self.r[10][11]=1;self.r[11][11]=10;self.r[12][11]='HW';self.r[13][11]=9
        x=p.parse_scoresheet('12C',self.r);self.assertTrue(x['issues']);self.assertFalse(x['records'])
    def test_out_of_range(self):
        self.r[13][10]=11
        x=p.parse_scoresheet('12C',self.r);self.assertTrue(x['issues']);self.assertFalse(x['records'])
    def test_wrong_class(self):
        with self.assertRaises(ValueError):p.parse_scoresheet('12S1',self.r)
    def test_duplicate_id(self):
        self.r[17][7]=self.r[13][7]
        x=p.parse_scoresheet('12C',self.r);self.assertTrue(x['issues']);self.assertFalse(x['records'])
    def test_future_invalid_tag(self):
        self.r[10][10]=17
        x=p.parse_scoresheet('12C',self.r);self.assertTrue(x['issues']);self.assertFalse(x['records'])
    def test_last_progressive_column(self):
        self.r[10][177]=4;self.r[11][177]=10;self.r[12][177]='P-PRAC';self.r[13][177]=5
        x=p.parse_scoresheet('12C',self.r);self.assertTrue(any(a['column']=='FV' for a in x['assessments']))
        self.assertEqual(x['record_count'],3)
if __name__=='__main__': unittest.main()
