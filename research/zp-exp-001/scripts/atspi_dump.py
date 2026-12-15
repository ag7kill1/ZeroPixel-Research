#!/usr/bin/env python3
"""ZP-EXP-001: read-only AT-SPI tree dumper (v3, interface-gated).

Usage:
  python3 atspi_dump.py --app kate [--max-nodes 4000] [--text-limit 300] [--json out.json]

Design notes (each learned from a real failure in this experiment):
  * Atspi.Accessible.get_text() is a deprecated stub taking only `self`
    -> use Atspi.Text.get_text(acc, ...).
  * Atspi.Action exposes get_n_actions(), not get_action_count().
  * Text.get_character_count()/Value.get_current_value() do NOT raise when the
    object lacks the interface (Value returned uninitialized 2.6e-322), so every
    interface read is gated by acc.is_text()/is_action()/is_value()/is_component()
    and acc.get_interfaces() is recorded verbatim.
  * Read-only: no do_action(), no grab_focus(), no file/pixel access.
"""
import argparse
import json
import sys

import gi
gi.require_version('Atspi', '2.0')
from gi.repository import Atspi

STATE_NAMES = [n for n in dir(Atspi.StateType) if n.isupper()]
VALUE_ROLES = {'slider', 'scroll bar', 'spin button', 'progress bar', 'dial', 'level bar'}


def states_of(acc):
    try:
        sset = acc.get_state_set()
    except Exception as e:  # noqa: BLE001
        return [f'<err:{type(e).__name__}>']
    out = []
    for n in STATE_NAMES:
        try:
            if sset.contains(getattr(Atspi.StateType, n)):
                out.append(n.lower())
        except Exception:
            continue
    return out


def interfaces_of(acc):
    try:
        return list(acc.get_interfaces())
    except Exception as e:  # noqa: BLE001
        return [f'<err:{type(e).__name__}>']


def extents_of(acc):
    try:
        if not acc.is_component():
            return None, 'no-Component-interface'
        e = Atspi.Component.get_extents(acc, Atspi.CoordType.SCREEN)
        return (e.x, e.y, e.width, e.height), None
    except Exception as exc:  # noqa: BLE001
        return None, type(exc).__name__


def actions_of(acc):
    try:
        if not acc.is_action():
            return None
        n = Atspi.Action.get_n_actions(acc)
    except Exception:  # noqa: BLE001
        return None
    items = []
    for i in range(n):
        try:
            name = Atspi.Action.get_action_name(acc, i)
        except Exception:  # noqa: BLE001
            name = '<?>'
        try:
            kb = Atspi.Action.get_key_binding(acc, i)
        except Exception:  # noqa: BLE001
            kb = ''
        items.append(f'{name}:{kb}' if kb else name)
    return items


def text_of(acc, limit):
    try:
        if not acc.is_text():
            return None
        cnt = Atspi.Text.get_character_count(acc)
    except Exception:  # noqa: BLE001
        return None
    try:
        snip = Atspi.Text.get_text(acc, 0, min(cnt, limit))
    except Exception as exc:  # noqa: BLE001
        return (cnt, f'<text-error:{type(exc).__name__}>')
    return (cnt, snip)


def value_of(acc, role):
    if role not in VALUE_ROLES:
        return None
    try:
        if not acc.is_value():
            return None
        v = Atspi.Value.get_current_value(acc)
        return (v, Atspi.Value.get_maximum_value(acc), Atspi.Value.get_minimum_value(acc))
    except Exception:  # noqa: BLE001
        return None


def clip(s, n=110):
    if s is None:
        return 'None'
    s = s.replace('\n', '\\n').replace('\r', '\\r')
    return s if len(s) <= n else s[:n] + '…'


def find_app(name=None, pid=None):
    d = Atspi.get_desktop(0)
    for i in range(d.get_child_count()):
        a = d.get_child_at_index(i)
        try:
            if (name and a.get_name() == name) or (pid and a.get_process_id() == pid):
                return a
        except Exception:  # noqa: BLE001
            continue
    return None


def walk(acc, path, depth, cfg, records, meta):
    if cfg['count'] >= cfg['max_nodes']:
        return
    if depth > cfg['max_depth']:
        records.append({'path': path, 'note': 'depth-limit'})
        return
    cfg['count'] += 1

    try:
        role = acc.get_role_name()
    except Exception:  # noqa: BLE001
        role = '<role-err>'
    try:
        nm = acc.get_name()
    except Exception:  # noqa: BLE001
        nm = '<name-err>'
    try:
        desc = acc.get_description()
    except Exception:  # noqa: BLE001
        desc = None
    try:
        pid = acc.get_process_id()
    except Exception:  # noqa: BLE001
        pid = None
    try:
        objpath = acc.path
    except Exception:  # noqa: BLE001
        objpath = None

    ifaces = interfaces_of(acc)
    st = states_of(acc)
    ext, ext_err = extents_of(acc)
    acts = actions_of(acc)
    txt = text_of(acc, cfg['text_limit'])
    val = value_of(acc, role)

    meta['roles'][role] = meta['roles'].get(role, 0) + 1
    for i in ifaces:
        meta['ifaces'][i] = meta['ifaces'].get(i, 0) + 1
    if ext is not None:
        if ext[2] == 0 and ext[3] == 0:
            meta['zero_geom'] += 1
        else:
            meta['nonzero_geom'] += 1
    if txt is not None:
        meta['text_iface'] += 1
        if txt[0] > 0:
            meta['text_nonempty'] += 1
            meta['text_chars'] += txt[0]
    if acts:
        meta['with_actions'] += 1
        meta['actions_total'] += len(acts)
    if 'focused' in st:
        meta['focus'].append({'path': path, 'role': role, 'name': nm})

    rec = {'path': path, 'objpath': objpath, 'depth': depth, 'role': role, 'name': nm,
           'description': desc, 'interfaces': ifaces, 'states': st, 'extents': ext,
           'extents_error': ext_err, 'actions': acts,
           'text': None if txt is None else {'chars': txt[0], 'snippet': txt[1]},
           'value': None if val is None else {'current': val[0], 'max': val[1], 'min': val[2]},
           'pid': pid}
    records.append(rec)

    parts = [f'{path}', f'role={role}', f'name={clip(nm)!r}']
    if desc:
        parts.append(f'desc={clip(desc, 50)!r}')
    parts.append(f'ifaces=[{",".join(ifaces)}]')
    parts.append(f'states=[{",".join(st)}]')
    parts.append('ext=' + ('<none>' if ext is None else f'({ext[0]},{ext[1]},{ext[2]},{ext[3]})'))
    parts.append('actions=' + ('<none>' if acts is None else f'[{len(acts)}]' + ('' if not acts else '{' + '|'.join(acts) + '}')))
    if txt is not None:
        parts.append(f'text=[{txt[0]}ch]' + (f' {clip(txt[1], 90)!r}' if txt[0] else ''))
    if val is not None:
        parts.append(f'value={val[0]}/{val[1]}')
    meta['lines'].append('  ' * depth + ' '.join(parts))

    try:
        n = acc.get_child_count()
    except Exception:  # noqa: BLE001
        n = 0
    for i in range(n):
        try:
            ch = acc.get_child_at_index(i)
        except Exception as e:  # noqa: BLE001
            meta['lines'].append('  ' * (depth + 1) + f'{path}.{i} <child-error:{type(e).__name__}>')
            continue
        if ch is None:
            continue
        walk(ch, f'{path}.{i}', depth + 1, cfg, records, meta)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--app', default='kate')
    ap.add_argument('--pid', type=int, default=None)
    ap.add_argument('--max-nodes', type=int, default=4000)
    ap.add_argument('--max-depth', type=int, default=40)
    ap.add_argument('--text-limit', type=int, default=300)
    ap.add_argument('--json', default=None)
    args = ap.parse_args()

    app = find_app(args.app, args.pid)
    if app is None:
        print('TARGET NOT FOUND on AT-SPI desktop', file=sys.stderr)
        return 2

    meta = {'roles': {}, 'ifaces': {}, 'zero_geom': 0, 'nonzero_geom': 0, 'text_iface': 0,
            'text_nonempty': 0, 'text_chars': 0, 'with_actions': 0, 'actions_total': 0,
            'focus': [], 'lines': []}

    print('=== ZP-EXP-001 AT-SPI DUMP v3 ===')
    print(f'target_app={app.get_name()!r} pid={app.get_process_id()} role={app.get_role_name()} '
          f'children={app.get_child_count()} objpath={app.path}')
    try:
        print(f'toolkit={app.get_toolkit_name()!r} toolkit_version={app.get_toolkit_version()!r} '
              f'atspi_version={app.get_atspi_version()!r}')
    except Exception as e:  # noqa: BLE001
        print(f'toolkit=<err:{type(e).__name__}>')
    print(f'app_interfaces={app.get_interfaces()}')
    print('--- tree ---')

    cfg = {'count': 0, 'max_nodes': args.max_nodes, 'max_depth': args.max_depth,
           'text_limit': args.text_limit}
    records = []
    walk(app, '0', 0, cfg, records, meta)
    print('\n'.join(meta['lines']))

    print('--- summary ---')
    print(f'nodes_dumped={cfg["count"]}')
    print('roles: ' + ', '.join(f'{k}={v}' for k, v in sorted(meta['roles'].items(), key=lambda kv: -kv[1])))
    print('interfaces: ' + ', '.join(f'{k}={v}' for k, v in sorted(meta['ifaces'].items(), key=lambda kv: -kv[1])))
    print(f'geometry: nonzero={meta["nonzero_geom"]} zero={meta["zero_geom"]}')
    print(f'text_nodes={meta["text_iface"]} nonempty={meta["text_nonempty"]} total_chars={meta["text_chars"]}')
    print(f'nodes_with_actions={meta["with_actions"]} action_slots={meta["actions_total"]}')
    print(f'focus_nodes={len(meta["focus"])}')
    for f in meta['focus']:
        print(f'  focused: {f["path"]} role={f["role"]} name={clip(f["name"], 60)!r}')

    if args.json:
        with open(args.json, 'w', encoding='utf-8') as fh:
            json.dump({'app': app.get_name(), 'pid': app.get_process_id(),
                       'toolkit': app.get_toolkit_name(), 'records': records},
                      fh, ensure_ascii=False, indent=1)
        print(f'json_written={args.json}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
