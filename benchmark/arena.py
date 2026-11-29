"""Evaluation 2.0: local, read-only, mixed-engine paired arena and V5 diagnostics.

Run python -m benchmark.arena --help. No engine installation, training, or promotion.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import datetime, timezone
import gzip
from itertools import combinations
import json
from pathlib import Path
import platform
import random
import re
import subprocess
from time import perf_counter

from chessai_version import project_version, ROOT
from neural.workload import exclusive_workload
from .run import digest, make_starts, timing
from .eval_v5 import PUBLIC_SUITE, validate_suite, category_metrics
from .stats import paired_rows, percentile, rating_report, score, summary
from .suite import signature

KINDS = ('policy', 'hybrid', 'mcts', 'core', 'stockfish', 'lc0')
SCHEMA = 'intelligence_evaluation_v2'


def write_json(path,value):
    # Atomic replace with retries for Windows reader-sharing races; strict JSON.
    from neural.selfplay import atomic_json
    json.dumps(value,allow_nan=False)
    atomic_json(path,value)


def parse_spec(raw):
    name, sep, value = raw.partition('=')
    kind, colon, path = value.partition(':')
    if not sep or not re.fullmatch(r'[A-Za-z0-9_.-]{1,48}', name) or kind not in KINDS:
        raise ValueError('Expected NAME=policy:CHECKPOINT, hybrid:CHECKPOINT, mcts:CHECKPOINT, core[:EXECUTABLE], stockfish or lc0')
    if (kind in ('policy','hybrid','mcts') and not path) or (colon and (not path or kind not in ('policy','hybrid','mcts','core'))):
        raise ValueError('Specify a checkpoint for policy/hybrid/mcts or an optional trusted executable for core')
    return {'name': name, 'kind': kind, 'checkpoint': Path(path).resolve() if path and kind!='core' else None,
            'executable': Path(path).resolve() if path and kind=='core' else None}


def check_cancel(output):
    if (output/'cancel.request').is_file():
        raise KeyboardInterrupt('Arena stopped by user')


def grace_ms(budget):
    return max(50, budget * .1)


def file_identity(path):
    return {'path':str(path), 'sha256':digest(path)}


def revision():
    try:
        commit = subprocess.check_output(['git','rev-parse','HEAD'], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
        dirty = bool(subprocess.check_output(['git','status','--porcelain','--untracked-files=normal'], cwd=ROOT, text=True))
    except (OSError, subprocess.CalledProcessError):
        commit, dirty = None, None
    # Record source identity even when installed from ZIP (including dependencies of the evaluator).
    files = ['VERSION','chessai_version.py',*[p.relative_to(ROOT).as_posix()
        for folder in ('benchmark','neural','external_core')
        for p in sorted((ROOT/folder).glob('*.py')) if not p.name.startswith('test_')]]
    return {'version':project_version(), 'git_commit':commit, 'dirty':dirty,
            'source_sha256':{p:digest(ROOT/p) for p in files}}


def material(fen):
    placement = fen.split()[0].lower()
    if len(placement.split('/')) != 8 or any(c not in 'pnbrqk12345678/' for c in placement):
        raise ValueError('Invalid FEN placement')
    if any(sum(int(c) if c.isdigit() else 1 for c in row) != 8 for row in placement.split('/')):
        raise ValueError('Invalid FEN rank')
    return tuple(placement.count(c) for c in 'pnbrqk')


def audit(paths, cases, cancel=None):
    """Scan supplied canonical FEN records, including archived gzip JSONL, with source hashes."""
    from neural.tactics import canonical
    targets = defaultdict(set)
    for c in cases:
        targets[canonical(c['fen'])].add(c['id'])
    materials = {material(c['fen']) for c in cases}
    hits = set()
    checked = bad = 0
    sources = []
    for path in sorted(set(paths)):
        identity = file_identity(path)
        count = malformed = 0
        opener = gzip.open if path.suffix == '.gz' else open
        if cancel:cancel()
        print('[AUDIT]', path, flush=True)
        with opener(path, 'rb') as f:
            for index,line in enumerate(f,1):
                if cancel and index%1024==0:cancel()
                if not line.strip():
                    continue
                try:
                    fen = json.loads(line)['fen']
                    if not isinstance(fen, str) or len(fen.split()) != 6 or fen.split()[1] not in ('w','b'):
                        raise ValueError('Invalid FEN record')
                    if material(fen) in materials:
                        hits.update(targets.get(canonical(fen), ()))
                    count += 1
                except (ValueError, KeyError, TypeError, IndexError, AttributeError):
                    malformed += 1
        if digest(path) != identity['sha256']:
            raise RuntimeError('Audit source changed: '+str(path))
        sources.append(dict(identity, records_checked=count, malformed_records=malformed))
        checked += count
        bad += malformed
    return {'status':'partial' if bad else 'scanned' if checked else 'not_audited',
            'records_checked':checked, 'malformed_records':bad, 'overlapping_ids':sorted(hits),
            'sources':sources, 'signature':'exact + color/rank + legal file reflections',
            'scope':'Supplied and automatically discovered FEN journals only; no proof of complete model ancestry or independence.'}


def installed_identity(kind):
    from external_core.install import DEST, verify_install
    folder = DEST/kind
    manifest = verify_install(folder, kind)
    return {'archive_sha256':manifest['archive_sha256'],
            'version':manifest['version'], 'files_sha256':manifest['files'],
            'exe_sha256':manifest['files'][manifest['exe']],
            'weights_sha256':manifest['files'].get(manifest.get('weights'))}


class Player:
    def __init__(self, spec, args, stack, bridge):
        import torch
        from external_core.uci import UCI, configured
        from neural.checkpoint import load_model
        self.kind = spec['kind']
        self.name = spec['name']
        self.args = args
        self.bridge = bridge
        self.model = None
        self.uci = None
        self.mcts = None
        self.identity = {'kind':self.kind, 'name':self.name,
                         'budget_ms':args.move_ms, 'grace_ms':grace_ms(args.move_ms)}
        if self.kind in ('policy','hybrid','mcts'):
            path = spec['checkpoint']
            self.identity.update(checkpoint=file_identity(path), device=args.device,
                                 torch_threads=torch.get_num_threads())
            # Store all models on CPU; move only active model to accelerator.
            self.model = load_model(path, 'cpu')
            self.identity.update(model_config=self.model.config,
                                 parameters=sum(p.numel() for p in self.model.parameters()),
                                 work='one forward' if self.kind=='policy' else 'all legal children + fixed-depth C++',
                                 hybrid_depth=args.depth if self.kind=='hybrid' else None,
                                 hybrid_style='balanced' if self.kind=='hybrid' else None,
                                 repertoire='standard' if self.kind=='hybrid' else None)
            if self.kind == 'mcts':
                from neural.mcts import Config, Session
                config = Config(args.mcts_batch, args.mcts_max_nodes, args.mcts_max_depth, args.mcts_cpuct)
                self.mcts = stack.enter_context(Session(args.engine, self.model, config))
                self.identity.update(work='batched PUCT', mcts={**vars(config),
                    'simulations':args.mcts_simulations, 'backend':self.mcts.backend})
            self.check_unchanged()
        elif self.kind == 'core':
            exe = spec.get('executable') or args.engine
            self.identity.update(executable=file_identity(exe), device='cpu')
            self.uci = stack.enter_context(UCI(exe, ('uci',)))
            self.uci.set_option('Hash', 64)
            self.uci.set_option('Threads', args.core_threads, False)
            self.check_unchanged()
        else:
            self.identity.update(installed_identity(self.kind))
            self.uci = stack.enter_context(configured(self.kind, 'fast'))
            if self.kind == 'stockfish':
                self.uci.set_option('Threads', args.threads)
                self.uci.set_option('Hash', 64)
            self.identity['device'] = 'cuda-fp16' if self.kind=='lc0' else 'cpu'
        if self.uci:
            self.uci.set_option('MultiPV', 1, False)
            self.uci.ready()
            self.identity.update(uci_name=self.uci.name, options=dict(self.uci.applied_options), advertised_options=self.uci.options, work='UCI movetime')

    def check_unchanged(self):
        if self.model is not None:
            item = self.identity['checkpoint']
            if digest(Path(item['path'])) != item['sha256']:
                raise RuntimeError('Checkpoint changed: '+self.name)
        elif self.kind == 'core':
            item = self.identity['executable']
            if digest(Path(item['path'])) != item['sha256']:
                raise RuntimeError('Core executable changed: '+self.name)
        elif self.kind in ('stockfish','lc0'):
            if any(self.identity[k]!=v for k,v in installed_identity(self.kind).items()):
                raise RuntimeError('External engine changed: '+self.name)

    def reset(self):
        if self.mcts:
            self.mcts.reset()
        if self.uci:
            self.uci.new_game()

    def select(self, state, initial, moves, fens):
        import torch
        from neural.agent import rank
        from neural.intelligence import choose_move
        # Model transfer and first inference warmup are outside timing, disclosed.
        # Only one model is placed on CUDA at a time (no training; preserve VRAM).
        if self.model is not None:
            self.model.to(self.args.device)
        try:
            if self.model is not None and self.args.device=='cuda':
                torch.cuda.synchronize()
            start = perf_counter()
            if self.uci:
                data = self.uci.analyse(initial,state['legal_moves'],moves,self.args.move_ms)
                move = data['bestmove']
                detail = {'lines':data['lines'], 'uci_elapsed_ms':data['elapsed_ms']}
            elif self.kind=='policy':
                ranks, value = rank(self.model,state['fen'],state['legal_moves'])
                move = ranks[0][0]
                detail = {'mode':'policy','value':value,'top3':ranks[:3]}
            elif self.mcts:
                detail = self.mcts.search(initial, moves, simulations=self.args.mcts_simulations,
                    movetime_ms=self.args.move_ms, expected=state)
                move = detail['best_move']
                detail['mode'] = 'mcts'
            else:
                move, _, detail = choose_move(self.model,state,self.bridge,self.args.engine,
                    depth=self.args.depth,deep_depth=None,history_moves=moves,history_fens=fens,
                    style='balanced',repertoire='standard')
            if self.model is not None and self.args.device=='cuda':
                torch.cuda.synchronize()
            ms = (perf_counter()-start)*1000
            if move not in state['legal_moves']:
                raise RuntimeError('Illegal move from '+self.name)
            # Hybrid's fallback/retry and budget overruns never contribute to rated pairs.
            fallback = detail.get('mode')=='neural_fallback' or (
                self.kind=='hybrid' and detail.get('shallow_depth',0)!=self.args.depth+1)
            status = 'fallback' if fallback else 'over_budget' if ms>self.args.move_ms+grace_ms(self.args.move_ms) else 'scored'
            return {'move':move,'elapsed_ms':ms,'status':status,'detail':detail}
        finally:
            if self.model is not None:
                self.model.cpu()


def exact_eval(result):
    lines = result.get('lines',[])
    if not lines or not lines[0].get('pv') or lines[0]['pv'][0] != result.get('bestmove'):
        return None
    s = lines[0].get('score')
    return s if s and s.get('bound')=='exact' else None


def move_loss(best, played, blunder_cp=200):
    """Same-root, same-perspective reference estimates; never mix mate values with cp."""
    if not best or not played or any(s.get('kind') not in ('cp','mate') or type(s.get('value')) is not int for s in (best,played)):
        return {'status':'unavailable','loss_cp':None,'blunder':None,'missed_mate':None,'allowed_mate':None}
    cp = best['kind']==played['kind']=='cp'
    missed = best['kind']=='mate' and best['value']>0 and not (played['kind']=='mate' and played['value']>0)
    allowed = played['kind']=='mate' and played['value']<0 and not (best['kind']=='mate' and best['value']<0)
    loss = max(0,best['value']-played['value']) if cp else None
    return {'status':'scored','loss_cp':loss,'blunder':loss>=blunder_cp if cp else None,
            'missed_mate':missed,'allowed_mate':allowed,'reference_best':best,'reference_played':played}


class Teacher:
    def __init__(self, args, stack):
        from external_core.uci import configured
        self.engine = stack.enter_context(configured('stockfish','fast'))
        self.engine.set_option('Threads',1)
        self.engine.set_option('Hash',64)
        self.engine.set_option('MultiPV',1,False)
        self.engine.ready()
        self.nodes = args.teacher_nodes
        self.identity = dict(installed_identity('stockfish'), uci_name=self.engine.name,
                             options=dict(self.engine.applied_options), nodes=self.nodes,
                             role='finite-budget reference, not ground truth; no independent rating of Stockfish itself')

    def assess(self, state, initial, history, move):
        # Fixed nodes, reset each root search; only Stockfish supports searchmoves here.
        self.engine.new_game()
        full = self.engine.analyse(initial,state['legal_moves'],history,nodes=self.nodes)
        if full['bestmove']==move:
            chosen = full
        else:
            self.engine.new_game()
            chosen = self.engine.analyse(initial,state['legal_moves'],history,nodes=self.nodes,searchmoves=[move])
        return move_loss(exact_eval(full),exact_eval(chosen))

    def check_unchanged(self):
        if any(self.identity[k]!=v for k,v in installed_identity('stockfish').items()):
            raise RuntimeError('Teacher changed')


def test_case(player, case, bridge, excluded):
    row = {'id':case['id'],'category':case['category'],'fen':case['fen'],'accepted':case['accepted']}
    if case['id'] in excluded:
        return dict(row,status='overlap_excluded')
    gid = 950003
    state = bridge.new(gid,case['initial_fen'])
    for m in case['history']:
        state = bridge.step(gid,m)
    try:
        results = []
        for _ in range(2 if case['category']=='Consistency' else 1):
            player.reset()
            results.append(player.select(state,case['initial_fen'],case['history'],case['history_fens']))
        statuses = {x['status'] for x in results}
        moves = [x['move'] for x in results]
        correct = all(m in case['accepted'] for m in moves) and len(set(moves))==1
        return dict(row,status='fallback' if 'fallback' in statuses else 'over_budget' if 'over_budget' in statuses else 'scored',
                    correct=correct, moves=moves, latencies_ms=[x['elapsed_ms'] for x in results], calls=results)
    finally:
        bridge.drop(gid)


def play(bridge, players, a, b, white, start, args, teacher=None):
    gid = 950010
    from external_core.uci import START_FEN
    state = bridge.new(gid, START_FEN)
    history = list(start['moves'])
    fens = [state['fen']]
    for move in history:
        state = bridge.step(gid,move)
        fens.append(state['fen'])
    if state['fen'] != start['fen']:
        raise RuntimeError('Opening replay mismatch')
    for name in (a,b):
        players[name].reset()
    plies = []
    visits = 0
    try:
        for _ in range(args.max_plies):
            check_cancel(args.output.resolve())
            if state['finished']:
                break
            actor = white if state['fen'].split()[1]=='w' else (b if white==a else a)
            answer = players[actor].select(state,START_FEN,history,fens)
            if teacher and players[actor].kind!='stockfish':
                answer['assessment'] = teacher.assess(state,START_FEN,history,answer['move'])
            state = bridge.step(gid,answer['move'])
            history.append(answer['move'])
            visits += signature(state['fen']) in {signature(f) for f in fens}
            fens.append(state['fen'])
            plies.append(dict(answer, actor=actor, fen=state['fen']))
        faults = Counter(p['status'] for p in plies if p['status']!='scored')
        return {'a':a,'b':b,'white':white,'opening':start['id'],'start_fen':start['fen'],
                'opening_moves':start['moves'],'result':state['result'] if state['finished'] else '*',
                'reason':state['reason'] if state['finished'] else 'max_plies_unfinished',
                'moves':[p['move'] for p in plies],'plies':plies,'position_revisits':visits,
                'faults':dict(faults),'final_fen':state['fen']}
    finally:
        bridge.drop(gid)


def assessment_summary(plies):
    assessments = [p['assessment'] for p in plies if 'assessment' in p]
    scored = [a for a in assessments if a['status']=='scored']
    losses = [a['loss_cp'] for a in scored if a['loss_cp'] is not None]
    return {'assessed':len(assessments),'scored':len(scored),'cp_count':len(losses),
            'mean_loss_cp':sum(losses)/len(losses) if losses else None,
            'blunders':sum(a['blunder'] is True for a in scored) if losses else None,
            'missed_mates':sum(a['missed_mate'] is True for a in scored) if scored else None,
            'allowed_mates':sum(a['allowed_mate'] is True for a in scored) if scored else None}


def aggregate(specs, games, seed):
    names = [s['name'] for s in specs]
    invalid = {(g['a'],g['b'],g['opening']) for g in games if g['faults']}
    valid = [g for g in games if (g['a'],g['b'],g['opening']) not in invalid]
    groups = {'policy':[s['name'] for s in specs if s['kind']=='policy'],
              'hybrid':[s['name'] for s in specs if s['kind']=='hybrid'],
              'mcts':[s['name'] for s in specs if s['kind']=='mcts'],
              'mixed':names}
    ratings = {}
    for group, members in groups.items():
        selected = [g for g in valid if g['a'] in members and g['b'] in members]
        ratings[group] = rating_report(members,selected,seed=seed) if len(members)>=2 else None
    rows = {}
    for name in names:
        relevant = [g for g in games if name in (g['a'],g['b'])]
        plies = [p for g in relevant for p in g['plies'] if p['actor']==name]
        rows[name] = dict(summary(score(g['result'],g['white']==name) for g in relevant),
            repetitions=sum('repetition' in g['reason'].lower() or 'threefold' in g['reason'].lower() for g in relevant),
            unique_sequences=len({(g['start_fen'],tuple(g['moves'])) for g in relevant}),
            position_revisits=sum(g['position_revisits'] for g in relevant),
            faults=dict(Counter(p['status'] for p in plies if p['status']!='scored')),
            timing=timing([p['elapsed_ms'] for p in plies]),
            assessment=assessment_summary(plies))
    matrix=[]
    for a,b in combinations(names,2):
        records = [g for g in valid if (g['a'],g['b'])==(a,b)]
        pairs = [r[3] for r in paired_rows(records)]
        rng = random.Random(seed)
        draws = [sum(rng.choices(pairs,k=len(pairs)))/len(pairs) for _ in range(1000)] if len(pairs)>=5 else []
        matrix.append({'a':a,'b':b,'complete_pairs':len(pairs),'score_a':sum(pairs)/len(pairs) if pairs else None,
                       'ci95':[percentile(draws,.025),percentile(draws,.975)] if draws else None})
    return {'agents':rows,'ratings':ratings,'head_to_head':matrix,'excluded_fault_pairs':len(invalid),
            'complete_valid_pairs':len(paired_rows(valid)),'games':len(games),
            'caveat':'Raw outcomes include budget faults; ratings and CIs include only complete fault-free color pairs. Mixed index is exploratory, never absolute Elo.'}


def sources_for(specs, args):
    from neural.storage import archived_segments
    runs = {p.resolve() for p in args.audit_run}
    for s in specs:
        path = s['checkpoint']
        if path and path.parent.name=='checkpoints':
            runs.add(path.parent.parent)
    paths = {p.resolve() for p in args.audit_source}
    # A candidate is usually trained from a chain of local tactical datasets
    # and replay snapshots plus a PPO reference. Conservatively scan all
    # available local ancestors rather than asserting the latest report is complete.
    if any(s['checkpoint'] and s['checkpoint'].is_relative_to(ROOT/'tactical_experiments') for s in specs):
        tactical=ROOT/'tactical_experiments'
        paths.update(p.resolve() for name in ('dataset.jsonl','replay.jsonl') for p in tactical.rglob(name) if p.is_file())
        if (ROOT/'runs').is_dir():
            runs.update(p.resolve() for p in (ROOT/'runs').iterdir() if p.is_dir() and not p.is_symlink())
    for p in runs:
        if not p.is_dir():
            raise ValueError('Audit run not found: '+str(p))
        paths.update(x.resolve() for x in archived_segments(p,'experience.jsonl')+[p/'experience.jsonl'] if x.is_file())
    if any(not p.is_file() for p in paths):
        raise ValueError('Audit source not found')
    return sorted(paths)


def check_private(payload, cases, args, audit_report):
    if payload['partition']!='private_final':
        return
    from neural.tactics import canonical
    known = set()
    for suite in sorted(PUBLIC_SUITE.parent.glob('suite_v*.json')):
        for c in json.loads(suite.read_text(encoding='utf-8'))['cases']:
            known.add(canonical(c['fen']))
    if any(canonical(c['fen']) in known for c in cases):
        raise ValueError('Private final suite overlaps public/local diagnostic suites')
    if args.skip_audit or audit_report['status']!='scanned' or audit_report['overlapping_ids']:
        raise ValueError('Private final suite requires readable supplied journals and zero known overlaps')
    if not args.confirm_private:
        raise ValueError('Confirm final suite was withheld from tuning with --confirm-private')


@exclusive_workload
def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--engine',type=Path,required=True)
    p.add_argument('--output',type=Path)
    p.add_argument('--agent',action='append',default=[],metavar='NAME=KIND[:FILE]')
    p.add_argument('--suite',type=Path,default=PUBLIC_SUITE)
    p.add_argument('--validate-suite',action='store_true')
    p.add_argument('--confirm-private',action='store_true',help='Attest private suite was not used for tuning; does not prove historical independence')
    p.add_argument('--audit-run',action='append',type=Path,default=[])
    p.add_argument('--audit-source',action='append',type=Path,default=[])
    p.add_argument('--skip-audit',action='store_true')
    p.add_argument('--pairs',type=int,default=6)
    p.add_argument('--max-plies',type=int,default=240)
    p.add_argument('--move-ms',type=int,default=1000)
    p.add_argument('--depth',type=int,default=2)
    p.add_argument('--mcts-simulations',type=int,default=256)
    p.add_argument('--mcts-batch',type=int,default=16)
    p.add_argument('--mcts-max-nodes',type=int,default=4096)
    p.add_argument('--mcts-max-depth',type=int,default=64)
    p.add_argument('--mcts-cpuct',type=float,default=1.5)
    p.add_argument('--threads',type=int,default=2)
    p.add_argument('--core-threads',type=int,default=1,help='C++ core search threads (experimental above 1)')
    p.add_argument('--device',choices=['cpu','cuda','auto'],default='auto')
    p.add_argument('--seed',type=int,default=9102026)
    p.add_argument('--teacher',choices=['none','stockfish'],default='none')
    p.add_argument('--teacher-nodes',type=int,default=50000)
    p.add_argument('--positions-only',action='store_true')
    args = p.parse_args(argv)
    args.engine = args.engine.resolve()
    if not args.engine.is_file():
        p.error('Build chess core first')
    if not (1<=args.pairs<=50 and 2<=args.max_plies<=800 and 100<=args.move_ms<=15000
            and 1<=args.depth<=3 and 1<=args.threads<=8 and 1<=args.core_threads<=8 and 100<=args.teacher_nodes<=1_000_000):
        p.error('Invalid evaluation budget')
    import torch
    from neural.mcts import Config
    from neural.selfplay import ChessBridge
    try:
        Config(args.mcts_batch,args.mcts_max_nodes,args.mcts_max_depth,args.mcts_cpuct)
        if not 1<=args.mcts_simulations<=100000:
            raise ValueError('Invalid MCTS simulations')
    except ValueError as exc:
        p.error(str(exc))
    args.device = 'cuda' if args.device=='auto' and torch.cuda.is_available() else 'cpu' if args.device=='auto' else args.device
    if not 0<=args.seed<=2147483647:
        p.error('Invalid seed')
    if args.device=='cuda' and not torch.cuda.is_available():
        p.error('CUDA unavailable')
    torch.set_num_threads(args.threads)
    random.seed(args.seed)
    torch.manual_seed(args.seed)
    if args.validate_suite:
        with ChessBridge(args.engine) as bridge:
            _,sha,cases=validate_suite(bridge,args.suite)
        print(f'Validated {len(cases)} V5 cases; SHA256 {sha}',flush=True)
        return
    try:
        specs = [parse_spec(v) for v in args.agent]
        if not 1<=len(specs)<=8 or len({s['name'] for s in specs})!=len(specs):
            raise ValueError('Use 1..8 uniquely named agents')
        if len(specs)<2 and not args.positions_only:
            raise ValueError('Arena requires at least two agents; use --positions-only for one')
        if any(s['checkpoint'] and not s['checkpoint'].is_file() for s in specs):
            raise ValueError('Checkpoint not found')
        if any(s['executable'] and not s['executable'].is_file() for s in specs):
            raise ValueError('Core executable not found')
        if args.output is None:
            raise ValueError('New --output directory required')
        out = args.output.resolve()
        if any(part.lower() in ('runs','models','config','checkpoints','tactical_experiments','external_engines','build','.git','.venv','.venv-cuda') for part in out.parts):
            raise ValueError('Report must be outside training, engine and config folders')
        out.mkdir(parents=True,exist_ok=False)
    except (ValueError,OSError) as exc:
        p.error(str(exc))
    report = {'schema':SCHEMA,'status':'running','phase':'initializing','created_at':datetime.now(timezone.utc).isoformat(),
              'project':revision(),'core':file_identity(args.engine),'suite':file_identity(args.suite.resolve()),
              'settings':{'seed':args.seed,'pairs':args.pairs,'max_plies':args.max_plies,'move_ms':args.move_ms,
                          'grace_ms':grace_ms(args.move_ms),'hybrid_depth':args.depth,'threads':args.threads,'core_threads':args.core_threads,
                          'device':args.device,'teacher':args.teacher,'teacher_nodes':args.teacher_nodes,
                          'positions_only':args.positions_only,'mcts_simulations':args.mcts_simulations,
                          'mcts_batch':args.mcts_batch,'mcts_max_nodes':args.mcts_max_nodes,
                          'mcts_max_depth':args.mcts_max_depth,'mcts_cpuct':args.mcts_cpuct},
              'environment':{'platform':platform.platform(),'cpu':platform.processor() or platform.machine(),
                             'torch':str(torch.__version__),'torch_cuda':torch.version.cuda,'gpu':torch.cuda.get_device_name() if torch.cuda.is_available() else None,
                             'cpu_threads_available':__import__('os').cpu_count()},
              'agents':{},'positions':{},'arena':None,'teacher':None,
              'method':'Common soft wall-clock target (including UCI protocol, excluding model transfer/reset); policy fixed forward, hybrid fixed depth, MCTS bounded simulations and soft deadline (root scan/batch may overrun). Overruns invalidate color pairs. No equal-FLOP claim.'}
    write_json(out/'report.json',report)
    try:
        with ExitStack() as stack:
            bridge = stack.enter_context(ChessBridge(args.engine))
            payload, suite_sha, cases = validate_suite(bridge,args.suite)
            if suite_sha!=report['suite']['sha256']:
                raise RuntimeError('Suite changed during validation')
            report['suite'].update(partition=payload['partition'],version=payload['version'],cases=len(cases))
            report['phase'] = 'audit'
            write_json(out/'report.json',report)
            paths = [] if args.skip_audit else sources_for(specs,args)
            audit_report = audit(paths,cases,cancel=lambda:check_cancel(out))
            audit_report['requested']=not args.skip_audit
            check_private(payload,cases,args,audit_report)
            check_cancel(out)
            report['audit'] = audit_report
            excluded = set(audit_report['overlapping_ids'])
            report['phase']='positions'
            players = {s['name']:Player(s,args,stack,bridge) for s in specs}
            report['agents'] = {n:p.identity for n,p in players.items()}
            teacher = Teacher(args,stack) if args.teacher=='stockfish' and not args.positions_only else None
            if teacher:
                report['teacher'] = teacher.identity
            write_json(out/'report.json',report)
            for name, player in players.items():
                first = next((c for c in cases if c['id'] not in excluded), None)
                if first:
                    # Separate untimed warmup on initial position, not on test cases.
                    from external_core.uci import START_FEN
                    state=bridge.new(950011,START_FEN)
                    player.reset()
                    player.select(state,START_FEN,[],[state['fen']])
                    bridge.drop(950011)
                rows=[]
                for case in cases:
                    check_cancel(out)
                    rows.append(test_case(player,case,bridge,excluded))
                    report['positions'][name] = {'categories':category_metrics(rows),'cases':rows}
                    if len(rows)%10==0:write_json(out/'report.json',report)
                report['positions'][name] = {'categories':category_metrics(rows),'cases':rows}
                print('[V5]',name,'completed',len(rows),'cases',flush=True)
                write_json(out/'report.json',report)
            games=[]
            if not args.positions_only:
                report['phase']='arena'
                starts=make_starts(bridge,args.pairs,args.seed,[signature(c['fen']) for c in cases])
                report['opening_starts']=starts
                write_json(out/'report.json',report)
                for a,b in combinations(players,2):
                    for start in starts:
                        for white in (a,b):
                            game=play(bridge,players,a,b,white,start,args,teacher)
                            games.append(game)
                            with (out/'games.jsonl').open('a',encoding='utf-8') as f:
                                f.write(json.dumps(game,allow_nan=False)+'\n')
                            print('[ARENA]',a,b,start['id'],white,game['result'],game['faults'],flush=True)
                        report['games_recorded']=len(games)
                        write_json(out/'report.json',report)
                report['arena']=aggregate(specs,games,args.seed)
            check_cancel(out)
            for player in players.values():
                player.check_unchanged()
            if teacher:
                teacher.check_unchanged()
            current=revision()
            if (digest(args.engine)!=report['core']['sha256'] or digest(args.suite)!=suite_sha
                    or current['source_sha256']!=report['project']['source_sha256']
                    or current['git_commit']!=report['project']['git_commit']):
                raise RuntimeError('Evaluation inputs changed; discard results')
            if not args.skip_audit and (sources_for(specs,args)!=paths or any(digest(Path(s['path']))!=s['sha256'] for s in audit_report['sources'])):
                raise RuntimeError('Training sources changed during evaluation')
        report.update(status='complete',phase='complete')
        write_json(out/'report.json',report)
    except BaseException as exc:
        report.update(status='interrupted' if isinstance(exc,KeyboardInterrupt) else 'failed',
                      error=str(exc),arena=None)
        write_json(out/'report.json',report)
        raise
    print('Report:',out/'report.json',flush=True)


if __name__=='__main__':
    main()
