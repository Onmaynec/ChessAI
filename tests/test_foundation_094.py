import gzip
import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import torch

from chessai_version import ROOT, project_version
from neural.model import ChessNet
from neural.random_state import capture_rng, restore_rng
from neural.workload import workload_lock, workload_busy
from neural.journal_recovery import recover
from neural.selfplay import parse_args, run
from tools.doctor import find_engine, diagnose
from tools.integrity import audit
from tools.apply_update import allowed

class FoundationTests(unittest.TestCase):
    def test_rng_checkpoint_safe_and_reproducible(self):
        random.seed(43);np.random.seed(43);torch.manual_seed(43)
        state=capture_rng('cpu')
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'rng.pt';torch.save(state,path)
            expected=(random.random(),np.random.rand(),torch.rand(5))
            random.seed(2);np.random.seed(2);torch.manual_seed(2)
            self.assertEqual(restore_rng(torch.load(path,weights_only=True),'cpu'),'restored')
            actual=(random.random(),np.random.rand(),torch.rand(5))
            self.assertEqual(expected[:2],actual[:2])
            self.assertTrue(torch.equal(expected[2],actual[2]))

    def test_process_lock_nested_and_released(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            code=('from pathlib import Path; from neural.workload import workload_busy; '
                  'import sys; print(workload_busy(Path(sys.argv[1])))')
            with workload_lock(root):
                with workload_lock(root):
                    self.assertEqual(subprocess.check_output([sys.executable,'-c',code,tmp],cwd=ROOT,text=True).strip(),'True')
            self.assertEqual(subprocess.check_output([sys.executable,'-c',code,tmp],cwd=ROOT,text=True).strip(),'False')

    def test_journal_repair_preserves_bad_bytes_and_prevents_join(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);metric=root/'metrics.jsonl';games=root/'games.jsonl'
            raw=b'{"iteration":1}\n{bad\n{"iteration":2}'
            metric.write_bytes(raw)
            games_raw=b'{"iteration":1,"game_id":1}\n{"iteration":3,"game_id":2}\nnot-json'
            games.write_bytes(games_raw)
            result=recover(root,{'iteration':2,'metrics':{'iteration':2}})
            self.assertEqual(result,{'metrics.jsonl':1,'games.jsonl':2})
            self.assertEqual([json.loads(x)['iteration'] for x in metric.read_text().splitlines()],[1,2])
            self.assertTrue(metric.read_bytes().endswith(b'\n'))
            copies=[gzip.decompress(p.read_bytes()) for p in (root/'recovery').glob('*.gz')]
            self.assertIn(raw,copies);self.assertIn(games_raw,copies)
            self.assertEqual(recover(root,{'iteration':2,'metrics':{'iteration':2}}),{})
            self.assertEqual(games.read_bytes(),b'{"iteration":1,"game_id":1}\n')

    def test_metric_ahead_refuses_without_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);path=root/'metrics.jsonl';original=b'{"iteration":3}\n';path.write_bytes(original)
            with self.assertRaisesRegex(ValueError,'newer'):
                recover(root,{'iteration':2,'metrics':{'iteration':2}})
            self.assertEqual(path.read_bytes(),original)

    def test_audit_identifies_corruption_without_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'VERSION').write_text(project_version())
            folder=root/'runs'/'demo'/'checkpoints';folder.mkdir(parents=True)
            model=ChessNet(8,1)
            from neural.encoding import FEATURE_VERSION
            path=folder/'latest.pt'
            torch.save({'model':model.state_dict(),'config':model.config,'feature_version':FEATURE_VERSION,
                        'iteration':1,'optimizer':torch.optim.AdamW(model.parameters()).state_dict()},path)
            (folder/'broken.pt').write_bytes(b'corrupt')
            before=path.read_bytes();result=audit(root)
            statuses={Path(r['path']).name:r['status'] for r in result['files']}
            self.assertEqual(statuses,{'latest.pt':'verified','broken.pt':'failed'})
            self.assertEqual(path.read_bytes(),before)
            path.write_bytes(b'damaged')
            comparison=audit(root,expected=result)['comparison']
            self.assertEqual(comparison['changed'],['runs/demo/checkpoints/latest.pt'])

    def test_update_data_paths_are_protected(self):
        for name in ('runs/a/checkpoints/latest.pt','config/python_path.txt','tactical_experiments/a/candidate.pt',
                     'build/chessai.exe','data_factory/pilot/dataset_meta.json','data_factory/pilot/generation.sqlite3','models/best.pt','external_engines/a/installed.json'):
            self.assertFalse(allowed(name))
        self.assertTrue(allowed('dashboard/ui/app.js'))

    @unittest.skipIf(find_engine() is None,'Chess Core required')
    def test_build_version_and_resume_random_stream(self):
        engine=find_engine()
        self.assertEqual(subprocess.check_output([str(engine),'--version'],text=True).strip(),project_version())
        self.assertTrue(diagnose()['ready'])
        with tempfile.TemporaryDirectory() as tmp:
            a=Path(tmp)/'continuous';b=Path(tmp)/'resumed'
            flags=['--engine',str(engine),'--device','cpu','--games-per-iteration','2',
                   '--parallel','1','--max-plies','16','--channels','8','--blocks','1','--arena-games','0',
                   '--best-every','0','--league-fraction','0','--archive-every','0','--save-every','0','--seed','42']
            run(parse_args([*flags,'--out',str(a),'--iterations','2']))
            run(parse_args([*flags,'--out',str(b),'--iterations','1']))
            run(parse_args([*flags,'--out',str(b),'--iterations','1','--resume']))
            def moves(folder):
                return [r['moves'] for r in map(json.loads,(folder/'games.jsonl').read_text().splitlines())]
            self.assertEqual(moves(a),moves(b))
            ck_a=torch.load(a/'checkpoints/latest.pt',weights_only=True)
            ck_b=torch.load(b/'checkpoints/latest.pt',weights_only=True)
            self.assertEqual(ck_a['iteration'],ck_b['iteration'])
            self.assertTrue(all(torch.equal(ck_a['model'][k],ck_b['model'][k]) for k in ck_a['model']))
            self.assertEqual(ck_a['rng_state']['numpy'],ck_b['rng_state']['numpy'])
