"""Neural Search: native history, batched PUCT, proof, reuse and compatibility."""
import os
from pathlib import Path
from threading import Event

import pytest
import torch

from neural.agent import START_FEN
from neural.mcts import BatchEvaluator, Config, Session
from neural.model import ChessNet
from neural.selfplay import ChessBridge

ROOT = Path(__file__).resolve().parents[1]
ENGINE = Path(os.environ.get("CHESSAI_TEST_ENGINE", ROOT/"build"/"chessai")).resolve()
pytestmark = pytest.mark.skipif(not ENGINE.is_file(), reason="Build chess core first")
MATE = "7k/8/5KQ1/8/8/8/8/8 w - - 0 1"
REPEAT = ["g1f3","g8f6","f3g1","f6g8"]*2


def uniform(states):
    return [({m:1/len(s["legal_moves"]) for m in s["legal_moves"]}, .25) for s in states]


def test_fork_is_atomic_and_preserves_repetitions():
    with ChessBridge(ENGINE) as b:
        assert b.call("capabilities 0")["fork"]
        parent = b.new(1, START_FEN)
        with pytest.raises(RuntimeError):
            b.call("fork 2 1 e2e5")
        with pytest.raises(RuntimeError):
            b.call("state 2")
        assert b.call("state 1")==parent
        for i, move in enumerate(REPEAT, 2):
            child = b.call(f"fork {i} {i-1} {move}")
        assert child["finished"] and child["result"]=="1/2-1/2"
        assert child["reason"]=="threefold_repetition" or "repetition" in child["reason"]
        assert b.call("state 1")==parent
        with pytest.raises(RuntimeError):
            b.call("retain 0 1 9999")
        assert b.call("state 9")==child
        assert b.call("retain 0 1 9")["retained"]==2
        with pytest.raises(RuntimeError):
            b.call("state 2")


@pytest.mark.parametrize("replay",[False,True])
def test_mate_and_draw_are_proven_without_neural_guess(replay):
    with Session(ENGINE, evaluator=uniform, force_replay=replay) as session:
        r=session.search(MATE,simulations=16)
        assert r["proof"]=="win" and r["completed_simulations"]==0
        assert r["root_value"]==1 and r["selection_reason"]=="proven"
        assert r["visit_policy"] is None
        assert next(c for c in r["candidates"] if c["move"]==r["best_move"])["proof"]=="win"
        r=session.search(START_FEN,REPEAT)
        assert r["proof"]=="draw" and r["best_move"] is None
        assert r["leaf_evaluations"]==0


def test_batch_distinct_leaves_backup_and_legal_pv():
    calls=[]
    def eval_batch(states):
        calls.append([s["fen"] for s in states])
        return uniform(states)
    with Session(ENGINE,config=Config(batch_size=8),evaluator=eval_batch) as session:
        r=session.search(simulations=8)
        assert r["completed_simulations"]==r["root_visits"]==8
        assert r["root_value"]==-.25
        assert sum(c["visits"] for c in r["candidates"])==8
        assert abs(sum(r["visit_policy"].values())-1)<1e-9
        assert r["max_batch"]==8 and r["batches"]==2 and r["leaf_evaluations"]==9
        assert len(calls[1])==len(set(calls[1]))==8
        assert all(n.pending==0 for n in session._nodes(session.root))
        with ChessBridge(ENGINE) as b:
            s=b.new(1,START_FEN)
            for move in r["pv"]:
                assert move in s["legal_moves"]
                s=b.step(1,move)


def test_reuse_exact_history_then_reset_on_divergence():
    with Session(ENGINE,config=Config(batch_size=8),evaluator=uniform) as s:
        first=s.search(simulations=64)
        chosen=next(c for c in first["candidates"] if c["move"]==first["best_move"])
        second=s.search(START_FEN,[first["best_move"]],simulations=16)
        assert second["reused_nodes"]>0
        assert second["reused_visits"]==chosen["visits"]
        assert second["root_visits"]==second["reused_visits"]+second["completed_simulations"]
        assert second["tree_nodes"]<=s.config.max_nodes
        third=s.search(START_FEN,[],simulations=8)
        assert third["reused_nodes"]==0
        again=s.search(simulations=8)
        assert again["reused_visits"]==third["root_visits"]


def test_native_and_replay_match():
    with Session(ENGINE,evaluator=uniform) as a, Session(ENGINE,evaluator=uniform,force_replay=True) as b:
        x=a.search(START_FEN,REPEAT[:4],simulations=48)
        y=b.search(START_FEN,REPEAT[:4],simulations=48)
        for key in ("best_move","root_value","root_visits","tree_nodes","candidates","pv"):
            assert x[key]==y[key]


def test_limits_and_cancellation():
    with Session(ENGINE,config=Config(batch_size=16,max_nodes=256,max_depth=4),evaluator=uniform) as s:
        r=s.search(simulations=10000)
        assert r["tree_nodes"]<=256 and r["stop_reason"]=="node_limit"
        flag=Event()
        flag.set()
        q=s.search(START_FEN,[],simulations=128,stop=flag)
        assert q["completed_simulations"]==0 and q["best_move"] in s.root.state["legal_moves"]
        with pytest.raises(ValueError):
            s.search(simulations=0)
        with pytest.raises(ValueError):
            Config(batch_size=0)


def test_invalid_evaluation_resets_tree_and_root_identity():
    def bad(states):
        ans=uniform(states)
        return [(p,float("nan")) for p,v in ans]
    with Session(ENGINE,evaluator=bad) as s:
        with pytest.raises(ValueError,match="Invalid neural"):
            s.search()
        assert s.root is None and s.count==0
        s.evaluate=uniform
        with pytest.raises(RuntimeError,match="history"):
            s.search(expected={"fen":"wrong"})
        assert s.root is None
        assert s.search(simulations=4)["completed_simulations"]==4


def test_existing_network_batch_and_promotion_mask():
    torch.manual_seed(98)
    torch.set_num_threads(2)
    model=ChessNet(8,1).eval()
    with ChessBridge(ENGINE) as b:
        states=[b.new(1,START_FEN),b.new(2,"7k/P7/8/8/8/8/8/7K w - - 0 1")]
        answers=BatchEvaluator(model)(states)
        for state,(p,v) in zip(states,answers):
            assert set(p)==set(state["legal_moves"])
            assert abs(sum(p.values())-1)<1e-6 and -1<=v<=1
        assert {"a7a8q","a7a8r","a7a8b","a7a8n"}<=set(answers[1][0])
    with Session(ENGINE,model,Config(batch_size=8)) as s:
        first=s.search(simulations=32)
        s.reset()
        second=s.search(simulations=32)
        assert first["best_move"]==second["best_move"]
        assert first["candidates"]==second["candidates"]


def test_arena_contract_validation():
    from benchmark.arena import parse_spec
    from dashboard.arena_api import ArenaConfig
    from pydantic import ValidationError
    assert parse_spec("neural=mcts:models/best.pt")["kind"]=="mcts"
    with pytest.raises(ValueError):
        parse_spec("neural=mcts")
    cfg=ArenaConfig(agents=[{"kind":"mcts","model_id":"models/best.pt"}],positions_only=True)
    assert cfg.mcts_batch==16
    with pytest.raises(ValidationError):
        ArenaConfig(agents=[{"kind":"mcts"}],mcts_batch=65)


def test_uci_stop_ready_nodes_and_terminal(tmp_path, monkeypatch):
    import sys
    from external_core.uci import UCI
    from neural.encoding import FEATURE_VERSION
    model=ChessNet(8,1)
    path=tmp_path/"fixture.pt"
    torch.save({"model":model.state_dict(),"config":model.config,"feature_version":FEATURE_VERSION},path)
    monkeypatch.setenv("PYTHONPATH",str(ROOT)+os.pathsep+os.environ.get("PYTHONPATH",""))
    with UCI(Path(sys.executable),("-m","neural.mcts","uci","--engine",str(ENGINE),"--checkpoint",str(path),"--device","cpu","--batch-size","8"),timeout=30) as engine:
        assert "Neural MCTS" in engine.name
        engine.send("position startpos")
        engine.send("go infinite")
        engine.ready()
        engine.send("stop")
        lines=list(engine.until(lambda line:line.startswith("bestmove "),10))
        assert lines[-1]!="bestmove 0000"
        engine.send("position startpos moves g1f3")
        engine.send("go nodes 16")
        lines=list(engine.until(lambda line:line.startswith("bestmove "),10))
        assert any(line.startswith("info nodes 16 ") for line in lines)
        engine.send("position startpos moves "+" ".join(REPEAT))
        engine.send("go nodes 16")
        lines=list(engine.until(lambda line:line.startswith("bestmove "),10))
        assert lines[-1]=="bestmove 0000"
