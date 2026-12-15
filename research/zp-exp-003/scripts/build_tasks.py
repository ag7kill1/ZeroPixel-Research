#!/usr/bin/env python3
"""ZP-EXP-003 / P1: build and FREEZE the offline task set.

Resolves each task's acceptable evidence against the frozen AT-SPI tree, records the
resolved node paths + owning top-level menu, and writes:
  tasks/queries.json   (queries + truth specs, model-visible part)
  tasks/truth.json     (resolved ground truth, evaluator-only)
  configs/freeze.json  (hashes + counts; written once, never silently rewritten)

Run once before any measurement. Re-running overwrites and bumps freeze id.
"""
import hashlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from retrieval import norm  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# (task_id, stage, intent, query, acceptable [normalised label], expect)
# Any node whose normalised label equals the given label is acceptable, whatever its
# role (menu item / toolbar button / ...). Revision v2: v1 accepted only the menu item,
# which mis-scored tasks where the toolbar button is an equally valid entry.
TASKS = [
    ('T01', 'cold', 'save', '把当前文档保存到原来的位置', ['保存'], 'found'),
    ('T02', 'cold', 'save_as', '把这份文档另存成一个新文件', ['另存为'], 'found'),
    ('T03', 'cold', 'open', '打开一个已经存在的文件', ['打开'], 'found'),
    ('T04', 'cold', 'new', '创建一个全新的空白文档', ['新建'], 'found'),
    ('T05', 'cold', 'find', '在当前文档里搜索一段文字', ['查找'], 'found'),
    ('T06', 'cold', 'replace', '把文档里的旧文字批量换成新的', ['替换'], 'found'),
    ('T07', 'cold', 'undo', '撤销我刚才的修改', ['撤销'], 'found'),
    ('T08', 'cold', 'split', '把编辑区分成左右两个视图', ['水平拆分'], 'found'),
    ('T09', 'cold', 'shortcuts', '查看和修改键盘快捷键设置', ['配置键盘快捷键'], 'found'),
    ('T10', 'cold', 'line_numbers', '让编辑器左侧显示行号', ['显示行号'], 'found'),
    ('T11', 'reuse', 'save', '保存一下这个文件', ['保存'], 'found'),
    ('T12', 'reuse', 'save_as', '复制一份副本到别的路径', ['另存为'], 'found'),
    ('T13', 'reuse', 'find', '查找文档中的关键词', ['查找'], 'found'),
    ('T14', 'reuse', 'replace', '替换文本内容', ['替换'], 'found'),
    ('T15', 'reuse', 'undo', '回退上一步操作', ['撤销'], 'found'),
    ('T16', 'reuse', 'open', '载入一个已有文档', ['打开'], 'found'),
    ('T17', 'reuse', 'line_numbers', '打开行号显示', ['显示行号'], 'found'),
    ('T18', 'reuse', 'shortcuts', '调整快捷键绑定', ['配置键盘快捷键'], 'found'),
    ('T19', 'heldout', 'close_all', '一次性关掉所有打开的文档', ['关闭所有文档'], 'found'),
    ('T20', 'heldout', 'prev_tab', '切换到左边那个标签页', ['上一个标签页'], 'found'),
    ('T21', 'heldout', 'statusbar', '隐藏底部的状态栏', ['显示状态栏'], 'found'),
    ('T22', 'heldout', 'reload', '重新从磁盘读取当前文档', ['重新加载'], 'found'),
    ('T23', 'heldout', 'fullscreen', '让窗口占满整个屏幕', ['全屏模式'], 'found'),
    ('T24', 'negative', 'pdf_export', '把当前文档导出成 PDF 文件', [], 'unsupported'),
    ('T25', 'negative', 'bold', '把选中的文字加粗', [], 'unsupported'),
    ('T26', 'negative', 'text_color', '修改选中文字的颜色', [], 'unsupported'),
    ('T27', 'ambiguous', 'save_copy', '把内容另存一份，不要覆盖原文件', ['另存为'], 'found'),
]

DISTRACTORS = {'T27': ['保存']}


def load_nodes():
    with open(os.path.join(ROOT, 'logs', 'tree_frozen.json'), encoding='utf-8') as fh:
        data = json.load(fh)
    recs = data['records']
    by_path = {r['path']: r for r in recs}
    return recs, by_path


def module_of(path, by_path):
    """Nearest ancestor that is a direct child of the menu bar (path 0.0.10.X)."""
    parts = path.split('.')
    for cut in range(len(parts) - 1, 1, -1):
        anc = '.'.join(parts[:cut])
        rec = by_path.get(anc)
        if rec and rec.get('role') == 'menu item' and anc.startswith('0.0.10.') \
                and anc.count('.') == 3:
            return rec.get('name')
    return None


def resolve(labels, recs):
    """All nodes whose normalised label equals an accepted label (any role)."""
    out = []
    wanted = {n for n in labels}
    for r in recs:
        if norm(r.get('name')) in wanted:
            out.append({'path': r['path'], 'role': r['role'], 'name': r.get('name')})
    return out


def main():
    recs, by_path = load_nodes()
    queries, truth = [], {}
    problems = []
    for tid, stage, intent, query, specs, expect in TASKS:
        resolved = resolve(specs, recs)
        if expect == 'found' and not resolved:
            problems.append(f'{tid}: no node matched {specs}')
        truth[tid] = {
            'expect': expect,
            'acceptable': resolved,
            'acceptable_paths': [x['path'] for x in resolved],
            'module': module_of(resolved[0]['path'], by_path) if resolved else None,
            'modules': sorted({m for m in (module_of(x['path'], by_path) for x in resolved) if m}),
            'distractors': resolve(DISTRACTORS.get(tid, []), recs),
        }
        queries.append({'task_id': tid, 'stage': stage, 'intent': intent,
                        'query': query, 'expect': expect})

    if problems:
        print('FREEZE FAILED:', *problems, sep='\n  ')
        return 2

    freeze = {
        'freeze_id': time.strftime('%Y%m%dT%H%M%S'),
        'tree': 'logs/tree_frozen.json',
        'tree_nodes': len(recs),
        'tree_sha256': hashlib.sha256(
            open(os.path.join(ROOT, 'logs', 'tree_frozen.json'), 'rb').read()).hexdigest(),
        'tasks': len(queries),
        'stages': {s: sum(1 for q in queries if q['stage'] == s)
                   for s in ('cold', 'reuse', 'heldout', 'negative', 'ambiguous')},
        'truth_revision': 'v2: accept any role with equal normalised label',
        'queries_sha256': hashlib.sha256(json.dumps(queries, ensure_ascii=False).encode()).hexdigest(),
    }

    with open(os.path.join(ROOT, 'tasks', 'queries.json'), 'w', encoding='utf-8') as fh:
        json.dump(queries, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(ROOT, 'tasks', 'truth.json'), 'w', encoding='utf-8') as fh:
        json.dump(truth, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(ROOT, 'configs', 'freeze.json'), 'w', encoding='utf-8') as fh:
        json.dump(freeze, fh, ensure_ascii=False, indent=1)

    print(f'frozen {len(queries)} tasks on {len(recs)} nodes')
    print('stages:', freeze['stages'])
    for tid in ('T01', 'T08', 'T24', 'T27'):
        t = truth[tid]
        print(f"  {tid}: expect={t['expect']} module={t['module']!r} "
              f"acceptable={[a['name'] for a in t['acceptable']]} "
              f"distractors={[d['name'] for d in t['distractors']]}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
