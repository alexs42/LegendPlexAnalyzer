"""Linux x86-64 build. Keep target files as immutable inputs to the archive writer."""
from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import binary
import bundle
import fetch
import icons
import verify

RELEASES = ROOT.parent / 'releases'


def compile_launchers(application, work):
    native = work / 'native'
    shutil.copytree(ROOT / 'native', native)
    icons.render(application / bundle.PACKAGE / 'web/favicon.svg', native)
    subprocess.run(['unzip', '-q', *fetch.files('compiler'), '-d', work], check=True)
    for archive in fetch.files('licences'):
        dest = work / ('win-licenses' if 'windows' in archive.name else 'mac-licenses')
        dest.mkdir()
        subprocess.run(['tar', '--zstd', '-xf', archive, '-C', dest, 'python/licenses'], check=True)
    zig = work / 'ziglang/zig'
    for arch, target in [('aarch64', 'arm'), ('x86_64', 'intel')]:
        subprocess.run([zig, 'cc', '-target', arch + '-macos.12.0', '-Os', '-s', 'macos.c', '-o', 'mac-' + target],
                       cwd=native, check=True)
    windows(work, 'windows.c', 'win.exe')


def windows(work, source, exe, *extra):
    native = work / 'native'
    subprocess.run([work / 'ziglang/zig', 'cc', '-target', 'x86_64-windows-gnu', '-Os', '-s',
                    '-Wl,--subsystem,windows', source, 'desktop.rc', '-luser32', '-lshell32',
                    *extra, '-o', exe], cwd=native, check=True)
    data = (native / exe).read_bytes()
    binary.pe(data, exe, gui='ours')
    verify.scan(exe, data)


def installer(work, archive, label):
    native = work / 'native'
    size = archive.stat().st_size
    digest = fetch.digest(archive)
    header = ('#define PAYLOAD_SIZE ' + str(size) + '\n#define PAYLOAD_DIGEST {' +
              ', '.join(map(str, bytes.fromhex(digest))) + '}\n#define RELEASE_LABEL L"' + label + '"\n')
    (native / 'payload.h').write_text(header)
    windows(work, 'setup.c', 'setup.exe', '-lbcrypt', '-lole32', '-luuid')
    dest = archive.with_name(archive.stem + '-Setup.exe')
    stub = (native / 'setup.exe').read_bytes()
    binary.require(bytes.fromhex(digest) in stub, 'Missing ZIP digest in setup')
    with dest.open('wb') as out, archive.open('rb') as payload:
        out.write(stub)
        shutil.copyfileobj(payload, out)
    with dest.open('rb') as f:
        binary.require(f.read(len(stub)) == stub and
                       hashlib.file_digest(f, 'sha256').hexdigest() == digest, 'Installer payload mismatch')
    print('Windows installer matches the verified portable archive.', flush=True)


def linux(application, version, work, wheels):
    root = work / 'Linux test with spaces'
    def put(name, data, mode):
        verify.clean_name(name)
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if stat.S_ISLNK(mode):
            link = data.decode()
            binary.require((path.parent / link).resolve().is_relative_to(root), f'Bad Linux link {name}')
            path.symlink_to(link)
        else:
            with path.open('xb') as f:
                f.write(data)
            path.chmod(stat.S_IMODE(mode))
    bundle.populate('linux', application, version, work, wheels, put)
    py = [root / 'runtime/bin/python3.12', '-I', '-B']
    home = work / 'test home'
    home.mkdir()
    env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / '.config'), XDG_CACHE_HOME=str(home / '.cache'))
    subprocess.run([*py, ROOT / 'test_launcher.py', root / 'desktop'], env=env, check=True)
    result = subprocess.run([*py, root / 'desktop/launcher.py', '--selftest'], env=env)
    state = home / '.local/state/legendplex-analyzer'
    report = (state / 'selftest.txt').read_text() if (state / 'selftest.txt').exists() else 'No report'
    print(report, flush=True)
    if result.returncode or not report.rstrip().endswith('PASS'):
        if (state / 'launcher.log').exists():
            print((state / 'launcher.log').read_text()[-3000:])
        raise RuntimeError('Self-test failed')
    (ROOT / 'LINUX-SELFTEST.txt').write_text(report)


def write_report(app, version, results, records):
    files = '\n'.join(f'| `{p.name}` | {p.stat().st_size:,} |' for p in results)
    signatures = ' and '.join(f"{records[t]['signed']} of {records[t]['Mach-O']} on {arch}"
                              for t, arch in [('arm', 'Apple Silicon'), ('intel', 'Intel')])
    gui = ('The test exercised hidden Tk controls, including the window close action.'
           if os.environ.get('DISPLAY') else 'This run was headless. Tk controls were skipped.')
    report = f"""# LegendPlex Analyzer {version}

The release directory contains the following files. Each ZIP contains CPython {fetch.BUILD}, the application, the guides and illustrations, licences and a file manifest.

| File | Bytes |
|---|---:|
{files}

From the parent of the packaging directory, run `bash packaging/build.sh APP LABEL`. Replace APP with the source directory and LABEL with the release label. Requirements and native test commands are in [README.md](README.md). [SOURCES.md](SOURCES.md) records downloads. PyPI supplies FlowIO only as source, so the build makes a universal wheel offline. All other dependencies use published wheels. The packaged copy points browser help to the control window and requires users to enter their own service address, including for OpenRouter. The Assistant defaults to off.

## Verified on Linux

The real loopback server started, issued fresh one-use addresses, rejected replay, missing credentials, wrong hosts and foreign origins, and shut down. A second process reused it. A busy port triggered a fallback. An invalid session folder produced a logged error. {gui} The browser handoff was captured. The isolated Linux self-test verified 94 application resources, read text, a table and a rendered page from the bundled PDF, ran an Assistant turn and a model check with a stub, imported the packages and matched three adjusted demonstration concentrations within 0.1%.

All ZIP member lists, hashes, modes and links matched their manifests. Checks covered target dependencies, the document readers’ individual licence texts, PDFium and other binary architectures, library names, build identifiers, and the Windows GUI subsystem, icon and per-user manifest. The installer contains the exact verified ZIP. Existing Mach-O signature page hashes matched on {signatures}. Unsigned Intel files remain unsigned.

## Before distribution

This report covers the Linux build. The [Windows Edge walk](WINDOWS-CHECK.md) runs separately against the extracted Windows archive and records its own results. On Windows 11 x64 and both Mac architectures, verify `--selftest`, installation, first-open warnings, the visible control window, the default browser, a second launch and Quit. The Linux build uses no model service.

The minimum Mac system is macOS 12.3. The Stanic Lab should assess Windows signing and Apple Developer ID signing and notarisation before wider distribution.

DONE
"""
    binary.require(len(report.split()) <= 400, 'Report exceeds 400 words')
    (ROOT / 'REPORT.md').write_text(report)


def build(app, version, work):
    out = work / 'release'
    out.mkdir()
    stem = 'LegendPlex-Analyzer-' + version
    print('Checking sources and preparing binary wheels.', flush=True)
    wheels = fetch.prepare(work)
    fetch.provenance(wheels['win'][-1])
    print('Compiling native launchers and preparing the Linux test.', flush=True)
    records = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        tests = pool.submit(linux, app, version, work, wheels['linux'])
        compile_launchers(app, work)
        def target_build(t):
            path = out / (stem + '-' + bundle.TARGETS[t] + '.zip')
            info = verify.archive(path, t, version, lambda put: bundle.populate(t, app, version, work, wheels[t], put))
            if t == 'win':
                installer(work, path, version)
            return info
        pending = {t: pool.submit(target_build, t) for t in bundle.TARGETS}
        for t, task in pending.items():
            records[t] = task.result()
        tests.result()
    shutil.copyfile(ROOT / 'INSTALL-GUIDE.md', out / (stem + '-INSTALL-GUIDE.md'))
    checks = out / (stem + '-SHA256SUMS.txt')
    checks.write_text(''.join(f'{fetch.digest(p)}  {p.name}\n' for p in sorted(out.iterdir())))
    RELEASES.mkdir(exist_ok=True)
    binary.require(not RELEASES.is_symlink(), 'Use a real releases directory')
    results = []
    for p in sorted(out.iterdir()):
        final = RELEASES / p.name
        original = fetch.digest(p)
        p.replace(final)
        binary.require(fetch.digest(final) == original, 'Published file hash mismatch')
        results.append(final)
    write_report(app, version, results, records)
    print('Published', version, 'to', RELEASES)


if __name__ == '__main__':
    source, label = Path(sys.argv[1]).resolve(), sys.argv[2]
    binary.require(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,39}', label) and not label.endswith('.'),
                   'Choose a short version label using letters, numbers, dots, +, - or _.')
    binary.require((source / bundle.PACKAGE / 'server/app.py').is_file(), 'Expected the application root')
    with (ROOT / '.cache/build.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with tempfile.TemporaryDirectory(prefix='build-', dir=ROOT / '.tmp') as directory:
            build(source, label, Path(directory))
