"""Invent the same small design for both operating systems. No office applications needed."""
import base64
import hashlib
import io
import json
from pathlib import Path

KIT = "Kit certificate Ω.pdf"
SLIDE = "Sample map été.pptx"
NOTES = "Plate notes Δ.docx"
SHEET = "Dilutions β.xlsx"
TABLE = "Sample list Å.csv"
PNG = "Card 青.png"
JPEG = "Label ö.jpeg"
GOOD = (KIT, SLIDE, NOTES, SHEET, TABLE, PNG, JPEG)
BAD = {"Broken plate.pdf": "damaged", "Empty sheet.csv": "empty", "Large map.png": "12 MiB",
       "Disguised image.pdf": "not a PDF"}


def make_files(folder):
    from docx import Document
    from openpyxl import Workbook
    from PIL import Image, ImageDraw, ImageFont
    from pptx import Presentation
    from pptx.util import Inches
    import reportlab
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen.canvas import Canvas

    folder.mkdir(parents=True, exist_ok=True)
    font = Path(reportlab.__file__).parent / "fonts/Vera.ttf"
    for name, label in [(PNG, "F5 diluted 1:15."), (JPEG, "G6 diluted 1:25.")]:
        image = Image.new("RGB", (480, 96), "white")
        ImageDraw.Draw(image).text((24, 23), label, font=ImageFont.truetype(str(font), 36), fill="#183d57")
        image.save(folder / name, quality=95)

    # Embed the font so different system fonts cannot move the printed columns.
    pdfmetrics.registerFont(TTFont("Vera", str(font)))
    c = Canvas(str(folder / KIT), pagesize=(440, 200), invariant=1)
    c.setFont("Vera", 16)
    c.drawString(25, 163, "Kit certificate")
    c.setFont("Vera", 12)
    for i, row in enumerate([["Bead", "Target", "Top (pg/mL)"], ["B4", "IL-6", "750"]]):
        for j, cell in enumerate(row):
            c.drawString(25 + 120*j, 115 - 32*i, cell)
    c.showPage()
    c.setFont("Vera", 14)
    c.drawString(25, 150, "A3 diluted 1:4.")
    c.save()

    slides = Presentation()
    slide = slides.slides.add_slide(slides.slide_layouts[6])
    slide.shapes.add_textbox(0, 0, Inches(6), Inches(1)).text = "Sample map"
    grid = slide.shapes.add_table(2, 3, 0, Inches(1), Inches(6), Inches(2)).table
    doc = Document()
    doc.add_paragraph("Plate notes")
    notes = doc.add_table(rows=2, cols=3)
    for table, data in [(grid, ("B4", "Amber", "8")), (notes, ("C5", "Coral", "6"))]:
        for r, values in enumerate([("Well", "Sample", "Dilution"), data]):
            for col, value in enumerate(values):
                table.cell(r, col).text = value
    doc.save(folder / NOTES)
    slides.save(folder / SLIDE)

    workbook = Workbook()
    workbook.active.title = "Dilutions"
    for row in [("Well", "Dilution"), ("D6", 16), ("D7", 20)]:
        workbook.active.append(row)
    workbook.save(folder / SHEET)
    (folder / TABLE).write_bytes(b"Well,Sample,Dilution\r\nE7,Indigo,8\r\nE8,Ochre,4\r\n")
    (folder / "Broken plate.pdf").write_bytes(b"%PDF-1.7\n1 0 obj\n")
    (folder / "Empty sheet.csv").write_bytes(b"")
    with (folder / "Large map.png").open("wb") as f:
        f.truncate(40 * 1024**2)
    (folder / "Disguised image.pdf").write_bytes((folder / PNG).read_bytes())


def reading(doc):
    """Compare all extracted fields apart from the random id. Compare actual pixels across PNG encoders."""
    from PIL import Image

    doc = {k: v for k, v in doc.items() if k != "id"}
    for page in doc["pages"]:
        pixels = []
        for png in page["images"]:
            with Image.open(io.BytesIO(base64.b64decode(png))) as image:
                pixels.append([image.mode, *image.size, hashlib.sha256(image.tobytes()).hexdigest()])
        page["images"] = pixels
    return doc


def extract_all(folder):
    from legendplex_analyzer.assistant import documents

    results = {}
    for name in (*GOOD, *BAD):
        try:
            with (folder / name).open("rb") as f:
                doc = documents.extract(name, f.read(documents.MAX_BYTES + 1))
        except documents.DocumentError as exc:
            assert name in BAD and BAD[name] in str(exc), (name, str(exc))
            results[name] = {"rejected": str(exc)}
        else:
            assert name in GOOD
            results[name] = reading(doc)
    return results


if __name__ == "__main__":
    import sys
    path = Path(sys.argv[1])
    if len(sys.argv) == 2:
        make_files(path)
        target = path / "linux.json"
    else:
        target = Path(sys.argv[2])
    target.write_text(json.dumps(extract_all(path), indent=2, ensure_ascii=False), encoding="utf-8")
