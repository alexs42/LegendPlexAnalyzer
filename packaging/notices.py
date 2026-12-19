"""The notices shipped with the pinned document readers and their native libraries."""
from email.parser import BytesParser
import hashlib
import re
from zipfile import ZipFile

from binary import require

READERS = ('defusedxml', 'pypdfium2', 'pillow')
PLATFORMS = {'win': 'windows_x64', 'arm': 'darwin_arm64', 'intel': 'darwin_x64', 'linux': 'linux_x64'}
PDFIUM = ('abseil.txt agg23.txt fast_float.txt freetype.txt icu.txt lcms.txt libjpeg_turbo.ijg '
          'libjpeg_turbo.md libopenjpeg.txt libpng.txt libtiff.txt llvm-libc.txt pdfium-binaries.txt '
          'pdfium.txt simdutf.txt zlib.txt').split()
BINDING = ('Apache-2.0.txt', 'BSD-3-Clause.txt', 'CC-BY-4.0.txt')
PILLOW = {
    'win': ('brotli freetype harfbuzz lcms2 libavif libjpeg-turbo libpng libwebp openjpeg tiff xz zlib-ng').split(),
    'mac': ('AOM BROTLI BZIP2 DAV1D FREETYPE2 HARFBUZZ LCMS2 LIBAVIF LIBJPEG LIBLZMA LIBPNG LIBTIFF '
            'LIBWEBP LIBYUV OPENJPEG RAQM TCL_TK XAU XCB XDMCP ZLIB ZSTD').split(),
}


def pillow_sections(data, platform):
    text = data.decode().replace('\r', '')
    pattern = r'^===== (.+?)-\d[\d.]* =====$' if platform == 'win' else r'^----\n\n([A-Z_0-9]+)\n'
    sections = re.split(pattern, text, flags=re.M)
    require('MIT-CMU' in sections[0] and 'Permission to use' in sections[0], 'Missing Pillow licence')
    require(sections[1::2] == PILLOW[platform], f'Review bundled Pillow components for {platform}')
    for key, body in zip(sections[1::2], sections[2::2]):
        require(len(body.strip()) > 400, f'Incomplete Pillow notice for {key}')


def expected(target):
    """Independently inventory all licence texts from checksum-pinned wheels, including nested files."""
    from fetch import files, valid

    texts = {}
    for name in READERS:
        wheel, = [f for f in files(target) if f.name.startswith(name + '-')]
        require(valid(wheel), f'Check the locked wheel for {name}')
        with ZipFile(wheel) as z:
            meta, = [p for p in z.namelist() if p.endswith('.dist-info/METADATA')]
            dist = meta.split('/')[0]
            folder = dist.removesuffix('.dist-info')
            declarations = BytesParser().parsebytes(z.read(meta)).get_all('License-File', [])
            paths = {p[len(dist)+1:] for p in z.namelist() if p.startswith(dist + '/licenses/') and not p.endswith('/')}
            if name == 'defusedxml':
                paths.add('LICENSE')
            require(all(p in paths or 'licenses/' + p in paths for p in declarations), f'Missing {name} licence')
            if name == 'pypdfium2':
                required = {'licenses/LICENSES/' + f for f in BINDING}
                required.update(f'licenses/data/{PLATFORMS[target]}/BUILD_LICENSES/{f}' for f in PDFIUM)
                require(paths == required, f'Review PDFium notices for {target}: {paths ^ required}')
            for path in sorted(paths):
                data = z.read(dist + '/' + path)
                require(data.strip(), f'Empty document licence: {path}')
                texts[folder + '/' + path] = data
            if name == 'pillow':
                platform, other = ('win', 'arm') if target == 'win' else ('mac', 'win')
                pillow_sections(texts[folder + '/licenses/LICENSE'], platform)
                # The Windows wheel lacks the full AOM notice. Mac wheels list
                # zlib and IJG but also ship zlib-ng and libjpeg-turbo.
                extra, = [p for p in files(other) if p.name.startswith(name + '-')]
                require(valid(extra), f'Check the companion wheel for {name}')
                with ZipFile(extra) as alternate:
                    supplement = alternate.read(dist + '/licenses/LICENSE')
                pillow_sections(supplement, 'mac' if platform == 'win' else 'win')
                texts[folder + '/supplement/' + extra.stem + '.txt'] = supplement
    return texts


def verify_texts(files, prefix, required):
    for path, data in required.items():
        entry = files.get(prefix + path)
        require(entry and entry[0] == hashlib.sha256(data).hexdigest(), f'Missing or altered licence: {path}')


def inventory():
    return [
        '## Design document readers',
        '',
        'The following texts are under `THIRD-PARTY-LICENSES`, in directories named for the locked '
        'distributions and versions. The build compares the complete files with their source wheels.',
        '',
        '* defusedxml includes the Python Software Foundation licence in `LICENSE`.',
        '* pypdfium2 includes ' + ', '.join(BINDING) + ' in `licenses/LICENSES`.',
        '* PDFium 151.0.7920.0 comes from pypdfium2_raw in the corresponding pypdfium2 wheel. '
        'Its own notice, the binary distributor’s notice and all third-party texts are in '
        '`licenses/data/<platform>/BUILD_LICENSES`. The files are ' + ', '.join(PDFIUM) + '.',
        '* Pillow and PIL include the MIT-CMU licence and component notices in `licenses/LICENSE`. '
        'The Windows wheel covers ' + ', '.join(PILLOW['win']) + '. The macOS wheels cover '
        + ', '.join(PILLOW['mac']) + '. WebP includes its mux, demux and SharpYUV libraries. '
        'Brotli includes the common and decoder libraries.',
        '* Each Pillow directory also carries the complete complementary notice in `supplement`. '
        'Windows takes the Apple Silicon text for AOM and dav1d. Both Mac targets take the Windows '
        'text for zlib-ng and libjpeg-turbo. The companion wheel contributes no code. '
        'The full XZ Utils liblzma 0BSD text is also in `Python-3.12.16/LICENSE.liblzma.txt`.',
        '',
        'This software is based in part on the work of the Independent JPEG Group. '
        'Portions of this software are copyright © 2026 The FreeType Project (https://freetype.org). '
        'All rights reserved.',
        '',
    ]
