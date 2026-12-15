"""Run the committed test suite in a disposable working directory."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix='xeh-ci-') as wd:
        profile = Path(wd)/'isolated.py'
        profile.write_text("CONFIG={'advanced':{'auto_update':'off','runtime_enabled':False},"
                           "'paths':{'runtime_dir':'./runtime'}}", encoding='utf8')
        env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1',
                   XEH_CONFIG_FILE=str(profile), XEH_TEST_LOG_ARTIFACT_DIR=str(Path(wd)/'testlogs'))
        # Keep launcher subprocesses on the same interpreter as the selected CI job.
        if os.name == 'nt':
            shim = Path(wd)/'py.cmd'
            shim.write_text('@echo off\n"'+sys.executable+'" %*\n', encoding='utf8')
            env['PATH'] = wd + os.pathsep + env['PATH']
        guard = Path(wd)/'sitecustomize.py'
        guard.write_text(
            "import socket\n"
            "def local_only(method):\n"
            "    def guarded(sock, address):\n"
            "        if not isinstance(address, tuple) or address[0] not in ('127.0.0.1','::1'):\n"
            "            raise AssertionError('External network forbidden in CI')\n"
            "        return method(sock, address)\n"
            "    return guarded\n"
            "socket.socket.connect = local_only(socket.socket.connect)\n"
            "socket.socket.connect_ex = local_only(socket.socket.connect_ex)\n"
            "OFFLINE = True\n", encoding='utf8')
        env['PYTHONPATH'] = wd + os.pathsep + str(ROOT)
        env['NO_PROXY'] = env['no_proxy'] = 'localhost,127.0.0.1,::1'
        probe = """import sitecustomize, socket
if not sitecustomize.OFFLINE:
    raise RuntimeError('Network guard missing')
with socket.socket() as sock:
    for method in (sock.connect, sock.connect_ex):
        try:
            method(('192.0.2.1', 80))
        except AssertionError:
            continue
        raise RuntimeError('Network guard inactive')
"""
        subprocess.run([sys.executable, '-B','-c',probe], env=env, cwd=wd, check=True)
        for key in ('XEH_TEST_SMB_PARENT','XEH_LOG_NATIVE_TTY'):
            env.pop(key, None)
        return subprocess.call([sys.executable,'-B','-m','unittest','discover','-s',str(ROOT/'tests'),
                                '-t',str(ROOT),'-p','test_*.py','-v'],cwd=wd,env=env)


if __name__ == '__main__':
    raise SystemExit(main())
