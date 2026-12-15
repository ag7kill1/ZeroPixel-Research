#!/usr/bin/env python3
"""ZP-EXP-003: real-GUI feasibility smoke test (non-controlled, no LLM).

Uses only supported accessibility interfaces (no injection, no pixels):
  1. locate Kate's editor view (role=text whose accessible-id ends with KateViewInternal)
  2. write a synthetic string through Atspi.EditableText.insert_text
  3. read it back through Atspi.Text

This is a tooling/feasibility check, not a task-success measurement.
"""
import sys
import time

import gi
gi.require_version('Atspi', '2.0')
from gi.repository import Atspi

TEXT = 'ZP-EXP-003 smoke test'


def find_kate():
    d = Atspi.get_desktop(0)
    for i in range(d.get_child_count()):
        a = d.get_child_at_index(i)
        if a.get_name() == 'kate':
            return a
    return None


def walk(acc, out, depth=0):
    if depth > 40:
        return
    try:
        if acc.get_role_name() == 'text' and acc.is_editable_text():
            aid = acc.get_accessible_id() or ''
            if 'KateViewInternal' in aid:
                out.append(acc)
    except Exception:
        pass
    try:
        n = acc.get_child_count()
    except Exception:
        return
    for i in range(n):
        try:
            walk(acc.get_child_at_index(i), out, depth + 1)
        except Exception:
            continue


def main():
    kate = find_kate()
    if kate is None:
        print('FAIL: kate not on AT-SPI desktop')
        return 2
    editors = []
    walk(kate, editors)
    if not editors:
        print('FAIL: no editable KTextEditor view found')
        return 2
    ed = editors[0]
    before = Atspi.Text.get_text(ed, 0, Atspi.Text.get_character_count(ed))
    print(f'editor={ed.get_accessible_id()}')
    print(f'before chars={Atspi.Text.get_character_count(ed)} text={before!r}')

    Atspi.EditableText.set_text_contents(ed, TEXT)
    time.sleep(0.3)
    after = Atspi.Text.get_text(ed, 0, Atspi.Text.get_character_count(ed))
    print(f'after  chars={Atspi.Text.get_character_count(ed)} text={after!r}')
    ok = after == TEXT
    print('RESULT:', 'PASS' if ok else 'MISMATCH')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
