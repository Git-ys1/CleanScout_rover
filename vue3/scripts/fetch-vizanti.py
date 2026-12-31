"""Fetch the reviewed ROS1 source archive, never a moving branch or nested Git repo."""
from pathlib import Path
import hashlib
import io
import json
import urllib.request
import zipfile

COMMIT = '1eb2d3b158a1aeab445440ec9d90dcdb6b2acafb'
URL = f'https://codeload.github.com/MoffKalast/vizanti/zip/{COMMIT}'
ROOT = Path(__file__).resolve().parents[1] / '.vendor' / 'vizanti'

def main():
    if ROOT.exists():
        raise SystemExit('Dependency already exists; preserve it. Verify or remove that directory explicitly before fetching again.')
    with urllib.request.urlopen(URL, timeout=60) as response:
        data = response.read(40 * 1024 * 1024 + 1)
    if len(data) > 40 * 1024 * 1024:
        raise SystemExit('Archive exceeds size limit')
    if hashlib.sha256(data).hexdigest() != 'fb592f06a245764077fe716aeee95e172ab47c5f765efcbc0ea2720224f8194e':
        raise SystemExit('Pinned archive checksum mismatch')
    archive = zipfile.ZipFile(io.BytesIO(data))
    prefix = f'vizanti-{COMMIT}/'
    for entry in archive.infolist():
        if not entry.filename.startswith(prefix) or '..' in Path(entry.filename).parts:
            raise SystemExit('Unexpected archive path')
        if (entry.external_attr >> 16) & 0o170000 == 0o120000:
            raise SystemExit('Archive symlink rejected')
    ROOT.mkdir(parents=True)
    for entry in archive.infolist():
        relative = entry.filename[len(prefix):]
        if not relative or entry.is_dir():
            continue
        dest = ROOT / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(archive.read(entry))
    receipt = dict(commit=COMMIT, url=URL, archiveSha256=hashlib.sha256(data).hexdigest())
    (ROOT / 'cleanscout-source.json').write_text(json.dumps(receipt, indent=2)+'\n', encoding='utf-8')
    print(json.dumps(receipt))

if __name__ == '__main__':
    main()
