"""Local dashboard endpoints for read-only Evaluation 2.0, isolated from PPO data."""
from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Literal

from fastapi import HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field


class ArenaAgent(BaseModel):
    kind: Literal['policy','hybrid','mcts','core','stockfish','lc0']
    model_id: str | None = Field(None,max_length=500)


class ArenaConfig(BaseModel):
    agents: list[ArenaAgent] = Field(min_length=1,max_length=8)
    pairs: int = Field(2,ge=1,le=50)
    max_plies: int = Field(80,ge=2,le=800)
    move_ms: int = Field(1000,ge=100,le=15000)
    depth: int = Field(2,ge=1,le=3)
    mcts_simulations: int = Field(256,ge=1,le=100000)
    mcts_batch: int = Field(16,ge=1,le=64)
    mcts_max_nodes: int = Field(4096,ge=256,le=32768)
    threads: int = Field(2,ge=1,le=8)
    seed: int = Field(9102026,ge=0,le=2147483647)
    device: Literal['cpu','cuda','auto'] = 'auto'
    teacher: Literal['none','stockfish'] = 'none'
    positions_only: bool = False
    skip_audit: bool = False


def options(root):
    from neural.model_catalog import inventory
    from external_core.install import ASSETS
    entries=inventory(root)
    models=[{'id':m['id'],'label':m['label'],'revision':m['revision']}
            for m in entries if m['selectable'] and m['status']!='external' and m['id'].endswith('.pt')]
    baseline=root/'models'/'neural_best.pt'
    if baseline.is_file() and not baseline.is_symlink():
        from neural.model_catalog import file_info
        info=file_info(baseline)
        if info['sha256']:
            models.append({'id':'models/neural_best.pt','label':'ChessNet исходный эталон · '+info['revision'],'revision':info['revision']})
    # Availability is only manifest presence; actual load verifies every pinned file.
    engines=[k for k in ASSETS if (root/'external_engines'/'v0935'/k/'installed.json').is_file()]
    return {'models':models,'external':engines}


def report_id(path):
    return bool(re.fullmatch(r'arena_[a-zA-Z0-9_-]{1,100}',path))


def register(server):
    app=server.app

    def folder():
        return server.ROOT/'benchmark_reports'/'evaluation_v2'

    def arena_engine():
        # Evaluation can use a separate candidate; do not switch the training core.
        from chessai_version import project_version
        stamp = project_version().replace('.', '')
        folder = server.ROOT / ('build-search-' + stamp)
        candidates = [folder/'Release'/'chessai.exe', folder/'chessai.exe'] if os.name=='nt' else [folder/'chessai']
        return next((p for p in candidates if p.is_file()), server.default_engine())

    @app.get('/api/arena/options')
    def arena_options():
        return options(server.ROOT)

    @app.get('/api/arena')
    def arena_reports():
        rows=[]
        root=folder()
        if root.is_dir():
            for sub in sorted(root.iterdir(),reverse=True):
                if not sub.is_dir() or sub.is_symlink() or not report_id(sub.name):
                    continue
                if len(rows)>=50:break
                if (sub/'report.json').is_symlink():continue
                report=server.json_file(sub/'report.json',{})
                if not isinstance(report,dict) or report.get('schema')!='intelligence_evaluation_v2':
                    continue
                rows.append({'id':sub.name,'status':report.get('status'),'phase':report.get('phase'),
                             'created_at':report.get('created_at'),'settings':report.get('settings'),
                             'agents':list(report.get('agents',{}))})
        process=server.evaluation_status()
        name=process.get('output') if process.get('run')=='arena_v2' else None
        log=server.tail_text(root/(name+'.log'),8) if name and report_id(name) and not (root/(name+'.log')).is_symlink() else []
        return {'reports':rows,'process':process,'log':log,
                'busy':server.workload_busy(server.ROOT) or server.process_status()['active'] or
                       server.agent_process_status()['active'] or process['active'],
                'engine_ready':arena_engine().is_file()}

    def lookup(name):
        target=folder()/name
        if not report_id(name) or target.is_symlink() or not target.is_dir():
            raise HTTPException(404,'Unknown arena report')
        if not target.resolve().is_relative_to(folder().resolve()):
            raise HTTPException(404,'Unknown arena report')
        if (target/'report.json').is_symlink():
            raise HTTPException(404,'Unknown arena report')
        report=server.json_file(target/'report.json',{})
        if not isinstance(report,dict) or report.get('schema')!='intelligence_evaluation_v2':
            raise HTTPException(404,'Report not ready')
        return target,report

    @app.get('/api/arena/reports/{name}')
    def arena_report(name: str):
        return lookup(name)[1]

    @app.get('/api/arena/reports/{name}/download/{kind}')
    def arena_download(name: str,kind: Literal['report','games']):
        target,_=lookup(name)
        path=target/('report.json' if kind=='report' else 'games.jsonl')
        if not path.is_file() or path.is_symlink():
            raise HTTPException(404,'No report data')
        return FileResponse(path,filename=name+'-'+path.name)

    @app.post('/api/arena/stop/{name}')
    def arena_stop(name:str):
        with server.proc_lock:
            proc=server.evaluation_status()
            if not proc['active'] or proc['run']!='arena_v2' or proc['output']!=name:
                raise HTTPException(409,'No matching active arena')
            target,_=lookup(name)
            # The worker checks between moves/cases, leaving partial reports and
            # releasing the OS lock. Never terminate unrelated training.
            marker=target/'cancel.request'
            if marker.is_symlink():
                raise HTTPException(409,'Invalid cancellation marker')
            marker.touch(exist_ok=True)
            return {'ok':True}

    @app.post('/api/arena')
    def arena_start(config: ArenaConfig):
        if len(config.agents)<2 and not config.positions_only:
            raise HTTPException(422,'Arena requires at least two agents')
        engine=arena_engine()
        if not engine.is_file():
            raise HTTPException(409,'Chess core is not built')
        with server.training_mutation_lock,server.proc_lock:
            server.ensure_workload_idle()
            available=options(server.ROOT)
            models={m['id'] for m in available['models']}
            kinds=set(available['external'])
            if config.teacher=='stockfish' and 'stockfish' not in kinds:
                raise HTTPException(409,'Install verified Stockfish first')
            args=[];seen=set()
            for i,agent in enumerate(config.agents,1):
                entry=(agent.kind,agent.model_id)
                if entry in seen:
                    raise HTTPException(422,'Duplicate agent')
                seen.add(entry)
                name=f'{agent.kind}_{i}'
                if agent.kind in ('policy','hybrid','mcts'):
                    if agent.model_id not in models:
                        raise HTTPException(422,'Select a registered checkpoint')
                    path=(server.ROOT/agent.model_id).resolve()
                    if not path.is_relative_to(server.ROOT.resolve()) or not path.is_file():
                        raise HTTPException(422,'Invalid checkpoint')
                    spec=f'{name}={agent.kind}:{path}'
                else:
                    if agent.model_id is not None:
                        raise HTTPException(422,'External/native agents do not use ChessNet checkpoints')
                    if agent.kind in ('lc0','stockfish') and agent.kind not in kinds:
                        raise HTTPException(409,'Selected external engine is not installed')
                    spec=f'{name}={agent.kind}'
                args.extend(['--agent',spec])
            root=folder();root.mkdir(parents=True,exist_ok=True)
            name='arena_'+datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')+'_'+os.urandom(4).hex()
            cmd=[sys.executable,'-m','benchmark.arena','--engine',str(engine),
                 '--output',str(root/name),'--pairs',str(config.pairs),'--max-plies',str(config.max_plies),
                 '--move-ms',str(config.move_ms),'--depth',str(config.depth),'--threads',str(config.threads),
                 '--mcts-simulations',str(config.mcts_simulations),'--mcts-batch',str(config.mcts_batch),
                 '--mcts-max-nodes',str(config.mcts_max_nodes),'--seed',str(config.seed),'--device',config.device,'--teacher',config.teacher,*args]
            if config.positions_only:cmd.append('--positions-only')
            if config.skip_audit:cmd.append('--skip-audit')
            log=(root/(name+'.log')).open('x',encoding='utf-8')
            try:
                proc=subprocess.Popen(cmd,cwd=server.ROOT,stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL)
            except BaseException:
                log.close()
                raise
            server.active_eval=proc;server.active_eval_log=log
            server.active_eval_run='arena_v2';server.active_eval_output=name
            return {'ok':True,'id':name}
