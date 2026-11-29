"""Native, statistical, protocol and API regressions for Evaluation 2.0."""
from __future__ import annotations

from collections import Counter
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import torch
from fastapi.testclient import TestClient
from benchmark import arena
from benchmark.eval_v5 import CATEGORIES, validate_suite
from benchmark.suite import signature
from external_core.uci import UCI, START_FEN, ProtocolError
from neural.checkpoint import load_model
from neural.encoding import FEATURE_VERSION
from neural.model import ChessNet
from neural.selfplay import ChessBridge
from neural.tactics import canonical
from tools.doctor import find_engine
from chessai_version import ROOT
from tools.apply_update import allowed

ENGINE = find_engine()


def pair(a,b,i,first='1-0',second='0-1',fault=False):
    return [dict(a=a,b=b,opening=i,start_fen='fen'+str(i),white=w,result=r,
                 reason='threefold_repetition_claimed' if r=='1/2-1/2' else 'test',
                 moves=['e2e4'],plies=[{'actor':w,'elapsed_ms':10,'status':'over_budget' if fail else 'scored'}],
                 position_revisits=1,faults={'over_budget':1} if fail else {})
            for w,r,fail in [(a,first,fault),(b,second,False)]]


class ArenaStatsTests(unittest.TestCase):
    def test_color_pairs_and_separate_ratings(self):
        specs=[{'name':n,'kind':kind} for n,kind in [('p1','policy'),('p2','policy'),('h1','hybrid'),('h2','hybrid'),('c','core')]]
        games=[]
        for i in range(6):
            games+=pair('p1','p2',i)
            games+=pair('h1','h2',i,'1/2-1/2','1/2-1/2')
        games+=pair('p1','p2',6,fault=True)
        games+=pair('p1','p2',7,first='*')
        result=arena.aggregate(specs,games,10)
        self.assertEqual(result['complete_valid_pairs'],12)
        self.assertEqual(result['excluded_fault_pairs'],1)
        self.assertEqual(result['agents']['p1']['unfinished'],1)
        self.assertEqual(result['agents']['h1']['repetitions'],12)
        self.assertEqual(set(result['ratings']['policy']['agents']),{'p1','p2'})
        self.assertEqual(set(result['ratings']['hybrid']['agents']),{'h1','h2'})
        self.assertIsNotNone(result['ratings']['policy']['agents']['p1']['ci95'])
        self.assertIsNone(result['ratings']['mixed']['agents']['c']['rating'])
        self.assertEqual(result['head_to_head'][0]['score_a'],1.)
        self.assertEqual(result['head_to_head'][0]['complete_pairs'],6)

    def test_loss_cp_and_mate_not_mixed(self):
        cp=lambda v:{'kind':'cp','value':v,'bound':'exact'}
        mate=lambda v:{'kind':'mate','value':v,'bound':'exact'}
        self.assertEqual(arena.move_loss(cp(150),cp(-100))['loss_cp'],250)
        self.assertTrue(arena.move_loss(cp(150),cp(-100))['blunder'])
        self.assertEqual(arena.move_loss(cp(0),cp(10))['loss_cp'],0)
        self.assertTrue(arena.move_loss(mate(2),cp(600))['missed_mate'])
        self.assertTrue(arena.move_loss(cp(-300),mate(-3))['allowed_mate'])
        self.assertIsNone(arena.move_loss(cp(0),mate(-4))['loss_cp'])
        self.assertIsNone(arena.move_loss(None,cp(0))['blunder'])
        self.assertIsNone(arena.exact_eval({'bestmove':'e2e4','lines':[{'pv':['e2e4'],'score':{'kind':'cp','value':12,'bound':'lower'}}]}))
        self.assertIsNone(arena.assessment_summary([])['mean_loss_cp'])

    def test_canonical_overlap_gzip_and_malformed(self):
        cases=json.loads(arena.PUBLIC_SUITE.read_text())['cases'][:2]
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'source.jsonl.gz'
            with gzip.open(path,'wt',encoding='utf-8') as f:
                f.write(json.dumps({'fen':cases[0]['fen']})+'\n'+'malformed\n')
            result=arena.audit([path],cases)
            self.assertEqual(result['overlapping_ids'],sorted(c['id'] for c in cases))
            self.assertEqual(result['status'],'partial')
            self.assertEqual(result['malformed_records'],1)
            self.assertEqual(result['sources'][0]['sha256'],arena.digest(path))

    def test_private_final_refuses_public_and_unaudited(self):
        payload={'partition':'private_final'}
        cases=json.loads(arena.PUBLIC_SUITE.read_text())['cases']
        from types import SimpleNamespace
        args=SimpleNamespace(skip_audit=True,confirm_private=True)
        with self.assertRaisesRegex(ValueError,'overlaps'):
            arena.check_private(payload,cases,args,{'status':'scanned','overlapping_ids':[]})
        with self.assertRaisesRegex(ValueError,'readable'):
            arena.check_private(payload,[],args,{'status':'not_audited','overlapping_ids':[]})
        self.assertFalse(allowed('benchmark/private_final.json'))
        self.assertFalse(allowed('benchmark/suite_v4.json'))

    def test_spec_validation(self):
        self.assertEqual(arena.parse_spec('core=core')['kind'],'core')
        self.assertEqual(arena.parse_spec('old=core:C:/Chess AI/chessai.exe')['executable'].name,'chessai.exe')
        self.assertEqual(arena.parse_spec('m=policy:C:/Chess AI/latest.pt')['checkpoint'].name,'latest.pt')
        for bad in ['bad','a=policy','a=core:','a=unknown','bad name=core']:
            with self.assertRaises(ValueError):arena.parse_spec(bad)

    def test_uci_nodes_and_root_restriction(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'fake.py'
            f.write_text("""import sys
for line in sys.stdin:
 line=line.strip()
 if line=='uci': print('id name Fake Reference\\noption name MultiPV type spin default 1 min 1 max 5\\nuciok',flush=True)
 elif line=='isready': print('readyok',flush=True)
 elif line.startswith('go '):
  assert line=='go nodes 1000 searchmoves d2d4'
  print('info depth 3 score cp 17 nodes 1000 pv d2d4\\nbestmove d2d4',flush=True)
 elif line=='quit': break
""",encoding='utf-8')
            with UCI(sys.executable,('-u',str(f))) as engine:
                result=engine.analyse(START_FEN,['e2e4','d2d4'],nodes=1000,searchmoves=['d2d4'])
                self.assertEqual(result['bestmove'],'d2d4')
                self.assertEqual(result['budget_nodes'],1000)
                self.assertIsNone(result['budget_ms'])
                with self.assertRaises(ValueError):
                    engine.analyse(START_FEN,['d2d4'],nodes=1000,searchmoves=['e2e4'])


@unittest.skipIf(ENGINE is None,'Native core required')
class NativeTests(unittest.TestCase):
    def test_v5_cases_and_repetition_history(self):
        with ChessBridge(ENGINE) as b:
            payload,sha,cases=validate_suite(b)
            self.assertEqual(len(cases),28)
            self.assertEqual(set(CATEGORIES),{c['category'] for c in cases})
            self.assertEqual(len(sha),64)
            for case in [c for c in cases if c['category']=='Repetition']:
                state=b.new(9900,case['initial_fen'])
                for m in case['history']:state=b.step(9900,m)
                forbidden=set(state['legal_moves'])-set(case['accepted'])
                self.assertTrue(forbidden)
                for move in forbidden:
                    state=b.new(9901,case['initial_fen'])
                    for m in case['history']:state=b.step(9901,m)
                    final=b.step(9901,move)
                    self.assertTrue(final['finished'])
                    self.assertIn('repetition',final['reason'])
                    b.drop(9901)
                b.drop(9900)
            assert payload['partition']=='diagnostic'
        earlier={canonical(c['fen']) for i in (1,2,3) for c in json.loads((ROOT/f'benchmark/suite_v{i}.json').read_text())['cases']}
        self.assertFalse(earlier.intersection(canonical(c['fen']) for c in cases))

    def test_actual_read_only_run_policy_hybrid_core(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d);model=base/'checkpoint.pt';out=base/'arena'
            torch.manual_seed(7)
            net=ChessNet(8,1)
            torch.save({'model':net.state_dict(),'config':net.config,'feature_version':FEATURE_VERSION,
                        'iteration':57,'optimizer':torch.optim.AdamW(net.parameters()).state_dict()},model)
            original=arena.digest(model)
            args=['--engine',str(ENGINE),'--agent','policy=policy:'+str(model),
                  '--agent','hybrid=hybrid:'+str(model),'--agent','core=core',
                  '--output',str(out),'--move-ms','100','--depth','1','--pairs','1',
                  '--max-plies','2','--device','cpu','--skip-audit']
            arena.main(args)
            report=json.loads((out/'report.json').read_text())
            self.assertEqual(report['schema'],arena.SCHEMA)
            self.assertEqual(report['status'],'complete')
            self.assertEqual(report['project']['version'],(ROOT/'VERSION').read_text().strip())
            self.assertEqual(report['agents']['policy']['checkpoint']['sha256'],original)
            self.assertEqual(arena.digest(model),original)
            self.assertEqual(report['suite']['cases'],28)
            self.assertEqual(set(report['positions']),{'policy','hybrid','core'})
            self.assertEqual(report['audit']['status'],'not_audited')
            self.assertEqual(report['arena']['games'],6)
            self.assertEqual(report['arena']['complete_valid_pairs'],0)
            games=[json.loads(line) for line in (out/'games.jsonl').read_text().splitlines()]
            self.assertEqual(len(games),6)
            self.assertTrue(all(g['result']=='*' for g in games))
            for i in range(0,6,2):
                a,b=games[i:i+2]
                self.assertEqual(a['start_fen'],b['start_fen'])
                self.assertNotEqual(a['white'],b['white'])
                self.assertEqual(a['opening_moves'],b['opening_moves'])
            with self.assertRaises(SystemExit):arena.main(args)
            self.assertEqual(arena.digest(model),original)


class ArenaAPITests(unittest.TestCase):
    def test_reports_and_whitelist(self):
        import dashboard.server as d
        with tempfile.TemporaryDirectory() as td, patch.object(d,'ROOT',Path(td)):
            root=Path(td)
            engine=root/'build'/'chessai';engine.parent.mkdir();engine.write_bytes(b'fixture')
            model=root/'runs'/'demo'/'checkpoints'/'latest.pt';model.parent.mkdir(parents=True);model.write_bytes(b'fixture')
            folder=root/'benchmark_reports'/'evaluation_v2'/'arena_example';folder.mkdir(parents=True)
            report={'schema':arena.SCHEMA,'status':'complete','agents':{'p':{}},'settings':{}}
            (folder/'report.json').write_text(json.dumps(report),encoding='utf-8')
            client=TestClient(d.app)
            self.assertEqual(client.get('/api/arena/options').json()['models'][0]['id'],'runs/demo/checkpoints/latest.pt')
            self.assertEqual(client.get('/api/arena').json()['reports'][0]['id'],'arena_example')
            self.assertEqual(client.get('/api/arena/reports/arena_example').json(),report)
            self.assertEqual(client.get('/api/arena/reports/arena_example/download/report').status_code,200)
            self.assertEqual(client.get('/api/arena/reports/nope').status_code,404)
            self.assertEqual(client.post('/api/arena/stop/arena_example').status_code,409)
            with patch.object(d,'evaluation_status',return_value={'active':True,'run':'arena_v2','output':'arena_example'}):
                self.assertEqual(client.post('/api/arena/stop/arena_example').status_code,200)
                self.assertTrue((folder/'cancel.request').exists())
                with self.assertRaises(KeyboardInterrupt):
                    arena.check_cancel(folder)
                self.assertEqual(client.post('/api/arena/stop/arena_wrong').status_code,409)

            request={'agents':[{'kind':'policy','model_id':'../outside.pt'}],'positions_only':True}
            self.assertEqual(client.post('/api/arena',json=request).status_code,422)
            request={'agents':[{'kind':'stockfish'}],'positions_only':True}
            self.assertEqual(client.post('/api/arena',json=request).status_code,409)
            request={'agents':[{'kind':'core'},{'kind':'core'}]}
            self.assertEqual(client.post('/api/arena',json=request).status_code,422)
            from neural.workload import workload_lock
            with workload_lock(root):
                # TestClient runs endpoints on another thread.
                self.assertEqual(client.post('/api/arena',json={'agents':[{'kind':'core'}],'positions_only':True}).status_code,409)

class FrozenSuiteTests(unittest.TestCase):
    """A new library must not invalidate the user's frozen Scaling inputs."""
    def test_pre_v5_generation_and_scaling_resume(self):
        import shutil
        from benchmark import suite
        from neural import tactical_data, scaling_experiment
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);folder=root/'benchmark';folder.mkdir()
            for i in (1,2,3):
                shutil.copy2(ROOT/f'benchmark/suite_v{i}.json',folder/f'suite_v{i}.json')
            # Simulated prior V4 fixture (local V4 itself is never required in CI).
            v4=folder/'suite_v4.json'
            v4.write_text(json.dumps({'version':'benchmark_v4','purpose':'evaluation_only','cases':[{'id':'v4','fen':START_FEN}]}))
            with patch.object(suite,'SUITE_PATH',folder/'suite_v1.json'):
                old={p.name:sha for p,_,sha in suite.frozen_suites()}
                exe=root/'engine';src=root/'source.pt';ref=root/'reference.pt';data=root/'excluded.jsonl'
                for p in (exe,src,ref,data):p.write_bytes(b'fixture')
                cfg={'schema':'scaling_experiment_v1','engine_sha256':arena.digest(exe),
                     'source':str(src),'source_sha256':arena.digest(src),'reference':str(ref),'reference_sha256':arena.digest(ref),
                     'excluded_hashes':{str(data):arena.digest(data)},'suite_hashes':old}
                scaling_experiment.verify_inputs(cfg,exe)
                shutil.copy2(arena.PUBLIC_SUITE,folder/'suite_v5.json')
                scaling_experiment.verify_inputs(cfg,exe)
                self.assertEqual({p.name:sha for p,_,sha in suite.frozen_suites(old)},old)
                self.assertIn('suite_v5.json',{p.name for p,_,_ in suite.frozen_suites()})
                out=root/'generation';out.mkdir()
                (out/'generation_state.json').write_text(json.dumps({'config':{'suite_hashes':old}}))
                with patch.object(tactical_data,'generate_locked',return_value=None) as gen:
                    tactical_data.generate(exe,out,10,2,123,100,resume=True)
                    self.assertEqual(gen.call_args.args[2]['suite_hashes'],old)
                with patch.object(tactical_data,'generate_locked',return_value=None) as gen:
                    fresh=root/'fresh';fresh.mkdir()
                    tactical_data.generate(exe,fresh,10,2,123,100)
                    self.assertIn('suite_v5.json',gen.call_args.args[2]['suite_hashes'])
                v4.write_text(v4.read_text()+'\n')
                with self.assertRaisesRegex(ValueError,'Frozen suite changed'):
                    scaling_experiment.verify_inputs(cfg,exe)

    def test_existing_dataset_keeps_original_exclusion_set(self):
        from benchmark import suite
        from neural.tactical_train import load_rows
        from shutil import copy2
        cases=json.loads(arena.PUBLIC_SUITE.read_text())['cases']
        # Four independent V5 positions; old data may legitimately contain them.
        cases=[cases[i] for i in (0,2,4,6)]
        with tempfile.TemporaryDirectory() as d, patch.object(suite,'SUITE_PATH',Path(d)/'suite_v1.json'):
            for i in (1,2,3,5):
                copy2(ROOT/f'benchmark/suite_v{i}.json',Path(d)/f'suite_v{i}.json')
            old={p.name:sha for p,_,sha in suite.frozen_suites() if p.name!='suite_v5.json'}
            path=Path(d)/'dataset.jsonl'
            rows=[{'fen':c['fen'],'accepted':['a1a2'],'legal':['a1a2'],'source':str(i),
                   'split':'train' if i<2 else 'validation'} for i,c in enumerate(cases)]
            path.write_text(''.join(json.dumps(r)+'\n' for r in rows))
            path.with_name('dataset_meta.json').write_text(json.dumps({'suite_hashes':old}))
            result=load_rows(path)
            self.assertEqual(len(result['train']),2)
            path.with_name('dataset_meta.json').write_text(json.dumps({'suite_hashes':{p.name:sha for p,_,sha in suite.frozen_suites()}}))
            with self.assertRaisesRegex(ValueError,'overlap'):
                load_rows(path)
