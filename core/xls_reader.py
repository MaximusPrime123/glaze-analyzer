"""
Read Excel 97-2003 workbooks (.xls) with the standard library only.

An .xls file is an OLE2 compound document holding a BIFF8 workbook stream.
This module reads the compound-file chain, the workbook globals (sheet list,
shared strings, number formats) and the cell records, and returns plain text
rows -- the same shape the .xlsx reader in core.material_import produces.

Only BIFF8 (Excel 97-2003) is supported. BIFF5/7 files, encrypted workbooks
and files that are not OLE2 workbooks raise ValueError with a message fit to
show to the user. No third-party dependency is used.
"""

from __future__ import annotations

import math
import re
import struct
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

_CFB_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ENDOFCHAIN = 0xFFFFFFFE
_FREESECT = 0xFFFFFFFF

# BIFF8 record opcodes used here.
_BOF = 0x0809
_EOF = 0x000A
_BOUNDSHEET = 0x0085
_SST = 0x00FC
_CONTINUE = 0x003C
_FORMAT = 0x041E
_XF = 0x00E0
_DATEMODE = 0x0022
_FILEPASS = 0x002F

_LABELSST = 0x00FD
_LABEL = 0x0204
_NUMBER = 0x0203
_RK = 0x027E
_MULRK = 0x00BD
_FORMULA = 0x0006
_STRING = 0x0207
_BOOLERR = 0x0205
_MERGEDCELLS = 0x00E5

# Built-in Excel number formats that show a date or a time.
_DATE_FORMAT_IDS = set(range(14, 23)) | set(range(27, 37)) | set(range(45, 48)) | set(range(50, 59)) | set(range(71, 82))

_ERROR_TEXT = {
    0x00: "#NULL!",
    0x07: "#DIV/0!",
    0x0F: "#VALUE!",
    0x17: "#REF!",
    0x1D: "#NAME?",
    0x24: "#NUM!",
    0x2A: "#N/A",
}


@dataclass
class XlsSheet:
    """One worksheet: its name and rows padded to the used width."""

    name: str
    rows: list[list[str]]


def _is_date_format_code(code: str) -> bool:
    """True when a custom number format shows a date or time, not a number."""
    stripped = re.sub(r'"[^"]*"', "", code or "")
    stripped = re.sub(r"\[[^\]]*\]", "", stripped)
    stripped = re.sub(r"\\.", "", stripped)
    return bool(re.search(r"[ymdhs]", stripped, re.IGNORECASE))


def _excel_date_text(serial: float, date1904: bool = False) -> str:
    """An Excel date serial as an ISO date, with a time when one is stored."""
    base = date(1904, 1, 1) if date1904 else date(1899, 12, 30)
    whole = math.floor(serial)
    fraction = serial - whole
    try:
        day = base + timedelta(days=whole)
    except OverflowError:
        return f"{serial:g}"
    if fraction > 0.0001:
        minutes = round(fraction * 24 * 60)
        return f"{day.isoformat()} {minutes // 60:02d}:{minutes % 60:02d}"
    return day.isoformat()


def _format_number(value: float) -> str:
    """A numeric cell as the shortest text that reads back as the same value."""
    if not math.isfinite(value):
        return ""
    if value == int(value) and abs(value) < 1e15:
        return str(int(value))
    return format(value, ".15g")


def _read_sector(data: bytes, sector_id: int, sector_size: int) -> bytes:
    offset = (sector_id + 1) * sector_size
    if offset < 0 or offset >= len(data):
        raise ValueError("That .xls file isn't a readable workbook")
    chunk = data[offset:offset + sector_size]
    if len(chunk) < sector_size:
        chunk = chunk + b"\x00" * (sector_size - len(chunk))
    return chunk


def _ole_stream(data: bytes, wanted_names: tuple[str, ...]) -> bytes:
    """The first named stream inside an OLE2 compound document."""
    if len(data) < 512 or data[:8] != _CFB_SIGNATURE:
        raise ValueError("That file isn't a readable .xls workbook")
    sector_shift, mini_shift = struct.unpack_from("<HH", data, 0x1E)
    if sector_shift not in (9, 12) or mini_shift != 6:
        raise ValueError("That .xls file isn't a readable workbook")
    sector_size = 1 << sector_shift
    mini_size = 1 << mini_shift
    num_fat_sectors = struct.unpack_from("<I", data, 0x2C)[0]
    dir_start = struct.unpack_from("<I", data, 0x30)[0]
    mini_cutoff = struct.unpack_from("<I", data, 0x38)[0]
    minifat_start = struct.unpack_from("<I", data, 0x3C)[0]
    num_minifat_sectors = struct.unpack_from("<I", data, 0x40)[0]
    difat_start = struct.unpack_from("<I", data, 0x44)[0]
    num_difat_sectors = struct.unpack_from("<I", data, 0x48)[0]

    # DIFAT: 109 entries in the header, then an optional chain of DIFAT sectors.
    fat_sector_ids = list(struct.unpack_from("<109I", data, 0x4C))
    fat_sector_ids = [sid for sid in fat_sector_ids if sid not in (_FREESECT, _ENDOFCHAIN)]
    difat_sid = difat_start
    seen_difat: set[int] = set()
    entries_per_sector = sector_size // 4
    for _ in range(min(num_difat_sectors, 100000)):
        if difat_sid in (_FREESECT, _ENDOFCHAIN) or difat_sid in seen_difat:
            break
        seen_difat.add(difat_sid)
        block = _read_sector(data, difat_sid, sector_size)
        values = struct.unpack(f"<{entries_per_sector}I", block)
        fat_sector_ids.extend(
            sid for sid in values[:-1] if sid not in (_FREESECT, _ENDOFCHAIN)
        )
        difat_sid = values[-1]
    fat_sector_ids = fat_sector_ids[:num_fat_sectors]
    if num_fat_sectors and not fat_sector_ids:
        raise ValueError("That .xls file isn't a readable workbook")

    fat_bytes = b"".join(
        _read_sector(data, sid, sector_size) for sid in fat_sector_ids
    )
    if len(fat_bytes) < 4:
        raise ValueError("That .xls file isn't a readable workbook")
    fat = struct.unpack(f"<{len(fat_bytes) // 4}I", fat_bytes[:len(fat_bytes) // 4 * 4])

    def chain(start: int) -> list[int]:
        sectors: list[int] = []
        seen: set[int] = set()
        sid = start
        while sid not in (_ENDOFCHAIN, _FREESECT) and sid < len(fat) and sid not in seen:
            seen.add(sid)
            sectors.append(sid)
            sid = fat[sid]
        return sectors

    def read_chain(start: int) -> bytes:
        return b"".join(_read_sector(data, sid, sector_size) for sid in chain(start))

    directory = read_chain(dir_start)
    entries: list[tuple[str, int, int, int]] = []
    for offset in range(0, len(directory) - 127, 128):
        entry = directory[offset:offset + 128]
        name_len = struct.unpack_from("<H", entry, 64)[0]
        object_type = entry[66]
        if object_type == 0:
            continue
        if name_len >= 2:
            name = entry[:name_len - 2].decode("utf-16-le", errors="replace")
        else:
            name = ""
        start_sector = struct.unpack_from("<I", entry, 0x74)[0]
        stream_size = struct.unpack_from("<Q", entry, 0x78)[0]
        entries.append((name, object_type, start_sector, stream_size))

    root = next((item for item in entries if item[1] == 5), None)
    if root is None:
        raise ValueError("That .xls file isn't a readable workbook")

    target = None
    for wanted in wanted_names:
        for entry in entries:
            if entry[1] == 2 and entry[0].casefold() == wanted.casefold():
                target = entry
                break
        if target is not None:
            break
    if target is None:
        raise ValueError("That .xls file has no workbook stream")
    _name, _type, start_sector, size = target

    if size < mini_cutoff and start_sector not in (_ENDOFCHAIN, _FREESECT):
        mini_stream = read_chain(root[2])
        minifat_bytes = read_chain(minifat_start)
        needed = num_minifat_sectors * sector_size
        if needed:
            minifat_bytes = minifat_bytes[:needed]
        else:
            minifat_bytes = b""
        minifat = struct.unpack(
            f"<{len(minifat_bytes) // 4}I", minifat_bytes[:len(minifat_bytes) // 4 * 4]
        )
        parts: list[bytes] = []
        seen_mini: set[int] = set()
        sid = start_sector
        while sid not in (_ENDOFCHAIN, _FREESECT) and sid < len(minifat) and sid not in seen_mini:
            seen_mini.add(sid)
            offset = sid * mini_size
            parts.append(mini_stream[offset:offset + mini_size])
            sid = minifat[sid]
        stream = b"".join(parts)
    else:
        stream = read_chain(start_sector)
    if not stream:
        raise ValueError("That .xls file has no workbook stream")
    return stream[:size] if size else stream


def _read_records(stream: bytes) -> list[tuple[int, int, bytes]]:
    """[(byte offset, opcode, record data)] for the whole workbook stream."""
    records: list[tuple[int, int, bytes]] = []
    pos = 0
    length = len(stream)
    while pos + 4 <= length:
        opcode, size = struct.unpack_from("<HH", stream, pos)
        if pos + 4 + size > length:
            break
        records.append((pos, opcode, stream[pos + 4:pos + 4 + size]))
        pos += 4 + size
    return records


def _decode_rk(rk: int) -> float:
    if rk & 0x02:
        signed = struct.unpack("<i", struct.pack("<I", rk))[0]
        value = float(signed >> 2)
    else:
        value = struct.unpack(
            "<d", b"\x00\x00\x00\x00" + struct.pack("<I", rk & 0xFFFFFFFC)
        )[0]
    return value / 100.0 if rk & 0x01 else value


class _SstParser:
    """Read the shared string table, including strings split by CONTINUE."""

    def __init__(self, blocks: list[bytes]) -> None:
        if not blocks or len(blocks[0]) < 8:
            raise ValueError("That .xls file isn't a readable workbook")
        self.blocks = blocks
        self.index = 0
        self.data = blocks[0]
        self.length = len(self.data)
        self.pos = 8
        self.count = struct.unpack_from("<I", self.data, 4)[0]

    def _raw(self, size: int) -> bytes:
        out = bytearray()
        while size > 0:
            if self.pos >= self.length:
                self.index += 1
                if self.index >= len(self.blocks):
                    raise ValueError("That .xls file has a damaged string table")
                self.data = self.blocks[self.index]
                self.length = len(self.data)
                self.pos = 0
                continue
            take = min(size, self.length - self.pos)
            out.extend(self.data[self.pos:self.pos + take])
            self.pos += take
            size -= take
        return bytes(out)

    def strings(self) -> list[str]:
        result: list[str] = []
        for _ in range(self.count):
            header = self._raw(3)
            nchars = struct.unpack_from("<H", header, 0)[0]
            options = header[2]
            rtcount = 0
            phonetic_size = 0
            if options & 0x08:
                rtcount = struct.unpack("<H", self._raw(2))[0]
            if options & 0x04:
                phonetic_size = struct.unpack("<i", self._raw(4))[0]
            parts: list[str] = []
            got = 0
            while got < nchars:
                if self.pos >= self.length:
                    self.index += 1
                    if self.index >= len(self.blocks):
                        raise ValueError("That .xls file has a damaged string table")
                    self.data = self.blocks[self.index]
                    self.length = len(self.data)
                    self.pos = 0
                    if self.length == 0:
                        continue
                    options = self.data[0]
                    self.pos = 1
                    continue
                if options & 0x01:
                    available = min((self.length - self.pos) // 2, nchars - got)
                    if available <= 0:
                        self.pos = self.length
                        continue
                    raw = self.data[self.pos:self.pos + 2 * available]
                    self.pos += 2 * available
                    parts.append(raw.decode("utf-16-le", errors="replace"))
                else:
                    available = min(self.length - self.pos, nchars - got)
                    raw = self.data[self.pos:self.pos + available]
                    self.pos += available
                    parts.append(raw.decode("latin-1"))
                got += available
            if rtcount:
                self._raw(rtcount * 4)
            if phonetic_size > 0:
                self._raw(phonetic_size)
            result.append("".join(parts))
        return result


def _unicode_string(data: bytes, pos: int, len_bytes: int = 2) -> str:
    """An XLUnicodeString: character count, option flags, then characters."""
    if pos + len_bytes > len(data):
        return ""
    if len_bytes == 1:
        nchars = data[pos]
    else:
        nchars = struct.unpack_from("<H", data, pos)[0]
    pos += len_bytes
    if nchars == 0:
        return ""
    if pos >= len(data):
        return ""
    options = data[pos]
    pos += 1
    if options & 0x08:
        pos += 2
    if options & 0x04:
        pos += 4
    if options & 0x01:
        raw = data[pos:pos + 2 * nchars]
        return raw.decode("utf-16-le", errors="replace")
    raw = data[pos:pos + nchars]
    return raw.decode("latin-1")


def _parse_sheet(
    records: list[tuple[int, int, bytes]],
    start_index: int,
    shared: list[str],
    date_xfs: list[bool],
    date1904: bool,
) -> list[list[str]]:
    grid: dict[int, dict[int, str]] = {}
    merges: list[tuple[int, int, int, int]] = []

    def xf_is_date(xf_index: int) -> bool:
        return 0 <= xf_index < len(date_xfs) and date_xfs[xf_index]

    def format_cell(value: float, xf_index: int) -> str:
        if xf_is_date(xf_index):
            return _excel_date_text(value, date1904)
        return _format_number(value)

    index = start_index
    while index < len(records):
        _offset, opcode, data = records[index]
        if opcode == _EOF:
            break
        if opcode == _LABELSST and len(data) >= 10:
            row, col, _xf, sst_index = struct.unpack_from("<HHHi", data, 0)
            text = shared[sst_index] if 0 <= sst_index < len(shared) else ""
            grid.setdefault(row, {})[col] = text
        elif opcode == _LABEL and len(data) >= 6:
            row, col, _xf = struct.unpack_from("<HHH", data, 0)
            text = _unicode_string(data, 6, 2)
            grid.setdefault(row, {})[col] = text
        elif opcode == _NUMBER and len(data) >= 14:
            row, col, xf, value = struct.unpack_from("<HHHd", data, 0)
            grid.setdefault(row, {})[col] = format_cell(value, xf)
        elif opcode == _RK and len(data) >= 10:
            row, col, xf, rk = struct.unpack_from("<HHHI", data, 0)
            grid.setdefault(row, {})[col] = format_cell(_decode_rk(rk), xf)
        elif opcode == _MULRK and len(data) >= 12:
            row, first_col = struct.unpack_from("<HH", data, 0)
            last_col = struct.unpack_from("<H", data, len(data) - 2)[0]
            offset = 4
            col = first_col
            while offset + 6 <= len(data) - 2 and col <= last_col:
                xf, rk = struct.unpack_from("<HI", data, offset)
                offset += 6
                grid.setdefault(row, {})[col] = format_cell(_decode_rk(rk), xf)
                col += 1
        elif opcode == _BOOLERR and len(data) >= 8:
            row, col, _xf, value, is_error = struct.unpack_from("<HHHBB", data, 0)
            if is_error:
                text = _ERROR_TEXT.get(value, "#ERROR!")
            else:
                text = "TRUE" if value else "FALSE"
            grid.setdefault(row, {})[col] = text
        elif opcode == _FORMULA and len(data) >= 14:
            row, col, xf = struct.unpack_from("<HHH", data, 0)
            result = data[6:14]
            if result[6:8] == b"\xff\xff":
                kind = result[0]
                if kind == 0:
                    # String result: the text is in the next STRING record.
                    next_index = index + 1
                    while next_index < len(records) and records[next_index][1] not in (
                        _STRING,
                        _EOF,
                    ):
                        next_index += 1
                    if next_index < len(records) and records[next_index][1] == _STRING:
                        grid.setdefault(row, {})[col] = _unicode_string(
                            records[next_index][2], 0, 2
                        )
                        index = next_index
                elif kind == 1:
                    grid.setdefault(row, {})[col] = "TRUE" if result[2] else "FALSE"
                elif kind == 2:
                    grid.setdefault(row, {})[col] = _ERROR_TEXT.get(result[2], "#ERROR!")
                else:
                    grid.setdefault(row, {})[col] = ""
            else:
                value = struct.unpack("<d", result)[0]
                grid.setdefault(row, {})[col] = format_cell(value, xf)
        elif opcode == _MERGEDCELLS and len(data) >= 2:
            count = struct.unpack_from("<H", data, 0)[0]
            offset = 2
            for _ in range(count):
                if offset + 8 > len(data):
                    break
                row_first, row_last, col_first, col_last = struct.unpack_from(
                    "<HHHH", data, offset
                )
                offset += 8
                merges.append((row_first, row_last, col_first, col_last))
        index += 1

    for row_first, row_last, col_first, col_last in merges:
        value = grid.get(row_first, {}).get(col_first, "")
        if not value:
            continue
        for row in range(row_first, row_last + 1):
            for col in range(col_first, col_last + 1):
                row_values = grid.setdefault(row, {})
                if not row_values.get(col):
                    row_values[col] = value

    max_row = max(grid) if grid else 0
    rows: list[list[str]] = []
    for row in range(max_row + 1):
        values = grid.get(row, {})
        width = max(values) + 1 if values else 0
        rows.append([(values.get(col, "") or "").strip() for col in range(width)])
    return rows


def read_sheets(path: str | Path) -> list[XlsSheet]:
    """Read every worksheet in an .xls workbook, in workbook order.

    Raises ValueError when the file is not a readable BIFF8 workbook, is
    encrypted, or has no worksheets.
    """
    raw = Path(path).read_bytes()
    try:
        stream = _ole_stream(raw, ("Workbook", "Book"))
        records = _read_records(stream)
        if not records or records[0][1] != _BOF or len(records[0][2]) < 2:
            raise ValueError("That file isn't a readable .xls workbook")
        version = struct.unpack_from("<H", records[0][2], 0)[0]
        if version != 0x0600:
            raise ValueError(
                "That .xls file uses an older Excel version that can't be read"
            )

        boundsheets: list[tuple[int, str]] = []
        shared: list[str] = []
        formats: dict[int, str] = {}
        xf_formats: list[int] = []
        date1904 = False

        index = 1
        while index < len(records):
            _offset, opcode, data = records[index]
            if opcode == _EOF:
                break
            if opcode == _FILEPASS:
                raise ValueError("That .xls workbook is password-protected")
            if opcode == _BOUNDSHEET and len(data) >= 8:
                sheet_offset, _visibility, sheet_type = struct.unpack_from("<iBB", data, 0)
                if sheet_type == 0:
                    boundsheets.append((sheet_offset, _unicode_string(data, 6, 1)))
            elif opcode == _SST:
                blocks = [data]
                next_index = index + 1
                while next_index < len(records) and records[next_index][1] == _CONTINUE:
                    blocks.append(records[next_index][2])
                    next_index += 1
                shared = _SstParser(blocks).strings()
                index = next_index - 1
            elif opcode == _FORMAT and len(data) >= 5:
                format_id = struct.unpack_from("<H", data, 0)[0]
                formats[format_id] = _unicode_string(data, 2, 2)
            elif opcode == _XF and len(data) >= 4:
                xf_formats.append(struct.unpack_from("<H", data, 2)[0])
            elif opcode == _DATEMODE and len(data) >= 2:
                date1904 = bool(struct.unpack_from("<H", data, 0)[0])
            index += 1

        if not boundsheets:
            raise ValueError("That .xls file has no worksheets")

        date_xfs = [
            format_id in _DATE_FORMAT_IDS
            or (format_id in formats and _is_date_format_code(formats[format_id]))
            for format_id in xf_formats
        ]

        offset_to_index: dict[int, int] = {}
        for rec_index, (offset, opcode, _data) in enumerate(records):
            if opcode == _BOF:
                offset_to_index.setdefault(offset, rec_index)

        sheets: list[XlsSheet] = []
        for sheet_offset, name in boundsheets:
            start = offset_to_index.get(sheet_offset)
            if start is None:
                raise ValueError("That .xls file isn't a readable workbook")
            rows = _parse_sheet(records, start, shared, date_xfs, date1904)
            sheets.append(XlsSheet(name=name, rows=rows))
        return sheets
    except (struct.error, IndexError, OverflowError, UnicodeError) as exc:
        raise ValueError("That .xls file isn't a readable workbook") from exc


def sheet_names(path: str | Path) -> list[str]:
    """Worksheet names of an .xls workbook, or [] when it cannot be read."""
    try:
        return [sheet.name for sheet in read_sheets(path)]
    except (OSError, ValueError):
        return []
