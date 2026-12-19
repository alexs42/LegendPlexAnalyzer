"""Read a PDF table from the printed borders and the boxes of individual characters."""
from __future__ import annotations

import ctypes
from bisect import bisect_right
from collections import defaultdict


def _segments(page, raw):
    vertical, horizontal = set(), set()
    count = 0
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_PATH]):
        matrix = obj.get_matrix()
        parent = obj.container
        while parent is not None and hasattr(parent, "get_matrix"):
            matrix = matrix.multiply(parent.get_matrix())
            parent = parent.container
        start = last = None
        count += raw.FPDFPath_CountSegments(obj)
        if count > 100000:
            raise ValueError("Too many path segments.")
        for j in range(raw.FPDFPath_CountSegments(obj)):
            s = raw.FPDFPath_GetPathSegment(obj, j)
            x, y = ctypes.c_float(), ctypes.c_float()
            if not raw.FPDFPathSegment_GetPoint(s, x, y):
                raise ValueError("The border could not be located.")
            point = matrix.on_point(x.value, y.value)
            kind = raw.FPDFPathSegment_GetType(s)
            if kind == raw.FPDF_SEGMENT_MOVETO:
                start = point
            pairs = [(last, point)] if kind == raw.FPDF_SEGMENT_LINETO else []
            if raw.FPDFPathSegment_GetClose(s):
                pairs.append((point, start))
            for a, b in pairs:
                if not a or not b:
                    continue
                if abs(a[0]-b[0]) < .2 and abs(a[1]-b[1]) > 3:
                    vertical.add((round(a[0], 2), min(a[1], b[1]), max(a[1], b[1])))
                if abs(a[1]-b[1]) < .2 and abs(a[0]-b[0]) > 3:
                    horizontal.add((round(a[1], 2), min(a[0], b[0]), max(a[0], b[0])))
            last = point
    return sorted(vertical), sorted(horizontal)


def _cuts(rules, coordinate):
    result = []
    for value, lower, upper in rules:
        if lower <= coordinate <= upper and (not result or value - result[-1] > 1):
            result.append(value)
    return tuple(result)


def _join(chars):
    out = ""
    end = None
    for left, right, height, c in sorted(chars):
        if end is not None and left-end > height * .23:
            out += " "
        out += c
        end = right
    return out.strip()


def rows(page, text, raw, positions):
    """Split at paths before joining words. Empty intervals retain their column."""
    vertical, horizontal = _segments(page, raw)
    lines = []
    chars = []
    for j in range(text.count_chars()):
        c = text.get_text_range(j, 1)
        if not c or c.isspace():
            continue
        x, y, r, t = text.get_charbox(j, loose=True)
        # A border through a space can split a word group even when
        # neither of the two adjacent glyphs touches the line.
        obj = raw.FPDFText_GetTextObject(text, j) if vertical else None
        run = ctypes.cast(obj, ctypes.c_void_p).value if obj else None
        chars.append((-y, x, r, max(1, t-y), c, text.get_charbox(j), run))
    if not vertical and not horizontal:
        bad = set()
        return positions([v[:5] for v in chars], damage=bad), bad
    for y, x, right, height, c, ink, run in sorted(chars):
        if not lines or y-lines[-1][0] > max(1, height * .45):
            lines.append((y, []))
        lines[-1][1].append((x, right, height, c, ink, run))

    rows, damage = [], set()
    pending = []
    previous = None

    def flush():
        if pending:
            bad = set()
            group = positions([g[:5] for g in pending], damage=bad)
            # Horizontal ruling alone still detects a label that crosses rows.
            # Without a safe column assignment, leave the affected line open.
            lines = sorted(set(g[0] for g in pending))
            for y, left, right, height, c, (x0, y0, x1, y1) in pending:
                if any(y0 < cut < y1 and a < x1 and b > x0 for cut, a, b in horizontal):
                    index = lines.index(y)
                    if index < len(group):
                        bad.update((index, j) for j in range(len(group[index])))
            damage.update((i+len(rows), j) for i,j in bad)
            rows.extend(group)
            pending.clear()

    for y, glyphs in lines:
        glyphs.sort()
        baseline = -y + glyphs[0][2] * .5
        cuts = _cuts(vertical, baseline)
        if len(cuts) < 2 or glyphs[-1][1] <= cuts[0] or glyphs[0][0] >= cuts[-1]:
            pending.extend((y, *g[:5]) for g in glyphs)
            previous = None
            continue
        flush()
        cells, bad = defaultdict(list), set()
        last = None
        runs = defaultdict(set)
        for left, right, height, c, (x0, y0, x1, y1), run in glyphs:
            col = bisect_right(cuts, (x0+x1)/2)
            cells[col].append((left, right, height, c))
            if run:
                runs[run].add(col)
                if len(runs[run]) > 1:
                    bad.update(runs[run])
            if last:
                prev, end = last
                if (prev != col and left-end < .12 * height) or left < end - .25 * height:
                    bad.update((prev, col))
            last = col, right
            for j, cut in enumerate(cuts):
                if x0 < cut < x1:
                    bad.update((j, j+1))
            if any(y0 < cut < y1 and a < x1 and b > x0 for cut, a, b in horizontal):
                bad.add(col)
        # Some grids place row letters just outside the left border.
        first = 0 if 0 in cells else 1
        end = len(cuts) + (len(cuts) in cells)
        row = [_join(cells[j]) for j in range(first, end)]
        xs = _cuts(horizontal, (cuts[0]+cuts[1])/2)
        band = bisect_right(xs, baseline)
        signature = (cuts, band, first)
        if previous == signature and 0 < band < len(xs):
            # Two lines in one ruled cell have no reliable single reading.
            for i, label in enumerate(row):
                if label:
                    rows[-1][i] += "\n" + label
                    damage.add((len(rows)-1, i))
        else:
            rows.append(row)
        previous = signature
        damage.update((len(rows)-1, i-first) for i in bad if first <= i < end)
    flush()
    return rows, damage
