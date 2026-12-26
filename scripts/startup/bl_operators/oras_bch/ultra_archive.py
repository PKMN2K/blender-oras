# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read selected resources from a plain Ultra Sun image or its RomFS tree."""

from contextlib import contextmanager
from struct import unpack_from


def _read(f, offset, size):
    if offset < 0 or not 0 < size <= 64 * 1024 * 1024:
        raise ValueError("Invalid asset range")
    f.seek(offset)
    result = f.read(size)
    if len(result) != size:
        raise ValueError("Truncated asset")
    return result


def _u32(data, pos):
    return unpack_from('<I', data, pos)[0]


def _member(f, start, size, index, limit=None):
    """Follow the GARC directory without expanding the full trainer archive."""
    def read(pos, length):
        if pos < 0 or pos + length > size:
            raise ValueError("GARC entry outside file")
        return _read(f, start + pos, length)

    header = read(0, 24)
    if header[:4] != b'CRAG':
        raise ValueError("Expected an extracted GARC")
    directory = _u32(header, 4)
    data_start = _u32(header, 16)
    table = read(directory, 12)
    count = unpack_from('<H', table, 8)[0]
    if table[:4] != b'OTAF' or _u32(table, 4) < 12 + 4 * count:
        raise ValueError("Invalid GARC directory")
    if index is None:
        return count
    if not 0 <= index < count:
        raise ValueError(f"Missing GARC entry {index}")
    records = directory + _u32(table, 4)
    if read(records, 4) != b'BTAF':
        raise ValueError("Invalid GARC file table")
    offset = _u32(read(directory + 12 + index * 4, 4), 0)
    record = records + 12 + offset
    mask = _u32(read(record, 4), 0)
    if not mask:
        return b''
    begin, end, length = unpack_from('<3I', read(record + 4, 12))
    if mask != 1 or begin + length > end or data_start + end > size:
        raise ValueError("Unexpected asset archive layout")
    size_to_read = length if limit is None else min(limit, length)
    return read(data_start + begin, size_to_read) if size_to_read else b''


def _romfs(f, *, omega_ruby=False):
    game = "Omega Ruby" if omega_ruby else "Ultra Sun"
    code = b"CTR-P-ECRA" if omega_ruby else b"CTR-P-A2AA"
    header = _read(f, 0x100, 0x28)
    if header[:4] != b'NCSD':
        raise ValueError(f"Choose a plain {game} .3ds file or an extracted GARC")
    partition = _u32(header, 0x20) * 512
    content = _read(f, partition + 0x100, 0xc0)
    if content[:4] != b'NCCH' or content[0x50:0x5a] != code:
        raise ValueError(f"Expected Pokémon {game} ({code.decode()})")
    start = partition + _u32(content, 0xb0) * 512
    ivfc = _read(f, start, 0x60)
    if ivfc[:4] != b'IVFC' or _u32(ivfc, 0x4c) != 12:
        raise ValueError(f"Requires a readable, unencrypted {game} RomFS")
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

    def read(archive, index, limit=None):
        parent = 0
        for name in ('a', str(archive // 100), str(archive // 10 % 10)):
            parent = locate(directories, _u32(directories, parent + 8), name, 24)
        pos = locate(files, _u32(directories, parent + 12), str(archive % 10), 32)
        offset, size = unpack_from('<QQ', files, pos + 8)
        return _member(f, payload + offset, size, index, limit)
    return read


@contextmanager
def source(path, *, omega_ruby=False):
    if path.suffix.lower() == '.3ds':
        with path.open('rb') as f:
            yield _romfs(f, omega_ruby=omega_ruby)
        return
    if path.is_dir():
        root = path if path.name == 'a' else path / 'a'
    elif len(path.parts) >= 4 and path.parts[-4] == 'a' and all(
            len(v) == 1 and v.isdigit() for v in path.parts[-3:]):
        root = path.parents[2]
    else:
        raise ValueError("Select a plain Ultra Sun .3ds or a file in the extracted tree a/#/#/#")

    def read(archive, index, limit=None):
        target = root / str(archive // 100) / str(archive // 10 % 10) / str(archive % 10)
        with target.open('rb') as f:
            return _member(f, 0, f.seek(0, 2), index, limit)
    yield read
