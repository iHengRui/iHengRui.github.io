"""Check portable copies of the authors' required source files."""
from base64 import b64decode, b64encode
from hashlib import sha256
from urllib.parse import urlsplit
import re


SUPPLEMENT_KEYS = {'archive_path', 'source_url', 'sha256', 'base64_data'}
MAX_FILE_BYTES = 2 * 1024 * 1024


def validate_author_supplements(proof, record_id):
    if 'supplements' not in proof:
        return
    files = proof['supplements']
    if not isinstance(files, list) or not 1 <= len(files) <= 10:
        raise ValueError(f'Invalid author file list for {record_id}')
    names = set()
    total = 0
    for asset in files:
        if not isinstance(asset, dict) or set(asset) != SUPPLEMENT_KEYS:
            raise ValueError(f'Invalid author file entry for {record_id}')
        name = asset['archive_path']
        if not (isinstance(name, str) and len(name) <= 200 and name.endswith(('.nb', '.csv'))
                and all(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', segment) for segment in name.split('/'))
                and name not in names):
            raise ValueError(f'Invalid or duplicate author file name for {record_id}')
        names.add(name)
        origin = asset['source_url']
        if not isinstance(origin, str) or len(origin) > 512:
            raise ValueError(f'Invalid author file origin for {record_id}')
        if origin:
            url = urlsplit(origin)
            if not (url.scheme == 'https' and url.netloc and not url.username and not url.password
                    and not url.query and not url.fragment and url.path.endswith('/' + name.split('/')[-1])):
                raise ValueError(f'Invalid author file HTTPS path for {record_id}')
        encoded = asset['base64_data']
        if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_FILE_BYTES + 2) // 3):
            raise ValueError(f'Invalid author file payload size for {record_id}')
        data = b64decode(encoded, validate=True)
        total += len(data)
        if not data or total > 4 * MAX_FILE_BYTES or len(data) > MAX_FILE_BYTES or b64encode(data).decode('ascii') != encoded:
            raise ValueError(f'Invalid author file payload for {record_id}')
        if sha256(data).hexdigest() != asset['sha256']:
            raise ValueError(f'Author file digest differs for {record_id}')
