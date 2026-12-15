#!/usr/bin/env python3
"""ZP-EXP-003 / P0: environment precheck -> environment.json

Collects versions, display/AT-SPI state, tool availability, LLM accessibility and
the hard capability limits. Never prints secrets: API-key env vars are reported as
booleans only. Local absolute paths are sanitised to '~'.
"""
import json
import os
import re
import subprocess
import time

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'environment.json')
HOME = os.path.expanduser('~')
KATE_PREFIX = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), 'zp-exp-001')


def run(cmd, env=None, timeout=20):
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                           timeout=timeout, env=env)
        return (p.stdout + p.stderr).strip()
    except Exception as e:  # noqa: BLE001
        return f'<error:{type(e).__name__}>'


def sanitize(s):
    if not s:
        return s
    s = s.replace(HOME, '~')
    return s


def main():
    env_kate = dict(os.environ)
    env_kate['PATH'] = f'{KATE_PREFIX}/opt/kate/usr/bin:' + env_kate.get('PATH', '')
    env_kate['XDG_DATA_DIRS'] = f'{KATE_PREFIX}/opt/kate/usr/share:/usr/share'
    env_kate['LD_LIBRARY_PATH'] = f'{KATE_PREFIX}/opt/kate/usr/lib'
    env_kate['QT_PLUGIN_PATH'] = f'{KATE_PREFIX}/opt/kate/usr/lib/qt6/plugins:/usr/lib/qt6/plugins'

    api_keys = ['OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'DEEPSEEK_API_KEY', 'GEMINI_API_KEY',
                'GOOGLE_API_KEY', 'AZURE_OPENAI_API_KEY', 'MISTRAL_API_KEY', 'OPENROUTER_API_KEY']

    data = {
        'collected_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
        'repo': {
            'branch': run('git -C ' + os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + ' branch --show-current'),
            'commit': run('git -C ' + os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + ' rev-parse --short HEAD'),
        },
        'os': {
            'kernel': run('uname -r'),
            'distro': run("grep '^PRETTY_NAME=' /etc/os-release | cut -d= -f2- | tr -d '\"'"),
            'arch': run('uname -m'),
        },
        'desktop': {
            'plasma': run('plasmashell --version'),
            'kwin': run('kwin_wayland --version'),
            'qt': run('qmake6 --version | tail -1'),
        },
        'display': {
            'session_type': os.environ.get('XDG_SESSION_TYPE'),
            'wayland_display': os.environ.get('WAYLAND_DISPLAY'),
            'x11_display': os.environ.get('DISPLAY'),
            'compositor_mode': (re.search(r'Operation Mode: (\w+)', run('gdbus call --session --dest org.kde.KWin --object-path /KWin --method org.kde.KWin.supportInformation', timeout=30) or '') or [None, None])[1],
        },
        'atspi': {
            'package': run('pacman -Q at-spi2-core'),
            'is_enabled': run('busctl --user get-property org.a11y.Bus /org/a11y/bus org.a11y.Status IsEnabled'),
        },
        'apps': {},
        'tools': {},
        'python': {
            'version': run('python3 --version'),
            'gi_atspi': run("python3 -c \"import gi; gi.require_version('Atspi','2.0'); from gi.repository import Atspi; print('ok')\""),
        },
        'llm': {
            'independent_session_available': False,
            'reason': 'no LLM API access permitted or configured in this environment; '
                      'executor is a single ongoing session and must not be treated as multiple models',
            'api_key_env_present': {k: bool(os.environ.get(k)) for k in api_keys},
            'usage_metering_available': False,
            'tokenizer_available': False,
        },
        'capabilities': {
            'screenshot_ocr_vlm': False,
            'process_injection': False,
            'privilege_escalation': False,
            'proc_of_target_visible': False,
            'atspi_tree': True,
            'dbus_actions': True,
            'filesystem_verification': True,
            'gui_actions_via_atspi_or_dbus': True,
        },
        'limits': [
            'no independent LLM calls -> all token/success claims are unmeasured in this round',
            'PID namespace isolated (bwrap): /proc of target applications unavailable',
            'no screenshot/OCR/VLM by protocol',
            'no injection, no memory read, no privilege escalation (sudo blocked by no_new_privs)',
            'clipboard read is restricted to test content only',
        ],
    }

    kate_ver = run(f'kate --version', env=env_kate)
    pid = run('busctl --user call org.freedesktop.DBus /org/freedesktop/DBus '
              'org.freedesktop.DBus GetConnectionUnixProcessID s org.kde.kate-2')
    data['apps']['kate'] = {
        'version': kate_ver,
        'install': 'local unpacked prefix (no system install)',
        'running': 'org.kde.kate-2' in run('busctl --user list'),
        'pid': pid,
        'toolkit': run("python3 -c \"import gi; gi.require_version('Atspi','2.0'); from gi.repository import Atspi;"
                        "d=Atspi.get_desktop(0);"
                        "[print(a.get_toolkit_name(), a.get_toolkit_version()) for a in "
                        "[d.get_child_at_index(i) for i in range(d.get_child_count())] if a.get_name()=='kate']\""),
    }

    for b in ['git', 'python3', 'gcc', 'busctl', 'gdbus', 'qdbus6', 'wayland-info',
              'xprop', 'xdotool', 'wtype', 'ydotool', 'gh']:
        data['tools'][b] = run(f'command -v {b}') or 'MISSING'

    data['tools']['gh'] = run(f'command -v {KATE_PREFIX}/opt/gh/usr/bin/gh')

    text = json.dumps(data, ensure_ascii=False, indent=2)
    text = sanitize(text).replace(KATE_PREFIX, '<workspace>/zp-exp-001')
    with open(OUT, 'w', encoding='utf-8') as fh:
        fh.write(text + '\n')
    print(f'wrote {OUT}')
    print(text[:800])


if __name__ == '__main__':
    main()
