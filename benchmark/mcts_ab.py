"""Reproducible MCTS batching/reuse diagnostic and optional four-way arena.

Without --checkpoint uses an explicitly untrained seeded fixture. No strength claim.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import median

import torch
from neural.checkpoint import load_model
from neural.encoding import FEATURE_VERSION
from neural.mcts import Config, Session, START_FEN
from neural.model import ChessNet
from neural.workload import exclusive_workload
from .run import digest
from .arena import main as arena


@exclusive_workload
def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--engine',type=Path,required=True)
    p.add_argument('--checkpoint',type=Path)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--device',choices=['cpu','cuda'],default='cpu')
    p.add_argument('--simulations',type=int,default=128)
    p.add_argument('--arena',action='store_true')
    p.add_argument('--move-ms',type=int,default=200)
    args=p.parse_args(argv)
    if args.device=='cuda' and not torch.cuda.is_available():
        p.error('CUDA unavailable')
    if not args.engine.is_file() or not 1<=args.simulations<=100000 or not 100<=args.move_ms<=15000:
        p.error('Invalid core/budget')
    if args.checkpoint and not args.checkpoint.is_file():
        p.error('Checkpoint not found')
    out=args.output.resolve()
    if any(x.lower() in ('runs','models','config','checkpoints','tactical_experiments','data_factory','external_engines','build','.git','.venv','.venv-cuda') for x in out.parts):
        p.error('Output must be separate from training and engine data')
    out.mkdir(parents=True,exist_ok=False)
    torch.set_num_threads(2)
    torch.manual_seed(98)
    path=args.checkpoint.resolve() if args.checkpoint else out/'fixture_untrained.pt'
    if not args.checkpoint:
        model=ChessNet(8,1)
        torch.save({'model':model.state_dict(),'config':model.config,'feature_version':FEATURE_VERSION},path)
    before=digest(path)
    model=load_model(path,args.device)
    rows=[]
    for batch in (1,8,16):
        with Session(args.engine,model,Config(batch_size=batch)) as s:
            s.search(simulations=16)  # warm-up excluded
            for moves in ([],['e2e4','e7e5','g1f3','b8c6'],['d2d4','d7d5','c2c4','e7e6']):
                s.reset()
                r=s.search(START_FEN,moves,simulations=args.simulations)
                next_=s.search(START_FEN,[*moves,r['best_move']],simulations=32)
                rows.append({'batch':batch,'history':moves,**{k:r[k] for k in
                    ('best_move','elapsed_ms','inference_ms','batches','leaf_evaluations','max_batch','completed_simulations','backend')},
                    'reused_nodes_next':next_['reused_nodes'],'reused_visits_next':next_['reused_visits']})
    info={'checkpoint_sha256':before,'fixture_untrained':not bool(args.checkpoint),
          'engine_sha256':digest(args.engine),'torch':str(torch.__version__),'device':args.device,
          'simulations':args.simulations,'rows':rows,'summary':{
              str(b):{'forward_calls':sum(r['batches'] for r in rows if r['batch']==b),
                      'leaf_evals':sum(r['leaf_evaluations'] for r in rows if r['batch']==b),
                      'median_ms':median(r['elapsed_ms'] for r in rows if r['batch']==b)}
              for b in (1,8,16)}}
    (out/'batch.json').write_text(json.dumps(info,indent=2,allow_nan=False),encoding='utf-8')
    print(json.dumps(info['summary'],indent=2),flush=True)
    model.cpu()
    if args.arena:
        arena(['--engine',str(args.engine),'--output',str(out/'arena'),
               '--agent',f'policy=policy:{path}','--agent',f'hybrid=hybrid:{path}',
               '--agent',f'neural=mcts:{path}','--agent','core=core',
               '--pairs','1','--max-plies','12','--move-ms',str(args.move_ms),'--depth','1',
               '--mcts-simulations',str(args.simulations),'--mcts-batch','8','--device',args.device,'--skip-audit'])
    if digest(path)!=before:
        raise RuntimeError('Checkpoint changed')


if __name__=='__main__':
    main()
