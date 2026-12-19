"""Offline structural checks. These cannot replace the Windows loader, codesign or Gatekeeper."""
from hashlib import new
from struct import unpack_from


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pe(data, filename, gui=False):
    def read(fmt, offset):
        return unpack_from('<' + fmt, data, offset)

    header, = read('I', 60)
    magic, cpu, count = read('4sHH', header)
    require(magic == b'PE\0\0' and cpu == 0x8664, f'Not AMD64 PE: {filename}')
    opt = header + 24
    table = opt + read('H', header + 20)[0]
    require(read('H', opt)[0] == 0x20b, f'Not PE32+: {filename}')

    def pos(rva):
        for section in range(count):
            virt, addr, size, raw = read('4I', table + section * 40 + 8)
            if addr <= rva < addr + max(size, virt):
                return rva - addr + raw
        raise ValueError(f'Bad virtual address in {filename}')

    if gui:
        require(read('H', opt + 68)[0] == 2, f'Console subsystem: {filename}')
        if gui == 'ours':
            start = pos(read('I', opt + 128)[0])
            ntext, nids = read('HH', start + 12)
            ids = {read('I', start + 16 + 8 * i)[0] for i in range(ntext + nids)}
            require({3, 14, 24} <= ids and b'asInvoker' in data, 'Missing icon or asInvoker manifest')
    dlls = set()
    imports = read('I', opt + 120)[0]
    if imports:
        row = pos(imports)
        while name := read('I', row + 12)[0]:
            i = pos(name)
            dlls.add(data[i:data.index(b'\0', i)].decode().lower())
            row += 20
    return dlls


def check_signature(part, offset, length, filename):
    # Check each embedded CodeDirectory's per-page hashes over the original slice.
    def read(fmt, i):
        return unpack_from('>' + fmt, part, i)

    magic, total, count = read('3I', offset)
    require(magic == 0xfade0cc0 and total <= length, f'Bad signature in {filename}')
    dirs = 0
    for index in range(count):
        kind, relative = read('II', offset + 12 + index * 8)
        if kind != 0 and not 0x1000 <= kind <= 0x1005:
            continue
        cd = offset + relative
        tag, _, _, _, hashes, _, _, slots, limit = read('9I', cd)
        size, algo, _, bits = read('4B', cd + 36)
        require(tag == 0xfade0c02 and 0 < limit <= offset, f'Bad CodeDirectory in {filename}')
        page = (1 << bits) if bits else limit
        require(slots == (limit + page - 1) // page, f'Invalid signature length in {filename}')
        for n in range(slots):
            i = cd + hashes + n * size
            actual = new({1: 'sha1', 2: 'sha256', 3: 'sha256', 4: 'sha384'}[algo],
                         part[n*page:min((n+1)*page, limit)]).digest()[:size]
            require(actual == part[i:i+size], f'Invalid signature page {n} in {filename}')
        dirs += 1
    require(dirs, f'No CodeDirectory in {filename}')


def macho(data, filename, target):
    magic, count = unpack_from('>II', data)
    desired = 0x100000c if target == 'arm' else 0x1000007
    slices = [memoryview(data)]
    if magic in (0xcafebabe, 0xcafebabf):
        slices = []
        for n in range(count):
            if magic == 0xcafebabe:
                start, size = unpack_from('>II', data, 16 + 20*n)
            else:
                start, size = unpack_from('>QQ', data, 16 + 32*n)
            slices.append(memoryview(data)[start:start+size])
    result = None
    for part in slices:
        magic, cpu, _, _, ncmds = unpack_from('<5I', part)
        require(magic == 0xfeedfacf, f'Not Mach-O 64: {filename}')
        signed, version, loads, rpaths = False, 0, [], []
        i = 32
        for _ in range(ncmds):
            op, size = unpack_from('<II', part, i)
            op &= 0x7fffffff
            if op == 0x1d:
                check_signature(part, *unpack_from('<II', part, i + 8), filename)
                signed = True
            if op in (0x24, 0x32):
                version = unpack_from('<I', part, i + (12 if op == 0x32 else 8))[0]
            if op in (0xc, 0x1c, 0x1f):
                start = unpack_from('<I', part, i + 8)[0]
                value = bytes(part[i+start:i+size]).split(b'\0')[0].decode()
                (rpaths if op == 0x1c else loads).append(value)
            i += size
        if cpu == desired:
            result = signed, version, loads, rpaths
    require(result, f'Absent {target} architecture in {filename}')
    return result
