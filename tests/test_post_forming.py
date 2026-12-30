import math
import unittest

import yaml

from core.project import ROOT
from modules.downstream.post_forming import PostFormingHole,evaluate,apply_post_forming
from modules.downstream.tolerance_chain import BendModel


class PostFormingTests(unittest.TestCase):
    def spec(self,**kw):
        return PostFormingHole(tag='track_mount_hole',fixture_sigma_mm=.04,
            machining_sigma_mm=.04,process_reference='Proposed capability requirement; unvalidated',**kw)

    def test_repeatable_matches_analytic_and_retains_customer_tolerance(self):
        a=evaluate(self.spec(),.5,200000,11,.9973)
        self.assertEqual(a,evaluate(self.spec(),.5,200000,11,.9973))
        self.assertEqual(a['position_diameter_mm'],.5)
        self.assertLess(abs(a['pass_probability']-a['analytic_pass_probability']),.0001)
        self.assertEqual(a['status'],'PASS')
        self.assertFalse(a['process_validated'])

    def test_worse_process_fails(self):
        spec=self.spec();spec.fixture_sigma_mm=.3
        self.assertEqual(evaluate(spec,.5,10000,11,.9973)['status'],'FAIL')

    def test_proposal_keeps_old_failure_and_bend_scatter(self):
        cfg=BendModel(post_forming_holes=[self.spec()])
        report={'holes':[{'tag':'track_mount_hole','status':'FAIL','pass_probability':.69673,
                         'position_diameter_mm':.5}], 'bend_sigmas_deg':{'floor':.25},'open_items':[]}
        apply_post_forming(report,cfg)
        self.assertEqual(report['holes'][0]['status'],'PROPOSED')
        self.assertEqual(report['holes'][0]['before_post_forming']['status'],'FAIL')
        self.assertEqual(report['bend_sigmas_deg']['floor'],.25)
        self.assertFalse(report['review_ready'])

    def test_piercing_after_forming_is_its_own_operation(self):
        """Known answer: 1 - exp(-r^2 / 2 sigma^2) with r = 0.25 mm."""
        target=1-math.exp(-8)
        for piercing,expected,status in ((.025,1-math.exp(-25),'PASS'),(.0625,1-math.exp(-.0625/(2*(.025**2+.0625**2))),'FAIL')):
            with self.subTest(piercing=piercing):
                found=evaluate(PostFormingHole(tag='hole',operation='pierce_after_forming',fixture_sigma_mm=.025,
                    machining_sigma_mm=piercing,process_reference='Assumed',case='one'),.5,200000,11,target)
                self.assertAlmostEqual(found['analytic_pass_probability'],expected,9)
                self.assertAlmostEqual(found['pass_probability'],expected,delta=.0004)
                self.assertEqual(found['status'],status)
                self.assertFalse(found['process_validated'])
                self.assertIn('pierce the bolt hole from solid',found['route'])
                self.assertNotIn('drill',' '.join(found['route'])+found['method'])
                self.assertTrue(any('toolmaker' in text for text in found['limitations']))

    def test_drilling_still_says_drilling(self):
        self.assertIn('drill final hole from solid',evaluate(self.spec(),.5,1000,11,.9973)['route'])

    def test_the_study_proposes_piercing_for_the_folded_sheet_only(self):
        study=yaml.safe_load((ROOT/'studies/seat_riser_tolerancing.yaml').read_text(encoding='utf-8'))
        holes=study['post_forming_holes']
        self.assertEqual({item['concept'] for item in holes},{'C10_folded_box_3p2','C10r_folded_box_3p2'})
        self.assertEqual({item['operation'] for item in holes},{'pierce_after_forming'})
        self.assertEqual({(item['tag'],item['machining_sigma_mm']) for item in holes},
                         {(tag,sigma) for tag in study['positioned_holes'] for sigma in (.025,.0325,.0625)} | {('floor_tab_hole',.0325)})
        self.assertEqual({item['concept'] for item in holes if item['machining_sigma_mm']==.0325 and item['tag']!='floor_tab_hole'},{'C10r_folded_box_3p2'})

    def test_pre_pierced_operation_rejected(self):
        with self.assertRaises(ValueError):evaluate(self.spec(operation='ream_existing'),.5,1000,11,.9973)
