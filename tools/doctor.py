"""Read-only diagnosis. CUDA probes are opt-in and never install packages."""
from __future__ import annotations
import argparse
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

from chessai_version import ROOT, project_version
from neural.workload import workload_busy, workload_lock

def find_engine(root: Path = ROOT):
    names = ('build/Release/chessai.exe', 'build/chessai.exe', 'build/chessai') if sys.platform == 'win32' else ('build/chessai', 'build/Release/chessai')
    return next((root / name for name in names if (root / name).is_file()), None)

def diagnose(root=ROOT, *, cuda_probe=False):
    root = Path(root).resolve()
    version = project_version(root)
    result = {'version': version, 'python': {'executable': sys.executable, 'version': sys.version.split()[0],
              'supported': sys.version_info >= (3, 11)}, 'cmake': shutil.which('cmake'),
              'packages': {name: importlib.util.find_spec(name) is not None for name in
                           ('numpy', 'torch', 'fastapi', 'uvicorn', 'cv2', 'mss', 'PIL', 'pyautogui', 'customtkinter', 'tkinter')},
              'workload_busy': workload_busy(root), 'torch': {}, 'engine': {}, 'warnings': []}
    try:
        import torch
        result['torch'] = {'version': str(torch.__version__), 'compiled_cuda': torch.version.cuda,
                           'cuda_available': torch.cuda.is_available()}
        if torch.cuda.is_available():
            result['torch']['devices'] = [{'name': torch.cuda.get_device_name(i),
                                          'memory_bytes': torch.cuda.get_device_properties(i).total_memory}
                                         for i in range(torch.cuda.device_count())]
        if cuda_probe:
            try:
                with workload_lock(root):
                    if not torch.cuda.is_available():
                        raise RuntimeError('CUDA unavailable')
                    value = torch.tensor([2.0], device='cuda').square().item()
                    result['torch']['cuda_probe'] = value == 4.0
            except Exception as exc:
                result['torch']['cuda_probe'] = False
                result['warnings'].append(f'CUDA probe: {exc}')
    except Exception as exc:
        result['warnings'].append(f'PyTorch: {exc}')
    engine = find_engine(root)
    if engine is not None:
        result['engine']['path'] = str(engine)
        try:
            proc = subprocess.run([str(engine), '--version'], capture_output=True, text=True, timeout=5)
            result['engine']['version'] = proc.stdout.strip() if proc.returncode == 0 else None
            uci = subprocess.run([str(engine), 'uci'], input='uci\nisready\nquit\n', capture_output=True, text=True, timeout=5)
            result['engine']['uci_ready'] = uci.returncode == 0 and 'uciok' in uci.stdout and 'readyok' in uci.stdout
        except (OSError, subprocess.TimeoutExpired) as exc:
            result['warnings'].append(f'Chess Core: {exc}')
        result['engine']['matches_project'] = result['engine'].get('version') == version
        if not result['engine']['matches_project']:
            result['warnings'].append('Старое ядро: не пересобирайте его, если оно зафиксировано в незавершённом Tactical/Scaling эксперименте.')
    else:
        result['warnings'].append('C++ ядро отсутствует; scripts/build_windows.bat')
    result['ready'] = bool(result['python']['supported'] and all(result['packages'][n] for n in ('torch','numpy','fastapi','uvicorn')) and
                           result['torch'].get('version') and result['engine'].get('uci_ready') and result['engine'].get('matches_project'))
    return result

def main(argv=None):
    parser = argparse.ArgumentParser(description='Диагностика ChessAI без установки зависимостей и изменения моделей')
    parser.add_argument('--cuda-probe', action='store_true', help='Проверить вычисление на CUDA, только когда обучение остановлено')
    args = parser.parse_args(argv)
    result = diagnose(cuda_probe=args.cuda_probe)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['ready'] and (not args.cuda_probe or result['torch'].get('cuda_probe')) else 1

if __name__ == '__main__':
    raise SystemExit(main())
