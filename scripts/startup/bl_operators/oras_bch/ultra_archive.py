# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read selected player members from a plain Ultra Sun image or its RomFS tree."""

from contextlib import contextmanager
from struct import unpack_from


def _read(f, offset, size):
    if offset < 0 or not 0 < size <= 8 * 1024 * 1024:
        raise ValueError("Invalid player resource range")
    f.seek(offset)
    result = f.read(size)
    if len(result) != size:
        raise ValueError("Truncated player resource")
    return result


def _u32(data, pos):
    return unpack_from('<I', data, pos)[0]


def _member(f, start, size, index):
    """Follow the GARC directory without expanding the full trainer archive."""
    def read(pos, length):
        if pos < 0 or pos + length > size:
            raise ValueError("GARC entry outside file")
        return _read(f, start + pos, length)

    header = read(0, 24)
    if header[:4] != b'CRAG':
        raise ValueError("Expected an extracted Ultra Sun GARC")
    directory = _u32(header, 4)
    data_start = _u32(header, 16)
    table = read(directory, 12)
    if table[:4] != b'OTAF' or not 0 <= index < unpack_from('<H', table, 8)[0]:
        raise ValueError(f"Missing GARC entry {index}")
    records = directory + _u32(table, 4)
    if read(records, 4) != b'BTAF':
        raise ValueError("Invalid GARC file table")
    offset = _u32(read(directory + 12 + index * 4, 4), 0)
    mask, begin, end, length = unpack_from('<4I', read(records + 12 + offset, 16))
    if mask != 1 or begin + length > end or data_start + end > size:
        raise ValueError("Unexpected player archive layout")
    return read(data_start + begin, length)


def _romfs(f):
    header = _read(f, 0x100, 0x28)
    if header[:4] != b'NCSD':
        raise ValueError("Choose a plain Ultra Sun .3ds file or an extracted player GARC")
    partition = _u32(header, 0x20) * 512
    content = _read(f, partition + 0x100, 0xc0)
    if content[:4] != b'NCCH' or content[0x50:0x5a] != b'CTR-P-A2AA':
        raise ValueError("Expected Pokémon Ultra Sun (CTR-P-A2AA)")
    start = partition + _u32(content, 0xb0) * 512
    ivfc = _read(f, start, 0x60)
    if ivfc[:4] != b'IVFC' or _u32(ivfc, 0x4c) != 12:
        raise ValueError("Requires a readable, unencrypted Ultra Sun RomFS")
    base = start + ((0x60 + _u32(ivfc, 8) + 4095) & ~4095)
    header = _read(f, base, 40)
    if _u32(header, 0) != 40:
        raise ValueError("Invalid RomFS header")
    directories = _read(f, base + _u32(header, 12), _u32(header, 16))
    files = _read(f, base + _u32(header, 28), _u32(header, 32))
    payload = base + _u32(header, 36)

    def locate(table, current, name, header_size):
        visited = set()
        while current != 0xffffffff and current not in visited:
            visited.add(current)
            length = _u32(table, current + header_size - 4)
            pos = current + header_size
            if length > 512 or pos + length > len(table):
                raise ValueError("Invalid RomFS name")
            if table[pos:pos + length] == name.encode('utf-16-le'):
                return current
            current = _u32(table, current + 4)
        raise ValueError(f"Missing RomFS path component '{name}'")

    def read(archive, index):
        parent = 0
        for name in ('a', str(archive // 100), str(archive // 10 % 10)):
            parent = locate(directories, _u32(directories, parent + 8), name, 24)
        pos = locate(files, _u32(directories, parent + 12), str(archive % 10), 32)
        offset, size = unpack_from('<QQ', files, pos + 8)
        return _member(f, payload + offset, size, index)
    return read


@contextmanager
def source(path):
    if path.suffix.lower() == '.3ds':
        with path.open('rb') as f:
            yield _romfs(f)
        return
    if path.parts[-4:] not in (('a', '1', '7', '4'), ('a', '2', '0', '0')):
        raise ValueError("Select a plain Ultra Sun .3ds or the extracted file a/1/7/4 or a/2/0/0")
    root = path.parents[2]

    def read(archive, index):
        target = root / str(archive // 100) / str(archive // 10 % 10) / str(archive % 10)
        with target.open('rb') as f:
            return _member(f, 0, f.seek(0, 2), index)
    yield read
