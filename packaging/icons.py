"""Render the supplied SVG with librsvg, then wrap its PNGs in ICO and ICNS containers."""
from ctypes import CDLL, POINTER, Structure, byref, c_char_p, c_double, c_int, c_void_p
from struct import pack


def render(svg, output):
    class Rect(Structure):
        _fields_ = [(name, c_double) for name in ('x', 'y', 'width', 'height')]

    def fn(lib, name, result, *args):
        func = getattr(lib, name)
        func.restype, func.argtypes = result, args
        return func

    rsvg = CDLL('librsvg-2.so.2')
    cairo = CDLL('libcairo.so.2')
    ptr = c_void_p
    handle = fn(rsvg, 'rsvg_handle_new_from_file', ptr, c_char_p, ptr)(bytes(svg), None)
    if not handle:
        raise ValueError('Could not read the application mark')
    png = {}
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256, 512, 1024):
        path = output / ('mark.png' if size == 48 else f'mark{size}.png')
        surface = fn(cairo, 'cairo_image_surface_create', ptr, c_int, c_int, c_int)(0, size, size)
        ctx = fn(cairo, 'cairo_create', ptr, ptr)(surface)
        ok = fn(rsvg, 'rsvg_handle_render_document', c_int, ptr, ptr, POINTER(Rect), ptr)(
            handle, ctx, byref(Rect(0, 0, size, size)), None)
        if not ok or fn(cairo, 'cairo_surface_write_to_png', c_int, ptr, c_char_p)(surface, bytes(path)):
            raise ValueError('Could not render the application mark')
        fn(cairo, 'cairo_destroy', None, ptr)(ctx)
        fn(cairo, 'cairo_surface_destroy', None, ptr)(surface)
        png[size] = path.read_bytes()
    fn(rsvg, 'g_object_unref', None, ptr)(handle)
    sizes = [s for s in png if s <= 256]
    header = pack('<HHH', 0, 1, len(sizes))
    offset = len(header) + 16 * len(sizes)
    for s in sizes:
        header += pack('<BBBBHHII', s % 256, s % 256, 0, 0, 1, 32, len(png[s]), offset)
        offset += len(png[s])
    (output / 'legend.ico').write_bytes(header + b''.join(png[s] for s in sizes))
    elements = {'icp4': 16, 'icp5': 32, 'icp6': 64, 'ic07': 128, 'ic08': 256, 'ic09': 512,
                'ic10': 1024, 'ic11': 32, 'ic12': 64, 'ic13': 256, 'ic14': 512}
    def chunk(kind, payload):
        return pack('>4sI', kind.encode(), len(payload) + 8) + payload
    (output / 'legend.icns').write_bytes(chunk('icns', b''.join(chunk(k, png[s]) for k, s in elements.items())))
