"""Validate inline proof figures rendered from exact author-source assets."""

from base64 import b64decode, b64encode
from binascii import crc32
from hashlib import sha256
from struct import unpack
import re
import zlib


PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
MAX_FIGURE_BYTES = 256 * 1024
MAX_RENDERED_PIXELS = 4_000_000
ASSET_FIELDS = {
    'archive_path', 'archive_sha256', 'source_line', 'source_tex', 'media_type',
    'image_sha256', 'width', 'height', 'base64_png',
}


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_rgb_png(data, width, height):
    """Accept bounded RGB PNGs without alternate frames or hidden payloads."""
    _require(data.startswith(PNG_SIGNATURE), 'Expected a PNG signature')
    _require(0 < width <= 4096 and 0 < height <= 4096 and width * height <= MAX_RENDERED_PIXELS,
             'Proof figure exceeds the raster size limit')
    offset = len(PNG_SIGNATURE)
    seen = set()
    pixels = bytearray()
    while offset < len(data):
        _require(offset + 12 <= len(data), 'Truncated PNG chunk')
        length, kind = unpack('>I4s', data[offset:offset + 8])
        end = offset + 8 + length
        _require(end + 4 <= len(data), 'Truncated PNG payload')
        payload = data[offset + 8:end]
        checksum, = unpack('>I', data[end:end + 4])
        _require(crc32(kind + payload) == checksum, 'PNG chunk checksum differs')
        if not seen:
            _require(kind == b'IHDR' and payload == unpack_rgb_header(width, height),
                     'Expected an eight-bit RGB PNG matching the declared dimensions')
        elif kind == b'IDAT':
            pixels.extend(payload)
        elif kind == b'IEND':
            _require(not payload and end + 4 == len(data) and pixels, 'Invalid PNG termination')
        else:
            _require(b'IDAT' not in seen and kind not in seen, 'Unexpected PNG chunk order')
            _require((kind == b'sRGB' and length == 1 and payload[0] <= 3)
                     or (kind == b'pHYs' and length == 9 and payload[8] <= 1),
                     'Unexpected proof-figure PNG metadata')
        seen.add(kind)
        offset = end + 4
    _require(b'IEND' in seen, 'PNG terminal chunk missing')
    row_bytes = 3 * width + 1
    expected = row_bytes * height
    decoder = zlib.decompressobj()
    decoded = decoder.decompress(pixels, expected + 1)
    _require(len(decoded) == expected and decoder.eof and not decoder.unused_data,
             'PNG decoded byte size differs from its dimensions')
    _require(all(decoded[offset] <= 4 for offset in range(0, expected, row_bytes)), 'Invalid PNG row filter')


def unpack_rgb_header(width, height):
    """Return the expected fixed-format IHDR payload."""
    return width.to_bytes(4, 'big') + height.to_bytes(4, 'big') + b'\x08\x02\x00\x00\x00'


def validate_proof_figures(proof, record_id):
    """Bind optional PNG payloads to exact proof lines and archive-relative paths."""
    if 'figures' not in proof:
        return
    figures = proof['figures']
    _require(isinstance(figures, list) and 1 <= len(figures) <= 8, f'Invalid figure list at {record_id}')
    previous_line = 0
    total = 0
    for asset in figures:
        _require(isinstance(asset, dict) and set(asset) == ASSET_FIELDS, f'Invalid proof figure at {record_id}')
        archive = asset['archive_path']
        _require(isinstance(archive, str) and len(archive) <= 200
                 and all(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', part) for part in archive.split('/'))
                 and archive.endswith(('.mps', '.eps', '.pdf', '.png')), 'Invalid relative author asset path')
        for field in ('archive_sha256', 'image_sha256'):
            _require(isinstance(asset[field], str) and re.fullmatch(r'[0-9a-f]{64}', asset[field]),
                     f'Invalid digest at {record_id}.{field}')
        line = asset['source_line']
        _require(type(line) is int and line > previous_line, 'Proof figures require distinct ascending source lines')
        previous_line = line
        owners = [unit for unit in proof['units'] if unit.get('start_line', 0) <= line <= unit.get('end_line', -1)]
        _require(len(owners) == 1, 'Figure does not resolve to exactly one proof unit')
        owner = owners[0]
        source_lines = owner['raw_tex'].splitlines()
        position = line - owner['start_line']
        source_tex = asset['source_tex']
        literal_tikz = re.fullmatch(r'\s*\\includetikz\{([A-Za-z0-9][A-Za-z0-9_./-]*)\}\s*', source_tex) if isinstance(source_tex, str) else None
        paths_match = isinstance(source_tex, str) and (
            ('\\includegraphics' in source_tex and archive.rsplit('/', 1)[-1].rsplit('.', 1)[0] in source_tex)
            or (literal_tikz is not None and archive == f'Pics/Tikz/{literal_tikz[1]}.pdf'))
        _require(position < len(source_lines) and source_tex == source_lines[position] and paths_match,
                 'Figure source is not the exact matching include command line')
        width, height = asset['width'], asset['height']
        _require(type(width) is int and type(height) is int and asset['media_type'] == 'image/png', 'Figures require an RGB PNG')
        encoded = asset['base64_png']
        _require(isinstance(encoded, str) and len(encoded) <= 4 * ((MAX_FIGURE_BYTES + 2) // 3), 'Encoded figure too large')
        data = b64decode(encoded, validate=True)
        _require(b64encode(data).decode('ascii') == encoded, 'Noncanonical image base64 encoding')
        total += len(data)
        _require(len(data) <= MAX_FIGURE_BYTES and total <= 2 * MAX_FIGURE_BYTES, 'Proof figure byte budget exceeded')
        _require(sha256(data).hexdigest() == asset['image_sha256'], 'Proof figure hash differs')
        validate_rgb_png(data, width, height)
