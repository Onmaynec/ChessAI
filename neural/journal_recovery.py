"""Lossless repair of append-only journals, under the workload lease."""
import gzip
import json
import os
from pathlib import Path
from uuid import uuid4

from .storage import _archive_digest, digest, BUFFER

JOURNALS = ('metrics.jsonl', 'games.jsonl', 'experience.jsonl', 'arena_games.jsonl')

def classify(line: bytes, committed: int):
    if not line.strip():
        return 'keep', None
    try:
        record = json.loads(line)
        if not isinstance(record, dict):
            raise ValueError('not an object')
        iteration = record.get('iteration')
        if not isinstance(iteration, int) or isinstance(iteration, bool) or iteration < 0:
            raise ValueError('invalid iteration')
        return ('future' if iteration > committed else 'keep'), iteration
    except (ValueError, UnicodeDecodeError):
        return 'invalid', None

def inspect(path: Path, committed: int):
    counts = {'invalid': 0, 'future': 0}
    last = b''
    has_checkpoint = False
    if path.is_file():
        with path.open('rb') as stream:
            for line in stream:
                last = line
                status, iteration = classify(line, committed)
                if status != 'keep':
                    counts[status] += 1
                if status == 'keep' and iteration == committed:
                    has_checkpoint = True
    return {**counts, 'missing_newline': bool(last and not last.endswith(b'\n')),
            'has_checkpoint_metric': has_checkpoint}

def backup_bytes(path: Path, folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    source_hash = digest(path)
    source_size = path.stat().st_size
    backup = folder / f'{path.name}.{uuid4().hex}.{source_hash[:12]}.full-original.gz'
    try:
        with path.open('rb') as inp, backup.open('xb') as target:
            with gzip.GzipFile(filename='', mode='wb', fileobj=target, mtime=0) as zipped:
                for block in iter(lambda: inp.read(BUFFER), b''):
                    zipped.write(block)
            target.flush()
            os.fsync(target.fileno())
        if _archive_digest(backup) != (source_hash, source_size) or digest(path) != source_hash:
            raise ValueError('Original journal changed or recovery backup failed verification')
    except BaseException:
        backup.unlink(missing_ok=True)
        raise
    return backup, source_hash

def repair(path: Path, committed: int, report: dict, checkpoint_metric=None):
    """Replace journal atomically only after preserving and verifying its original bytes."""
    if not (report['invalid'] or report['future'] or report['missing_newline'] or checkpoint_metric is not None):
        return
    folder = path.parent / 'recovery'
    backup, source_hash = backup_bytes(path, folder) if path.is_file() else (None, None)
    uid = uuid4().hex
    discarded = folder / f'{path.name}.{uid}.uncommitted'
    temp = path.with_name(path.name + '.' + uid + '.recovery.tmp')
    folder.mkdir(parents=True, exist_ok=True)
    try:
        with temp.open('xb') as kept, discarded.open('xb') as skipped:
            if backup:
                with gzip.open(backup, 'rb') as source:
                    for line in source:
                        status, _ = classify(line, committed)
                        if status == 'keep':
                            kept.write(line if line.endswith(b'\n') else line + b'\n')
                        else:
                            skipped.write(line)
            if checkpoint_metric is not None:
                kept.write((json.dumps(checkpoint_metric, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8'))
            kept.flush()
            os.fsync(kept.fileno())
            skipped.flush()
            os.fsync(skipped.fileno())
        if source_hash is not None and digest(path) != source_hash:
            raise ValueError('Journal changed during recovery; original left untouched')
        if source_hash is None and path.exists():
            raise ValueError('Journal appeared during recovery; refusing replacement')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)

def recover(out: Path, checkpoint: dict):
    committed = int(checkpoint.get('iteration', 0))
    plans = {name: inspect(out / name, committed) for name in JOURNALS}
    metrics = plans['metrics.jsonl']
    if metrics['future']:
        raise ValueError('Metrics iteration is newer than model checkpoint; manual review required')
    metric = None
    if committed and not metrics['has_checkpoint_metric']:
        metric = checkpoint.get('metrics')
        if not isinstance(metric, dict) or metric.get('iteration') != committed:
            raise ValueError('Checkpoint metric missing; cannot reconcile safely')
    quarantined = {}
    for name, plan in plans.items():
        repair(out / name, committed, plan, metric if name == 'metrics.jsonl' else None)
        if plan['invalid'] or plan['future']:
            quarantined[name] = plan['invalid'] + plan['future']
    return quarantined
