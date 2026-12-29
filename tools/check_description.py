"""The Odoo Apps store page must render as written: python3 tools/check_description.py

Fails if hadir_chat/static/description/index.html has any non-ASCII byte (the store decodes the file
wrongly, so write &#NNNN; entities instead), or if an <img src> names a file that is not in
static/description (the store shows a broken image).
"""
import pathlib
import re
import sys

d = pathlib.Path(__file__).resolve().parent.parent / 'hadir_chat' / 'static' / 'description'
raw = (d / 'index.html').read_bytes()
errors = []
bad = [i for i, b in enumerate(raw) if b > 127]
if bad:
    errors.append(f'index.html has {len(bad)} non-ASCII byte(s), first at offset {bad[0]}: use &#NNNN; entities')
have = {p.name for p in d.iterdir() if p.is_file()}
for src in re.findall(rb'<img\b[^>]*\bsrc="([^"]+)"', raw):
    name = src.decode('ascii', 'replace')
    if name.startswith(('http://', 'https://', '//')):
        errors.append(f'<img src="{name}"> points outside static/description')
    elif name not in have:
        errors.append(f'<img src="{name}"> does not exist in static/description')
if errors:
    print('\n'.join(errors))
    sys.exit(1)
print(f'index.html: ASCII only, {len(re.findall(rb"<img", raw))} image(s), all present')
