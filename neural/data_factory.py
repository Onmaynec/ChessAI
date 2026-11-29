"""Neural Data Factory: deterministic native labels, isolated families, transactional resume."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import re
import sqlite3
import tempfile

from chessai_version import ROOT
from .workload import exclusive_workload
from .tactical_learning import atomic_json, experiment_lock
from .tactical_data import hash_file, sparse_fen, children
from .tactics import board, canonical, describe, attacks, enemy, square
from .mastery import targeted_fen, validate_scores

SCHEMA = 'neural_data_factory_v1'
PROFILES = {
    'balanced': ('opening', 'middlegame', 'endgame', 'mate1', 'capture', 'check_evasion', 'promotion', 'fork'),
    'positional': ('opening', 'middlegame', 'endgame'),
    'tactical': ('mate1', 'mate2_plus', 'capture', 'check_evasion', 'promotion', 'fork'),
}
BATCH = 16
HASH_MB = 4
ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}')
MOVE = re.compile(r'[a-h][1-8][a-h][1-8][qrbn]?')
SOURCE_FILES = ('neural/data_factory.py', 'neural/mastery.py', 'neural/tactics.py',
                'neural/tactical_data.py', 'neural/selfplay.py', 'neural/intelligence.py',
                'external_core/uci.py')


def packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(packed(value).encode('utf-8')).hexdigest()


def valid_fen(fen):
    """Strict syntax for scalable exclusions; generated examples also use native legality."""
    if not isinstance(fen, str) or len(fen) > 128 or '\n' in fen or '\r' in fen:
        raise ValueError('Invalid FEN')
    fields = fen.split()
    if len(fields) != 6:
        raise ValueError('FEN must have six fields')
    placement, turn, rights, ep, half, full = fields
    ranks = placement.split('/')
    if len(ranks) != 8 or any(not re.fullmatch(r'[prnbqkPRNBQK1-8]+', r)
                              or sum(int(c) if c.isdigit() else 1 for c in r) != 8 for r in ranks):
        raise ValueError('Invalid FEN board')
    if placement.count('K') != 1 or placement.count('k') != 1 or turn not in ('w', 'b'):
        raise ValueError('Invalid FEN kings or turn')
    if (rights != '-' and (not re.fullmatch(r'[KQkq]{1,4}', rights) or len(set(rights)) != len(rights))
            or ep != '-' and not re.fullmatch(r'[a-h][36]', ep)
            or not half.isdecimal() or not full.isdecimal() or not 0 <= int(half) <= 65535
            or not 1 <= int(full) <= 65535):
        raise ValueError('Invalid FEN state')
    if any(c in 'Pp' for c in ranks[0]+ranks[-1]):
        raise ValueError('Pawn on promotion rank')
    return ' '.join(fields)


def position_key(fen):
    """Conservative overlap: ignore clocks, castling and EP; group reflections."""
    placement, turn, *_ = valid_fen(fen).split()
    return hashlib.sha256(canonical(f'{placement} {turn} - - 0 1').encode()).hexdigest()


def family_key(fen):
    """Material, pawn skeleton and two king zones, normalized by color/file.

    A conservative coarse grouping, not a proof of absence of all near-duplicates.
    """
    fen = valid_fen(fen)
    pieces = list(board(fen))
    if fen.split()[1] == 'b':
        pieces = [p.swapcase() for r in range(7, -1, -1) for p in pieces[r*8:r*8+8]]
    material = tuple(pieces.count(p) for p in 'PNBRQpnbrq')
    def pattern(mirror):
        def mapped(s):
            return s//8*8+(7-s%8 if mirror else s%8)
        pawns = tuple(sorted((p, mapped(i)) for i,p in enumerate(pieces) if p in 'Pp'))
        kings = tuple((mapped(pieces.index(k))//8//2, mapped(pieces.index(k))%8//2) for k in 'Kk')
        return pawns, kings
    return fingerprint((material, min(pattern(False), pattern(True))))


def quotas(count, categories):
    return {c: count//len(categories)+(i < count%len(categories)) for i,c in enumerate(categories)}


def safe_output(path):
    path = Path(path).absolute()
    if path.parent.name != 'data_factory' or not ID.fullmatch(path.name):
        raise ValueError('Output must be a direct child of data_factory/ with a safe ID')
    # Never place a new factory under existing training/checkpoint/build trees.
    blocked = {'runs','models','config','checkpoints','tactical_experiments','benchmark_reports',
               'external_engines','build','.git','.venv','.venv-cuda'}
    if any(p.lower() in blocked or p.lower().startswith('build-search-') for p in path.parts):
        raise ValueError('Factory directory must be separate from training and binaries')
    if any(p.is_symlink() for p in (path,*path.parents)):
        raise ValueError('Symbolic links are not supported for factory directories')
    if path.is_dir() and any(p.is_symlink() for p in path.iterdir()):
        raise ValueError('Symbolic links are not supported inside factory directories')
    return path.resolve()


def suite_inputs(exclude, holdout, suite_folder=None):
    from benchmark.suite import frozen_suites
    folder = Path(suite_folder or ROOT/'benchmark')
    suites = frozen_suites(folder=folder)
    modes = {p.resolve(): 'holdout' for p,_,_ in suites}
    # V4 and local private suites are not distributed. If present, they are pinned too.
    for p in (*folder.glob('private*.json'), *(folder/'private').glob('*.json')):
        if p.is_file():
            modes[p.resolve()] = 'holdout'
    for mode, paths in (('exclude', exclude), ('holdout', holdout)):
        for p in paths:
            path = Path(p).resolve()
            if mode == 'holdout' or path not in modes:
                modes[path] = mode
    inputs = []
    for p,mode in sorted(modes.items(), key=lambda x:str(x[0])):
        if not p.is_file() or not (p.suffix == '.json' or p.name.endswith(('.jsonl','.jsonl.gz'))):
            raise ValueError(f'Expected readable JSON suite or JSONL(.gz): {p}')
        inputs.append({'path':str(p), 'mode':mode, 'sha256':hash_file(p)})
    hashes={i['path']:i['sha256'] for i in inputs}
    if any(hashes[str(p.resolve())]!=sha for p,_,sha in suites):
        raise ValueError('Suite changed while freezing inputs')
    return inputs, {p.name:sha for p,_,sha in suites}


def input_rows(path):
    if path.suffix == '.json':
        payload = json.loads(path.read_text(encoding='utf-8'))
        rows = payload['cases'] if isinstance(payload, dict) else payload
        if not isinstance(rows, list):
            raise ValueError('Expected JSON cases array')
        for row in rows:
            yield valid_fen(row['fen'])
    else:
        opener = gzip.open if path.suffix == '.gz' else open
        with opener(path, 'rt', encoding='utf-8') as stream:
            for n,line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    yield valid_fen(json.loads(line)['fen'])
                except (ValueError, KeyError, TypeError) as exc:
                    raise ValueError(f'Malformed exclusion {path.name}:{n}') from exc


def check_code(config):
    if set(config['code'])!=set(SOURCE_FILES) or any(hash_file(ROOT/p)!=digest for p,digest in config['code'].items()):
        raise ValueError('Factory source changed during generation')


def check_inputs(inputs):
    for item in inputs:
        if hash_file(Path(item['path'])) != item['sha256']:
            raise ValueError('Frozen exclusion changed: '+item['path'])


def exclusion_tables(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS exclusions(key TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS held_families(family TEXT PRIMARY KEY);
    ''')


def index_exclusions(db, inputs):
    counts = []
    for item in inputs:
        path = Path(item['path'])
        n = 0
        for fen in input_rows(path):
            db.execute('INSERT OR IGNORE INTO exclusions VALUES (?)', (position_key(fen),))
            if item['mode'] == 'holdout':
                db.execute('INSERT OR IGNORE INTO held_families VALUES (?)', (family_key(fen),))
            n += 1
        if n < 1 or hash_file(path) != item['sha256']:
            raise ValueError('Empty or changed exclusion: '+str(path))
        counts.append(dict(item, records=n))
    return counts


def connect(path):
    db = sqlite3.connect(path, timeout=5)
    db.execute('PRAGMA foreign_keys=ON')
    db.execute('PRAGMA synchronous=FULL')
    db.execute('PRAGMA journal_mode=DELETE')
    return db


def initialize(db, config):
    exclusion_tables(db)
    db.executescript('''
        CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE families(family TEXT PRIMARY KEY, split TEXT NOT NULL,
                              UNIQUE(family,split));
        CREATE TABLE records(attempt INTEGER PRIMARY KEY, key TEXT UNIQUE NOT NULL,
                             family TEXT NOT NULL, split TEXT NOT NULL, category TEXT NOT NULL,
                             payload TEXT NOT NULL,
                             FOREIGN KEY(family,split) REFERENCES families(family,split));
        CREATE TABLE rejects(reason TEXT PRIMARY KEY,n INTEGER NOT NULL);
    ''')
    with db:
        stats = index_exclusions(db, config['inputs'])
        db.executemany('INSERT INTO settings VALUES (?,?)', (
            ('config', packed(config)), ('cursor','0'), ('input_stats', packed(stats)),
        ))


def setting(db,key):
    r = db.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
    if r is None:
        raise ValueError('Missing factory state: '+key)
    return json.loads(r[0])


def counts_for(db):
    return Counter({(split,cat):n for split,cat,n in db.execute(
        'SELECT split,category,count(*) FROM records GROUP BY split,category')})


def validate_journal(db,config):
    if db.execute('PRAGMA quick_check').fetchone()[0]!='ok' or db.execute('PRAGMA foreign_key_check').fetchone():
        raise ValueError('Corrupt factory journal')
    if setting(db,'config')!=config:
        raise ValueError('Frozen configuration, code, teacher or exclusions changed')
    cursor=setting(db,'cursor')
    counts=counts_for(db)
    if (type(cursor) is not int or cursor<0 or any(s not in config['targets'] or c not in config['targets'][s]
            or n>config['targets'][s][c] for (s,c),n in counts.items())):
        raise ValueError('Invalid factory cursor or quotas')
    maximum=db.execute('SELECT max(attempt) FROM records').fetchone()[0]
    rejected=db.execute('SELECT coalesce(sum(n),0) FROM rejects').fetchone()[0]
    if (maximum is not None and maximum>=cursor) or rejected+sum(counts.values())!=cursor:
        raise ValueError('Journal cursor and accepted/rejected records disagree')
    return counts


def summary(db,config,status):
    counts = counts_for(db)
    return {
        'schema': SCHEMA, 'status':status, 'profile':config['profile'], 'depth':config['depth'],
        'seed':config['seed'], 'count':config['count'], 'cursor':setting(db,'cursor'),
        'accepted':sum(counts.values()), 'targets':config['targets'],
        'category_splits':{s:{c:counts[s,c] for c in target} for s,target in config['targets'].items()},
        'rejected':dict(db.execute('SELECT reason,n FROM rejects ORDER BY reason')),
        'excluded_positions':db.execute('SELECT count(*) FROM exclusions').fetchone()[0],
        'held_families':db.execute('SELECT count(*) FROM held_families').fetchone()[0],
    }


def propose(bridge, rng, focus):
    from external_core.uci import START_FEN
    if focus in ('opening','middlegame'):
        state = bridge.new(1,START_FEN)
        limit = rng.randint(4,18) if focus == 'opening' else rng.randint(24,68)
        # Random legal trajectories are local generated examples, not copied puzzles.
        for _ in range(limit):
            if state['finished']:
                return None
            moves = state['legal_moves']
            b = board(state['fen'])
            weights = [3 if b[square(m[2:4])] != '.' and focus == 'middlegame' else 1 for m in moves]
            state = bridge.step(1,rng.choices(moves,weights=weights)[0])
        return state, 'trajectory'
    if focus == 'endgame':
        fen = sparse_fen(rng,extra=bool(rng.randrange(2)))
    else:
        fen = targeted_fen(rng,focus)
    if not fen:
        return None
    try:
        return bridge.new(1,fen), 'synthetic'
    except RuntimeError:
        if bridge.proc.poll() is not None:
            raise
        return None


def capture(fen,move):
    b = board(fen)
    src,dst = square(move[:2]),square(move[2:4])
    return b[dst] != '.' or (b[src].lower() == 'p' and src%8 != dst%8)


def checked(fen):
    b = board(fen)
    side = fen.split()[1]
    k = b.index('K' if side == 'w' else 'k')
    return any(enemy(p,side) and k in attacks(b,i) for i,p in enumerate(b))


def matches(focus,fen,move,after,score):
    if focus == 'capture':
        return capture(fen,move)
    if focus == 'promotion':
        return len(move) == 5
    if focus == 'fork':
        return any(t['kind']=='fork' for t in describe(fen,move,after,score))
    return True


class NativeWorker:
    """Each lane owns its own bridge and synchronous request/response UCI process."""
    def __init__(self,engine,depth,stack):
        from neural.selfplay import ChessBridge
        from external_core.uci import UCI
        self.bridge = stack.enter_context(ChessBridge(engine))
        self.uci = stack.enter_context(UCI(engine,('uci',)))
        if not self.uci.name.startswith('ChessAI-Core-'):
            raise ValueError('Factory teacher must be a trusted local ChessAI Core')
        self.uci.set_option('Hash',HASH_MB)
        self.uci.set_option('Threads',1,False)
        self.uci.set_option('Use Null Move','false',False)
        self.uci.ready()
        self.depth = depth

    def identity(self):
        return {'name':self.uci.name, 'options':dict(self.uci.applied_options),
                'advertised':{k:list(v) for k,v in self.uci.options.items()}}

    def label(self,state,focus):
        fen = state['fen']
        if state['finished'] or len(state['legal_moves']) < 2:
            return None
        if focus == 'check_evasion' and not checked(fen):
            return None
        moves = children(self.bridge,state)
        side = fen.split()[1]
        win = '1-0' if side=='w' else '0-1'
        immediate = sorted(m for m,s in moves.items() if s['finished'] and s['result']==win and s['reason']=='checkmate')
        if focus == 'mate1' and not immediate or focus == 'mate2_plus' and immediate:
            return None
        if focus in ('capture','fork','promotion') and not any(matches(focus,fen,m,s['fen'],0) for m,s in moves.items()):
            return None
        scores = {}
        for m,s in sorted(moves.items()):
            if s['finished']:
                scores[m] = 29999 if s['result']==win else 0 if s['result']=='1/2-1/2' else -29999
                continue
            self.uci.new_game()
            answer = self.uci.analyse(s['fen'],s['legal_moves'],depth=self.depth)
            if not answer['lines']:
                raise RuntimeError('Teacher returned no complete label')
            line = answer['lines'][0]
            score = line['score']
            if (not score or score['kind']!='cp' or score['bound']!='exact' or line['pv'][0]!=answer['bestmove']
                    or line['depth'] is None or (line['depth'] < self.depth and abs(score['value']) < 29000)):
                raise RuntimeError('Incomplete or unsupported teacher score; batch not committed')
            v = -score['value']
            scores[m] = v-1 if v>=29000 else v+1 if v<=-29000 else v
        best = max(scores.values())
        accepted = sorted(m for m,v in scores.items() if (v==best if abs(best)>=29000 else v>=best-35))
        choices = sorted(m for m,v in scores.items() if v==best and matches(focus,fen,m,moves[m]['fen'],best))
        if not choices or (focus=='mate2_plus' and best<29000):
            return None
        if focus in ('capture','fork'):
            others = [v for m,v in scores.items() if m not in accepted]
            if not others or best-max(others)<100:
                return None
        chosen = choices[0]
        row = {'fen':fen, 'legal':sorted(moves), 'accepted':accepted, 'move_scores':scores, 'teacher_cp':best,
               'category':focus, 'evidence':describe(fen,chosen,moves[chosen]['fen'],best),
               'teacher_best_move':chosen, 'mate1_proven':bool(immediate)}
        validate_scores(row)
        return row

    def attempts(self, jobs, seed):
        result = []
        for i,focus in jobs:
            p = propose(self.bridge,random.Random(seed*1000003+i),focus)
            if p is None:
                result.append((i,None,'proposal'));continue
            state,origin = p
            row = self.label(state,focus)
            if row is None:
                result.append((i,None,'unsuitable'));continue
            row.update(source=f'factory:{seed}:{i}',origin=origin,attempt=i)
            result.append((i,row,None))
        return result


def allocate(db,config,counts,row):
    key = position_key(row['fen'])
    family = family_key(row['fen'])
    if db.execute('SELECT 1 FROM exclusions WHERE key=?',(key,)).fetchone():
        return 'excluded_position'
    if db.execute('SELECT 1 FROM held_families WHERE family=?',(family,)).fetchone():
        return 'heldout_family'
    if db.execute('SELECT 1 FROM records WHERE key=?',(key,)).fetchone():
        return 'duplicate'
    cat = row['category']
    fixed = db.execute('SELECT split FROM families WHERE family=?',(family,)).fetchone()
    choices = [s for s,target in config['targets'].items() if counts[s,cat]<target[cat]
               and (not fixed or s==fixed[0])]
    if not choices:
        return 'family_or_quota'
    # Prefer largest relative category deficit, with a deterministic tie-break.
    def rank(s):
        goal = config['targets'][s][cat]
        return ((goal-counts[s,cat])/goal, fingerprint((config['seed'],family,s)))
    split=max(choices,key=rank)
    db.execute('INSERT OR IGNORE INTO families VALUES (?,?)',(family,split))
    row.update(family_id=family,position_key=key,split=split)
    db.execute('INSERT INTO records VALUES (?,?,?,?,?,?)',
               (row['attempt'],key,family,split,cat,packed(row)))
    counts[split,cat]+=1
    return None


def reject(db,reason):
    db.execute('INSERT INTO rejects VALUES (?,1) ON CONFLICT(reason) DO UPDATE SET n=n+1',(reason,))


def validate_record(row,config,bridge,db,counts,prior_attempt):
    if not isinstance(row,dict) or type(row.get('attempt')) is not int or row['attempt']<=prior_attempt:
        raise ValueError('Invalid or unordered attempt')
    if row['source'] != f"factory:{config['seed']}:{row['attempt']}":
        raise ValueError('Invalid attempt provenance')
    key = position_key(row['fen']);family = family_key(row['fen'])
    if key!=row['position_key'] or family!=row['family_id']:
        raise ValueError('Position/family identity mismatch')
    if db.execute('SELECT 1 FROM exclusions WHERE key=?',(key,)).fetchone() or db.execute(
            'SELECT 1 FROM held_families WHERE family=?',(family,)).fetchone():
        raise ValueError('Holdout/excluded data leakage')
    legal = row['legal'];accepted=row['accepted']
    if (not legal or not accepted or legal!=sorted(set(legal)) or accepted!=sorted(set(accepted))
            or not set(accepted)<=set(legal) or not all(MOVE.fullmatch(m) for m in legal)):
        raise ValueError('Invalid all-legal teacher data')
    validate_scores(row)
    best=row['teacher_cp']
    expected=sorted(m for m,v in row['move_scores'].items() if (v==best if abs(best)>=29000 else v>=best-35))
    if accepted!=expected or row['teacher_best_move'] not in accepted or row['move_scores'][row['teacher_best_move']]!=best:
        raise ValueError('Invalid best move or accepted set')
    split,cat=row['split'],row['category']
    if split not in config['targets'] or cat not in config['targets'][split] or cat!=PROFILES[config['profile']][row['attempt']%len(PROFILES[config['profile']])]:
        raise ValueError('Invalid split/category provenance')
    if row['origin'] != ('trajectory' if cat in ('opening','middlegame') else 'synthetic'):
        raise ValueError('Invalid origin')
    s=bridge.new(2,row['fen'])
    if s['finished'] or s['fen']!=row['fen'] or sorted(s['legal_moves'])!=legal:
        raise ValueError('Native legality mismatch')
    child=bridge.step(2,row['teacher_best_move'])
    if not matches(cat,row['fen'],row['teacher_best_move'],child['fen'],best):
        raise ValueError('Category does not match the best move')
    if cat=='check_evasion' and not checked(row['fen']):
        raise ValueError('Check evasion must start in check')
    if cat=='mate1' or row['mate1_proven']:
        immediate=[]
        win='1-0' if row['fen'].split()[1]=='w' else '0-1'
        for m in legal:
            bridge.new(2,row['fen'])
            c=bridge.step(2,m)
            if c['finished'] and c['result']==win and c['reason']=='checkmate':
                immediate.append(m)
        if not immediate or row['mate1_proven'] is not True or best!=29999 or accepted!=immediate:
            raise ValueError('Mate-in-one proof mismatch')
    if cat=='mate2_plus' and (best<29000 or row['mate1_proven']):
        raise ValueError('Invalid teacher-reported longer mate')
    if cat in ('fork','capture'):
        others=[v for m,v in row['move_scores'].items() if m not in accepted]
        if not others or best-max(others)<100:
            raise ValueError('Insufficient teacher score separation')
    old=db.execute('SELECT split FROM verified_families WHERE family=?',(family,)).fetchone()
    if old and old[0]!=split:
        raise ValueError('Train/validation family leakage')
    db.execute('INSERT OR IGNORE INTO verified_families VALUES (?,?)',(family,split))
    try:
        db.execute('INSERT INTO verified_positions VALUES (?)',(key,))
    except sqlite3.IntegrityError as exc:
        raise ValueError('Duplicate/reflected position') from exc
    counts[split,cat]+=1
    return row['attempt']


def scan_dataset(path,config,engine,db):
    from neural.selfplay import ChessBridge
    db.executescript('CREATE TABLE verified_positions(key TEXT PRIMARY KEY); CREATE TABLE verified_families(family TEXT PRIMARY KEY,split TEXT);')
    counts=Counter();last=-1;legal_total=0;mates=0;min_cp=30000;max_cp=-30000
    with ChessBridge(engine) as bridge,path.open(encoding='utf-8') as stream:
        for line in stream:
            row=json.loads(line)
            last=validate_record(row,config,bridge,db,counts,last)
            legal_total+=len(row['legal'])
            mates+=row['mate1_proven'] is True
            min_cp=min(min_cp,row['teacher_cp']);max_cp=max(max_cp,row['teacher_cp'])
    actual={s:{c:counts[s,c] for c in target} for s,target in config['targets'].items()}
    if actual!=config['targets'] or sum(counts.values())!=config['count']:
        raise ValueError('Dataset does not meet frozen category quotas')
    return {'rows':sum(counts.values()),'category_splits':actual,'mean_legal_moves':legal_total/config['count'],
            'mate1_rows':mates,'teacher_cp_range':[min_cp,max_cp],
            'families':dict(db.execute('SELECT split,count(*) FROM verified_families GROUP BY split')),
            'canonical_overlaps':0,'holdout_family_overlaps':0,'split_family_overlaps':0}


def verify_dataset(folder,engine,relabel=0):
    """Independent, read-only verification; do not trust the generation journal."""
    folder=safe_output(folder)
    path=folder/'dataset.jsonl'
    meta=json.loads((folder/'dataset_meta.json').read_text(encoding='utf-8'))
    config=meta['factory_config']
    if (meta.get('factory_schema')!=SCHEMA or not meta.get('complete') or meta.get('schema')!='tactical_data_v3'
            or config.get('schema')!=SCHEMA or hash_file(path)!=meta['dataset_sha256']
            or hash_file(engine)!=config['engine_sha256'] or meta['engine_sha256']!=config['engine_sha256']
            or meta['suite_hashes']!=config['suite_hashes']):
        raise ValueError('Incomplete, changed or incompatible factory dataset')
    categories=PROFILES[config['profile']]
    expected={'train':quotas(config['count']-config['validation_count'],categories),
              'validation':quotas(config['validation_count'],categories)}
    if (config['targets']!=expected or not len(categories)<=config['validation_count']<=config['count']-len(categories)
            or config['position_policy']!='board_turn_symmetry_v1' or config['family_policy']!='material_pawns_king_zones_v1'):
        raise ValueError('Invalid frozen quota/family configuration')
    # New local public/private suites are always checked too; a stale data set may fail.
    current,suite_hashes=suite_inputs([],[])
    if suite_hashes!=config['suite_hashes'] or any(i not in config['inputs'] for i in current):
        raise ValueError('Benchmark/holdout inventory changed; create a new dataset')
    check_inputs(config['inputs'])
    with tempfile.TemporaryDirectory(prefix='factory-audit-') as td,closing(connect(Path(td)/'audit.sqlite3')) as db:
        exclusion_tables(db)
        with db:
            index_exclusions(db,config['inputs'])
            report=scan_dataset(path,config,engine,db)
    check_inputs(config['inputs'])
    if hash_file(path)!=meta['dataset_sha256'] or hash_file(engine)!=config['engine_sha256']:
        raise ValueError('Dataset or engine changed during verification')
    if report!=meta['quality'] or meta['category_splits']!=report['category_splits']:
        raise ValueError('Quality metadata mismatch')
    if relabel:
        if not 1<=relabel<=min(config['count'],100):
            raise ValueError('Relabel sample must contain 1..100 available rows')
        check_code(config)
        chosen=set(random.Random(config['seed']).sample(range(config['count']),relabel))
        with ExitStack() as stack,path.open(encoding='utf-8') as f:
            lane=NativeWorker(Path(engine),config['depth'],stack)
            if lane.identity()!=config['teacher']:
                raise ValueError('Teacher identity changed')
            for i,line in enumerate(f):
                if i not in chosen:
                    continue
                r=json.loads(line)
                row=lane.label(lane.bridge.new(1,r['fen']),r['category'])
                if row is None or any(r[k]!=v for k,v in row.items()):
                    raise ValueError('Teacher relabel mismatch: '+r['source'])
        check_inputs(config['inputs'])
        if hash_file(path)!=meta['dataset_sha256'] or hash_file(engine)!=config['engine_sha256']:
            raise ValueError('Input changed during relabel')
        report=dict(report,relabelled=relabel)
    return report


def publish(db,out,config,engine):
    check_code(config)
    check_inputs(config['inputs'])
    if hash_file(engine)!=config['engine_sha256']:
        raise ValueError('Teacher binary changed')
    path=out/'dataset.jsonl';meta_path=out/'dataset_meta.json';tmp=out/'dataset.jsonl.tmp'
    if meta_path.exists():
        return verify_dataset(out,engine)
    with tmp.open('w',encoding='utf-8',newline='\n') as f:
        for payload, in db.execute('SELECT payload FROM records ORDER BY attempt'):
            f.write(payload+'\n')
        f.flush();os.fsync(f.fileno())
    with tempfile.TemporaryDirectory(prefix='factory-publish-') as td,closing(connect(Path(td)/'audit.sqlite3')) as audit:
        exclusion_tables(audit)
        with audit:
            index_exclusions(audit,config['inputs'])
            quality=scan_dataset(tmp,config,engine,audit)
    sha=hash_file(tmp)
    check_code(config)
    if path.exists():
        if hash_file(path)!=sha:
            raise ValueError('Existing unpublished dataset differs; refusing overwrite')
        tmp.unlink()
    else:
        os.replace(tmp,path)
    check_inputs(config['inputs'])
    if hash_file(engine)!=config['engine_sha256']:
        raise ValueError('Teacher changed during publication')
    meta={'schema':'tactical_data_v3','factory_schema':SCHEMA,'factory_config':config,
          'complete':True,'dataset_sha256':sha,'engine_sha256':config['engine_sha256'],
          'suite_hashes':config['suite_hashes'],'score_schema':'all_legal_cp_v1',
          'counts':dict(Counter({cat:sum(t[cat] for t in config['targets'].values()) for cat in PROFILES[config['profile']]})),
          'splits':{s:sum(t.values()) for s,t in config['targets'].items()},
          'category_splits':quality['category_splits'],'quality':quality}
    atomic_json(meta_path,meta)  # publication marker is written last
    return quality


@exclusive_workload
def generate(engine,out,count,validation,profile,depth,seed,workers,attempts,exclude=(),holdout=(),resume=False):
    engine=Path(engine).resolve();out=safe_output(out)
    categories=PROFILES[profile]
    if (not engine.is_file() or not len(categories)<=validation<=count-len(categories) or count>1000000
            or not 1<=depth<=4 or not 0<=seed<=2147483647 or not 1<=workers<=8 or not 1<=attempts<=100000000):
        raise ValueError('Invalid factory parameters; each split needs at least one row per category')
    inputs,suites=suite_inputs(exclude,holdout)
    if any(Path(i['path']).is_relative_to(out) for i in inputs):
        raise ValueError('Cannot use this factory output as an input')
    config={'schema':SCHEMA,'profile':profile,'count':count,'validation_count':validation,'depth':depth,'seed':seed,
            'targets':{'train':quotas(count-validation,categories),'validation':quotas(validation,categories)},
            'engine_sha256':hash_file(engine),'suite_hashes':suites,'inputs':inputs,
            'code':{p:hash_file(ROOT/p) for p in SOURCE_FILES},'python':platform.python_version(),
            'position_policy':'board_turn_symmetry_v1','family_policy':'material_pawns_king_zones_v1'}
    if resume and not out.is_dir():
        raise ValueError('No factory to resume')
    out.mkdir(parents=True,exist_ok=resume)
    safe_output(out)
    with experiment_lock(out),ExitStack() as stack:
        lanes=[NativeWorker(engine,depth,stack) for _ in range(workers)]
        config['teacher']=lanes[0].identity()
        if any(w.identity()!=config['teacher'] for w in lanes):
            raise ValueError('Worker teacher identities differ')
        db_path=out/'generation.sqlite3'
        initial=out/'initial_config.json'
        if not db_path.is_file():
            if resume:
                if not initial.is_file() or json.loads(initial.read_text(encoding='utf-8'))!=config or (out/'dataset_meta.json').exists() or (out/'dataset.jsonl').exists():
                    raise ValueError('Missing durable journal or changed initial configuration')
            else:
                atomic_json(initial,config)
            # An interrupted exclusion index never becomes the authoritative DB.
            stage=out/'generation.sqlite3.tmp'
            for p in (stage,Path(str(stage)+'-journal')):
                if p.exists():
                    p.unlink()
            with closing(connect(stage)) as staged:
                initialize(staged,config)
            os.replace(stage,db_path)
        with closing(connect(db_path)) as db:
            counts=validate_journal(db,config)
            state=summary(db,config,'running')
            atomic_json(out/'progress.json',state)
            try:
                cursor=setting(db,'cursor')
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    while sum(counts.values())<count and cursor<attempts:
                        jobs=[[] for _ in lanes];results=[]
                        for i in range(cursor,min(cursor+BATCH,attempts)):
                            cat=categories[i%len(categories)]
                            if all(counts[s,cat]>=target[cat] for s,target in config['targets'].items()):
                                results.append((i,None,'quota'))
                            else:
                                jobs[(i-cursor)%workers].append((i,cat))
                        pending=[pool.submit(lane.attempts,j,seed) for lane,j in zip(lanes,jobs) if j]
                        for future in pending:
                            results.extend(future.result())
                        # Only the ordered prefix is committed; no worker writes the journal.
                        with db:
                            for i,row,reason in sorted(results,key=lambda x:x[0]):
                                if i!=cursor:
                                    raise RuntimeError('Incomplete attempt batch')
                                cat=categories[i%len(categories)]
                                if all(counts[s,cat]>=target[cat] for s,target in config['targets'].items()):
                                    reason='quota'
                                elif row is not None:
                                    reason=allocate(db,config,counts,row)
                                if reason:
                                    reject(db,reason)
                                cursor=i+1
                                if sum(counts.values())==count:
                                    break
                            db.execute("UPDATE settings SET value=? WHERE key='cursor'",(str(cursor),))
                        state=summary(db,config,'running')
                        atomic_json(out/'progress.json',state)
                        if (state['accepted']!=0 and state['cursor']%128<BATCH) or state['accepted']==count:
                            print(f"[FACTORY] {state['accepted']}/{count}; attempt {cursor}/{attempts}",flush=True)
                if sum(counts.values())!=count:
                    state=summary(db,config,'incomplete')
                    atomic_json(out/'progress.json',state)
                    print('[FACTORY] Quotas not met; journal preserved. Resume with larger --attempts.',flush=True)
                    return state
                publish(db,out,config,engine)
                state=summary(db,config,'complete')
                atomic_json(out/'progress.json',state)
                print('[FACTORY] Verified dataset:',out/'dataset.jsonl',flush=True)
                return state
            except BaseException as exc:
                state=summary(db,config,'interrupted' if isinstance(exc,KeyboardInterrupt) else 'failed')
                atomic_json(out/'progress.json',state)
                raise


def wizard(engine):
    print('Neural Data Factory: 1. Новый набор  2. Возобновить  3. Проверить')
    alternate=input(f'Учитель [{engine}]; Enter или путь к прежнему exe: ').strip().strip(chr(34))
    if alternate:
        engine=Path(alternate).resolve()
    action=input('Действие: ').strip()
    name=input('Имя каталога (латиница/цифры/_/-): ').strip()
    out=safe_output(ROOT/'data_factory'/name)
    if action=='3':
        from .workload import workload_lock
        with workload_lock():
            print(json.dumps(verify_dataset(out,engine),ensure_ascii=False,indent=2))
        return
    if action=='2':
        if (out/'generation.sqlite3').is_file():
            with closing(sqlite3.connect(out/'generation.sqlite3')) as db:
                cfg=setting(db,'config')
        else:
            cfg=json.loads((out/'initial_config.json').read_text(encoding='utf-8'))
        settings={k:cfg[k] for k in ('count','profile','depth','seed')}
        settings['validation']=cfg['validation_count']
        exclude=[Path(x['path']) for x in cfg['inputs'] if x['mode']=='exclude']
        holdout=[Path(x['path']) for x in cfg['inputs'] if x['mode']=='holdout']
    elif action=='1':
        settings={'profile':input('Профиль balanced / positional / tactical [balanced]: ').strip() or 'balanced',
                  'count':int(input('Число позиций [64]: ') or '64'),
                  'validation':int(input('Validation [16]: ') or '16'),
                  'depth':int(input('Глубина учителя [2]: ') or '2'),
                  'seed':int(input('Seed [9702026]: ') or '9702026')}
        exclude=[Path(x.strip()) for x in input('Исключить JSONL/GZ (пути через ;, или Enter): ').split(';') if x.strip()]
        holdout=[Path(x.strip()) for x in input('Дополнительный закрытый holdout (пути через ;, или Enter): ').split(';') if x.strip()]
    else:
        raise ValueError('Invalid action')
    workers=int(input('Параллельных CPU workers [2]: ') or '2')
    attempts=int(input('Общий лимит попыток [20000]: ') or '20000')
    result=generate(engine,out,**settings,workers=workers,attempts=attempts,exclude=exclude,holdout=holdout,resume=action=='2')
    if result['status']!='complete':
        raise SystemExit(2)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='action',required=True)
    g=sub.add_parser('generate')
    g.add_argument('--engine',type=Path,required=True);g.add_argument('--output',type=Path,required=True)
    g.add_argument('--profile',choices=PROFILES,default='balanced')
    g.add_argument('--count',type=int,default=64);g.add_argument('--validation',type=int,default=16)
    g.add_argument('--depth',type=int,default=2);g.add_argument('--seed',type=int,default=9702026)
    g.add_argument('--workers',type=int,default=2);g.add_argument('--attempts',type=int,default=20000)
    g.add_argument('--exclude',action='append',type=Path,default=[])
    g.add_argument('--holdout',action='append',type=Path,default=[])
    g.add_argument('--resume',action='store_true')
    v=sub.add_parser('verify');v.add_argument('--engine',type=Path,required=True);v.add_argument('--output',type=Path,required=True);v.add_argument('--relabel',type=int,default=0)
    w=sub.add_parser('wizard');w.add_argument('--engine',type=Path,required=True)
    args=parser.parse_args(argv)
    try:
        if args.action=='generate':
            result=generate(**{k:v for k,v in vars(args).items() if k not in ('action','output')},out=args.output)
            if result['status']!='complete':
                return 2
        elif args.action=='verify':
            from .workload import workload_lock
            with workload_lock():
                print(json.dumps(verify_dataset(args.output,args.engine.resolve(),args.relabel),ensure_ascii=False,indent=2))
        else:
            wizard(args.engine.resolve())
    except (ValueError,RuntimeError,OSError,sqlite3.Error,KeyError,TypeError) as exc:
        parser.exit(1,f'[FACTORY] {exc}\n')
    return 0


if __name__=='__main__':
    raise SystemExit(main())
