"""Asynchronous native search integration tests, exercised on Windows and Linux."""
import os
from pathlib import Path
import queue
import re
import time
import unittest

from external_core.uci import UCI, START_FEN, ProtocolError
from neural.selfplay import ChessBridge
from neural.intelligence import evaluate_fens

ROOT = Path(__file__).resolve().parents[1]
ENGINE = Path(os.environ.get('CHESSAI_TEST_ENGINE', ROOT/'build'/'chessai')).resolve()


@unittest.skipUnless(ENGINE.is_file(), 'Build native core first')
class SearchProtocol(unittest.TestCase):
    def open(self):
        return UCI(ENGINE, ('uci',))

    def best(self, engine):
        rows = list(engine.until(lambda line: line.startswith('bestmove '), 10))
        return rows[-1].split()[1], rows

    def test_infinite_ready_stop_and_reuse(self):
        with self.open() as engine:
            engine.send('position startpos')
            engine.send('go infinite')
            list(engine.until(lambda line: line.startswith('info depth 1 '), 5))
            engine.send('isready')
            rows = list(engine.until(lambda line: line == 'readyok', 2))
            self.assertFalse(any(r.startswith('bestmove ') for r in rows))
            start = time.monotonic()
            engine.send('stop')
            move, rows = self.best(engine)
            self.assertLess(time.monotonic()-start, 2)
            self.assertRegex(move, r'^[a-h][1-8][a-h][1-8]$')
            self.assertTrue(any(r == 'info string stopreason stop' for r in rows))
            engine.send('stop')
            engine.send('isready')
            rows = list(engine.until(lambda line: line == 'readyok', 2))
            self.assertFalse(any(r.startswith('bestmove ') for r in rows))
            engine.send('position startpos')
            engine.send('go depth 2 searchmoves e2e4')
            self.assertEqual(self.best(engine)[0], 'e2e4')

    def test_infinite_proven_mate_waits_for_stop(self):
        with self.open() as engine:
            engine.send('position fen 7k/8/5KQ1/8/8/8/8/8 w - - 0 1')
            engine.send('go infinite')
            list(engine.until(lambda line: 'score cp 29999 ' in line, 5))
            with self.assertRaises(queue.Empty):
                engine.lines.get(timeout=.12)
            engine.send('stop')
            move, _ = self.best(engine)
            with ChessBridge(ENGINE) as bridge:
                bridge.new(0, '7k/8/5KQ1/8/8/8/8/8 w - - 0 1')
                self.assertTrue(bridge.step(0, move)['finished'])

    def test_shared_nodes_and_legal_pv(self):
        with self.open() as engine, ChessBridge(ENGINE) as bridge:
            engine.set_option('Threads', 3)
            state = bridge.new(0, START_FEN)
            answer = engine.analyse(START_FEN, state['legal_moves'], nodes=800)
            line = answer['lines'][0]
            self.assertGreaterEqual(line['depth'], 1)
            self.assertLessEqual(line['nodes'], 800)
            for move in line['pv']:
                state = bridge.step(0, move)
            engine.set_option('Threads', 1)
            engine.new_game()
            engine.send('position startpos')
            engine.send('go wtime 1000 btime 1000 winc 0 binc 0 movestogo 10')
            _, rows = self.best(engine)
            self.assertTrue(any('stopreason time' in r or 'stopreason softtime' in r for r in rows))

    def test_invalid_position_does_not_search_previous_board(self):
        with self.open() as engine:
            engine.send('position startpos moves e2e5')
            self.assertIn('Error', engine.lines.get(timeout=3))
            engine.send('go depth 1')
            self.assertIn('Error', engine.lines.get(timeout=3))
            self.assertEqual(engine.lines.get(timeout=3), 'bestmove 0000')
            engine.send('position startpos')
            engine.send('go depth 2')
            move, rows = self.best(engine)
            self.assertNotEqual(move, '0000')
            self.assertTrue(any(r.startswith('info depth 2 ') for r in rows))

    def test_eof_reaps_search(self):
        with self.open() as engine:
            engine.send('go infinite')
            list(engine.until(lambda line: line.startswith('info depth 1 '), 5))
            engine.proc.stdin.close()
            self.assertEqual(engine.proc.wait(timeout=5), 0)

    def test_read_only_batch_compatibility(self):
        answers = evaluate_fens(ENGINE, [START_FEN, START_FEN], depth=2)
        self.assertEqual(len(answers), 2)
        self.assertEqual(answers[0].score_cp, answers[1].score_cp)


if __name__ == '__main__':
    unittest.main()
