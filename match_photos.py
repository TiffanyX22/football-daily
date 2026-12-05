"""Spool decoded, match-verified photo downloads until this report's PNGs are rendered."""
import http.client
import io
from pathlib import Path
import tempfile


_directory = tempfile.TemporaryDirectory(prefix='football-daily-photos-')

_prepared = {}


def prepare(photo, fetch):
    from PIL import Image
    url = photo.get('url', '')
    if not url.startswith('https://') or photo.get('kind') in ('logo', 'cover', 'video-cover'):
        return False
    if url in _prepared:
        return True
    try:
        data, mime = fetch(url, binary=True)
        if not mime.startswith('image/'):
            return False
        with Image.open(io.BytesIO(data)) as image:
            image.load()
        with tempfile.NamedTemporaryFile(dir=_directory.name, delete=False) as out:
            out.write(data)
        _prepared[url] = Path(out.name), mime
        return True
    except (OSError, http.client.HTTPException, ValueError, SyntaxError, Image.DecompressionBombError):
        return False


def for_export(fetch):
    def read(url, binary=False):
        if binary and url in _prepared:
            path, mime = _prepared[url]
            return path.read_bytes(), mime
        return fetch(url, binary=True) if binary else fetch(url)
    return read
