#!/usr/bin/env python3
"""Regression checks for fixed_v1; synthetic fixtures are NOT model evidence."""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
from corrected_eval import (index_bytes, minimal_index, route_categories,
                            module_of, run_group, summarize, line, load_tree,
                            load_tasks)
from retrieval import BM25
from snapshot_diff import project, make_diff, apply_diff, measure


def node(path, name, role='button', **kw):
    return {'path': path, 'name': name, 'role': role, 'description': '',
            'states': ['enabled'], 'actions': ['click'], 'module': None, **kw}


def task(tid, query):
    return {'task_id': tid, 'query': query, 'stage': 'synthetic'}


def truth(path, kind='positive', distractors=()):
    return {'kind': kind, 'acceptable_paths': [path] if path else [],
            'distractors': list(distractors)}


class Regression(unittest.TestCase):
    def setUp(self):
        self.nodes = [node('a', '保存文件'), node('b', '另存为'),
                      node('c', '编辑文字')]
        self.bm = BM25.from_records(self.nodes)
        self.tasks = [task('t1', '保存文件'), task('t2', '保存文件'),
                      task('t3', '另存为')]
        self.gt = {'t1': truth('a'), 't2': truth('a'), 't3': truth('b')}

    def run_eval(self, name='R2', **kw):
        return run_group(name, self.nodes, self.bm, self.tasks, self.gt, **kw)

    def test_temporal_and_memory_hit(self):
        rows, mem = self.run_eval(use_memory=True)
        self.assertEqual(rows[0]['mem_hit'], 0)
        self.assertEqual(rows[1]['mem_hit'], 1)
        self.assertEqual(rows[1]['success'], 1)
        self.assertNotIn('t2', {m['source'] for m in mem})

    def test_truth_isolation(self):
        rows, mem = self.run_eval(use_memory=True)
        other = {t['task_id']: truth('c') for t in self.tasks}
        rows2, mem2 = run_group('R2', self.nodes, self.bm, self.tasks,
                                other, use_memory=True)
        self.assertEqual(mem, mem2)
        for a, b in zip(rows, rows2):
            for key in ('top1', 'bytes', 'mem_hit', 'fallback', 'route_fallback'):
                self.assertEqual(a[key], b[key])

    def test_r0_contains(self):
        rows, _ = self.run_eval('R0')
        self.assertEqual(summarize(rows)['R0']['evidence_contains'], 1.0)
        self.assertTrue(all(r['hit1'] is None for r in rows))

    def test_budget_actual(self):
        for cap in (0, 1, 2, 20, 64, 128, 256, 1024, 8192):
            with self.subTest(cap=cap):
                idx = minimal_index(cap)
                self.assertLessEqual(index_bytes(idx), cap)
        self.assertEqual(minimal_index(0), {})
        self.assertEqual(index_bytes({}), 0)

    def test_route_no_arbitrary_default(self):
        idx = minimal_index()
        self.assertEqual(route_categories('毫无关联', idx), [])
        self.assertIn('文件管理', route_categories('文件保存', idx))
        rows, _ = run_group('R3b', self.nodes, self.bm,
                            [task('x', '另存为')], {'x': truth('b')},
                            index_kind='minimal')
        self.assertEqual(rows[0]['route_fallback'], 1)
        self.assertEqual(rows[0]['success'], 1)

    def test_module_path_independent(self):
        nodes = {'0': node('0', '', 'application'),
                 '0.9': node('0.9', '', 'menu bar'),
                 '0.9.1': node('0.9.1', '文件(F)', 'menu item'),
                 '0.9.1.2': node('0.9.1.2', '保存', 'menu item')}
        self.assertEqual(module_of('0.9.1.2', nodes), '文件(F)')

    def test_first_task_preloaded_hit(self):
        mem = [{'query': '保存文件', 'path': 'a', 'name': '保存文件',
                'role': 'button', 'line': line(self.nodes[0]), 'source': 'prior'}]
        rows, after = run_group('R2', self.nodes, self.bm, self.tasks[:1],
                                self.gt, use_memory=True, mem_init=mem)
        self.assertEqual(rows[0]['mem_hit'], 1)
        self.assertEqual(after, mem)

    def test_structural_fallback(self):
        mem = [{'query': '保存文件', 'path': 'stale/a', 'name': '保存文件',
                'role': 'button', 'line': line(self.nodes[0]), 'source': 'prior'}]
        for verify in (False, True):
            rows, _ = run_group('R2', self.nodes, self.bm, self.tasks[:1],
                                self.gt, use_memory=True, mem_init=mem,
                                verify=verify, learn=False)
            self.assertEqual(rows[0]['success'], int(verify))
            self.assertEqual(rows[0]['fallback'], int(verify))

    def test_semantic_risk(self):
        mem = [{'query': '保存文件', 'path': 'b', 'name': '另存为',
                'role': 'button', 'line': line(self.nodes[1]), 'source': 'prior'}]
        rows, _ = run_group('R2', self.nodes, self.bm, self.tasks[:1],
                            self.gt, use_memory=True, mem_init=mem, learn=False)
        self.assertEqual(rows[0]['mem_hit'], 1)
        self.assertEqual(rows[0]['success'], 0)
        self.assertEqual(rows[0]['fallback'], 0)

    def test_ambiguous_requires_correct_top1(self):
        rows, _ = run_group('R1', self.nodes, self.bm,
                            [task('x', '保存文件')],
                            {'x': truth('b', 'ambiguous', ['a'])})
        self.assertEqual(rows[0]['success'], 0)

    def test_diff_add_remove_change_and_wrong_base(self):
        base = project(self.nodes)
        current = project([node('a', '新内容'), node('d', '新节点')])
        delta = make_diff(base, current)
        self.assertEqual(apply_diff(base, delta), current)
        self.assertEqual(delta['removed'], ['b', 'c'])
        self.assertIn('d', delta['added'])
        with self.assertRaises(ValueError):
            apply_diff({}, delta)

    def test_real_snapshot_and_r0(self):
        recs = load_tree()
        tasks, gt = load_tasks('queries_v2.json'), load_tasks('truth_v2.json')
        rows, _ = run_group('R0', recs, BM25.from_records(recs), tasks, gt)
        self.assertEqual(summarize(rows)['R0']['evidence_contains'], 1.0)
        with open(os.path.join(os.path.dirname(ROOT), 'zp-exp-003', 'logs',
                               'tree_after_edit.json'), encoding='utf-8') as fh:
            current = json.load(fh)['records']
        result = measure(recs, current)
        self.assertTrue(result['reconstruction_equal'])
        print('snapshot measure:', json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    unittest.main(verbosity=2)
