"""Numbers typed or pasted by an operator, or read from a layout or panel file.

One function reads them all, so that "1,000" means one thousand wherever it is written. Digit groups of exactly three
digits separated by a comma, a space, a non-breaking space or an apostrophe are thousands ("1,000", "10,000.5",
"1 000", "1'000"); a comma followed by a single digit, or after a leading zero, is a decimal comma ("1,5", "0,5",
"0,125"). Whatever can be read in two ways ("1,00", "1.000,5", "1,0000") is refused with a message that asks for the
number without separators.
"""
from __future__ import annotations

import math
import re

_PLAIN = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
_THOUSANDS = re.compile(r"^[+-]?[1-9]\d{0,2}(?:([,'   ])\d{3})(?:\1\d{3})*(\.\d+)?$")
_DECIMAL_COMMA = re.compile(r"^[+-]?(?:\d+,\d|0,\d+)$")


def read_number(v, what: str = "The number", where: str = "") -> float:
    """A number from an operator's entry or a file cell. `what` names the quantity and `where` the well or bead, for the
    message when the entry cannot be read, or can be read in two ways. Raises ValueError."""
    place = f" ({where})" if where else ""
    if isinstance(v, bool):
        raise ValueError(f"{what}{place} must be a number; {v!r} is not.")
    if isinstance(v, (int, float)):
        f = float(v)
    else:
        t = str(v).strip().replace("−", "-")
        if _PLAIN.match(t):
            f = float(t)
        elif _THOUSANDS.match(t):
            f = float(re.sub(r"[,'   ]", "", t))
        elif _DECIMAL_COMMA.match(t):
            f = float(t.replace(",", "."))
        elif re.match(r"^[+-]?[\d.,'   ]+$", t) and re.search(r"\d", t):
            raise ValueError(f"{what}{place}: '{t}' can be read in more than one way. Write the number without separators, "
                             "for example 1000 or 1.5.")
        else:
            raise ValueError(f"{what}{place} must be a number; '{t}' is not.")
    if not math.isfinite(f):
        raise ValueError(f"{what}{place} must be a finite number.")
    return f
