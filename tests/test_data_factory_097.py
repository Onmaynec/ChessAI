"""Native factory and journal integrity regression coverage (Windows/Linux)."""
from __future__ import annotations
from contextlib import closing
import gzip
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from neural import data_factory as factory
from neural.mastery import transform_row
from neural.tactical_data import hash_file
from dashboard.data_factory_api import catalog
from external_core.uci import START_FEN

ROOT=Path(__file__).resolve().parents[1]
ENGINE=Path(os.environ.get('CHESSAI_TEST_ENGINE',ROOT/'build'/'chessai')).resolve()


class FactoryUnitTests(unittest.TestCase):
    def test_conservative_canonical_and_family(self):
        fen='4k3/7p/8/8/3N4/8/P7/2K5 w - - 0 1'
        r={'fen':fen,'legal':[],'accepted':[]}
        for flip in (False,True):
            for mirror in (False,True):
                other=transform_row(r,flip=flip,mirror=mirror)['fen']
                self.assertEqual(factory.position_key(fen),factory.position_key(other))
                self.assertEqual(factory.family_key(fen),factory.family_key(other))
        variation='4k3/7p/8/8/4N3/8/P7/2K5 w - - 0 1'
        self.assertNotEqual(factory.position_key(fen),factory.position_key(variation))
        self.assertEqual(factory.family_key(fen),factory.family_key(variation))
        self.assertEqual(factory.position_key(START_FEN),factory.position_key(START_FEN.replace('KQkq','-').replace('0 1','12 7')))
        for bad in ('bad',fen.replace('4k3','8'),fen.replace(' w ',' x '),fen.replace('0 1','-1 1')):
            with self.assertRaises(ValueError):factory.position_key(bad)

    def test_streamed_exclusion_and_family_rejection(self):
        fen='4k3/7p/8/8/3N4/8/P7/2K5 w - - 0 1'
        variation='4k3/7p/8/8/4N3/8/P7/2K5 w - - 0 1'
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);path=root/'source.jsonl.gz'
            with gzip.open(path,'wt',encoding='utf-8') as f:
                f.write(json.dumps({'fen':fen})+'\n')
            with closing(factory.connect(root/'db.sqlite3')) as db:
                factory.exclusion_tables(db)
                with db:factory.index_exclusions(db,[{'path':str(path),'mode':'holdout','sha256':hash_file(path)}])
                self.assertEqual(factory.allocate(db,{}, {}, {'fen':fen}),'excluded_position')
                self.assertEqual(factory.allocate(db,{}, {}, {'fen':variation}),'heldout_family')
            with gzip.open(path,'at',encoding='utf-8') as f:f.write('bad\n')
            with self.assertRaisesRegex(ValueError,'Malformed exclusion'):
                list(factory.input_rows(path))

    def test_catalog_omits_paths_and_unpublished_markers(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);base=root/'data_factory';one=base/'case_1';one.mkdir(parents=True)
            progress={'schema':factory.SCHEMA,'status':'complete','profile':'balanced','accepted':24,'count':24,
                      'cursor':80,'depth':2,'excluded_positions':5,'held_families':3,
                      'inputs':[{'path':'private secret'}],'targets':{'train':{'opening':2}},'category_splits':{}}
            (one/'progress.json').write_text(json.dumps(progress))
            rows=catalog(root);self.assertEqual(rows[0]['status'],'unknown')
            self.assertFalse(rows[0]['published']);self.assertNotIn('private secret',json.dumps(rows))
            (one/'dataset.jsonl').write_text('test\n')
            (one/'dataset_meta.json').write_text(json.dumps({'factory_schema':factory.SCHEMA,'complete':True,'dataset_sha256':'a'*64}))
            self.assertTrue(catalog(root)[0]['published'])
            progress['status']=['malformed'];progress['profile']={}
            (one/'progress.json').write_text(json.dumps(progress))
            self.assertEqual(catalog(root)[0]['status'],'unknown')
            with self.assertRaises(ValueError):factory.safe_output(root/'runs'/'data_factory'/'bad')

    def test_standalone_quota_plan(self):
        for n in range(16,110):
            q=factory.quotas(n,factory.PROFILES['balanced'])
            self.assertEqual(sum(q.values()),n)
            self.assertLessEqual(max(q.values())-min(q.values()),1)


@unittest.skipUnless(ENGINE.is_file(),'Compile native core first')
class NativeFactoryTests(unittest.TestCase):
    def args(self,root,out):
        return dict(engine=ENGINE,out=root/'data_factory'/out,count=6,validation=3,
                    profile='positional',depth=1,seed=9702026,workers=2,attempts=600)

    def test_resume_worker_independence_and_training_adapter(self):
        import torch
        from neural.model import ChessNet
        from neural.encoding import FEATURE_VERSION
        from neural.tactical_train import train
        with tempfile.TemporaryDirectory(prefix='factory-test-') as td:
            root=Path(td);a=self.args(root,'full');b=self.args(root,'resume')
            exclusion=root/'previous.jsonl.gz'
            with gzip.open(exclusion,'wt',encoding='utf-8') as f:f.write(json.dumps({'fen':START_FEN})+'\n')
            a['exclude']=[exclusion];b['exclude']=[exclusion]
            self.assertEqual(factory.generate(**a)['status'],'complete')
            stop=factory.generate(**dict(b,workers=1,attempts=2))
            self.assertEqual(stop['status'],'incomplete');self.assertEqual(stop['cursor'],2)
            self.assertFalse((b['out']/'dataset_meta.json').exists())
            with self.assertRaisesRegex(ValueError,'Frozen configuration'):
                factory.generate(**dict(b,seed=4,resume=True))
            self.assertEqual(factory.generate(**dict(b,resume=True,workers=3))['status'],'complete')
            pa=a['out']/'dataset.jsonl';pb=b['out']/'dataset.jsonl'
            self.assertEqual(pa.read_bytes(),pb.read_bytes())
            report=factory.verify_dataset(b['out'],ENGINE,relabel=6)
            self.assertEqual(report['relabelled'],6)
            self.assertEqual(report['canonical_overlaps'],0)
            # The legacy tactical trainer can consume the verified factory export.
            model=ChessNet(8,1);source=root/'source.pt'
            torch.save({'model':model.state_dict(),'feature_version':FEATURE_VERSION,'config':model.config},source)
            sha=hash_file(source);out=root/'candidate';out.mkdir()
            train(source,pb,out,ENGINE,1,2,1e-4,'cpu',97)
            self.assertEqual(hash_file(source),sha);self.assertEqual(pa.read_bytes(),pb.read_bytes())
            self.assertTrue((out/'training_report.json').is_file())
            data=pb.read_bytes();pb.write_bytes(data+b'\n')
            with self.assertRaisesRegex(ValueError,'changed'):
                factory.verify_dataset(b['out'],ENGINE)
            pb.write_bytes(data)
            with gzip.open(exclusion,'at',encoding='utf-8') as f:f.write(json.dumps({'fen':START_FEN})+'\n')
            with self.assertRaisesRegex(ValueError,'Frozen exclusion changed'):
                factory.verify_dataset(b['out'],ENGINE)

    def test_failed_batch_preserves_committed_cursor(self):
        with tempfile.TemporaryDirectory(prefix='factory-failure-') as td:
            cfg=self.args(Path(td),'fail')
            with patch.object(factory.NativeWorker,'attempts',side_effect=RuntimeError('simulated teacher crash')):
                with self.assertRaisesRegex(RuntimeError,'simulated'):
                    factory.generate(**cfg)
            status=json.loads((cfg['out']/'progress.json').read_text())
            self.assertEqual(status['status'],'failed')
            self.assertEqual(status['cursor'],0)
            self.assertEqual(status['accepted'],0)
            self.assertFalse((cfg['out']/'dataset_meta.json').exists())
            self.assertEqual(factory.generate(**dict(cfg,resume=True,workers=1))['status'],'complete')

    def test_tampered_cursor_refused_and_initial_index_resume(self):
        with tempfile.TemporaryDirectory(prefix='factory-journal-') as td:
            cfg=self.args(Path(td),'journal')
            with patch.object(factory,'initialize',side_effect=RuntimeError('interrupted indexing')):
                with self.assertRaisesRegex(RuntimeError,'interrupted indexing'):
                    factory.generate(**cfg)
            self.assertTrue((cfg['out']/'initial_config.json').is_file())
            self.assertFalse((cfg['out']/'generation.sqlite3').exists())
            self.assertEqual(factory.generate(**dict(cfg,resume=True,attempts=2))['cursor'],2)
            with closing(sqlite3.connect(cfg['out']/'generation.sqlite3')) as db:
                with db:db.execute("UPDATE settings SET value='999' WHERE key='cursor'")
            with self.assertRaisesRegex(ValueError,'cursor and accepted'):
                factory.generate(**dict(cfg,resume=True))

    def test_tactical_profile_and_reported_longer_mate(self):
        with tempfile.TemporaryDirectory(prefix='factory-tactical-') as td:
            cfg=dict(self.args(Path(td),'tactic'),profile='tactical',count=12,validation=6,workers=2,depth=2,attempts=20000)
            result=factory.generate(**cfg)
            self.assertEqual(result['status'],'complete')
            self.assertEqual(result['category_splits'],result['targets'])
            rows=[json.loads(line) for line in (cfg['out']/'dataset.jsonl').read_text().splitlines()]
            mate_two=[r for r in rows if r['category']=='mate2_plus']
            self.assertEqual(len(mate_two),2)
            self.assertTrue(all(r['teacher_cp']>=29000 and not r['mate1_proven'] for r in mate_two))
            self.assertEqual(factory.verify_dataset(cfg['out'],ENGINE,relabel=4)['rows'],12)

    def test_balanced_categories_and_all_legal_scores(self):
        with tempfile.TemporaryDirectory(prefix='factory-balanced-') as td:
            cfg=dict(self.args(Path(td),'balanced'),profile='balanced',count=16,validation=8,
                     workers=2,attempts=10000,depth=2)
            state=factory.generate(**cfg)
            self.assertEqual(state['status'],'complete')
            self.assertEqual(state['category_splits'],state['targets'])
            proof=factory.verify_dataset(cfg['out'],ENGINE,relabel=4)
            self.assertEqual(proof['rows'],16)
            self.assertEqual(proof['holdout_family_overlaps'],0)
            self.assertEqual(proof['split_family_overlaps'],0)
            self.assertGreaterEqual(proof['mate1_rows'],2)


if __name__=='__main__':
    unittest.main()
