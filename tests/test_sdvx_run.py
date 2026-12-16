import os
from pathlib import Path
import unittest

from iidxviewer.sdvx_run import _calibrate, miss_edges, missed, preview_run, simulate


class RunTests(unittest.TestCase):
    events = [(i*.02,i%8,i%8<6) for i in range(2000)]

    def test_fixed_judgments(self):
        events = [(0,0,True),(0,3,True),(.25,5,False),(.5,7,False)]
        for mode, score, ex, result in [('scritical',10000000,14,'perfect_s'),
                                         ('critical',10000000,12,'perfect'),
                                         ('near',7500000,8,'ultimate')]:
            run = simulate(events,mode)
            self.assertEqual(run['max_ex'],14)
            self.assertEqual(run['result'],result)
            self.assertEqual(run['frames'][-1][2:5],[4,score,ex])
            self.assertEqual([frame[8] for frame in run['frames']],[0,3,5,7])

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

    def test_ex_deficit_chain_break_and_timing_share_the_same_grades(self):
        chips = [(i*.2,i%6,True) for i in range(1,201)]
        run = simulate(chips, 'custom', (40,28,25,7), seed=869)
        self.assertEqual(run,simulate(chips,'custom',(40,28,25,7),seed=869))
        self.assertEqual(len(run['timing']),len(chips))
        broken = False
        loss = 0
        signs = set()
        for frame,(at,grade,delta) in zip(run['frames'],run['timing']):
            self.assertEqual((at,grade),tuple(frame[:2]))
            if grade in (1,2):
                low,high = (210,408) if grade==1 else (420,800)
                self.assertTrue(low <= abs(delta) <= high)
                signs.add(delta>0)
            else:
                self.assertEqual(delta,0)
            broken |= grade==3
            loss += (0,1,3,5)[grade]
            self.assertEqual(frame[9:],[loss,int(broken)])
        self.assertEqual(signs,{False,True})
        # One label per chord. Sustained objects do not overwrite its offset.
        chord = simulate([(1.,0,True),(1.,2,True),(1.,7,False),(1.1,5,False)],'near')
        self.assertEqual(len(chord['timing']),1)
        self.assertEqual(chord['frames'][-1][4],8)

    def test_variative_five_ranks_and_slam_weights(self):
        events = [(0,0,True),(.1,7,False),(.2,6,False)]
        for rank,remaining in enumerate(((97,96,94),(94,92,86),(90,88,78),(85,81,66),(90,85,75)),1):
            gauge = f'variative_{rank}'
            run = simulate(events,'custom',[0,0,0,1],gauge,slams={(.2,6)})
            self.assertEqual(tuple(row[5] for row in run['frames']),remaining)
            clear = simulate(self.events,'clear',gauge=gauge,seed=67)
            self.assertEqual(clear['result'],'complete')
            self.assertGreater(clear['frames'][-1][5],0)
        taps = [(i*.25,i%6,True) for i in range(100)]
        self.assertEqual(simulate(taps,'critical',gauge='variative_5')['result'],'crash')
        self.assertEqual(simulate(taps,'critical',gauge='variative_4')['result'],'perfect')
        self.assertEqual(simulate(taps,'near',gauge='variative_4')['result'],'crash')
        self.assertEqual(simulate(taps,'near',gauge='maxxive')['result'],'ultimate')
        self.assertEqual(simulate(taps,'custom',[0,0,0,1],gauge='maxxive',ars=True)['frames'][4][5:7],[0,1])

    @unittest.skipUnless(os.environ.get('SDVX_GAME_ROOT'),'optional SDVX data')
    def test_slow_charts_use_the_scoring_grid_reported_by_the_database(self):
        from iidxviewer.sdvx_run import scoring_events, _maximum
        checked = 0
        for prefix in ('1269_', '1977_'):
            for chart in (Path(os.environ['SDVX_GAME_ROOT'])/'data/music').glob(prefix+'*/*.vox'):
                maximum = _maximum(chart)
                if maximum:
                    run = simulate(scoring_events(chart)[0],'spuc')
                    self.assertEqual(run['max_ex'],maximum,chart.name)
                    checked += 1
        if not checked:
            self.skipTest('no slow charts with local EX scores')

    def test_hold_gate_includes_onset_and_recovers_per_lane(self):
        run = simulate([(.1,4,False),(.1,5,False),(.3,4,False),(.5,4,False)],"critical")
        frames = run["frames"]
        frames[0][1] = frames[-1][1] = 3
        edges = miss_edges(frames,[(4,0.,.6)])
        self.assertEqual(edges[4],[0.,.3,.5])
        self.assertFalse(missed(edges,5,.1))
        self.assertTrue(missed(edges,4,.01))
        self.assertFalse(missed(edges,4,.3))
        self.assertTrue(missed(edges,4,.5))
        errors = simulate(self.events,'custom',[0,0,0,1])
        self.assertEqual(miss_edges(errors['frames']),[[0.]]*8)
        self.assertEqual(errors['frames'][-1][9],errors['max_ex'])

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
