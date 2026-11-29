"""Build source/update archives from Git objects only, not the local filesystem."""
from __future__ import annotations
import argparse
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import zipfile

from chessai_version import ROOT
from tools.apply_update import allowed, apply, sha

BASELINES={
    '0.9.4':'be1663795d46d7d842a9153873ac36af2f5901a7',
    '0.9.5':'9fac2cd1178e715c2fe2add054135522fb0ca0cd',
    '0.9.6':'a1fa14e6f0b3e75c05a003f0ba4cc7bdf1cd773c',
    '0.9.7':'251cac2e84fc189584fd982758faa82105976d93',
    '0.9.8':'d2e028e5e10ec958f040f15acdae3e1d31e9b554',
}

def git(*args):
    return subprocess.check_output(['git','-C',str(ROOT),*args])

def build(output):
    version=git('show','HEAD:VERSION').decode().strip()
    if version not in BASELINES:raise ValueError('No verified update baseline for '+version)
    base_commit=BASELINES[version]
    revision=git('rev-parse','HEAD').decode().strip()
    if subprocess.call(['git','-C',str(ROOT),'merge-base','--is-ancestor',base_commit,revision]):
        raise ValueError('Update must descend from the verified baseline')
    output.mkdir(exist_ok=True,parents=True)
    source=output/f'ChessAI-v{version}-source.zip'
    source.write_bytes(git('archive','--format=zip','--prefix=ChessAI/','HEAD'))
    update=output/f'ChessAI-v{version}-update.zip'
    manifest={'schema':'chessai_update_v1','base_commit':base_commit,'commit':revision,
              'base_version':git('show',base_commit+':VERSION').decode().strip(),'version':version,'files':[]}
    changes=git('diff','--name-status','--no-renames',base_commit,'HEAD').decode().splitlines()
    with zipfile.ZipFile(update,'w',zipfile.ZIP_DEFLATED) as archive:
        for line in changes:
            status,name=line.split('\t',1)
            if status not in ('A','M') or not allowed(name):
                raise ValueError(f'Unsupported change in update package: {line}')
            data=git('show','HEAD:'+name)
            base=git('show',base_commit+':'+name) if status=='M' else None
            manifest['files'].append({'path':name,'sha256':sha(data),'base_sha256':sha(base) if base is not None else None})
            archive.writestr('payload/'+name,data)
        archive.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False,indent=2))
        archive.writestr('apply_update.py',git('show','HEAD:tools/apply_update.py'))
        archive.writestr('README.txt',git('show',f'HEAD:docs/RELEASE_{version}.md'))
    (output/'SHA256SUMS.txt').write_text(''.join(f'{sha(p.read_bytes())}  {p.name}\n' for p in (source,update)),encoding='utf-8')
    return update

def verify(update):
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);target=root/'installation';package=root/'package'
        target.mkdir();package.mkdir()
        with zipfile.ZipFile(update) as archive:archive.extractall(package)
        manifest=json.loads((package/'manifest.json').read_text(encoding='utf-8'))
        with zipfile.ZipFile(io.BytesIO(git('archive','--format=zip',manifest['base_commit']))) as archive:archive.extractall(target)
        preserved={'runs/demo/checkpoints/latest.pt':b'weights and optimizer',
                   'runs/demo/checkpoints/best.pt':b'best weights','runs/demo/metrics.jsonl':b'prior metrics',
                   'tactical_experiments/scaling/candidate.pt':b'candidate','benchmark/suite_v4.json':b'frozen suite',
                   'config/python_path.txt':b'original cuda python','build/Release/chessai.exe':b'frozen engine',
                   'benchmark_reports/evaluation_v2/arena_old/report.json':b'prior report',
                   'models/neural_best.pt':b'baseline model',
                   'benchmark/private_final.json':b'private suite',
                   'build-search-096/Release/chessai.exe':b'independent local build',
                   'data_factory/pilot/generation.sqlite3':b'committed data factory journal',
                   'data_factory/pilot/dataset_meta.json':b'local factory manifest',
                   'data_factory/pilot/dataset.jsonl':b'local generated positions',
                   'build-search-097/Release/chessai.exe':b'prior data factory teacher'}
        for name,data in preserved.items():
            path=target/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
        import sys
        cmd=[sys.executable,str(package/'apply_update.py'),'--target',str(target)]
        preview=json.loads(subprocess.check_output(cmd,cwd=package,text=True,encoding='utf-8',env={**__import__('os').environ,'PYTHONUTF8':'1'}))
        assert preview['files_to_update']
        result=json.loads(subprocess.check_output([*cmd,'--apply'],cwd=package,text=True,encoding='utf-8',env={**__import__('os').environ,'PYTHONUTF8':'1'}))
        assert result['mode']=='applied'
        for row in json.loads((package/'manifest.json').read_text())['files']:
            assert sha((target/row['path']).read_bytes())==row['sha256']
        assert all((target/name).read_bytes()==data for name,data in preserved.items())
        assert not apply(package,target)['files_to_update']
        print(f'Verified {result["updated"]} source files; all {len(preserved)} local data fixtures unchanged.')

def main():
    p=argparse.ArgumentParser();p.add_argument('--verify',action='store_true');args=p.parse_args()
    update=build(ROOT/'dist')
    if args.verify:verify(update)
    print(update)

if __name__=='__main__':main()
