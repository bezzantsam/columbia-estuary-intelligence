"""Positioned words from a PDF page's text layer (no OCR), using pypdf's public API.

pypdf's ``extract_text`` drops the horizontal position of each table cell and
collapses blank cells, so a row like ``4,196 352 3 4,551`` cannot be assigned to
months. This module walks the page's text-showing operators through pypdf's
``visitor_operand_before`` hook and returns every word with its left and right
x coordinate (PDF points) and baseline y, computed from the text matrix, the
current transformation matrix and the font's glyph widths. Table parsers then
assign each number to the column whose header it is aligned under.

Only horizontal text is returned (rotated/skewed text is skipped). Characters
are decoded with the font's ``/ToUnicode`` map when present, otherwise as
cp1252 (simple fonts) — characters that cannot be decoded become U+FFFD, so a
parser that needs them fails instead of reading the wrong text.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

GAP_EM = 0.2   # a TJ kerning gap wider than this (in em) starts a new word


@dataclass(frozen=True)
class Word:
    x0: float
    x1: float
    y: float
    text: str

    def to_list(self) -> list:
        return [round(self.x0, 2), round(self.x1, 2), round(self.y, 2), self.text]

    @classmethod
    def from_list(cls, item: list) -> "Word":
        return cls(float(item[0]), float(item[1]), float(item[2]), str(item[3]))


def _parse_tounicode(data: bytes) -> tuple[dict[int, str], int]:
    """{code: text} and code byte length from a ToUnicode CMap (bfchar and bfrange only)."""
    text = data.decode("latin-1")
    mapping: dict[int, str] = {}
    nbytes = 1

    def utf16(h: str) -> str:
        raw = bytes.fromhex(h)
        return raw.decode("utf-16-be", errors="replace") if len(raw) >= 2 else raw.decode("latin-1")

    for m in re.finditer(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", text):
        nbytes = max(nbytes, len(m.group(1)) // 2)
    for block in re.findall(r"beginbfchar(.*?)endbfchar", text, re.S):
        for src, dst in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]*)>", block):
            mapping[int(src, 16)] = utf16(dst)
    for block in re.findall(r"beginbfrange(.*?)endbfrange", text, re.S):
        for lo, hi, rest in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(\[[^\]]*\]|<[0-9A-Fa-f]+>)", block):
            lo_i, hi_i = int(lo, 16), int(hi, 16)
            if rest.startswith("["):
                for i, dst in enumerate(re.findall(r"<([0-9A-Fa-f]+)>", rest)):
                    mapping[lo_i + i] = utf16(dst)
            else:
                start = bytes.fromhex(rest[1:-1])
                for i in range(hi_i - lo_i + 1):
                    val = int.from_bytes(start, "big") + i
                    mapping[lo_i + i] = utf16(val.to_bytes(len(start), "big").hex())
    return mapping, nbytes


class _Font:
    def __init__(self, font: Any):
        font = font.get_object() if font is not None else None
        self.type0 = font is not None and font.get("/Subtype") == "/Type0"
        self.widths: dict[int, float] = {}
        self.default_width = 0.0
        self.tounicode: dict[int, str] | None = None
        self.nbytes = 2 if self.type0 else 1
        if font is None:
            return
        if "/ToUnicode" in font:
            try:
                self.tounicode, _ = _parse_tounicode(font["/ToUnicode"].get_object().get_data())
            except Exception:   # unreadable map: fall back below
                self.tounicode = None
        if self.type0:
            desc = font["/DescendantFonts"][0].get_object()
            self.default_width = float(desc.get("/DW", 1000))
            w = desc.get("/W")
            items = list(w.get_object()) if w is not None else []
            i = 0
            while i < len(items):
                first = int(items[i])
                nxt = items[i + 1].get_object() if hasattr(items[i + 1], "get_object") else items[i + 1]
                if isinstance(nxt, list) or type(nxt).__name__ == "ArrayObject":
                    for k, width in enumerate(nxt):
                        self.widths[first + k] = float(width)
                    i += 2
                else:
                    last, width = int(items[i + 1]), float(items[i + 2])
                    for code in range(first, last + 1):
                        self.widths[code] = width
                    i += 3
        else:
            first = int(font.get("/FirstChar", 0))
            for k, width in enumerate(font.get("/Widths", []) or []):
                self.widths[first + k] = float(width)
            descriptor = font.get("/FontDescriptor")
            if descriptor is not None:
                self.default_width = float(descriptor.get_object().get("/MissingWidth", 0))

    def glyphs(self, raw: bytes) -> list[tuple[str, float]]:
        """[(decoded text, width in 1/1000 em)] for each character code in ``raw``."""
        out = []
        step = self.nbytes
        for i in range(0, len(raw) - step + 1, step):
            code = int.from_bytes(raw[i:i + step], "big")
            if self.tounicode is not None and code in self.tounicode:
                ch = self.tounicode[code]
            elif not self.type0:
                ch = bytes([code]).decode("cp1252", errors="replace")
            else:
                ch = "\ufffd"
            out.append((ch, self.widths.get(code, self.default_width)))
        return out


def _raw(item: Any) -> bytes:
    if hasattr(item, "get_original_bytes"):
        return item.get_original_bytes()
    if isinstance(item, bytes):
        return item
    return str(item).encode("latin-1", errors="replace")


def page_words(page: Any) -> list[Word]:
    """Every horizontal word on a pypdf page, in content-stream order."""
    resources = page.get("/Resources")
    resources = resources.get_object() if resources is not None else {}
    font_res = resources.get("/Font") if resources else None
    font_res = font_res.get_object() if font_res is not None else {}
    cache: dict[str, _Font] = {}
    state = {"font": None, "fs": 1.0, "Tc": 0.0, "Tw": 0.0, "Tz": 1.0}
    stack: list[dict] = []
    words: list[Word] = []

    def font(name: str) -> _Font:
        if name not in cache:
            cache[name] = _Font(font_res.get(name) if font_res else None)
        return cache[name]

    def show(items: list, cm: list, tm: list) -> None:
        a, b, c, d, e, f = (float(v) for v in tm)
        A, B, C, D, E, F = (float(v) for v in cm)
        if abs(b) > 1e-6 or abs(c) > 1e-6 or abs(B) > 1e-6 or abs(C) > 1e-6 or a * A <= 0:
            return   # rotated, skewed or mirrored text: not a table cell
        scale = a * A
        x_origin, y = e * A + f * C + E, e * B + f * D + F
        fnt = state["font"] or _Font(None)
        fs, tz = state["fs"], state["Tz"]
        adv = 0.0
        cur: list[str] = []
        cur_x0: float | None = None
        cur_x1 = 0.0

        def flush():
            nonlocal cur, cur_x0
            if cur:
                words.append(Word(x_origin + cur_x0 * scale, x_origin + cur_x1 * scale, y, "".join(cur)))
            cur, cur_x0 = [], None

        for item in items:
            if isinstance(item, (int, float)) or type(item).__name__ in ("FloatObject", "NumberObject"):
                shift = -float(item) / 1000 * fs * tz
                if float(item) <= -GAP_EM * 1000:
                    flush()
                adv += shift
                continue
            for ch, width in fnt.glyphs(_raw(item)):
                w = (width / 1000 * fs + state["Tc"] + (state["Tw"] if ch == " " else 0.0)) * tz
                if ch.isspace():
                    flush()
                else:
                    if cur_x0 is None:
                        cur_x0 = adv
                    cur.append(ch)
                    cur_x1 = adv + (width / 1000 * fs) * tz
                adv += w
        flush()

    def before(op: bytes, args: list, cm: list, tm: list) -> None:
        if op == b"q":
            stack.append(dict(state))
        elif op == b"Q" and stack:
            state.update(stack.pop())
        elif op == b"Tf":
            state["font"], state["fs"] = font(args[0]), float(args[1])
        elif op == b"Tc":
            state["Tc"] = float(args[0])
        elif op == b"Tw":
            state["Tw"] = float(args[0])
        elif op == b"Tz":
            state["Tz"] = float(args[0]) / 100.0
        elif op == b"TJ":
            show(list(args[0]), cm, tm)
        elif op == b"Tj":
            show([args[0]], cm, tm)
        elif op in (b"'", b'"'):
            raise ValueError("PDF uses the ' or \" text operator; positions not supported")

    page.extract_text(visitor_operand_before=before)
    return words


def rows(words: list[Word], tol: float = 2.0) -> list[list[Word]]:
    """Words grouped into visual rows (baselines within ``tol`` points), top to bottom,
    each row sorted left to right."""
    out: list[list[Word]] = []
    for w in sorted(words, key=lambda w: (-w.y, w.x0)):
        if out and abs(out[-1][0].y - w.y) <= tol:
            out[-1].append(w)
        else:
            out.append([w])
    return [sorted(r, key=lambda w: w.x0) for r in out]


def row_text(row: list[Word]) -> str:
    return " ".join(w.text for w in row)
