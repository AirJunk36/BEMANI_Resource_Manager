import os
from pathlib import Path
import unittest

from iidxviewer.sdvx_run import _calibrate, preview_run, simulate


class RunTests(unittest.TestCase):
    events = [(i*.02,i%8,i%8<6) for i in range(2000)]

    def test_fixed_judgments(self):
        events = [(0,0,True),(0,3,True),(.25,5,False),(.5,7,False)]
        for mode, score, ex, result in [('scritical',10000000,14,'perfect_s'),
                                         ('critical',10000000,8,'perfect'),
                                         ('near',7500000,6,'ultimate')]:
            run = simulate(events,mode)
            self.assertEqual(run['max_ex'],14)
            self.assertEqual(run['result'],result)
            self.assertEqual(run['frames'][-1][2:5],[4,score,ex])
            self.assertEqual([frame[-1] for frame in run['frames']],[0,3,5,7])

    def test_repeatable_random_profiles(self):
        for gauge in ('effective','excessive','maxxive','permissive'):
            for mode, result in [('uc','ultimate'),('puc','perfect'),('spuc','perfect_s'),
                                 ('clear','complete'),('crash','crash')]:
                run = simulate(self.events,mode,gauge=gauge,seed=35)
                self.assertEqual(run['result'],result,(gauge,mode))
                self.assertEqual(run,simulate(self.events,mode,gauge=gauge,seed=35))
                self.assertEqual(len(run['frames']),len(self.events))
        self.assertNotEqual(simulate(self.events,'uc',seed=1),simulate(self.events,'uc',seed=2))

    def test_probabilities_and_ars(self):
        for invalid in ([0]*4,[2,3,4],[0,0,float('nan'),5]):
            with self.assertRaises(ValueError):
                simulate(self.events,'custom',invalid)
        for gauge in ['excessive','maxxive','permissive']:
            run = simulate(self.events,'custom',[0,0,0,50],gauge,ars=True)
            self.assertEqual(run['result'],'crash')
            self.assertEqual(run['frames'][-1][2:8],[0,0,0,0,int(gauge!='permissive'),0])
        run = simulate(self.events,'custom',[1,1,0,0])
        self.assertEqual({e[1] for e in run['frames']},{0,1})
        self.assertEqual(run['frames'][-1][7],2000)

    def test_calibration_does_not_move_chips_or_use_mismatched_database(self):
        aligned = _calibrate(self.events,8300)
        self.assertEqual([e for e in aligned if e[2]],[e for e in self.events if e[2]])
        self.assertEqual(simulate(aligned,'spuc')['max_ex'],8300)
        self.assertEqual(_calibrate(self.events,12345),self.events)

    @unittest.skipUnless(os.environ.get('SDVX_GAME_ROOT'),'optional SDVX data')
    def test_mxm_666_ex_budget(self):
        chart = next((Path(os.environ['SDVX_GAME_ROOT'])/'data/music').glob('1580*666*/*_5m.vox'),None)
        if not chart:
            self.skipTest('no MXM fixture')
        run = preview_run(dict(chart=chart,mode='spuc'))
        self.assertEqual(run['frames'][-1][3:5],[10000000,11517])
        self.assertEqual(run['max_ex'],11517)
