"""Audit local checkpoint bytes and structure, or explicitly repair one run.
No checkpoint is written, moved, promoted or deleted.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys

from chessai_version import ROOT, project_version
from neural.storage import digest
from neural.workload import workload_lock

def check_checkpoint(path: Path, *, ppo=False):
    import torch
    from neural.checkpoint import load_model
    model = load_model(path, 'cpu')
    ck = torch.load(path, map_location='cpu', weights_only=True)
    for name, tensor in model.state_dict().items():
        if tensor.is_floating_point() and not torch.isfinite(tensor).all().item():
            raise ValueError(f'Non-finite model tensor: {name}')
    if ppo:
        if not isinstance(ck.get('iteration'),int) or ck['iteration'] < 0 or not isinstance(ck.get('optimizer'),dict):
            raise ValueError('Missing PPO iteration or optimizer')
        optimizer = torch.optim.AdamW(model.parameters())
        optimizer.load_state_dict(ck['optimizer'])
    return ck

def audit(root=ROOT, *, expected=None):
    root=Path(root).resolve()
    files=set()
    for folder in ('runs','models','tactical_experiments'):
        directory=root/folder
        if directory.is_dir() and not directory.is_symlink():
            files.update(p for p in directory.rglob('*.pt') if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(root))
    rows=[]
    for path in sorted(files):
        row={'path':path.relative_to(root).as_posix()}
        try:
            row['sha256']=digest(path)
            row['bytes']=path.stat().st_size
            # Recovery checkpoints may be trainer-specific snapshots, not standalone models.
            if path.name in ('recovery.pt','training_state.pt') or 'recovery' in path.name:
                row['status']='hashed_only'
            else:
                ck=check_checkpoint(path,ppo=(path.name=='latest.pt' and path.parent.name=='checkpoints'))
                row['iteration']=ck.get('iteration')
                row['status']='verified'
        except Exception as exc:
            row.update(status='failed',error=f'{type(exc).__name__}: {exc}')
        rows.append(row)
    report={'schema':'chessai_integrity_v1','version':project_version(root),'files':rows}
    if expected is not None:
        if expected.get('schema')!='chessai_integrity_v1':
            raise ValueError('Unsupported integrity manifest')
        current={r['path']:r.get('sha256') for r in rows}
        old={r['path']:r.get('sha256') for r in expected['files']}
        report['comparison']={'missing':sorted(old.keys()-current.keys()),
                              'changed':sorted(k for k in old.keys() & current.keys() if old[k]!=current[k]),
                              'added':sorted(current.keys()-old.keys())}
    return report

def main(argv=None):
    p=argparse.ArgumentParser(description='Проверка целостности моделей / безопасное восстановление журнала PPO')
    sub=p.add_subparsers(dest='action',required=True)
    a=sub.add_parser('audit');a.add_argument('--output',type=Path);a.add_argument('--compare',type=Path)
    r=sub.add_parser('recover');r.add_argument('--run',type=Path,required=True);r.add_argument('--apply',action='store_true')
    args=p.parse_args(argv)
    try:
        with workload_lock():
            if args.action=='audit':
                expected=json.loads(args.compare.read_text(encoding='utf-8')) if args.compare else None
                result=audit(expected=expected)
                if args.output:
                    with args.output.open('x',encoding='utf-8') as f:json.dump(result,f,ensure_ascii=False,indent=2)
                c=result.get('comparison',{})
                failed=any(r['status']=='failed' for r in result['files']) or bool(c.get('missing') or c.get('changed'))
            else:
                from neural.journal_recovery import JOURNALS, inspect, recover
                run=args.run.resolve()
                if not run.is_relative_to(ROOT/'runs') or run.parent != ROOT/'runs':
                    raise ValueError('Укажите один локальный каталог runs/<ID>')
                ck=check_checkpoint(run/'checkpoints'/'latest.pt',ppo=True)
                result={'run':run.name,'checkpoint_iteration':ck['iteration'],
                        'journals':{n:inspect(run/n,ck['iteration']) for n in JOURNALS},'mode':'preview'}
                if args.apply:
                    result.update(mode='applied',quarantined=recover(run,ck))
                failed=False
            print(json.dumps(result,ensure_ascii=False,indent=2))
            return int(failed)
    except Exception as exc:
        print(f'ERROR: {exc}',file=sys.stderr)
        return 1

if __name__=='__main__':
    raise SystemExit(main())
