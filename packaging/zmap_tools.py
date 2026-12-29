"""Portable Zebra passport codec (see kernel-open/nvidia/zebra_format.h)."""
import hashlib
import os
import re
import struct
import tempfile
import zlib
from pathlib import Path

HDR = struct.Struct('<8sII24sIII12s')
SIZES = (4194304, 8388608)
EARLY = '3b6cc0fcd7736f58eb6126890ab6a21d97e49bb848f7d98563d98880f66e39ee'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def serial(sn):
    require(re.fullmatch(r'[A-Za-z0-9_-]{6,20}', sn), 'invalid OBD serial')
    return sn.encode('ascii').ljust(24, b'\0')


def metrics(bits):
    require(len(bits)*8 in SIZES, 'expected a 524288 or 1048576 byte bitmap')
    require(hashlib.sha256(bits).hexdigest() != EARLY, 'incomplete V6 single-pass bitmap')
    value = int.from_bytes(bits, 'little')
    return (value.bit_count() if hasattr(value, 'bit_count') else bin(value).count('1'),
            zlib.crc32(bits) & 0xffffffff)


def pack(bits, sn, version=2):
    n, crc = metrics(bits)
    require(version == 2 or (version == 1 and len(bits)*8 == SIZES[1]), 'v1 requires 32 GiB')
    return HDR.pack(b'NVRSZMP6' if version == 1 else b'NVRSZMP7', version, 0,
                    serial(sn), n, crc, 0 if version == 1 else len(bits)*8, bytes(12)) + bits


def verify(data, expected=None, geometry=None):
    require(len(data) >= HDR.size, 'truncated zmap')
    magic, v, flags, field, n, crc, pfns, pad = HDR.unpack_from(data)
    if (magic, v) == (b'NVRSZMP6', 1):
        require(pfns == 0, 'v1 reserved bytes')
        pfns = SIZES[1]
    else:
        require((magic, v) == (b'NVRSZMP7', 2), 'bad magic or version')
    require(not flags and not any(pad), 'flags or padding')
    require(pfns in SIZES and len(data) == HDR.size + pfns//8, 'size / PFN mismatch')
    require(geometry is None or geometry == pfns, 'wrong card geometry')
    sn = field.split(b'\0', 1)[0].decode('ascii')
    require(serial(sn) == field and expected in (None, sn), 'serial mismatch or padding')
    require((n, crc) == metrics(data[HDR.size:]), 'weight or CRC32 mismatch')
    return sn, v, pfns, n, crc


def read_map(path):
    with path.open('rb') as f:
        return f.read(1048576 + HDR.size + 1)


def atomic(path, data, mode=0o600, *, exclusive=False):
    require(not path.is_symlink(), 'refusing symlink '+str(path))
    f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with f:
            os.fchmod(f.fileno(), mode)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if exclusive:
            # Atomic create-only publication: even a racing writer cannot lose evidence.
            os.link(f.name, path)
            os.unlink(f.name)
        else:
            os.replace(f.name, path)
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        Path(f.name).unlink(missing_ok=True)


def merge_zmaps(path_a, path_b, out_path):
    """Validate both observations, union raw exclusions and create a NEW v2 file."""
    a = read_map(Path(path_a))
    sn, _, pfns, _, _ = verify(a)
    b = read_map(Path(path_b))
    verify(b, sn, pfns)
    union = int.from_bytes(a[HDR.size:], 'little') | int.from_bytes(b[HDR.size:], 'little')
    data = pack(union.to_bytes(pfns // 8, 'little'), sn)
    result = verify(data, sn, pfns)
    atomic(Path(out_path), data, exclusive=True)
    return result
