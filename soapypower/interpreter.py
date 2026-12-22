"""Which Python runs the console's numeric workers (orbital predictions, traceback, preflight).

The console itself needs only the standard library, so it may run under an interpreter without numpy or sgp4. Its workers
do need them. As the report runner does, probe the known interpreters and use the first one that can import both."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

MODULES = ('numpy', 'sgp4.api')
RETRY_S = 60.0
_lock = threading.Lock()
_found = {}


def candidates(sessions):
    """Interpreters to try, best first, without duplicates."""
    # receiver setup names its environment after the Python it was made from: .venv-_opt_homebrew_bin_python3
    names = [Path(sessions) / '.venv/bin/python', *sorted(Path(sessions).glob('.venv-*/bin/python')), sys.executable, '/opt/homebrew/bin/python3.13', '/opt/homebrew/bin/python3',
             '/usr/local/bin/python3', shutil.which('python3.13'), shutil.which('python3')]
    out = []
    for name in names:
        if name and Path(name).is_file() and str(name) not in out:
            out.append(str(name))
    return out


def usable(python):
    try:
        env = {k: v for k, v in os.environ.items() if k != 'PYTHONPATH'}
        return subprocess.run([python, '-c', 'import ' + ', '.join(MODULES)], capture_output=True, timeout=20, env=env).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def science_python(sessions):
    """Path of an interpreter with the numeric modules; the default one when none has them (its error then names them)."""
    key = str(sessions)
    with _lock:
        python, checked = _found.get(key, (None, -RETRY_S))
        if python and Path(python).is_file():
            return python
        options = candidates(sessions)
        default = options[0] if options else sys.executable
        if time.monotonic() - checked < RETRY_S:
            return default
        python = next((p for p in options if usable(p)), None)
        _found[key] = (python, time.monotonic())
        return python or default
