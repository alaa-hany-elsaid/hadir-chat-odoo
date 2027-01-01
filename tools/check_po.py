#!/usr/bin/env python3
"""Every Python string in the translation files carries '#. odoo-python': Odoo 17+ loads a Python string's translation
only with that mark, so an entry added by hand without it shows in English to an Arabic user (found on 20.0.0.3.0)."""
import pathlib
import sys

bad = []
for f in sorted(pathlib.Path(__file__).resolve().parent.parent.glob('hadir_chat*/i18n/*.po*')):
    for block in f.read_text(encoding='utf-8').split('\n\n'):
        lines = block.split('\n')
        if any(line.startswith('#: code:') and '.py:' in line for line in lines) and '#. odoo-python' not in lines:
            bad.append(f'{f.name}: {next((l for l in lines if l.startswith("msgid")), "?")[:70]}')
for b in bad:
    print('missing #. odoo-python:', b)
sys.exit(1 if bad else 0)
