"""Map the application, runtime and locked wheels onto the same layout for all three OSes."""
from email.parser import BytesParser
import hashlib
import json
from pathlib import Path, PurePosixPath
import plistlib
import re
import stat
import tarfile
import tomllib
from zipfile import ZipFile

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name, parse_wheel_filename

from binary import require
import desktop_edits
import notices
from fetch import ROOT, BUILD, files

NAME = 'LegendPlex Analyzer'
PACKAGE = 'legendplex_analyzer'
LICENCES = 'THIRD-PARTY-LICENSES'
TARGETS = {'win': 'Windows-x64', 'arm': 'macOS-Apple-Silicon', 'intel': 'macOS-Intel'}
MAC_MIN = '12.3'
MARKERS = {'win': ('win32', 'Windows', 'AMD64'), 'intel': ('darwin', 'Darwin', 'x86_64'),
           'arm': ('darwin', 'Darwin', 'arm64'), 'linux': ('linux', 'Linux', 'x86_64')}


def check_deps(target, application, wheels):
    """Check transitive closure with target markers, not pip's Linux host markers."""
    sysname, system, machine = MARKERS[target]
    env = dict(sys_platform=sysname, platform_system=system, platform_machine=machine, extra='',
               implementation_version=BUILD, python_version='3.12', python_full_version=BUILD,
               os_name='nt' if target == 'win' else 'posix')
    project = tomllib.loads((application / 'pyproject.toml').read_text())['project']
    require(BUILD in SpecifierSet(project['requires-python']), 'Project requires a different Python')
    versions, deps = {}, list(project['dependencies'])
    for path in wheels:
        name, version, _, _ = parse_wheel_filename(path.name)
        with ZipFile(path) as whl:
            meta, = [f for f in whl.namelist() if f.endswith('.dist-info/METADATA')]
            obj = BytesParser().parsebytes(whl.read(meta))
            require(canonicalize_name(obj['Name']) == name and str(version) == obj['Version'] and name not in versions,
                    f'Wheel metadata mismatch: {path.name}')
            versions[name] = str(version)
            require(BUILD in SpecifierSet(obj.get('Requires-Python', '')), f'Incompatible Python: {name}')
            deps.extend(obj.get_all('Requires-Dist', []))
    for item in deps:
        dep = Requirement(item)
        if dep.marker and not dep.marker.evaluate(env):
            continue
        version = versions.get(canonicalize_name(dep.name))
        require(version and version in dep.specifier and not dep.url and not dep.extras,
                f'{target}: refresh downloads.json for {item} (locked {version})')
    return versions


def runtime(target, add, work):
    win = target == 'win'
    archive, = [p for p in files(target) if p.name.endswith('.tar.gz')]
    lib = 'Lib' if win else 'lib/python3.12'
    license_path = 'LICENSE.txt' if win else f'{lib}/LICENSE.txt'
    with tarfile.open(archive, 'r|gz') as tar:
        for info in tar:
            if info.isdir():
                continue
            path = info.name.removeprefix('python/')
            parts = PurePosixPath(path).parts
            if win:
                if parts[0] not in ('Lib', 'DLLs', 'tcl') and path not in (
                        'python.exe', 'pythonw.exe', 'python312.dll', 'python3.dll', 'vcruntime140.dll',
                        'vcruntime140_1.dll', license_path):
                    continue
            elif not (path.startswith('lib/') or path in ('bin/python', 'bin/python3', 'bin/python3.12')):
                continue
            if (set(parts) & {'test', 'tests', 'site-packages', '__pycache__', 'ensurepip', 'idlelib', 'demos',
                              'pkgconfig', 'venv', 'turtledemo', 'config-3.12-darwin'} or
                    path.endswith(('.pyc', '.pyo', '.pdb', '.lib', '.a', '.whl'))):
                continue
            if info.issym():
                add('runtime/' + path, info.linkname.encode(), stat.S_IFLNK | 0o777)
            else:
                require(info.isfile(), f'Unexpected runtime member: {path}')
                data = tar.extractfile(info).read()
                if path == license_path:
                    add(f'{LICENCES}/Python-{BUILD}/LICENSE.txt', data)
                if path.endswith('/license.terms'):
                    add(f'{LICENCES}/Python-{BUILD}/' + path, data)
                add('runtime/' + path, data, stat.S_IFREG | (0o755 if info.mode & 0o111 else 0o644))
    if target != 'linux':
        lic = work / ('win-licenses' if win else 'mac-licenses') / 'python/licenses'
        for file in sorted(lic.glob('LICENSE*')):
            add(f'{LICENCES}/Python-{BUILD}/' + file.name, file.read_bytes())
        add(f'{LICENCES}/Zig/LICENSE', (work / 'ziglang/LICENSE').read_bytes())
        if win:
            add(f'{LICENCES}/MinGW-w64/COPYING', (work / 'ziglang/lib/libc/mingw/COPYING').read_bytes())


def packages(target, wheels, add):
    lib = 'Lib' if target == 'win' else 'lib/python3.12'
    outstanding = notices.expected(target)
    for file in wheels:
        name, version, _, _ = parse_wheel_filename(file.name)
        count = 0
        with ZipFile(file) as whl:
            for item in whl.infolist():
                path = item.filename
                parts = PurePosixPath(path).parts
                if item.is_dir() or set(parts) & {'__pycache__', 'tests', 'test'} or path.endswith(('.whl', '.pyc')):
                    continue
                data = whl.read(item)
                if (parts[0].endswith('.dist-info') and ('licenses' in parts or
                        re.match('licen[cs]e|copying|authors|notice|copyright', parts[-1], re.I))):
                    notice = f'{name}-{version}/' + '/'.join(parts[1:])
                    if name in notices.READERS:
                        require(outstanding.pop(notice, None) == data, f'Unexpected licence: {notice}')
                    add(f'{LICENCES}/{notice}', data)
                    count += 1
                elif re.match(r'^(?:LICENSE|LICENCE|COPYING|OFL|NOTICE)(?:[._-]|$)', parts[-1], re.I):
                    add(f'{LICENCES}/{name}-{version}/bundled/' + path, data)
                out = 'runtime/' + lib + '/site-packages/'
                if parts[0].endswith('.data'):
                    require(parts[1] in ('data', 'purelib', 'platlib'), 'Unsupported wheel layout')
                    if parts[1] == 'data':
                        out = 'runtime/'
                    path = '/'.join(parts[2:])
                add(out + path, data, stat.S_IFREG | (0o755 if item.external_attr >> 16 & 0o111 else 0o644))
        require(count, f'Missing licence for {name}')
    for path, data in outstanding.items():
        require('/supplement/' in path, f'Missing reader licence: {path}')
        add(f'{LICENCES}/{path}', data)
    add(f'{LICENCES}/document-readers.md', '\n'.join(notices.inventory()).encode())


# Exact paths relative to the import package, each with a specific reason.
DATA_EXCLUSIONS: dict[str, str] = {}


def source_files(application):
    root = application / PACKAGE
    included = dict(_selected_files(application))
    for path in root.rglob('*'):
        rel = path.relative_to(root).as_posix()
        require(not path.is_symlink(), f'Unexpected symbolic link {rel}')
        if not path.is_file() or path.suffix == '.py':
            continue
        if rel in DATA_EXCLUSIONS:
            require(DATA_EXCLUSIONS[rel].strip() and rel not in included, f'Invalid data exclusion: {rel}')
        else:
            require(rel in included, f'Unbundled application data: {rel}. Bundle it or document an exclusion.')
    yield from included.items()


def _selected_files(application):
    # Only code and package resources. Never glob the checkout, user state or example sessions.
    root = application / PACKAGE
    require(not root.is_symlink(), 'Refusing a linked application package')
    for path in sorted(root.rglob('*')):
        rel = path.relative_to(root)
        if rel.parts[0] not in {'engine', 'server', 'assistant', 'web', 'export', 'panels',
                               '__init__.py', '__main__.py'} or any(
                s.startswith('.') or s in ('__pycache__', 'sessions', 'cache', 'tests') for s in rel.parts):
            continue
        require(not path.is_symlink(), f'Unexpected symbolic link {rel}')
        if not path.is_file():
            continue
        if not (path.suffix == '.py' or
                (rel.parts[0] == 'web' and path.suffix in {'.html', '.js', '.mjs', '.css', '.svg', '.woff2',
                                                          '.png', '.webp', '.ttf', '.txt'}) or
                (rel.parent.as_posix() == 'export/fonts' and path.suffix in {'.txt', '.ttf'}) or
                (rel.parent.as_posix() == 'assistant/prompts' and path.suffix == '.md') or
                (rel.parent.as_posix() == 'panels' and path.suffix == '.yaml') or
                rel.as_posix() in ('assistant/providers/openrouter_recommended.yaml', 'assistant/common_words.txt')):
            continue
        require(path.name not in ('config.yaml', 'settings.yaml', 'secrets.py', 'session.yaml'), f'User file {rel}')
        data = path.read_bytes()
        if rel.as_posix() == 'web/js/lang.js':
            data = data.replace(
                b'Press Enter in the terminal window where LegendPlex Analyzer runs. It prints a new address; open that address in this browser.',
                b'Choose Open in browser in the LegendPlex Analyzer window to get a fresh address.'
            ).replace(b'running in its terminal window.', b'running in its control window.')
            data = data.replace(b', for example http://localhost:8000/v1,', b',')
        if rel.as_posix() == 'web/js/views/assistant.js':
            data = data.replace(b'http://localhost:8000/v1', b'Server address')
        if rel.as_posix() == 'assistant/providers/openai_compatible.py':
            data = data.replace(b'for example "\n                               "http://localhost:8000/v1.',
                                b'then save.')
        yield rel.as_posix(), desktop_edits.provider(rel.as_posix(), data)


def desktop(application, add, work, version):
    for name in ('LICENSE.md', 'README.md'):
        path = application / name
        require(not path.is_symlink(), 'Expected a regular document')
        add(name, path.read_bytes())
    add('INSTALL-GUIDE.md', (ROOT / 'INSTALL-GUIDE.md').read_bytes())
    # Keep the index, guides and linked illustrations beside the repository front page.
    docs = application / 'docs'
    require(not docs.is_symlink() and not (docs / 'img').is_symlink(), 'Expected a regular documentation directory')
    pictures = set()
    for stem in ('README', 'QUICK-START', 'USER-MANUAL', 'ASSISTANT-AND-PRIVACY',
                 'METHODS-AND-VALIDATION', 'INSTALLATION-AND-ADMINISTRATION',
                 'TECHNICAL-REFERENCE', 'BUILDING-AND-RELEASING'):
        path = docs / (stem + '.md')
        require(path.is_file() and not path.is_symlink(), f'Missing or linked guide {path.name}')
        data = path.read_bytes()
        add('docs/' + path.name, data)
        pictures.update(re.findall(r'!\[[^\]]*\]\((img/[a-zA-Z0-9_-]+\.png)\)', data.decode('utf-8')))
    for relative in sorted(pictures):
        path = docs / relative
        require(path.is_file() and not path.is_symlink(), f'Missing or linked illustration {relative}')
        add('docs/' + relative, path.read_bytes())
    resources = {}
    for rel, data in source_files(application):
        if not rel.endswith('.py'):
            resources[rel] = hashlib.sha256(data).hexdigest()
        add(f'desktop/{PACKAGE}/' + rel, data)
        if rel.startswith(('web/fonts/', 'web/vendor/', 'export/fonts/')) and rel.endswith('.txt'):
            add(f'{LICENCES}/application-assets/' + rel, data)
    add('desktop/resources.json', json.dumps(resources, sort_keys=True, indent=2).encode())
    for item in ('launcher.py', 'selftest.py', 'design-check.pdf'):
        add('desktop/' + item, (ROOT / item).read_bytes())
    add('desktop/mark.png', (work / 'native/mark.png').read_bytes())
    add('VERSION.txt', (version + '\n').encode())


def populate(target, application, version, work, wheels, put):
    versions = check_deps(target, application, wheels)
    mac = target in ('arm', 'intel')
    prefix = 'Contents/Resources/' if mac else ''
    def add(name, data, mode=stat.S_IFREG | 0o644):
        put(prefix + name, data, mode)
    if mac:
        numbers = re.findall(r'\d+', version)
        build = '.'.join(str(int(v)) for v in numbers[:3]) or '1'
        plist = dict(CFBundleExecutable='LegendPlex', CFBundleIdentifier='org.legendplex.analyzer',
                     CFBundleDisplayName=NAME, CFBundleName=NAME, CFBundlePackageType='APPL',
                     CFBundleShortVersionString=build, CFBundleVersion=build, CFBundleIconFile='LegendPlex.icns',
                     CFBundleInfoDictionaryVersion='6.0', CFBundleDevelopmentRegion='en',
                     LSMinimumSystemVersion=MAC_MIN, NSHighResolutionCapable=True,
                     NSPrincipalClass='NSApplication')
        put('Contents/Info.plist', plistlib.dumps(plist), 0o100644)
        put('Contents/MacOS/LegendPlex', (work / ('native/mac-' + target)).read_bytes(), 0o100755)
        add('LegendPlex.icns', (work / 'native/legend.icns').read_bytes())
    elif target == 'win':
        add(NAME + '.exe', (work / 'native/win.exe').read_bytes(), 0o100755)
    desktop(application, add, work, version)
    runtime(target, add, work)
    packages(target, wheels, add)
    add(f'{LICENCES}/packages.json', (json.dumps(versions, sort_keys=True, indent=2) + '\n').encode())
