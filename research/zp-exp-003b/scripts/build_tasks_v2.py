#!/usr/bin/env python3
"""ZP-EXP-003B: freeze the NEW held-out task set (v2) before measurement.

v1 (EXP-003) stays as a development/diagnostic set; it must not be used to tune the
v2 vocabulary, thresholds or templates. Truth is resolved once here and frozen.
"""
import hashlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from retrieval import norm  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UP = os.path.join(os.path.dirname(ROOT), 'zp-exp-003')

# (id, stage, kind, query, accepted labels)
TASKS = [
    ('V01', 'cold', 'positive', '把文件存一下', ['保存']),
    ('V02', 'cold', 'positive', '另存为新名字', ['另存为']),
    ('V03', 'cold', 'positive', '找找文中的词', ['查找']),
    ('V04', 'cold', 'positive', '把词换成别的', ['替换']),
    ('V05', 'cold', 'positive', '退回上一步', ['撤销']),
    ('V06', 'cold', 'positive', '让窗口铺满屏幕', ['全屏模式']),
    ('V07', 'reuse', 'positive', '从磁盘重新读一遍', ['重新加载']),
    ('V08', 'reuse', 'positive', '切到前一个页签', ['上一个标签页']),
    ('V09', 'reuse', 'positive', '把页签全部关掉', ['关闭所有文档']),
    ('V10', 'reuse', 'positive', '把下面那条栏藏起来', ['显示状态栏']),
    ('V11', 'reuse', 'positive', '改成左右并排', ['水平拆分']),
    ('V12', 'heldout', 'positive', '设置快捷键', ['配置键盘快捷键']),
    ('V13', 'heldout', 'positive', '打开行号', ['显示行号']),
    ('V14', 'negative', 'negative', '把文档转换成 Word 格式', []),
    ('V15', 'negative', 'negative', '在文档里插入图片', []),
    ('V16', 'negative', 'negative', '把文字改成红色', []),
    ('V17', 'ambiguous', 'ambiguous', '复制一份另存，原文件别动', ['另存为']),
]
DISTRACTOR = {'V17': ['保存']}


def main():
    with open(os.path.join(UP, 'logs', 'tree_frozen.json'), encoding='utf-8') as fh:
        recs = json.load(fh)['records']
    by_path = {r['path']: r for r in recs}

    def resolve(labels):
        wanted = set(labels)
        return [{'path': r['path'], 'role': r['role'], 'name': r.get('name')}
                for r in recs if norm(r.get('name')) in wanted]

    def module_of(path):
        parts = path.split('.')
        for cut in range(len(parts) - 1, 1, -1):
            anc = '.'.join(parts[:cut])
            rec = by_path.get(anc)
            if rec and rec.get('role') == 'menu item' and anc.startswith('0.0.10.') and anc.count('.') == 3:
                return rec.get('name')
        return None

    queries, truth = [], {}
    problems = []
    for tid, stage, kind, query, labels in TASKS:
        acc = resolve(labels)
        if kind != 'negative' and not acc:
            problems.append(f'{tid}: no node for {labels}')
        truth[tid] = {
            'kind': kind,
            'acceptable_paths': [a['path'] for a in acc],
            'acceptable': acc,
            'modules': sorted({m for m in (module_of(a['path']) for a in acc) if m}),
            'distractors': [d['path'] for d in resolve(DISTRACTOR.get(tid, []))],
        }
        queries.append({'task_id': tid, 'stage': stage, 'kind': kind, 'query': query})

    if problems:
        print('FREEZE FAILED:', *problems, sep='\n  ')
        return 2

    out_q = os.path.join(ROOT, 'tasks', 'queries_v2.json')
    out_t = os.path.join(ROOT, 'tasks', 'truth_v2.json')
    json.dump(queries, open(out_q, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    json.dump(truth, open(out_t, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

    freeze = {
        'freeze_id': time.strftime('%Y%m%dT%H%M%S'),
        'tree': '../zp-exp-003/logs/tree_frozen.json',
        'tree_sha256': hashlib.sha256(
            open(os.path.join(UP, 'logs', 'tree_frozen.json'), 'rb').read()).hexdigest(),
        'tasks': len(queries),
        'kinds': {k: sum(1 for q in queries if q['kind'] == k)
                  for k in ('positive', 'negative', 'ambiguous')},
        'queries_sha256': hashlib.sha256(open(out_q, 'rb').read()).hexdigest(),
        'truth_sha256': hashlib.sha256(open(out_t, 'rb').read()).hexdigest(),
        'note': 'v2 held-out set, frozen after EXP-003; not used to tune retrieval',
    }
    json.dump(freeze, open(os.path.join(ROOT, 'configs', 'freeze_v2.json'), 'w'),
              ensure_ascii=False, indent=1)
    print(f"frozen {len(queries)} v2 tasks: {freeze['kinds']}")
    for tid in ('V01', 'V17', 'V14'):
        print(' ', tid, truth[tid]['kind'],
              [a['name'] for a in truth[tid]['acceptable']], 'distractors',
              [by_path[p].get('name') for p in truth[tid]['distractors']])
    return 0


if __name__ == '__main__':
    sys.exit(main())
