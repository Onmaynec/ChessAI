"""Read-only, path-confined Data Factory catalog. Never return positions or input paths."""
from __future__ import annotations

import json
from pathlib import Path
import re

SCHEMA = 'neural_data_factory_v1'
ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}')
CATEGORIES = {'opening','middlegame','endgame','mate1','mate2_plus','capture','check_evasion','promotion','fork'}
PROFILES = {'balanced','positional','tactical'}
STATUSES = {'running','incomplete','interrupted','failed','complete'}


def read_manifest(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size>524288:
        return {}
    try:
        value=json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value,dict) else {}
    except (ValueError,OSError):
        return {}


def natural(value):
    return value if type(value) is int and 0<=value<=100000000 else None


def distribution(value):
    if not isinstance(value,dict):
        return {}
    return {s:{c:natural(n) for c,n in group.items() if c in CATEGORIES and natural(n) is not None}
            for s,group in value.items() if s in ('train','validation') and isinstance(group,dict)}


def catalog(root):
    base=Path(root)/'data_factory'
    rows=[]
    if base.is_symlink() or not base.is_dir():
        return rows
    for sub in sorted(base.iterdir(),key=lambda p:p.name,reverse=True):
        if not ID.fullmatch(sub.name) or sub.is_symlink() or not sub.is_dir():
            continue
        progress=read_manifest(sub/'progress.json')
        meta=read_manifest(sub/'dataset_meta.json')
        if progress.get('schema')!=SCHEMA:
            continue
        status=progress.get('status')
        if not isinstance(status,str):
            status='unknown'
        profile=progress.get('profile')
        if not isinstance(profile,str):
            profile=None
        dataset=sub/'dataset.jsonl'
        published=(status=='complete' and meta.get('factory_schema')==SCHEMA and meta.get('complete') is True
                   and not dataset.is_symlink() and dataset.is_file() and isinstance(meta.get('dataset_sha256'),str)
                   and bool(re.fullmatch(r'[0-9a-f]{64}',meta['dataset_sha256'])))
        rows.append({'id':sub.name,'status':status if status in STATUSES and (status!='complete' or published) else 'unknown',
                     'profile':profile if profile in PROFILES else None,
                     'count':natural(progress.get('count')),'accepted':natural(progress.get('accepted')),
                     'attempt':natural(progress.get('cursor')),'depth':natural(progress.get('depth')),
                     'targets':distribution(progress.get('targets')),'category_splits':distribution(progress.get('category_splits')),
                     'excluded_positions':natural(progress.get('excluded_positions')),
                     'held_families':natural(progress.get('held_families')),
                     'published':published,
                     'dataset_sha256':meta.get('dataset_sha256') if published and isinstance(meta.get('dataset_sha256'),str)
                     and re.fullmatch(r'[0-9a-f]{64}',meta['dataset_sha256']) else None})
        if len(rows)>=50:
            break
    return rows


def register(server):
    @server.app.get('/api/data-factory')
    def data_factory():
        return {'datasets':catalog(server.ROOT),'busy':server.workload_busy(server.ROOT)}
