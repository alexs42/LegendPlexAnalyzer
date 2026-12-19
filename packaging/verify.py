"""Inspect final ZIP members without following links or executing foreign binaries."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import plistlib
import posixpath
import pwd
import re
import socket
import stat
import sys
import unicodedata
import zipfile

from binary import require, pe, macho
import notices

MANIFEST = 'MANIFEST.json'
owner = pwd.getpwuid(os.getuid())
markers = {owner.pw_dir, owner.pw_name, socket.gethostname(), str(Path(__file__).resolve().parent)}
markers = [item.lower().encode(encoding) for item in markers if len(item) > 3
           for encoding in ('utf-8', 'utf-16le', 'utf-16be')]
SYSTEM = {s + '.dll' for s in (
    'advapi32 bcrypt bcryptprimitives cabinet comctl32 comdlg32 crypt32 gdi32 imm32 iphlpapi kernel32 '
    'msi msvcrt netapi32 ntdll ole32 oleaut32 propsys psapi rpcrt4 shell32 user32 userenv version winmm ws2_32'
).split()}


def scan(name, data):
    lower = data.lower()
    for item in markers:
        require(item not in lower, f'Build identifier in {name}')
    require(not re.search(br'-----begin (?:rsa |ec |openssh |dsa |encrypted )?private key-----', lower),
            f'Private key in {name}')
    if 'desktop/legendplex_analyzer/' in name:
        require(b'https://openrouter.ai/' not in lower, 'Preconfigured service address in ' + name)
        require(not re.search(br'(?i)https?://(?:localhost|(?:\d{1,3}\.){3}\d{1,3}):\d+|sk-[a-z0-9_-]{24,}', data),
                f'Private model address or key candidate in {name}')


def clean_name(name):
    path = PurePosixPath(name)
    require(not path.is_absolute() and str(path) == name and '..' not in path.parts and '\\' not in name,
            f'Unsafe member name {name}')
    require(not set(path.parts) & {'__pycache__', '.git', 'config.yaml', 'session.json', 'sessions', '.env',
                                   'openrouter_models.json', '.venv'} and
            not name.endswith(('.pyc', '.pyo', '.log', '.key', '.whl', '.pfx', '.p12', '.fcs', '.pdb')),
            f'Unexpected state or development file {name}')


def signature(data, mode):
    return [hashlib.sha256(data).hexdigest(), len(data), oct(mode)]


def archive(path, target, label, populate):
    top = 'LegendPlex Analyzer' + ('' if target == 'win' else '.app') + '/'
    expected = {}
    seen = set()
    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        def put(name, data, mode):
            clean_name(name)
            key = unicodedata.normalize('NFC', name.casefold())
            require(key not in seen, f'Duplicate path {name}')
            seen.add(key)
            info = zipfile.ZipInfo(top + name, (2024, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = mode << 16
            if name != MANIFEST:
                expected[name] = signature(data, mode)
            z.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
        populate(put)
        manifest = dict(target=target, version=label, fields=['sha256', 'size', 'mode'], files=expected)
        put(MANIFEST, json.dumps(manifest, sort_keys=True, indent=1).encode() + b'\n', 0o100644)
    return verify(path, manifest)


def verify(path, wanted=None):
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        manifest_path, = [name for name in names if name.count('/') == 1 and name.endswith('/' + MANIFEST)]
        top = manifest_path.removesuffix(MANIFEST)
        raw = z.read(manifest_path)
        scan(manifest_path, raw)
        manifest = json.loads(raw)
        require(wanted is None or manifest == wanted, 'Archive does not contain the input manifest')
        target = manifest['target']
        win = target == 'win'
        prefix = '' if win else 'Contents/Resources/'
        files = manifest['files']
        require(top == ('LegendPlex Analyzer/' if win else 'LegendPlex Analyzer.app/'), 'Wrong archive root')
        require(len(names) == len(set(names)) and set(names) == {top + n for n in files} | {manifest_path},
                'Missing, extra or duplicate ZIP member')
        scan('file list', '\n'.join(names).encode())
        mandatory = ['README.md', 'LICENSE.md', 'INSTALL-GUIDE.md', 'docs/README.md',
                     'docs/QUICK-START.md', 'docs/USER-MANUAL.md', 'docs/ASSISTANT-AND-PRIVACY.md',
                     'docs/METHODS-AND-VALIDATION.md', 'docs/INSTALLATION-AND-ADMINISTRATION.md',
                     'docs/TECHNICAL-REFERENCE.md', 'docs/BUILDING-AND-RELEASING.md',
                     'desktop/launcher.py', 'desktop/mark.png',
                     'desktop/selftest.py', 'desktop/resources.json', 'desktop/design-check.pdf',
                     'desktop/legendplex_analyzer/assistant/prompts/documents.md',
                     'desktop/legendplex_analyzer/web/js/views/documents.js',
                     'THIRD-PARTY-LICENSES/document-readers.md',
                     'THIRD-PARTY-LICENSES/Python-3.12.16/LICENSE.liblzma.txt',
                     'desktop/legendplex_analyzer/assistant/common_words.txt', 'desktop/legendplex_analyzer/server/app.py',
                     'desktop/legendplex_analyzer/web/index.html', 'desktop/legendplex_analyzer/web/favicon.svg',
                     'desktop/legendplex_analyzer/assistant/providers/openrouter_recommended.yaml']
        if win:
            mandatory += ['runtime/Lib/site-packages/pypdfium2_raw/pdfium.dll',
                          'LegendPlex Analyzer.exe', 'runtime/pythonw.exe', 'runtime/python312.dll',
                          'runtime/DLLs/_tkinter.pyd', 'runtime/tcl/tcl8.6/init.tcl', 'runtime/tcl/tk8.6/tk.tcl']
        else:
            plist = plistlib.loads(z.read(top + 'Contents/Info.plist'))
            require(plist['CFBundleExecutable'] == 'LegendPlex' and plist['LSMinimumSystemVersion'] == '12.3' and
                    z.read(top + prefix + plist['CFBundleIconFile']).startswith(b'icns'), 'Incorrect app metadata')
            require(files['Contents/MacOS/LegendPlex'][2] == '0o100755' and
                    files[prefix + 'runtime/bin/python3.12'][2] == '0o100755', 'Non-executable Mac launcher')
            mandatory += ['runtime/lib/python3.12/site-packages/pypdfium2_raw/libpdfium.dylib',
                          'runtime/bin/python', 'runtime/bin/python3', 'runtime/lib/tcl9.0/init.tcl',
                          'runtime/lib/tk9.0/tk.tcl', 'runtime/lib/python3.12/lib-dynload/_tkinter.cpython-312-darwin.so']
        required = {prefix + p for p in mandatory}
        require(required <= files.keys(), f'Missing files: {required - files.keys()}')
        licences = prefix + 'THIRD-PARTY-LICENSES/'
        notices.verify_texts(files, licences, notices.expected(target))
        require(b'Permission to use' in z.read(top + licences + 'Python-3.12.16/LICENSE.liblzma.txt'),
                'Missing liblzma permission text')
        packages = json.loads(z.read(top + licences + 'packages.json'))
        require(licences+'Python-3.12.16/LICENSE.txt' in files and
                licences+'Python-3.12.16/LICENSE.tcl.txt' in files, 'Python or Tcl licence missing')
        for pkg, ver in packages.items():
            require(any(k.startswith(f'{licences}{pkg}-{ver}/') for k in files), f'No licence: {pkg}')
        require(len([k for k in files if k.endswith('.dist-info/METADATA')]) == len(packages), 'Distribution count')
        dlls, needs = set(), set()
        stats = Counter()
        for name, record in files.items():
            clean_name(name)
            info = z.getinfo(top + name)
            content = z.read(info)
            mode = info.external_attr >> 16
            require(signature(content, mode) == record, f'Manifest mismatch: {name}')
            scan(name, content)
            if stat.S_ISLNK(mode):
                link = content.decode()
                dest = posixpath.normpath(posixpath.join(posixpath.dirname(name), link))
                require(not win and not link.startswith('/') and dest in files, 'Invalid link ' + name)
                stats['links'] += 1
            else:
                require(stat.S_ISREG(mode), 'Bad mode ' + name)
            if win:
                require(not re.search(r'[<>:"|?*]|[. ](?:/|$)', name), 'Windows path ' + name)
                if name.lower().endswith(('.pyd', '.dll', '.exe')):
                    gui = 'ours' if name == 'LegendPlex Analyzer.exe' else name.endswith('/pythonw.exe')
                    needs.update(pe(content, name, gui))
                    dlls.add(PurePosixPath(name).name.lower())
                    stats['PE'] += 1
            elif name.endswith(('.so', '.dylib', '/bin/python3.12', 'MacOS/LegendPlex')):
                signed, version, loads, paths = macho(content, name, target)
                require(version <= 0xc0300, f'Requires newer macOS: {name}')
                require(signed or target == 'intel', 'Unsigned arm64 member ' + name)
                stats['Mach-O'] += 1
                stats['signed'] += int(signed)
                here = posixpath.dirname(name)
                def expand(s):
                    return s.replace('@loader_path', here).replace('@executable_path', prefix + 'runtime/bin')
                for load in loads:
                    if load.startswith(('/System/', '/usr/lib/')):
                        continue
                    candidates = [expand(load)] if '@rpath' not in load else [
                        load.replace('@rpath', expand(p)) for p in paths + ['@executable_path/../lib']]
                    require(any(posixpath.normpath(p) in files for p in candidates),
                            f'Unresolved library {load} in {name}')
        missing = {n for n in needs - dlls - SYSTEM if not n.startswith('api-ms-win-')}
        require(not missing, 'Unresolved imports ' + str(missing))
        if not win:
            require(stats['links'] >= 2, 'Missing Python links')
        print(f'{target}: {len(files)} manifest entries matched, {len(packages)} packages, {dict(stats)}', flush=True)
        return dict(files=len(files), packages=len(packages), **stats)


if __name__ == '__main__':
    for arg in sys.argv[1:]:
        verify(Path(arg))
