"""Standalone manifest-verified updater for an existing supported installation.
Only changed tracked source files; never training data or a compiled engine.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sys
from uuid import uuid4

BASE = Path(__file__).resolve().parent

def sha(data):
    return hashlib.sha256(data).hexdigest()

def safe_path(root, name):
    p=PurePosixPath(name)
    if (p.is_absolute() or not p.parts or any(x in ('..','.') for x in p.parts)
            or '\\' in name or ':' in name):
        raise ValueError(f'Unsafe path: {name}')
    dest=root.joinpath(*p.parts)
    if any(x.is_symlink() for x in [dest,*dest.parents] if x==root or root in x.parents):
        raise ValueError(f'Symlink path: {name}')
    if not dest.resolve().is_relative_to(root):
        raise ValueError(f'Unsafe path: {name}')
    return dest

def allowed(name):
    p=PurePosixPath(name)
    blocked={'runs','tactical_experiments','data_factory','benchmark_reports','models','config','external_engines',
             'model_catalog_sessions','build','dist','.git','.venv','.venv-cuda','output',
             'patch_backups','migration_reports','.local-upgrade-backups'}
    return bool(p.parts and not (p.parts[0]=='benchmark' and ('private' in p.name.lower() or p.name=='suite_v4.json')) and p.parts[0] not in blocked and not p.parts[0].startswith('build-search-') and p.suffix.lower() not in
                ('.pt','.pth','.ckpt','.exe','.jsonl','.gz','.log','.zip'))

def preflight(package, target):
    package=Path(package).resolve();target=Path(target).resolve()
    if target==package or target in package.parents or package in target.parents:
        raise ValueError('Extract the package OUTSIDE the installation')
    if not (target/'neural/selfplay.py').is_file() or not (target/'VERSION').is_file():
        raise ValueError('Target does not look like ChessAI installation')
    manifest=json.loads((package/'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('schema')!='chessai_update_v1':
        raise ValueError('Wrong manifest')
    if (target/'VERSION').read_text(encoding='utf-8').strip() not in (manifest['base_version'],manifest['version']):
        raise ValueError('Unsupported target version')
    rows=[];seen=set()
    for item in manifest['files']:
        name=item['path']
        if name in seen or not allowed(name):
            raise ValueError(f'Unexpected or protected file: {name}')
        seen.add(name)
        source=safe_path(package/'payload',name)
        dest=safe_path(target,name)
        data=source.read_bytes()
        if sha(data)!=item['sha256']:
            raise ValueError(f'Package checksum mismatch: {name}')
        current=sha(dest.read_bytes()) if dest.is_file() else None
        if dest.exists() and not dest.is_file():
            raise ValueError(f'Not a regular destination file: {name}')
        if current==item['sha256']:continue
        if current!=item['base_sha256']:
            raise ValueError(f'Local changes or unsupported baseline: {name}; nothing modified')
        rows.append((name,dest,data,current))
    return manifest,rows

def apply(package,target,*,apply_changes=False):
    package=Path(package).resolve();target=Path(target).resolve()
    manifest,rows=preflight(package,target)
    report={'version':manifest['version'],'files_to_update':[r[0] for r in rows],'mode':'preview'}
    if not apply_changes or not rows:return report
    # Load the new workload module from the checked payload, including on old installations.
    sys.path.insert(0,str(target))
    sys.path.insert(0,str(package/'payload'))
    from neural.workload import workload_lock
    with workload_lock(target):
        manifest,rows=preflight(package,target)
        backup=target/'.local-upgrade-backups'/('v'+manifest['version']+'-'+uuid4().hex)
        backup.mkdir(parents=True,exist_ok=False)
        # Save all original bytes before modifying any target.
        for name,dest,data,current in rows:
            if current is not None:
                out=backup/name;out.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(dest,out)
                if sha(out.read_bytes())!=current:raise ValueError(f'Backup mismatch: {name}')
        (backup/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
        changed=[]
        try:
            for name,dest,data,current in rows:
                actual=sha(dest.read_bytes()) if dest.is_file() else None
                if actual!=current:raise ValueError(f'Target changed during update: {name}')
                dest.parent.mkdir(parents=True,exist_ok=True)
                temp=dest.with_name(dest.name+'.'+uuid4().hex+'.tmp')
                try:
                    temp.write_bytes(data)
                    if sha(temp.read_bytes())!=sha(data):raise ValueError(f'Copy verification failed: {name}')
                    os.replace(temp,dest)
                    changed.append((name,dest,current))
                finally:temp.unlink(missing_ok=True)
        except BaseException:
            for name,dest,current in reversed(changed):
                if current is None:dest.unlink(missing_ok=True)
                else:
                    temp=dest.with_name(dest.name+'.'+uuid4().hex+'.tmp')
                    shutil.copy2(backup/name,temp)
                    os.replace(temp,dest)
            raise
        return {**report,'mode':'applied','backup':str(backup),'updated':len(changed)}

def main():
    p=argparse.ArgumentParser(description='Безопасное обновление ChessAI; по умолчанию только проверка')
    p.add_argument('--target',type=Path,required=True)
    p.add_argument('--apply',action='store_true',help='Закройте ВСЕ старые процессы ChessAI, затем примените обновление')
    a=p.parse_args()
    try:print(json.dumps(apply(BASE,a.target,apply_changes=a.apply),ensure_ascii=False,indent=2))
    except Exception as exc:p.exit(1,f'ERROR: {exc}\n')

if __name__=='__main__':
    main()
