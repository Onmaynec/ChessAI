"""Start a disposable local server and always stop it on Linux or Windows."""
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.request import urlopen

def main():
    command = shutil.which('npx')
    if not command:
        raise RuntimeError('npx not installed')
    with Path('lab-server.log').open('w', encoding='utf-8') as log:
        server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'dashboard.server:app',
                                   '--host', '127.0.0.1', '--port', '8765'], stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(60):
                if server.poll() is not None:
                    raise RuntimeError('Lab server exited')
                try:
                    with urlopen('http://127.0.0.1:8765/', timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(.25)
            else:
                raise RuntimeError('Lab server did not become ready')
            return subprocess.call([command, 'playwright', 'test', 'tests/lab_ui.spec.js',
                                    '--workers=1', '--reporter=line', '--timeout=60000'])
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()

if __name__ == '__main__':
    raise SystemExit(main())
