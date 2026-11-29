"""Read-only native search A/B: identical FENs, alternating order, fixed depth/nodes."""
from __future__ import annotations
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import platform
import statistics

from external_core.uci import UCI, START_FEN
from external_core.install import digest
from neural.workload import exclusive_workload

POSITIONS = {
    'start': START_FEN,
    'kiwipete': 'r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1',
    'poisoned_pawn': '3r2k1/8/8/3p4/8/8/8/3Q2K1 w - - 0 1',
    'middlegame': 'r1bq1rk1/ppp2ppp/2np1n2/2b1p3/2B1P3/2NP1N2/PPP2PPP/R1BQ1RK1 w - - 2 8',
    'rook_endgame': '8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1',
    'mate_two': 'k7/8/8/K7/8/8/8/3Q4 w - - 0 1',
}


@exclusive_workload
def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True, help='New JSON under benchmark_reports/')
    parser.add_argument('--depth', type=int, default=4)
    parser.add_argument('--nodes', type=int, default=10000)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--threads', type=int, default=1)
    parser.add_argument('--candidate-null', action='store_true')
    args = parser.parse_args(argv)
    if not (3 <= args.depth <= 6 and 100 <= args.nodes <= 1000000
            and 1 <= args.repeats <= 10 and 1 <= args.threads <= 8):
        parser.error('Invalid search budgets')
    output = args.output.resolve()
    if output.suffix.lower() != '.json' or 'benchmark_reports' not in output.parts:
        parser.error('Output must be a new benchmark_reports/*.json file')
    if any(part.lower() in ('runs', 'models', 'config', 'tactical_experiments', 'external_engines', 'build', '.git')
           for part in output.parts):
        parser.error('Do not write into local training or engine directories')
    if output.exists():
        parser.error('Report already exists')
    from neural.selfplay import ChessBridge
    paths = {'baseline': args.baseline.resolve(), 'candidate': args.candidate.resolve()}
    report = {'schema': 'chessai_search_ab_v1', 'status': 'complete', 'environment': platform.platform(),
              'settings': {'depth': args.depth, 'nodes': args.nodes, 'repeats': args.repeats,
                           'threads_requested': args.threads, 'hash_mb': 64,
                           'candidate_null': args.candidate_null,
                           'clear_between_positions': True, 'sequential': True},
              'engines': {}, 'positions': POSITIONS, 'rows': []}
    with ExitStack() as stack:
        bridge = stack.enter_context(ChessBridge(paths['candidate']))
        engines = {}
        for key, path in paths.items():
            before = digest(path)
            engine = stack.enter_context(UCI(path, ('uci',)))
            engine.set_option('Hash', 64)
            engine.set_option('Threads', args.threads, required=args.threads != 1)
            if key == 'candidate' and args.candidate_null:
                engine.set_option('Use Null Move', 'true')
            engine.ready()
            engines[key] = engine
            report['engines'][key] = {'path': str(path), 'sha256': before, 'uci_name': engine.name,
                                      'options': engine.applied_options, 'advertised_options': engine.options}
        for repeat in range(args.repeats):
            for name, fen in POSITIONS.items():
                for mode in ('depth', 'nodes'):
                    for key in (paths if repeat % 2 == 0 else reversed(paths)):
                        engine = engines[key]
                        engine.new_game()
                        legal = bridge.new(0, fen)['legal_moves']
                        result = engine.analyse(fen, legal, **{mode: getattr(args, mode)})
                        if not result['lines']:
                            raise RuntimeError('No complete search line: '+key+' '+name)
                        line = result['lines'][0]
                        if line['pv'][0] != result['bestmove'] or line['depth'] is None or line['nodes'] is None:
                            raise RuntimeError('Missing required search telemetry')
                        if mode == 'nodes' and line['nodes'] > args.nodes:
                            raise RuntimeError('Node budget exceeded')
                        for move in line['pv']:
                            state = bridge.step(0, move)
                        if name == 'mate_two' and mode == 'depth':
                            if line['score'] != {'kind': 'cp', 'value': 29997, 'bound': 'exact'}:
                                raise RuntimeError('Mate-in-two regression: '+key)
                        report['rows'].append(dict(result, agent=key, position=name, mode=mode, repeat=repeat))
        for key, path in paths.items():
            if digest(path) != report['engines'][key]['sha256']:
                raise RuntimeError('Executable changed during benchmark')
    report['summary'] = {}
    for mode in ('depth', 'nodes'):
        report['summary'][mode] = {}
        for key in paths:
            rows = [r for r in report['rows'] if r['agent'] == key and r['mode'] == mode]
            report['summary'][mode][key] = {
                'searches': len(rows),
                'mean_completed_depth': statistics.mean(r['lines'][0]['depth'] for r in rows),
                'median_elapsed_ms': statistics.median(r['elapsed_ms'] for r in rows),
                'total_nodes': sum(r['lines'][0]['nodes'] for r in rows)}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
    print(json.dumps(report['summary'], indent=2))
    print('Report:', output)


if __name__ == '__main__':
    main()
