"""Download only pinned artifacts. Use the same locked inputs for a cold or warm build."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / '.cache'
LOCK = json.loads((ROOT / 'downloads.json').read_text())
BUILD = '3.12.16'
PLATFORMS = {
    'win': ['win_amd64'], 'arm': ['macosx_12_0_arm64'], 'intel': ['macosx_12_0_x86_64'],
    'linux': [f'manylinux_2_{minor}_x86_64' for minor in range(34, 16, -1)],
}
PIP = [sys.executable, '-I', '-B', '-m', 'pip', '--isolated', '--disable-pip-version-check',
       '--no-cache-dir', '--no-input', '--quiet']


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def files(target):
    return [CACHE / name for name, record in LOCK.items() if target in record['targets']]


def valid(path):
    return path.is_file() and digest(path) == LOCK[path.name]['sha256']


def fetch(path):
    if valid(path):
        return
    url = LOCK[path.name]['url']
    tmp = path.with_name(path.name + '.part')
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=120) as stream, tmp.open('wb') as out:
                shutil.copyfileobj(stream, out)
            if digest(tmp) != LOCK[path.name]['sha256']:
                raise ValueError(f'Checksum mismatch for {path.name}')
            tmp.replace(path)
            return
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def download_wheels(target, flow, work):
    paths = [p for p in files(target) if p.suffix == '.whl']
    requirements = work / (target + '.txt')
    with requirements.open('w') as req:
        for path in paths + [flow]:
            if path == flow:
                url, sha = flow.as_uri(), digest(flow)
            else:
                obj = LOCK[path.name]
                url, sha = obj['url'], obj['sha256']
                if path.exists() and not valid(path):
                    raise ValueError(f'Corrupt wheel in cache: {path.name}')
            print(url, '--hash=sha256:' + sha, file=req)
    flags = [s for tag in PLATFORMS[target] for s in ('--platform', tag)]
    subprocess.run([*PIP, 'download', '--no-index', '--no-deps', '--require-hashes', '--dest', CACHE,
                    '--only-binary=:all:', '--python-version', BUILD, '--implementation', 'cp', '--abi', 'cp312',
                    *flags, '-r', requirements], check=True)
    if not all(valid(p) for p in paths) or digest(CACHE / flow.name) != digest(flow):
        raise ValueError('Wheel checksum mismatch')
    return paths + [flow]


def prepare(work):
    CACHE.mkdir(exist_ok=True)
    for name, obj in LOCK.items():
        if (Path(name).name != name or obj['url'].split('/')[-1] != name or not
                obj['url'].startswith(('https://files.pythonhosted.org/packages/',
                                       'https://github.com/astral-sh/python-build-standalone/releases/download/'))):
            raise ValueError('Unexpected download in lock')
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(fetch, [CACHE / name for name in LOCK if not name.endswith('.whl')] + files('compiler')))
    checks = dict(row.split()[::-1] for row in files('checksums')[0].read_text().splitlines())
    for name in LOCK:
        if name.startswith('cpython-') and LOCK[name]['sha256'] != checks[name]:
            raise ValueError(f'Upstream checksum mismatch for {name}')
    # FlowIO publishes no binary wheels. Build the universal wheel offline once per build.
    out = work / 'flow'
    subprocess.run([*PIP, 'wheel', '--no-index', '--no-deps', '--no-build-isolation',
                    '--wheel-dir', out, *files('source')], check=True)
    flow, = out.glob('*-py3-none-any.whl')
    print('FlowIO', flow.name, digest(flow), flush=True)
    # Prefetch shared wheels once, avoiding concurrent writes to the shared cache.
    wheels = {'win': download_wheels('win', flow, work)}
    with ThreadPoolExecutor(3) as pool:
        pending = {t: pool.submit(download_wheels, t, flow, work) for t in ['linux', 'arm', 'intel']}
        wheels.update({t: task.result() for t, task in pending.items()})
    return wheels


def provenance(flow):
    from notices import inventory
    rows = ['# Download record', '',
            'The build verifies each artifact against `downloads.json`. CPython also matches the '
            'release checksum file. The two full Python archives supply licence texts only. '
            'Linux is for testing. The compiler wheel supplies Zig and MinGW-w64 for this build.',
            '', 'FlowIO 1.4.0 is source-only on PyPI. The build uses its upstream build backend offline '
            'to make one pure Python wheel before the binary-only pip step for each target. '
            f'The local file `{flow.name}` has SHA-256 `{digest(flow)}`.', '',
            'The resolver used PyPI package metadata. Every downloaded distribution and checksum file is listed below. '
            'The app, mark, browser libraries and fonts come from the supplied tree.', '',
            *inventory(), '## Pinned inputs', '', '| File and URL | Version | Use | SHA-256 |', '|---|---|---|---|']
    for name, obj in sorted(LOCK.items(), key=lambda pair: pair[0].lower()):
        rows.append(f"| [{name}]({obj['url']}) | {obj['version']} | {', '.join(obj['targets'])} | `{obj['sha256']}` |")
    (ROOT / 'SOURCES.md').write_text('\n'.join(rows) + '\n')
