"""Experimental history-aware, batched PUCT search over the unchanged ChessNet.

The native bridge owns all legal states and game outcomes. Values are always
from the side to move; only rule-proven outcomes propagate as proofs.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import heapq
import json
import math
from pathlib import Path
import re
import sys
from threading import Event, Thread
from time import perf_counter

import numpy as np
import torch

from .encoding import encode_fen, encode_move, POLICY_SIZE
from .selfplay import ChessBridge, START_FEN
from .workload import exclusive_workload


@dataclass(frozen=True)
class Config:
    batch_size: int = 16
    max_nodes: int = 4096
    max_depth: int = 64
    cpuct: float = 1.5

    def __post_init__(self):
        if not (all(type(x) is int for x in (self.batch_size,self.max_nodes,self.max_depth))
                and 1 <= self.batch_size <= 64 and 256 <= self.max_nodes <= 32768
                and 4 <= self.max_depth <= 128 and .1 <= self.cpuct <= 10):
            raise ValueError("Invalid MCTS configuration")


def terminal_value(state):
    if not state["finished"]:
        return None
    if state["result"] == "1/2-1/2":
        return 0
    if state["result"] not in ("1-0", "0-1"):
        raise ValueError("Unknown terminal outcome")
    return 1 if (state["result"] == "1-0") == (state["fen"].split()[1] == "w") else -1


@dataclass
class Edge:
    move: str
    prior: float
    child: Node | None = None


@dataclass
class Node:
    state: dict
    path: tuple
    id: int
    visits: int = 0
    total: float = 0.
    pending: int = 0
    value: float | None = None
    edges: list[Edge] | None = None
    proof: int | None = None

    def __post_init__(self):
        self.proof = terminal_value(self.state)

    @property
    def mean(self):
        return self.total / self.visits if self.visits else self.value


class BatchEvaluator:
    def __init__(self, model):
        self.model = model.eval()

    @torch.inference_mode()
    def __call__(self, states):
        if not states:
            return []
        x = torch.from_numpy(np.stack([encode_fen(s["fen"]) for s in states]))
        x = x.to(next(self.model.parameters()).device)
        logits, values = self.model(x)
        if logits.shape != (len(states), POLICY_SIZE) or values.shape != (len(states),):
            raise ValueError("Unexpected ChessNet output shape")
        logits = logits.float().cpu().numpy()
        values = values.float().cpu().tolist()
        results = []
        for row, value, state in zip(logits, values, states):
            moves = state["legal_moves"]
            indices = [encode_move(m) for m in moves]
            if not indices or len(set(indices)) != len(indices):
                raise ValueError("Invalid legal action mask")
            scores = row[indices].astype(np.float64)
            if not np.isfinite(scores).all() or not math.isfinite(value) or abs(value) > 1.000001:
                raise ValueError("Nonfinite or invalid neural evaluation")
            probabilities = np.exp(scores - scores.max())
            probabilities = .99 * probabilities / probabilities.sum() + .01 / len(moves)
            results.append((dict(zip(moves, probabilities.tolist())), max(-1., min(1., value))))
        return results


class Session:
    """One frozen network and one game tree; no FEN-only transpositions."""

    def __init__(self, engine, model=None, config=Config(), *, evaluator=None, force_replay=False):
        self.config = config
        self.evaluate = evaluator if evaluator is not None else BatchEvaluator(model)
        self.bridge = ChessBridge(Path(engine))
        try:
            self.native = False
            if not force_replay:
                try:
                    caps = self.bridge.call("capabilities 0")
                    self.native = caps.get("fork") is True and caps.get("retain") is True
                except RuntimeError as exc:
                    if str(exc) != "Chess bridge rejected command 'capabilities 0'" or self.bridge.proc.poll() is not None:
                        raise
            self.root = None
            self.initial = None
            self.count = 0
            self.free = list(range(1, config.max_nodes + 1))
        except BaseException:
            self.bridge.__exit__()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.bridge.__exit__()

    @property
    def backend(self):
        return "native-fork" if self.native else "history-replay"

    def reset(self):
        self.root = None
        self.initial = None
        self.count = 0
        self.free = list(range(1, self.config.max_nodes + 1))
        if self.native:
            self.bridge.call("retain 0")
        else:
            self.bridge.drop(0)

    def _replay(self, initial, path, key):
        state = self.bridge.new(key, initial)
        for move in path:
            state = self.bridge.step(key, move)
        return state

    def _fresh(self, initial, path):
        self.reset()
        self.initial = initial
        key = heapq.heappop(self.free) if self.native else 0
        self.root = Node(self._replay(initial, path, key), path, key)
        self.count = 1

    @staticmethod
    def _nodes(root):
        stack = [root]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(e.child for e in node.edges or [] if e.child is not None)

    def _sync(self, initial, path):
        node = self.root
        if self.initial == initial and node is not None and path[:len(node.path)] == node.path:
            for move in path[len(node.path):]:
                node = next((e.child for e in node.edges or [] if e.move == move), None)
                if node is None:
                    break
            if node is not None:
                if node is not self.root:
                    retained = list(self._nodes(node))
                    if self.native:
                        ids = {n.id for n in retained}
                        self.bridge.call("retain 0 " + " ".join(map(str, sorted(ids))))
                        self.free = [i for i in range(1, self.config.max_nodes + 1) if i not in ids]
                    self.root = node
                    self.count = len(retained)
                missing = len(node.state["legal_moves"]) if node.edges is None else sum(e.child is None for e in node.edges)
                if self.count + missing <= self.config.max_nodes:
                    return self.count, node.visits
        self._fresh(initial, path)
        return 0, 0

    def _child(self, node, edge):
        if edge.child is not None:
            return edge.child
        if self.count >= self.config.max_nodes:
            return None
        path = node.path + (edge.move,)
        if self.native:
            key = heapq.heappop(self.free)
            state = self.bridge.call(f"fork {key} {node.id} {edge.move}")
        else:
            key = 0
            state = self._replay(self.initial, path, key)
        edge.child = Node(state, path, key)
        self.count += 1
        return edge.child

    @staticmethod
    def _prove(node):
        if not node.edges:
            return
        proofs = [e.child.proof if e.child else None for e in node.edges]
        if -1 in proofs:
            node.proof = 1
        elif None not in proofs:
            node.proof = 0 if 0 in proofs else -1

    def _evaluate(self, nodes, stats):
        if not nodes:
            return
        t = perf_counter()
        answers = self.evaluate([n.state for n in nodes])
        stats["inference_ms"] += (perf_counter() - t) * 1000
        if len(answers) != len(nodes):
            raise ValueError("Wrong number of batch evaluations")
        for node, (priors, value) in zip(nodes, answers):
            moves = node.state["legal_moves"]
            if (set(priors) != set(moves) or any(not math.isfinite(p) or p <= 0 for p in priors.values())
                    or not math.isclose(sum(priors.values()), 1., abs_tol=1e-5)
                    or not math.isfinite(value) or abs(value) > 1):
                raise ValueError("Invalid neural evaluation")
            node.edges = [Edge(m, priors[m]) for m in sorted(moves)]
            node.value = value
        stats["batches"] += 1
        stats["leaf_evaluations"] += len(nodes)
        stats["max_batch"] = max(stats["max_batch"], len(nodes))

    def _select(self, node, depth=0):
        if node.proof is not None or node.edges is None or depth >= self.config.max_depth:
            return [node] if not node.pending else None
        scale = self.config.cpuct * math.sqrt(max(1, node.visits + node.pending))

        def score(edge):
            c = edge.child
            q = -c.mean if c is not None and c.visits else max(-1., node.value - .2)
            n = c.visits + c.pending if c is not None else 0
            return q + scale * edge.prior / (1+n) - (.15*c.pending if c else 0)

        for edge in sorted(node.edges, key=lambda e: (-score(e), -e.prior, e.move)):
            if edge.child is not None and edge.child.proof is not None:
                continue
            child = self._child(node, edge)
            if child is None:
                continue
            suffix = self._select(child, depth+1)
            if suffix:
                return [node] + suffix
        return None

    @staticmethod
    def _best(node):
        edges = node.edges or []
        if not edges:
            return None
        if node.proof is not None:
            edges = [e for e in edges if e.child and e.child.proof == -node.proof] or edges
        else:
            edges = [e for e in edges if not e.child or e.child.proof != 1] or edges
        def key(e):
            c = e.child
            q = -c.proof if c and c.proof is not None else -c.mean if c and c.visits else -2
            return (-(c.visits if c else 0), -q, -e.prior, e.move)
        return min(edges, key=key)

    def search(self, initial=START_FEN, moves=(), *, simulations=256, movetime_ms=0, stop=None, expected=None):
        if type(simulations) is not int or type(movetime_ms) is not int or not 1 <= simulations <= 100000 or not 0 <= movetime_ms <= 3600000:
            raise ValueError("Invalid MCTS budget")
        if isinstance(moves, str):
            raise ValueError("Invalid move history")
        moves = tuple(moves)
        if any(not re.fullmatch(r"[a-h][1-8][a-h][1-8][qrbn]?", m) for m in moves):
            raise ValueError("Invalid move history")
        path = tuple(moves)
        started = perf_counter()
        deadline = started + movetime_ms/1000 if movetime_ms else math.inf
        stats = dict(batches=0, leaf_evaluations=0, max_batch=0, inference_ms=0.)
        completed = 0
        try:
            reused, reused_visits = self._sync(initial, path)
            root = self.root
            if expected is not None and any(root.state[k] != expected[k] for k in ("fen","finished","result","reason","legal_moves")):
                raise RuntimeError("MCTS root does not match the game history")
            if root.proof is None:
                if root.edges is None:
                    self._evaluate([root], stats)
                # Full legal root scan: detect mate in one even with poor weights,
                # and preserve draw/repetition information in each child.
                for edge in root.edges:
                    if self._child(root, edge) is None:
                        raise RuntimeError("Root expansion exceeded node budget")
                self._prove(root)
            reason = "simulations"
            while completed < simulations:
                if root.proof is not None:
                    reason = "proof"
                    break
                if self.count >= self.config.max_nodes:
                    reason = "node_limit"
                    break
                if stop is not None and stop.is_set():
                    reason = "stop"
                    break
                if perf_counter() >= deadline:
                    reason = "time"
                    break
                paths = []
                for _ in range(min(self.config.batch_size, simulations-completed)):
                    if paths and (perf_counter() >= deadline or (stop is not None and stop.is_set())):
                        break
                    selected = self._select(root)
                    if selected is None:
                        break
                    for node in selected:
                        node.pending += 1
                    paths.append(selected)
                if not paths:
                    reason = "node_limit" if self.count >= self.config.max_nodes else "no_leaf"
                    break
                self._evaluate([p[-1] for p in paths if p[-1].proof is None and p[-1].edges is None], stats)
                for selected in paths:
                    leaf = selected[-1]
                    value = leaf.proof if leaf.proof is not None else leaf.value
                    for node in reversed(selected):
                        node.visits += 1
                        node.total += value
                        node.pending -= 1
                        self._prove(node)
                        value = -value
                    completed += 1
            if root.proof is not None:
                reason = "proof"
            best = self._best(root)
            pv = []
            node = root
            while node is not None and len(pv) < 32:
                edge = self._best(node)
                if not edge:
                    break
                pv.append(edge.move)
                node = edge.child
            labels = {-1:"loss", 0:"draw", 1:"win", None:"unknown"}
            candidates = []
            for edge in root.edges or []:
                c = edge.child
                candidates.append(dict(move=edge.move, prior=edge.prior, visits=c.visits if c else 0,
                    q=(-c.mean if c and c.mean is not None else None), proof=labels[-c.proof if c and c.proof is not None else None]))
            visits = sum(c["visits"] for c in candidates)
            return dict(best_move=best.move if best else None, pv=pv, root_value=root.proof if root.proof is not None else root.mean,
                proof=labels[root.proof], selection_reason="proven" if root.proof is not None else "visits" if visits else "prior",
                completed_simulations=completed, root_visits=root.visits, tree_nodes=self.count,
                reused_nodes=reused, reused_visits=reused_visits, backend=self.backend, stop_reason=reason,
                candidates=candidates, visit_policy={c["move"]:c["visits"]/visits for c in candidates} if visits else None,
                elapsed_ms=(perf_counter()-started)*1000, **stats)
        except BaseException:
            # Incomplete batches must never contaminate a later search.
            try:
                self.reset()
            except Exception:
                self.root = None
            raise


def uci(session, simulations, default_ms):
    initial, moves = START_FEN, ()
    stop = Event()
    worker = None

    def finish():
        if worker is not None and worker.is_alive():
            stop.set()
            worker.join()

    def run(count, ms, infinite, fen, history):
        try:
            result = session.search(fen, history, simulations=count, movetime_ms=ms, stop=stop)
            if infinite:
                stop.wait()
            print("info string value", result["root_value"], "proof", result["proof"], "backend", result["backend"], flush=True)
            print("info nodes", result["completed_simulations"], "time", int(result["elapsed_ms"]), "pv", " ".join(result["pv"]), flush=True)
            print("bestmove", result["best_move"] or "0000", flush=True)
        except Exception as exc:
            print("info string search error:", str(exc).replace("\n"," ").replace("\r"," "), flush=True)
            print("bestmove 0000", flush=True)

    try:
        for line in sys.stdin:
            bits = line.split()
            if not bits:
                continue
            cmd = bits[0]
            try:
                if cmd == "uci":
                    from chessai_version import project_version
                    print("id name ChessAI Neural MCTS "+project_version()+"\nid author ChessAI\noption name Simulations type spin default", simulations, "min 1 max 100000\nuciok", flush=True)
                elif cmd == "isready":
                    print("readyok", flush=True)
                elif cmd == "stop":
                    finish()
                elif cmd == "quit":
                    break
                elif cmd == "ucinewgame":
                    finish()
                    session.reset()
                    initial, moves = START_FEN, ()
                elif cmd == "setoption":
                    finish()
                    if bits[1:4] != ["name","Simulations","value"] or len(bits)!=5:
                        raise ValueError("Unsupported option")
                    num = int(bits[4])
                    if not 1 <= num <= 100000:
                        raise ValueError("Invalid simulation limit")
                    simulations = num
                elif cmd == "position":
                    finish()
                    if bits[1:2] == ["startpos"]:
                        fen, rest = START_FEN, bits[2:]
                    elif bits[1:2] == ["fen"] and len(bits)>=8:
                        fen, rest = " ".join(bits[2:8]), bits[8:]
                    else:
                        raise ValueError("Invalid position")
                    if rest and rest[0]!="moves":
                        raise ValueError("Invalid move list")
                    initial, moves = fen, tuple(rest[1:])
                elif cmd == "go":
                    finish()
                    count, ms, infinite = simulations, default_ms, False
                    if bits[1:] == ["infinite"]:
                        count, ms, infinite = 100000, 0, True
                    else:
                        if (len(bits)-1)%2:
                            raise ValueError("Use go nodes N, go movetime N or go infinite")
                        for name, raw in zip(bits[1::2],bits[2::2]):
                            if name == "nodes":
                                count = int(raw)
                            elif name == "movetime":
                                ms = int(raw)
                            else:
                                raise ValueError("Unsupported go parameter: "+name)
                    stop.clear()
                    worker = Thread(target=run, args=(count, ms, infinite, initial, moves))
                    worker.start()
            except (ValueError, IndexError) as exc:
                print("info string", exc, flush=True)
                if cmd == "go":
                    print("bestmove 0000", flush=True)
    finally:
        finish()


@exclusive_workload
def main(argv=None):
    from .checkpoint import load_model
    from benchmark.run import digest
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["analyze","uci","wizard"])
    p.add_argument("--engine", type=Path, required=True)
    p.add_argument("--checkpoint", type=Path, default=Path("models/neural_best.pt"))
    p.add_argument("--fen", default=START_FEN)
    p.add_argument("--moves", nargs="*", default=[])
    p.add_argument("--device", choices=["auto","cpu","cuda"], default="auto")
    p.add_argument("--threads", type=int, default=2)
    p.add_argument("--simulations", type=int, default=256)
    p.add_argument("--batch-size", type=int, default=16)
    p.add_argument("--max-nodes", type=int, default=4096)
    p.add_argument("--max-depth", type=int, default=64)
    p.add_argument("--cpuct", type=float, default=1.5)
    p.add_argument("--movetime", type=int, default=0)
    args = p.parse_args(argv)
    if args.mode=="wizard":
        args.checkpoint = Path(input(f"Checkpoint [{args.checkpoint}]: ").strip().strip('"') or args.checkpoint)
        args.simulations = int(input(f"Simulations [{args.simulations}]: ").strip() or args.simulations)
        args.batch_size = int(input(f"Batch [{args.batch_size}]: ").strip() or args.batch_size)
        args.fen = input("FEN [startpos]: ").strip() or START_FEN
    if not 1 <= args.threads <= 8:
        p.error("Invalid thread count")
    device = ("cuda" if torch.cuda.is_available() else "cpu") if args.device=="auto" else args.device
    if device=="cuda" and not torch.cuda.is_available():
        p.error("CUDA unavailable")
    torch.set_num_threads(args.threads)
    before = digest(args.checkpoint)
    config = Config(args.batch_size, args.max_nodes, args.max_depth, args.cpuct)
    model = load_model(args.checkpoint, device)
    with Session(args.engine, model, config) as session:
        if args.mode=="uci":
            uci(session, args.simulations, args.movetime)
        else:
            result = session.search(args.fen, args.moves, simulations=args.simulations, movetime_ms=args.movetime)
            result.update(checkpoint_sha256=before, device=device, config=vars(config))
            print(json.dumps(result, indent=2, allow_nan=False))
    if digest(args.checkpoint)!=before:
        raise RuntimeError("Checkpoint changed during search")


if __name__ == "__main__":
    main()
