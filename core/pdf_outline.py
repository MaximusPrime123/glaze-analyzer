"""
Bookmarks for a PDF: the named entries a viewer shows in its outline panel.

Qt's PDF writer cannot write an outline -- QPdfWriter has no call for it -- so
the finished file is extended instead. The update is the standard one: the old
bytes stay as they are, and new objects (a copy of the catalogue that points at
an outline, the outline itself and one item per entry) follow with a fresh
cross-reference section that points back at the old one. Every viewer follows
that chain, and a viewer that cannot read the outline still shows the pages.

This reads the shape QPdfWriter produces: a classic cross-reference table and
plain objects, with generation 0 and object numbers starting at 1. A file with
a cross-reference stream is refused with a message instead of being damaged.
Do not feed a file back in after this has run: the newest table then lists only
the objects added here, and the older ones cannot be found.

Pure bytes in, pure bytes out: no Qt, no file I/O, so it can be tested on its
own and used by any caller that has a PDF in memory.
"""

from __future__ import annotations

import re


def add_outline(pdf: bytes, entries) -> bytes:
    """Return `pdf` with an outline panel that lists `entries`.

    `entries` is a list of (title, page) pairs. Pages are 1-based and must be
    pages this file has. A title with any kind of text is safe: it is written
    as a UTF-16 string, so quotes, brackets and accents need no escaping.
    Raises ValueError for a file this writer cannot read or a page out of
    range, so a caller can report it instead of writing a broken PDF.
    """
    items = [(str(title), int(page)) for title, page in entries]
    if not items:
        return pdf

    start = _find_startxref(pdf)
    offsets, trailer = _read_xref(pdf, start)
    catalogue_number = _int_after(trailer, b"/Root")
    if catalogue_number is None:
        raise ValueError("the PDF has no catalogue")
    catalogue = _object_body(pdf, _offset_of(offsets, catalogue_number))
    pages_number = _int_after(catalogue, b"/Pages")
    if pages_number is None:
        raise ValueError("the PDF has no page tree")
    pages = _page_objects(pdf, offsets, pages_number)
    for title, page in items:
        if not 1 <= page <= len(pages):
            raise ValueError(f"'{title}' asks for page {page}, and the PDF has {len(pages)}")

    # /Size is the highest object number plus one, so new objects start there.
    new_catalogue_number = _int_after(trailer, b"/Size") or (max(offsets) + 1)
    outline_number = new_catalogue_number + 1
    item_numbers = [outline_number + 1 + index for index in range(len(items))]
    size = item_numbers[-1] + 1

    new_catalogue = (
        catalogue.strip()[:-2].rstrip()
        + b"\n/Outlines "
        + _number(outline_number)
        + b" 0 R\n/PageMode /UseOutlines\n>>"
    )

    out = bytearray(pdf)
    if not out.endswith(b"\n"):
        out += b"\n"
    new_offsets: dict[int, int] = {}

    def add_object(number: int, content: bytes) -> None:
        new_offsets[number] = len(out)
        out.extend(_number(number) + b" 0 obj\n" + content + b"\nendobj\n")

    add_object(new_catalogue_number, new_catalogue)
    add_object(
        outline_number,
        b"<<\n/Type /Outlines\n/First "
        + _number(item_numbers[0])
        + b" 0 R\n/Last "
        + _number(item_numbers[-1])
        + b" 0 R\n/Count "
        + _number(len(items))
        + b"\n>>",
    )
    for index, (title, page) in enumerate(items):
        links = b""
        if index:
            links += b"/Prev " + _number(item_numbers[index - 1]) + b" 0 R\n"
        if index + 1 < len(items):
            links += b"/Next " + _number(item_numbers[index + 1]) + b" 0 R\n"
        add_object(
            item_numbers[index],
            b"<<\n/Title "
            + _pdf_text(title)
            + b"\n/Parent "
            + _number(outline_number)
            + b" 0 R\n"
            + links
            + b"/Dest ["
            + _number(pages[page - 1])
            + b" 0 R /Fit]\n>>",
        )

    xref_at = len(out)
    out.extend(b"xref\n0 1\n0000000000 65535 f \n")
    for number in sorted(new_offsets):
        out.extend(_number(number) + b" 1\n")
        out.extend(b"%010d 00000 n \n" % new_offsets[number])

    new_trailer = (
        b"<<\n/Size "
        + _number(size)
        + b"\n/Root "
        + _number(new_catalogue_number)
        + b" 0 R\n/Prev "
        + _number(start)
        + b"\n"
    )
    info = _int_after(trailer, b"/Info")
    if info is not None:
        new_trailer += b"/Info " + _number(info) + b" 0 R\n"
    identity = _raw_array(trailer, b"/ID")
    if identity:
        new_trailer += b"/ID " + identity + b"\n"
    new_trailer += b">>"
    out.extend(b"trailer\n" + new_trailer + b"\nstartxref\n" + _number(xref_at) + b"\n%%EOF\n")
    return bytes(out)


def _number(value: int) -> bytes:
    return str(value).encode("ascii")


def _pdf_text(value: str) -> bytes:
    """A PDF string that carries any text: hex UTF-16BE with a byte-order mark."""
    return b"<" + ("\ufeff" + value).encode("utf-16-be").hex().upper().encode("ascii") + b">"


def _find_startxref(pdf: bytes) -> int:
    at = pdf.rfind(b"startxref")
    if at < 0:
        raise ValueError("this is not a PDF: it has no startxref")
    try:
        return int(pdf[at + len(b"startxref") :].split()[0])
    except (IndexError, ValueError) as exc:
        raise ValueError("the PDF has a damaged cross-reference pointer") from exc


def _read_xref(pdf: bytes, start: int) -> tuple[dict[int, int], bytes]:
    """Object offsets and the trailer text of the last cross-reference table."""
    if pdf[start : start + 4] != b"xref":
        raise ValueError("this PDF uses a cross-reference stream")
    position = start + 4
    offsets: dict[int, int] = {}
    while True:
        end = pdf.find(b"\n", position)
        if end < 0:
            raise ValueError("the PDF ends inside its cross-reference table")
        line = pdf[position:end].strip()
        position = end + 1
        if line == b"trailer":
            break
        if not line:  # Qt leaves a blank line between the table and /trailer
            continue
        first, count = (int(part) for part in line.split()[:2])
        for index in range(count):
            entry = pdf[position : position + 20]
            position += 20
            if entry[17:18] == b"n":
                offsets.setdefault(first + index, int(entry[:10]))
    return offsets, pdf[position : pdf.find(b"startxref", position)]


def _offset_of(offsets: dict[int, int], number: int) -> int:
    offset = offsets.get(number)
    if offset is None:
        raise ValueError(f"object {number} is not in the cross-reference table")
    return offset


def _object_body(pdf: bytes, offset: int) -> bytes:
    """The dictionary of the object that starts at `offset`, header removed."""
    end = pdf.find(b"endobj", offset)
    if end < 0:
        raise ValueError("an object in the PDF has no end")
    chunk = pdf[offset:end]
    marker = chunk.find(b"obj")
    if marker < 0:
        raise ValueError("an object in the PDF has no header")
    return chunk[marker + 3 :].strip()


def _page_objects(pdf: bytes, offsets: dict[int, int], pages_number: int) -> list[int]:
    """The page objects in reading order, by walking the page tree."""
    numbers: list[int] = []

    def walk(number: int) -> None:
        body = _object_body(pdf, _offset_of(offsets, number))
        kids = _raw_array(body, b"/Kids")
        if not kids:
            numbers.append(number)
            return
        for kid in re.findall(rb"(\d+)\s+0\s+R", kids):
            walk(int(kid))

    walk(pages_number)
    return numbers


def _int_after(data: bytes, key: bytes) -> int | None:
    match = re.search(re.escape(key) + rb"\s+(\d+)", data)
    return int(match.group(1)) if match else None


def _raw_array(data: bytes, key: bytes) -> bytes:
    """The [... ] value that follows `key`, brackets included; empty if none."""
    at = data.find(key)
    if at < 0:
        return b""
    opened = data.find(b"[", at)
    closed = data.find(b"]", opened) if opened >= 0 else -1
    if closed < 0:
        return b""
    return data[opened : closed + 1]
