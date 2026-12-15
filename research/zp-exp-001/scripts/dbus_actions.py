#!/usr/bin/env python3
"""ZP-EXP-001 Experiment C: read-only property snapshot of Kate's D-Bus action objects.

Only calls org.freedesktop.DBus.Properties.GetAll and org.freedesktop.DBus.Introspectable
(implicitly via busctl tree). No business methods are invoked.

Usage: python3 dbus_actions.py [service] [json_out]
"""
import json
import re
import subprocess
import sys

SERVICE = 'org.kde.kate-2'
PREFIX = '/kate/MainWindow_1/actions/'

MODS = [(0x04000000, 'Ctrl'), (0x02000000, 'Shift'), (0x08000000, 'Alt'), (0x10000000, 'Meta')]


SPECIAL = {
    0x01000001: 'Tab', 0x01000002: 'Backtab', 0x01000003: 'Backspace', 0x01000004: 'Return',
    0x01000005: 'Enter', 0x01000006: 'Insert', 0x01000007: 'Delete', 0x01000008: 'Pause',
    0x01000009: 'Print', 0x0100000a: 'SysReq', 0x0100000b: 'Clear', 0x01000010: 'Home',
    0x01000011: 'End', 0x01000012: 'Left', 0x01000013: 'Up', 0x01000014: 'Right',
    0x01000015: 'Down', 0x01000016: 'PageUp', 0x01000017: 'PageDown', 0x01000020: 'Shift',
    0x01000021: 'Ctrl', 0x01000022: 'Meta', 0x01000023: 'Alt', 0x01000024: 'CapsLock',
    0x01000025: 'NumLock', 0x01000026: 'ScrollLock', 0x01000030: 'F1', 0x01000031: 'F2',
    0x01000032: 'F3', 0x01000033: 'F4', 0x01000034: 'F5', 0x01000035: 'F6',
    0x01000036: 'F7', 0x01000037: 'F8', 0x01000038: 'F9', 0x01000039: 'F10',
    0x0100003a: 'F11', 0x0100003b: 'F12',
}


def decode_key(code):
    mods = [name for bit, name in MODS if code & bit]
    key = code & 0x01FFFFFF  # keep Qt special-key prefix 0x01000000, strip only modifier bits
    if key in SPECIAL:
        k = SPECIAL[key]
    elif 0x20 <= key < 0x7F:
        k = chr(key).upper()
    else:
        k = f'<0x{key:x}>'
    return '+'.join(mods + [k])


def decode_shortcut(seq):
    if not seq:
        return ''
    out = []
    for i in range(0, len(seq) - 3, 4):
        combo = seq[i:i + 4]
        if combo == [0, 0, 0, 0]:
            continue
        out.append(decode_key(combo[0]))
    return ', '.join(out)


def get_tree():
    p = subprocess.run(['busctl', '--user', 'tree', SERVICE],
                       capture_output=True, text=True, timeout=60)
    paths = []
    for line in p.stdout.splitlines():
        m = re.search(r'(/\S+)', line)
        if m and PREFIX in m.group(1):
            paths.append(m.group(1))
    return sorted(paths)


def get_all(path):
    p = subprocess.run(['gdbus', 'call', '--session', '--dest', SERVICE, '--object-path', path,
                        '--method', 'org.freedesktop.DBus.Properties.GetAll',
                        'org.qtproject.Qt.QAction'],
                       capture_output=True, text=True, timeout=30)
    txt = p.stdout.strip()
    out = {}
    for key in ('text', 'iconText', 'toolTip', 'statusTip', 'whatsThis'):
        m = re.search(r"'%s': <'((?:[^'\\]|\\.)*)'>" % key, txt)
        if m:
            raw = m.group(1)
            out[key] = raw.encode('latin-1', 'backslashreplace').decode('unicode_escape')
    for key in ('enabled', 'visible', 'checkable', 'checked'):
        m = re.search(r"'%s': <(true|false)>" % key, txt)
        out[key] = (m.group(1) == 'true') if m else None
    m = re.search(r"'shortcut': <\(?\[([-\d,\s]*)\]", txt)
    seq = []
    if m and m.group(1).strip():
        seq = [int(x) for x in re.findall(r'-?\d+', m.group(1))]
    out['shortcut_raw'] = seq
    out['shortcut'] = decode_shortcut(seq)
    return out, txt


def main():
    service = sys.argv[1] if len(sys.argv) > 1 else SERVICE
    out_json = sys.argv[2] if len(sys.argv) > 2 else None
    paths = get_tree()
    print(f'service={service} action_objects={len(paths)}')
    print(f'{"action":38s} {"en":3s} {"vis":3s} {"chk":3s} {"shortcut":14s} text')
    records = []
    for path in paths:
        name = path[len(PREFIX):]
        props, raw = get_all(path)
        rec = {'path': path, 'action': name, **props}
        records.append(rec)
        print(f'{name:38s} {str(props.get("enabled"))[0]:3s} {str(props.get("visible"))[0]:3s} '
              f'{str(props.get("checked"))[0]:3s} {props.get("shortcut", ""):14s} {props.get("text", "")}')
    if out_json:
        with open(out_json, 'w', encoding='utf-8') as fh:
            json.dump(records, fh, ensure_ascii=False, indent=1)
        print(f'json_written={out_json}')


if __name__ == '__main__':
    main()
