#!/usr/bin/env python3
"""ZP-EXP-001 Experiment E: multi-source snapshot + diff.

Captures, without pixels and without input injection:
  * AT-SPI: Kate tree stats, text nodes, focus nodes, all top-level frames (any app)
  * D-Bus: Kate action objects (enabled/text), windowTitle, save-related actions

Usage:
  python3 snapshot.py --label 00_baseline
  python3 snapshot.py --diff logs/E_snap_00_baseline.json logs/E_snap_02_newdoc.json
"""
import argparse
import collections
import concurrent.futures
import json
import re
import subprocess
import sys

import gi
gi.require_version('Atspi', '2.0')
from gi.repository import Atspi

SERVICE = 'org.kde.kate-2'
API = '/kate/MainWindow_1/actions/'
STATE_NAMES = [n for n in dir(Atspi.StateType) if n.isupper()]


def states(acc):
    try:
        ss = acc.get_state_set()
    except Exception:
        return []
    return [n.lower() for n in STATE_NAMES if ss.contains(getattr(Atspi.StateType, n))]


def atspi_snapshot():
    d = Atspi.get_desktop(0)
    out = {'kate': None, 'frames': [], 'active_frame': None}
    for i in range(d.get_child_count()):
        app = d.get_child_at_index(i)
        try:
            aname, apid = app.get_name(), app.get_process_id()
        except Exception:
            continue
        for j in range(app.get_child_count()):
            try:
                w = app.get_child_at_index(j)
                role = w.get_role_name()
                if role not in ('frame', 'dialog', 'alert'):
                    continue
                e = Atspi.Component.get_extents(w, Atspi.CoordType.SCREEN)
                st = states(w)
                rec = {'app': aname, 'pid': apid, 'role': role, 'name': w.get_name(),
                       'extents': [e.x, e.y, e.width, e.height], 'states': st}
                out['frames'].append(rec)
                if 'active' in st:
                    out['active_frame'] = f"{aname}: {w.get_name()}"
            except Exception:
                continue
        if aname != 'kate':
            continue
        info = {'pid': apid, 'windows': [], 'nodes': 0, 'roles': {}, 'text_nodes': [],
                'focus_nodes': [], 'editor_like': [], 'interfaces': {}}
        for j in range(app.get_child_count()):
            w = app.get_child_at_index(j)
            try:
                e = Atspi.Component.get_extents(w, Atspi.CoordType.SCREEN)
                info['windows'].append({'name': w.get_name(), 'role': w.get_role_name(),
                                        'extents': [e.x, e.y, e.width, e.height],
                                        'states': states(w)})
            except Exception:
                pass
        stack = [(app, '0', 0)]
        while stack and info['nodes'] < 5000:
            acc, path, depth = stack.pop()
            info['nodes'] += 1
            try:
                role = acc.get_role_name()
            except Exception:
                continue
            info['roles'][role] = info['roles'].get(role, 0) + 1
            try:
                ifaces = list(acc.get_interfaces())
            except Exception:
                ifaces = []
            for k in ifaces:
                info['interfaces'][k] = info['interfaces'].get(k, 0) + 1
            st = states(acc)
            if 'focused' in st:
                info['focus_nodes'].append({'path': path, 'role': role, 'name': acc.get_name()})
            try:
                if acc.is_text():
                    cnt = Atspi.Text.get_character_count(acc)
                    snip = Atspi.Text.get_text(acc, 0, min(cnt, 120)) if cnt else ''
                    if cnt:
                        info['text_nodes'].append({'path': path, 'role': role,
                                                   'chars': cnt, 'snippet': snip})
            except Exception:
                pass
            try:
                aid = acc.get_accessible_id() or ''
            except Exception:
                aid = ''
            if ('KateViewSpace' in aid or role == 'text') and 'WelcomeView' not in aid:
                info['editor_like'].append({'path': path, 'role': role, 'id': aid,
                                            'extents': None, 'states': st})
            n = 0
            try:
                n = acc.get_child_count()
            except Exception:
                pass
            for k in range(n - 1, -1, -1):
                try:
                    ch = acc.get_child_at_index(k)
                except Exception:
                    continue
                if ch is not None:
                    stack.append((ch, f'{path}.{k}', depth + 1))
        out['kate'] = info
    return out


def action_paths():
    p = subprocess.run(['busctl', '--user', 'tree', SERVICE],
                       capture_output=True, text=True, timeout=60)
    return sorted(m.group(1) for m in re.finditer(r'(/\S+)', p.stdout) if API in m.group(1))


def one_action(path):
    p = subprocess.run(['gdbus', 'call', '--session', '--dest', SERVICE, '--object-path', path,
                        '--method', 'org.freedesktop.DBus.Properties.GetAll',
                        'org.qtproject.Qt.QAction'],
                       capture_output=True, text=True, timeout=30)
    txt = p.stdout
    en = re.search(r"'enabled': <(true|false)>", txt)
    tx = re.search(r"'text': <'((?:[^'\\]|\\.)*)'>", txt)
    rec = {'action': path[len(API):], 'enabled': (en.group(1) == 'true') if en else None,
           'text': tx.group(1) if tx else None}
    return rec


def dbus_snapshot():
    try:
        paths = action_paths()
    except Exception as e:
        return {'error': f'{type(e).__name__}: {e}'}
    out = {'action_count': len(paths), 'actions': []}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        out['actions'] = list(ex.map(one_action, paths))
    out['save_actions'] = sorted(a['action'] for a in out['actions'] if 'save' in a['action'])
    out['disabled'] = sorted(a['action'] for a in out['actions'] if a['enabled'] is False)
    for prop in ('windowTitle', 'geometry'):
        p = subprocess.run(['gdbus', 'call', '--session', '--dest', SERVICE,
                            '--object-path', '/kate/MainWindow_1',
                            '--method', 'org.freedesktop.DBus.Properties.Get',
                            'org.qtproject.Qt.QWidget', prop],
                           capture_output=True, text=True, timeout=20)
        out[prop] = p.stdout.strip()
    out['hidden_actions'] = sorted(a['action'] for a in out['actions'] if a['enabled'] is None)
    return out


def capture(label):
    snap = {'label': label, 'atspi': atspi_snapshot(), 'dbus': dbus_snapshot()}
    path = f'logs/E_snap_{label}.json'
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(snap, fh, ensure_ascii=False, indent=1)
    k = snap['atspi']['kate'] or {}
    print(f'snapshot -> {path}')
    print(f"  kate_pid={k.get('pid')} nodes={k.get('nodes')} windows={[w['name'] for w in k.get('windows', [])]}")
    print(f"  text_nodes_nonempty={len(k.get('text_nodes', []))} "
          f"focus_nodes={len(k.get('focus_nodes', []))} active={snap['atspi']['active_frame']!r}")
    print(f"  frames={len(snap['atspi']['frames'])} "
          f"dialogs={[f['name'] for f in snap['atspi']['frames'] if f['role'] in ('dialog', 'alert')]}")
    db = snap['dbus']
    print(f"  dbus_actions={db.get('action_count')} disabled={len(db.get('disabled', []))} "
          f"save_actions={db.get('save_actions')}")
    print(f"  windowTitle={db.get('windowTitle')!r}")
    return 0


def diff(a_path, b_path):
    a = json.load(open(a_path, encoding='utf-8'))
    b = json.load(open(b_path, encoding='utf-8'))
    ka, kb = a['atspi']['kate'] or {}, b['atspi']['kate'] or {}
    da, db = a['dbus'], b['dbus']
    print(f"=== DIFF {a['label']} -> {b['label']} ===")
    print(f"nodes: {ka.get('nodes')} -> {kb.get('nodes')}  ({kb.get('nodes', 0) - ka.get('nodes', 0):+d})")
    print(f"frames: {len(a['atspi']['frames'])} -> {len(b['atspi']['frames'])}")
    print(f"active: {a['atspi']['active_frame']!r} -> {b['atspi']['active_frame']!r}")

    wa = [w['name'] for w in ka.get('windows', [])]
    wb = [w['name'] for w in kb.get('windows', [])]
    if wa != wb:
        print(f"kate windows: {wa} -> {wb}")
        for w in kb.get('windows', []):
            if w['name'] not in wa:
                print(f"  + window {w['name']!r} {w['extents']} states={w['states']}")

    ra, rb = ka.get('roles', {}), kb.get('roles', {})
    delta = {k: rb.get(k, 0) - ra.get(k, 0) for k in set(ra) | set(rb)}
    delta = {k: v for k, v in delta.items() if v}
    print(f"role delta: {delta}")

    ta = {(t['path'], t['chars']) for t in ka.get('text_nodes', [])}
    tb = kb.get('text_nodes', [])
    new_text = [t for t in tb if (t['path'], t['chars']) not in ta]
    print(f"text nodes: {len(ta)} -> {len(tb)}")
    for t in new_text[:12]:
        print(f"  + {t['path']} {t['role']} chars={t['chars']} {t['snippet'][:100]!r}")

    fa = {f['path']: f for f in ka.get('focus_nodes', [])}
    fb = {f['path']: f for f in kb.get('focus_nodes', [])}
    if set(fa) != set(fb):
        print(f"focus paths: {sorted(set(fa) - set(fb))} removed, {sorted(set(fb) - set(fa))} added")
        for p in sorted(set(fb) - set(fa))[:6]:
            print(f"  + focus {p} {fb[p]['role']} {fb[p]['name']!r}")

    print(f"dbus actions: {da.get('action_count')} -> {db.get('action_count')}")
    aa = {x['action']: x for x in da.get('actions', [])}
    ab = {x['action']: x for x in db.get('actions', [])}
    for name in sorted(set(ab) - set(aa)):
        print(f"  + action {name} enabled={ab[name]['enabled']} text={ab[name]['text']!r}")
    for name in sorted(set(aa) - set(ab)):
        print(f"  - action {name}")
    changed = [n for n in set(aa) & set(ab) if aa[n]['enabled'] != ab[n]['enabled']]
    for name in sorted(changed):
        print(f"  ~ action {name} enabled {aa[name]['enabled']} -> {ab[name]['enabled']}")
    print(f"save_actions: {da.get('save_actions')} -> {db.get('save_actions')}")
    print(f"windowTitle: {da.get('windowTitle')!r} -> {db.get('windowTitle')!r}")
    print(f"active frame: {a['atspi']['active_frame']!r} -> {b['atspi']['active_frame']!r}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--label')
    ap.add_argument('--diff', nargs=2)
    args = ap.parse_args()
    if args.diff:
        return diff(*args.diff)
    if not args.label:
        ap.error('need --label or --diff')
    return capture(args.label)


if __name__ == '__main__':
    sys.exit(main())
