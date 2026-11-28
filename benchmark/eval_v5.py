"""V5 diagnostic cases: curated objectives, proved mates, and actual game history."""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from .suite import load_suite, prepare_case, signature
from .stats import percentile

PUBLIC_SUITE = Path(__file__).with_name('suite_v5.json')
CATEGORIES = ('Tactics', 'Calculation', 'Defense', 'Strategy', 'Opening', 'Endgame',
              'Consistency', 'Repetition')


def validate_suite(bridge, path=PUBLIC_SUITE):
    payload, sha = load_suite(path)
    if payload['version'] != 'benchmark_v5' or payload.get('partition') not in ('diagnostic', 'private_final'):
        raise ValueError('Expected V5 evaluation-only suite with explicit partition')
    cases = payload['cases']
    if len(cases)>2000:
        raise ValueError('V5 accepts at most 2000 cases')
    if set(c['category'] for c in cases) != set(CATEGORIES):
        raise ValueError('V5 must cover all eight categories')
    prepared = []
    for case in cases:
        if 'mate_plies' in case and case['mate_plies'] not in (1,3):
            raise ValueError('V5 native proof supports mate in one or two only')
        if len(case.get('history',[]))>800:
            raise ValueError('V5 history too long')
        gid = 950001
        state = bridge.new(gid, case.get('initial_fen', case['fen']))
        initial = state['fen']
        moves = case.get('history', [])
        fens = [initial]
        for move in moves:
            if state['finished'] or move not in state['legal_moves']:
                raise ValueError('Invalid history: ' + case['id'])
            state = bridge.step(gid, move)
            fens.append(state['fen'])
        if state['fen'] != case['fen'] or state['finished']:
            raise ValueError('History/FEN mismatch or terminal case: ' + case['id'])
        if case['category'] == 'Repetition':
            # Explicit synthetic objective: avoid an immediate threefold repetition.
            # A draw may be optimal in a real game; this is not a best-move label.
            if len(moves) < 4:
                raise ValueError('Repetition case requires actual history')
            counts = Counter(signature(f) for f in fens)
            expected, repeated = [], []
            for move in state['legal_moves']:
                bridge.new(950002, state['fen'])
                child = bridge.step(950002, move)
                (repeated if counts[signature(child['fen'])] >= 2 else expected).append(move)
            bridge.drop(950002)
            if not repeated or not expected:
                raise ValueError('Repetition case must offer both choices')
            if case.get('accepted') and set(case['accepted']) != set(expected):
                raise ValueError('Repetition labels mismatch')
        else:
            expected = prepare_case(bridge, case)
        bridge.drop(gid)
        prepared.append(dict(case, accepted=sorted(expected), initial_fen=initial,
                             history=list(moves), history_fens=fens))
    return payload, sha, prepared


def category_metrics(rows):
    result = {}
    for category in CATEGORIES:
        cases = [x for x in rows if x['category'] == category]
        valid = [x for x in cases if x['status'] == 'scored']
        correct = sum(x['correct'] for x in valid)
        calls = [ms for x in cases for ms in x.get('latencies_ms', [])]
        result[category] = {'total': len(cases), 'scored': len(valid), 'correct': correct,
                            'accuracy': correct / len(valid) if valid else None,
                            'excluded': len(cases) - len(valid),
                            'median_ms': percentile(calls, .5),
                            'p95_ms': percentile(calls, .95)}
    return result
