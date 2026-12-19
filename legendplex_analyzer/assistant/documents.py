"""Local extraction of design documents. Only the bounded extraction stays with the plate."""
from __future__ import annotations

import base64
import csv
import io
import json
import math
import posixpath
import re
import tempfile
import threading
import uuid
import zipfile
from pathlib import Path

from ..server.security import safe_filename, safe_join

MAX_BYTES = 12 * 1024**2
MAX_IMAGES = 6
MAX_ENCODED = 12 * 1024**2
MAX_PAGES = 8
MAX_CHARS = 24000
MAX_FILES = 8
MAX_ROWS, MAX_COLUMNS = 512, 64
IMAGE_EDGE = 1440
SHEETS = {"xlsx", "csv"}
KINDS = {"xlsx": "sheet", "csv": "sheet", "docx": "page", "pptx": "slide",
         "pdf": "page", "png": "picture", "jpg": "picture", "jpeg": "picture"}
# PDFium requires serial access, even to unrelated documents.
_reader = threading.Lock()


class DocumentError(ValueError):
    """An explanation safe to return to the browser."""


def _require(ok, message):
    if not ok:
        raise DocumentError(message)


def _page():
    return {"text": "", "tables": [], "images": []}


def _check_count(n):
    _require(n <= MAX_PAGES, f"This file has more than {MAX_PAGES} pages, slides or sheets. Save just the design pages.")


def _table(rows):
    _require(len(rows) <= MAX_ROWS and all(len(r) <= MAX_COLUMNS for r in rows),
             f"This table is too large. Keep at most {MAX_ROWS} rows and {MAX_COLUMNS} columns.")
    return [["" if v is None else str(v).strip() for v in r] for r in rows if any(v not in (None, "") for v in r)]


def _picture(image):
    from PIL import Image, ImageOps

    _require(image.width * image.height <= 24_000_000, "This picture is too large. Resize it to at most 24 million pixels.")
    im = ImageOps.exif_transpose(image)
    im.thumbnail((IMAGE_EDGE, IMAGE_EDGE), Image.Resampling.LANCZOS)
    # Composite transparency and discard all metadata, including location and file names.
    flat = Image.new("RGB", im.size, "white")
    rgba = im.convert("RGBA")
    flat.paste(rgba, mask=rgba.getchannel("A"))
    buf = io.BytesIO()
    flat.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _image(data, kind=None):
    from PIL import Image

    formats = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG"}
    with Image.open(io.BytesIO(data), formats=[formats[kind]] if kind else ["PNG", "JPEG", "GIF", "BMP", "TIFF"]) as im:
        return _picture(im)


def _positions(items, *, shapes=False, damage=None):
    """Group characters or slide shapes on the same baseline, retaining gaps between cells."""
    lines = []
    for y, x, right, height, text in sorted(items):
        if not lines or y - lines[-1][0] > max(1, height * .45):
            lines.append((y, []))
        lines[-1][1].append((x, right, height, text))
    rows, columns = [], []
    for _, line in lines:
        cells, starts, ends, end = [], [], [], None
        overlaps = set()
        for left, right, height, text in sorted(line):
            gap = left - end if end is not None else 0
            if shapes or not cells or gap > height * .95:
                cells.append(text)
                starts.append(left)
                ends.append(right)
            else:
                if gap < -.22*height:
                    overlaps.add(len(cells)-1)
                ends[-1] = max(ends[-1], right)
                cells[-1] += (" " if gap > height * .23 else "") + text
            end = right
        cells = [c.strip() for c in cells]
        # Empty cells have no glyphs. Locate each label by its horizontal
        # position under the numbered heading, never by its ordinal in the row.
        numeric = all(re.fullmatch(r"0?[1-9]|1[0-2]", c) for c in cells)
        if len(cells) >= 2 and numeric and len(set(cells)) == len(cells):
            columns = starts
            cells.insert(0, "")
        elif columns and re.fullmatch("[A-H]", cells[0], re.I):
            aligned = [cells[0]] + [""] * len(columns)
            spacing = min(b-a for a, b in zip(columns, columns[1:]))
            for k, (left, label) in enumerate(zip(starts[1:], cells[1:]), 1):
                col = min(range(len(columns)), key=lambda j: abs(left - columns[j]))
                ambiguous = abs(left - columns[col]) >= .49 * spacing or bool(aligned[col+1])
                if damage is not None:
                    # A label cannot occupy a second heading's space. Withhold
                    # the entire span, even if the neighbours have no glyphs.
                    if ambiguous or k in overlaps or ends[k] - left >= spacing:
                        damage.add((len(rows), col+1))
                        for j, x in enumerate(columns):
                            if left-.49*spacing < x <= ends[k]+.15*spacing:
                                damage.add((len(rows), j+1))
                else:
                    _require(not ambiguous, "Two cells cannot be separated. Save the grid as a spreadsheet or a clear picture.")
                aligned[col+1] += label
            cells = aligned
        else:
            columns = []
        rows.append(cells)
    return rows


def _lines(page, rows, damage=(), *, shapes=False):
    table = []
    for index, row in enumerate([*rows, []]):
        # Prose boxes retain their own boundaries even in a two-column list.
        if shapes and len(row) > 1 and any(re.search(r"(?i)\bbead\s+[ab]\d|[ab]\d{1,2}\s*[:=]", x) for x in row):
            _lines(page, table)
            table = []
            page["text"] += "\n".join(row) + "\n"
            continue
        if len(row) >= 2:
            table.append(row)
        else:
            if len(table) > 1:
                page.setdefault("table_offsets", []).append(len(page["text"]))
                bad = sorted((i-index+len(table), j) for i, j in damage if index-len(table) <= i < index)
                if bad:
                    page.setdefault("damage", {})[str(len(page["tables"]))] = bad
                page["tables"].append(_table(table))
            else:
                for previous in table:
                    page["text"] += ("\n" if shapes else " ").join(previous) + "\n"
            table = []
            if row:
                page["text"] += row[0] + "\n"


def _pdf(data):
    import pypdfium2 as pdf

    pages = []
    with pdf.PdfDocument(data) as doc:
        _require(len(doc) <= MAX_IMAGES, "This PDF has more than six pages. Save just the design pages.")
        _require(pdf.raw.FPDF_GetSecurityHandlerRevision(doc) == -1,
                 "This PDF is protected. Save an unprotected copy of the design pages.")
        for i in range(len(doc)):
            page = _page()
            p = doc[i]
            text = p.get_textpage()
            _require(text.count_chars() <= MAX_CHARS, "This page has too much text. Save just the design table.")
            from . import design_pdf
            rows, bad = design_pdf.rows(p, text, pdf.raw, _positions)
            _lines(page, rows, bad)
            width, height = p.get_size()
            _require(0 < min(width, height) and math.isfinite(width + height),
                     "The page size is missing. Save the pages as pictures.")
            if any(p.get_objects(filter=[pdf.raw.FPDF_PAGEOBJ_IMAGE])):
                page["has_raster"] = True
            bitmap = p.render(scale=min(3, IMAGE_EDGE / max(width, height)))
            page["images"].append(_picture(bitmap.to_pil()))
            pages.append(page)
            bitmap.close()
            text.close()
            p.close()
    return pages


def _xml(data):
    from defusedxml.ElementTree import fromstring
    return fromstring(data, forbid_dtd=True)


def _rels(z, part):
    folder, name = posixpath.split(part)
    path = f"{folder}/_rels/{name}.rels"
    if path not in z.namelist():
        return {}
    return {r.get("Id"): posixpath.normpath(posixpath.join(folder, r.get("Target", ""))).lstrip("/")
            for r in _xml(z.read(path)) if r.get("TargetMode") != "External"}


def _attr(node, name):
    return next((v for k, v in node.attrib.items() if k.endswith("}" + name)), "")


def _text(node):
    return "".join(x.text or "" for x in node.iterfind(".//{*}t")).strip()


def _office(z, kind):
    ppt = kind == "pptx"
    parts = ["word/document.xml"]
    if ppt:
        index = "ppt/presentation.xml"
        links = _rels(z, index)
        parts = [links[_attr(s, "id")] for s in _xml(z.read(index)).iterfind(".//{*}sldId")]
    _check_count(len(parts))
    pages, pictures = [], 0
    for part in parts:
        links, root = _rels(z, part), _xml(z.read(part))
        if ppt:
            _require(root.get("show") not in ("0", "false"), "A slide is hidden. Save just the visible design slides.")
        page = _page()
        pages.append(page)
        shapes = []
        elements = root.find(".//{*}spTree" if ppt else ".//{*}body")

        def add_picture(blip):
            nonlocal pictures
            target = links.get(_attr(blip, "embed"))
            if target:
                pictures += 1
                _require(pictures <= MAX_IMAGES, "There are too many pictures. Save just the design pages.")
                page["images"].append(_image(z.read(target)))

        for element in elements:
            tag = element.tag.split("}")[-1]
            if not ppt and tag == "p":
                for node in element.iter():
                    local = node.tag.split("}")[-1]
                    if (local in ("pageBreakBefore", "lastRenderedPageBreak") or
                            local == "br" and _attr(node, "type") == "page"):
                        page = _page()
                        pages.append(page)
                        _check_count(len(pages))
                    elif local == "t":
                        page["text"] += node.text or ""
                    elif local in ("tab", "br", "cr"):
                        page["text"] += "\t" if local == "tab" else "\n"
                    elif local == "blip":
                        add_picture(node)
                page["text"] += "\n"
                continue
            table = element if tag == "tbl" else element.find(".//{*}tbl")
            if table is not None:
                rows, bad = [], []
                for i, row in enumerate(table.findall("{*}tr")):
                    cells = []
                    for cell in row.findall("{*}tc"):
                        span = cell.find(".//{*}gridSpan")
                        width = int(_attr(span, "val") or "1") if span is not None else 1
                        _require(1 <= width <= MAX_COLUMNS, "A merged cell is too wide. Split the table.")
                        if (width > 1 or cell.find(".//{*}vMerge") is not None or
                                any(cell.get(k) for k in ("gridSpan", "rowSpan", "hMerge", "vMerge"))):
                            bad.extend((i, len(cells)+j) for j in range(width))
                        cells.append("\n".join(_text(p) for p in cell.iterfind(".//{*}p") if _text(p)))
                        cells.extend([""] * (width-1))
                    rows.append(cells)
                if bad:
                    present = [i for i, row in enumerate(rows) if any(row)]
                    index = {i: n for n, i in enumerate(present)}
                    page.setdefault("damage", {})[str(len(page["tables"]))] = [(index[i], j) for i, j in bad if i in index]
                page.setdefault("table_offsets", []).append(None if ppt else len(page["text"]))
                page["tables"].append(_table(rows))
            elif ppt:
                for shape in ([element] if tag == "sp" else element.iterfind(".//{*}sp")):
                    offset = shape.find(".//{*}xfrm/{*}off")
                    labels = [_text(p) for p in shape.iterfind(".//{*}p") if _text(p)]
                    if len(labels) == 1 and offset is not None:
                        x = int(offset.get("x"))
                        size = shape.find(".//{*}xfrm/{*}ext")
                        # Each box is a cell. Allow baseline drift in proportion
                        # to its height, even on a slide of a different size.
                        height = max(1, int(size.get("cy"))) if size is not None else 1
                        shapes.append((int(offset.get("y")), x, x, height, labels[0]))
                    elif labels:
                        page["text"] += "\n".join(labels) + "\n"
            elif _text(element):
                page["text"] += _text(element) + "\n"
            for blip in element.iterfind(".//{*}blip"):
                add_picture(blip)
        _lines(page, _positions(shapes, shapes=True), shapes=True)
    return pages


def _workbook(z, data):
    from openpyxl import load_workbook
    from openpyxl.utils import coordinate_to_tuple

    merged = {}
    for path in z.namelist():
        if path.startswith("xl/worksheets/") and path.endswith(".xml"):
            xml = _xml(z.read(path))
            merged[path] = [m.get("ref") for m in xml.iterfind(".//{*}mergeCell")]
            _require(not any(node.get("hidden") in ("1", "true")
                             for tag in ("row", "col") for node in xml.iterfind(".//{*}" + tag)),
                     "The sheet has hidden rows or columns. Copy the visible design into a new sheet.")
            for cell in xml.iterfind(".//{*}c"):
                r, c = coordinate_to_tuple(cell.get("r", "A1"))
                _require(r <= MAX_ROWS and c <= MAX_COLUMNS,
                         "This sheet is too large. Copy the design table into a smaller sheet.")
                value = cell.find("{*}v")
                _require(cell.find("{*}f") is None or value is not None and value.text,
                         "A formula has no stored result. Recalculate and save the workbook or paste the values.")
    book = load_workbook(io.BytesIO(data), data_only=True, read_only=True, keep_links=False)
    try:
        _check_count(len(book.worksheets))
        pages = []
        for sheet in book.worksheets:
            _require(sheet.sheet_state == "visible", "A sheet is hidden. Copy the visible design into a new workbook.")
            sheet.reset_dimensions()
            page = _page()
            page["title"] = sheet.title
            from openpyxl.utils import range_boundaries
            bad = []
            for ref in merged[sheet._worksheet_path.lstrip("/")]:
                left, top, right, bottom = range_boundaries(ref)
                _require(bottom <= MAX_ROWS and right <= MAX_COLUMNS, "A merged range exceeds the sheet limits.")
                bad.extend((i, j) for i in range(top-1, bottom) for j in range(left-1, right))
            rows = list(sheet.iter_rows(max_row=MAX_ROWS, values_only=True))
            if bad:
                present = [i for i, row in enumerate(rows) if any(v not in (None, "") for v in row)]
                index = {i: n for n, i in enumerate(present)}
                page["damage"] = {"0": [(index[i], j) for i, j in bad if i in index]}
            page["tables"] = [_table(rows)]
            pages.append(page)
        return pages
    finally:
        book.close()


def _read(data, kind):
    if kind == "pdf":
        _require(data[:1024].find(b"%PDF-") >= 0, "This is not a PDF. Save a PDF copy and try again.")
        return _pdf(data)
    if kind == "csv":
        _require(len(data) <= 4 * MAX_CHARS, "This CSV file is too long. Save just the design table.")
        text = data.decode("utf-8-sig")
        _require("\0" not in text and not text.startswith("%PDF"), "Save the table as a UTF-8 CSV file.")
        first = next((line for line in text.splitlines() if line.strip()), "")
        sep = max(",;\t", key=first.count)
        rows = _table(list(csv.reader(io.StringIO(text), delimiter=sep, strict=True)))
        _require(rows and len(rows[0]) > 1, "This file has no table. Save it as a CSV file with column headings.")
        return [dict(_page(), tables=[rows])]
    if kind in ("pptx", "docx", "xlsx"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            _require(len(set(z.namelist())) == len(z.namelist()), "The file has duplicate parts. Save a new copy.")
            _require(len(z.infolist()) <= 1500 and sum(x.file_size for x in z.infolist()) <= 40 * 1024**2,
                     "This file is too large when opened. Save the design alone in a new file.")
            return _workbook(z, data) if kind == "xlsx" else _office(z, kind)
    return [dict(_page(), images=[_image(data, kind)])]


def extract(name, data):
    _require(name == safe_filename(name) and not re.search(r"[\u202a-\u202e\u2066-\u2069]", name),
             "Use a plain file name without folders or special characters.")
    kind = Path(name).suffix.lower()[1:]
    if kind in ("doc", "ppt", "xls"):
        raise DocumentError(f"Save this file as .{kind}x and attach that copy.")
    _require(kind in KINDS, "Choose a PDF, PowerPoint, Word, Excel, CSV, PNG or JPEG file.")
    _require(data, "This file is empty. Save a copy containing the design and attach it again.")
    _require(len(data) <= MAX_BYTES, "Choose a file of at most 12 MiB. Save just the design pages.")
    try:
        with _reader:
            pages = _read(data, kind)
    except DocumentError:
        raise
    except (ImportError, OSError) as exc:
        if isinstance(exc, ImportError) or "library" in str(exc).lower():
            raise DocumentError("A document reader is missing. Reinstall the application or paste the design as text.") from None
        raise DocumentError("The picture could not be read. Save a new PNG or JPEG copy.") from None
    except Exception:
        raise DocumentError("This file may be damaged, protected or of another type. Save a new, unprotected copy.") from None
    _require(any(p["text"].strip() or any(p["tables"]) or p["images"] for p in pages),
             "There is no readable text, table or picture. Save the design as a PDF or a picture.")
    chars = sum(len(page_text(p)) for p in pages)
    images = sum(len(p["images"]) for p in pages)
    _require(_encoded_size(pages) <= MAX_ENCODED,
             "The page pictures take more than 12 MiB when encoded. Save fewer or smaller pictures.")
    _require(chars <= MAX_CHARS and images <= MAX_IMAGES,
             "Keep at most 24,000 characters and six pictures. Each PDF page counts as a picture.")
    return dict(id=uuid.uuid4().hex, name=name, kind=kind, unit=KINDS[kind], count=len(pages),
                direct=kind in SHEETS, chars=chars, images=images, pages=pages)


def _encoded_size(pages):
    return sum(len(png) for page in pages for png in page["images"])


def page_text(page):
    return "\n".join([page["text"], *("\t".join(row) for t in page["tables"] for row in t)]).strip("\n")


def _path(handle, key):
    _require(bool(re.fullmatch("[a-f0-9]{32}", key)), "Choose an attached document.")
    return safe_join(handle.dir, "documents", key + ".json")


def get(handle, key):
    path = _path(handle, key)
    if not path.is_file():
        raise FileNotFoundError
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise DocumentError("The saved reading was damaged. Remove the file and attach it again.") from None


def listing(handle):
    folder = safe_join(handle.dir, "documents")
    files = [p for p in folder.glob("*.json") if re.fullmatch("[a-f0-9]{32}", p.stem)]
    result = []
    for p in sorted(files, key=lambda f: (f.stat().st_mtime_ns, f.name)):
        try:
            result.append({k: v for k, v in get(handle, p.stem).items() if k != "pages"})
        except DocumentError:
            result.append(dict(id=p.stem, name="Damaged reading", kind="unknown", unit="page", count=0))
    return result


def attach(handle, doc):
    with handle.lock:
        existing = listing(handle)
        _require(len(existing) < MAX_FILES, "Eight files are attached. Remove one before adding another.")
        _require(all(d["name"] != doc["name"] for d in existing), "This file name is in use. Rename the file or remove the first copy.")
        path = _path(handle, doc["id"])
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
            json.dump(doc, f, ensure_ascii=False)
        Path(f.name).replace(path)
        return listing(handle)


def remove(handle, key):
    with handle.lock:
        _path(handle, key).unlink()
        return listing(handle)


def selected(handle, keys):
    _require(isinstance(keys, list) and 0 < len(keys) <= MAX_FILES and all(isinstance(k, str) for k in keys)
             and len(keys) == len(set(keys)), "Select documents from this plate and try again.")
    with handle.lock:
        docs = [get(handle, k) for k in keys]
    _require(sum(_encoded_size(d["pages"]) for d in docs) <= MAX_ENCODED,
             "Select fewer files. Together the encoded pictures take more than 12 MiB.")
    _require(sum(d["images"] for d in docs) <= MAX_IMAGES and
             sum(d["chars"] for d in docs if not d["direct"]) <= MAX_CHARS,
             "Select fewer files. One request can hold six pictures and 24,000 characters. Each PDF page counts as a picture.")
    return docs
