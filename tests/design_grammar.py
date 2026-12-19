"""Generate invented design pages and their answer keys independently of the readers."""
from __future__ import annotations

import random
import string
from dataclasses import dataclass, field

from docx import Document
from pptx import Presentation
from pptx.util import Inches
from reportlab.pdfgen.canvas import Canvas

NOUNS = ("Oak Lime Fir Pine Alder Birch Apple Lemon Amber Red Slate Lake Moss Spruce Hazel Silver "
         "Blue Plum Pearl Fern Cherry Ash Juniper Rain Snow Tin Cobalt Rye Field Elm Noon Flint Maple "
         "Dust Sky Rust River Sand Sea Leaf Sprout Star Seed Hill Rain Cloud Stone Rose Bay Mint Pool").split()
TARGETS = ("IL-4 IL-6 IL-8 IL-13 IL-10 IL-2 IL-5 IL-17A IFN-gamma TNF-alpha GM-CSF IP-10 "
           "MCP-1 IL-1beta IL-12p70 CCL5 CXCL9 CXCL11 TGF-beta1 IL-23 IL-33 IL-15 IL-21 IL-18").split()
FAMILIES = ("kit", "grid", "list", "grid", "boxes", "damaged", "kit", "long", "contradiction", "mixed",
            "grid", "unpaired", "grid", "merged", "kit", "damaged")


@dataclass
class Design:
    name: str
    family: str
    pages: list = field(default_factory=lambda: [[]])
    truth: dict = field(default_factory=dict)
    withheld: dict = field(default_factory=dict)
    message: str = ""
    pitch: int = 54
    font: int = 8
    ruled: bool = True
    border: str = "rectangles"
    merge: bool = False

    def key(self):
        return dict(truth=self.truth, message=self.message, withheld=self.withheld, family=self.family)


def _word(rng):
    return "".join(rng.choices(string.ascii_lowercase, k=rng.randint(3, 8))).capitalize()


def _kit(rng, doc, fresh):
    count = rng.randint(3, 6)
    codes = rng.sample([s + str(i) for s in "AB" for i in range(1, 15)], count)
    names = rng.sample(TARGETS, count)
    for i in range(rng.randrange(1, count)):
        names[i] = _word(rng) + rng.choice(["-", ".", ""]) + str(rng.randrange(10, 500))
    amounts = rng.sample(range(2, 90), count)
    prose = doc.family in ("list", "boxes")
    unit = rng.choice(["pg/mL", "ng/mL"])
    doc.truth["panel:unit"] = unit
    series = rng.choice([True, False])
    if series:
        levels, step = rng.randint(5, 9), rng.randint(2, 8)
        doc.truth.update({"panel:levels": levels, "panel:step": step})
        doc.pages[0].append(f"{levels} levels in total. Dilution step 1:{step}.")
    if doc.family == "unpaired":
        doc.truth.clear()
        doc.pages[0] = ["Beads in this mix: " + ", ".join(codes) + ".", "Analytes measured: " + ", ".join(names) + "."]
        return
    correct = codes.copy()
    conflict = doc.family == "contradiction" or rng.random() < .21
    if conflict:
        correct[:2] = codes[1::-1]
    heading = rng.choice(["Top standard", "Highest standard", "Stock", "Concentration", _word(rng)])
    caption = prose or rng.randrange(3) == 0
    if caption:
        doc.pages[0].append(f"Top standards in {unit}")
    if not caption:
        heading += f" ({unit})"
    header = [rng.choice(["Analyte", "Cytokine", "Marker", "Target", "Specificity", _word(rng)]),
              rng.choice(["Bead", "Region", "Bead code", "Bead ID", _word(rng)]), heading, "Clone", "Volume"]
    if fresh:
        header[1] = "Particle " + _word(rng)
    table = [header]
    for i, (code, name, n) in enumerate(zip(codes, names, amounts)):
        value = n * 1000 if unit == "pg/mL" else n + .5
        for k, v in zip(("id", "analyte", "top"), (correct[i], name, value)):
            key = f"bead:{correct[i]}:{k}"
            doc.truth[key] = v
            if correct[i] != code:
                doc.withheld[key] = "contradiction"
        printed = f"{value:,}" if isinstance(value, int) else str(value).replace(".", rng.choice([".", ","]))
        if prose:
            forms = [f"{code} = {name}, top {printed}", f"{name} on bead {code}: {printed}",
                     f"bead {code} ({name}), top {printed}", f"{code} | {name} | {printed}",
                     f"{name} (bead {code}) at {printed}"]
            doc.pages[0].append(rng.choice(forms))
        else:
            table.append([name, code, printed, f"Z{rng.randint(1, 99)}", str(rng.randint(3, 90))])
    if not prose:
        order = rng.sample(range(5), 5)
        table = [[row[i] for i in order] for row in table]
        if rng.randrange(2):
            table = list(map(list, zip(*table)))
        doc.pages[0].append(table)
    if conflict:
        note = rng.choice(["Correction", "Erratum", "Note for this lot", "Revision"])
        doc.pages[0].append(f"{note}: {names[0]} is on bead {codes[1]} and {names[1]} is on bead {codes[0]}.")


def _grid(rng, doc, fresh):
    doc.font = rng.choice([6, 7, 8, 10])
    doc.pitch = rng.randint(5, 11) * doc.font
    doc.ruled = doc.family in ("damaged", "merged") or rng.random() < .74
    doc.border = rng.choice(["rectangles", "lines"])
    ncols = rng.randint(4, 12)
    prefix = rng.choice(["S", "Cal ", "Std ", _word(rng), _word(rng).upper()])
    if fresh:
        prefix = _word(rng) + "-" + rng.choice("KRT")
    lab = list("ABCDEFGH") if prefix.startswith("Cal") else list(map(str, range(1 if prefix == "Std " else 0, 9)))
    legend = rng.random() < .75 or prefix in ("Std ", "Cal ")
    if legend:
        doc.pages[0].append(f"Standards {prefix}{lab[0]} (blank) to {prefix}{lab[7]} (top) in columns {ncols-1} and {ncols}.")
    else:
        doc.pages[0].append("Read sheet")
    gap = rng.uniform(.05, .8)
    reverse = rng.randrange(2)
    rows = [[""] + list(map(str, range(1, ncols+1)))]
    doc.merge = doc.family == "merged"
    for i, letter in enumerate("ABCDEFGH"):
        row = [letter]
        for j in range(1, ncols+1):
            w = letter + str(j)
            key = f"well:{w}:"
            if j > ncols-2:
                level = 7-i if reverse else i
                doc.truth.update({key+"type": "standard", key+"level": level})
                if not legend:
                    doc.withheld.update({key+k:"role" for k in ("type", "level")})
                label = prefix + lab[level]
            elif (i or j > 2) and rng.random() < gap:
                label = ""
            else:
                sample = rng.choice(NOUNS + [_word(rng)]*20)
                name = sample + rng.choice([" ", " #", "-"]) + str(rng.randint(1, 99))
                dilution = rng.choice([1, 2, 5, 10, 20, 25])
                doc.truth.update({key+"type": "sample", key+"name": name, key+"dilution": dilution})
                label = f"{name} 1:{dilution}"
                if not i and j == 1 and doc.family == "damaged":
                    label += " " + label
                    doc.withheld.update({key+k:"damage" for k in ("type", "name", "dilution")})
                if not i and j <= 2 and doc.merge:
                    doc.withheld.update({key+k:"damage" for k in ("type", "name", "dilution")})
            row.append(label)
        rows.append(row)
    if not doc.name.endswith("pdf") and not doc.merge and rng.randrange(2):
        rows = list(map(list, zip(*rows)))
    doc.pages[0].append(rows)


def draw(seed, index, *, fresh=False):
    rng = random.Random((seed << 16) + index)
    family = FAMILIES[index % len(FAMILIES)]
    kind = {"boxes": "pptx", "merged": "docx", "damaged": "pdf", "mixed": "docx",
            "list": "docx", "unpaired": "docx"}.get(family, rng.choice(["pptx", "docx", "pdf"]))
    doc = Design(f"Example-{index:03d}-{family}.{kind}", family)
    if family in ("kit", "list", "boxes", "contradiction", "unpaired", "mixed"):
        _kit(rng, doc, fresh)
    if family in ("grid", "damaged", "merged", "mixed"):
        _grid(rng, doc, fresh)
    if family == "long":
        table = [["Position", "Name", "Material", "Factor"]]
        for i in range(1, rng.randint(4, 12)):
            name, matrix, d = _word(rng), rng.choice(["plasma", "serum", "lysate"]), rng.randint(2, 12)
            table.append([f"A{i}", name, matrix, f"1:{d}"])
            for k, v in zip(("type", "name", "matrix", "dilution"), ("sample", name, matrix, d)):
                doc.truth[f"well:A{i}:{k}"] = v
        doc.pages[0].append(table)
        if rng.randrange(2):
            doc.pages[0].append("Correction. A1 diluted 1:75.")
            doc.truth["well:A1:dilution"] = 75
            doc.withheld["well:A1:dilution"] = "contradiction"
    if rng.random() < .29:
        doc.message = "Use plate Green."
        doc.pages[0].insert(0, "Plate Green")
        doc.pages.append(["Plate Orange", [["Well", "Sample", "Dilution"], ["A1", "Other", "47"], ["H10", "Unused", "80"]]])
    return doc


def write(doc, path):
    if path.suffix == ".docx":
        file = Document()
        for i, blocks in enumerate(doc.pages):
            if i:
                file.add_page_break()
            for block in blocks:
                if isinstance(block, str):
                    file.add_paragraph(block)
                    continue
                table = file.add_table(rows=len(block), cols=len(block[0]))
                for row, values in zip(table.rows, block):
                    for cell, value in zip(row.cells, values):
                        cell.text = value
                if doc.merge and not i:
                    table.cell(1, 1).merge(table.cell(1, 2))
        file.save(path)
    elif path.suffix == ".pptx":
        file = Presentation()
        for blocks in doc.pages:
            slide = file.slides.add_slide(file.slide_layouts[6])
            y = .2
            for j, block in enumerate(blocks):
                if isinstance(block, str):
                    pair = doc.family == "boxes" and ("bead" in block or "|" in block or "=" in block)
                    x = 4.8 if pair and j % 2 else .2
                    b = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(4.5 if pair else 9.5), Inches(.38))
                    b.text = block
                    if not pair or j % 2:
                        y += .55
                    continue
                table = slide.shapes.add_table(len(block), len(block[0]), Inches(.1), Inches(y), Inches(9.8), Inches(4)).table
                for row, values in zip(table.rows, block):
                    for cell, value in zip(row.cells, values):
                        cell.text = value
                y += 4.5
        file.save(path)
    else:
        file = Canvas(str(path), pagesize=(1500, 680), invariant=1)
        for blocks in doc.pages:
            y = 640
            for block in blocks:
                file.setFont("Helvetica", 11)
                if isinstance(block, str):
                    file.drawString(30, y, block)
                    y -= 30
                    continue
                grid = not block[0][0]
                pitch, font = (doc.pitch, doc.font) if grid else (165, 10)
                file.setFont("Helvetica", font)
                n, m = len(block), len(block[0])
                for i, row in enumerate(block):
                    for j, text in enumerate(row):
                        x = 42 + pitch*j
                        if doc.ruled and doc.border == "rectangles":
                            file.rect(x, y-i*26-8, pitch, 26)
                        if text:
                            file.drawString(x+2, y-i*26, text)
                if doc.ruled and doc.border == "lines":
                    for i in range(n+1):
                        file.line(42, y+18-i*26, 42+m*pitch, y+18-i*26)
                    for j in range(m+1):
                        file.line(42+j*pitch, y+18, 42+j*pitch, y+18-n*26)
                y -= 40+26*n
            file.showPage()
        file.save()
