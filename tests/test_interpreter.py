"""The console's numeric workers must find the environment the receiver setup really creates."""

import os
from pathlib import Path
import sys

import pytest

from soapypower import interpreter
from soapypower.satellites import SatelliteService
from soapypower.terrain import TerrainService

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(os.name == 'nt', reason='shell stubs')


def stub(path, ok):
    path.parent.mkdir(parents=True)
    path.write_text('#!/bin/sh\nexit ' + ('0' if ok else '1') + '\n', encoding='utf-8')
    path.chmod(0o755)
    return str(path)


def test_environment_named_after_its_python_is_found_when_the_default_lacks_numpy(tmp_path, monkeypatch):
    monkeypatch.setattr(interpreter, '_found', {})
    bad = stub(tmp_path / '.venv/bin/python', False)
    good = stub(tmp_path / '.venv-_opt_homebrew_bin_python3/bin/python', True)
    assert interpreter.candidates(tmp_path)[:2] == [bad, good]
    assert interpreter.science_python(tmp_path) == good
    assert SatelliteService(ROOT, tmp_path).python() == good and TerrainService(ROOT, tmp_path).python() == good


def test_without_any_usable_python_the_default_is_kept_and_probing_is_limited(tmp_path, monkeypatch):
    monkeypatch.setattr(interpreter, '_found', {})
    calls = []
    monkeypatch.setattr(interpreter, 'usable', lambda p: calls.append(p) or False)
    assert interpreter.science_python(tmp_path) == interpreter.candidates(tmp_path)[0]
    n = len(calls)
    interpreter.science_python(tmp_path)
    assert n and len(calls) == n and sys.executable in calls


def test_runner_steps_look_for_the_same_environments():
    text = (ROOT / 'tools/macos_runner/run_session.sh').read_text(encoding='utf-8')
    for line in text.splitlines():
        if line.strip().startswith('for candidate in "$OUTDIR/.venv/bin/python"'):
            assert '.venv-*/bin/python' in line or '.venv*/bin/python' in line, line
