"""The Odoo Apps store page must render as written: python3 tools/check_description.py

The store decodes index.html wrongly and strips background*, position and inset from inline
styles (owner, 2026-12-29). Fails on: any non-ASCII byte (write &#NNNN; entities); "background",
"position:", "inset" or "linear-gradient" anywhere; white or near-white text colour; an <img src>
that is not a file in static/description.
"""
import pathlib
import re
import sys

root = pathlib.Path(__file__).resolve().parent.parent
errors = []
for d in sorted(root.glob('*/static/description')):
    if not (d / 'index.html').exists():
        continue
    raw = (d / 'index.html').read_bytes()
    text = raw.decode('ascii', 'replace')
    module = d.parent.parent.name
    errors_before = len(errors)

    bad = [i for i, b in enumerate(raw) if b > 127]
    if bad:
        errors.append(f'{module}: {len(bad)} non-ASCII byte(s), first at offset {bad[0]}: use &#NNNN; entities')
    for word in ('background', 'position:', 'inset', 'linear-gradient'):
        if word in text:
            errors.append(f'{module}: "{word}" is stripped by the store: use a border, never rely on it')


    def near_white(value):
        value = value.strip().lower()
        if value in ('white', '#fff', '#ffffff'):
            return True
        m = re.fullmatch(r'#([0-9a-f]{3}|[0-9a-f]{6})', value)
        if m:
            h = m.group(1)
            if len(h) == 3:
                h = ''.join(c * 2 for c in h)
            return all(int(h[i:i + 2], 16) >= 0xE6 for i in (0, 2, 4))
        m = re.fullmatch(r'rgba?\((\d+),\s*(\d+),\s*(\d+)', value.split(')')[0] + '')
        return bool(m) and all(int(x) >= 230 for x in m.groups())


    for colour in re.findall(r'(?<![-\w])color\s*:\s*([^;"]+)', text):
        if near_white(colour):
            errors.append(f'{module}: white or near-white text colour "{colour.strip()}": dark text on white only')
    have = {p.name for p in d.iterdir() if p.is_file()}
    for src in re.findall(r'<img\b[^>]*\bsrc="([^"]+)"', text):
        if src.startswith(('http://', 'https://', '//')):
            errors.append(f'{module}: <img src="{src}"> points outside static/description')
        elif src not in have:
            errors.append(f'{module}: <img src="{src}"> does not exist in static/description')
if errors:
    print('\n'.join(errors))
    sys.exit(1)
print('index.html of every module: ASCII only, store-safe styles, every image present')
