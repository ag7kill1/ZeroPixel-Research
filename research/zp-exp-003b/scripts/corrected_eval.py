#!/usr/bin/env python3
"""ZP-EXP-003B: corrected offline evaluation.

Fixes over EXP-003 (see audit.md):
  F1 temporal stream: memory starts empty; each task is answered BEFORE any update,
     and the update may only use what that task returned (no future/other tasks).
  F2 no oracle: the learner never reads truth. An explicit `Oracle` group is kept
     separately as a non-deployable upper bound.
  F3 minimal index: R3b stores category names + reference ids only; the resolution
     table lives in ordinary memory and is reported separately. R3a routes on the
     native module skeleton (top-level menu names only).
  F4 budget: the complete serialized index is measured BEFORE insertion; a candidate
     that would exceed the cap is rejected and the assertion is recorded.
  F5 scoring: positives use hit@1/hit@k/MRR; negatives require an explicit refusal;
     T27 (ambiguous) has its own branch that is reachable.
  F6 memory verification + global fallback, multi-seed corruption with real counts.
"""
import argparse
import csv
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from retrieval import BM25, bigrams, norm  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Keep all previously reported results immutable.
OUTPUT = os.path.join(ROOT, 'results', 'fixed_v1')
UP = os.path.join(os.path.dirname(ROOT), 'zp-exp-003')
K = 5


def load_tree():
    with open(os.path.join(UP, 'logs', 'tree_frozen.json'), encoding='utf-8') as fh:
        recs = json.load(fh)['records']
    by_path = {r['path']: r for r in recs}
    for r in recs:
        r['module'] = module_of(r['path'], by_path)
    return recs


def module_of(path, by_path):
    """Find the top-level menu ancestor by role, not a hardcoded tree path."""
    parts = path.split('.')
    for cut in range(len(parts), 1, -1):
        anc = '.'.join(parts[:cut])
        rec = by_path.get(anc, {})
        parent = by_path.get('.'.join(parts[:cut-1]), {})
        if rec.get('role') == 'menu item' and parent.get('role') == 'menu bar':
            return rec.get('name')
    return None


def line(r):
    acts = ','.join(r.get('actions') or [])[:60]
    return f"{r['path']}\t{r['role']}\t{r.get('name') or ''}\t{(r.get('description') or '')[:40]}\t{acts}"


def load_tasks(name):
    with open(os.path.join(ROOT, 'tasks', name), encoding='utf-8') as fh:
        return json.load(fh)


# ---------------------------------------------------------------- expert index
CATEGORIES = {                      # human-configured, frozen, declared as such
    'Document': ['文件(F)'],
    'Editing': ['编辑(E)'],
    'Navigation': ['转到(G)'],
    'View': ['视图(V)'],
    'Projects': ['项目(P)'],
    'Tools': ['工具(T)'],
    'Settings': ['设置(S)'],
    'Sessions': ['会话(I)'],
    'Help': ['帮助(H)'],
}


# Labels reflect only the declared top-level categories, not held-out answers.
# This remains a lexical diagnostic, NOT a learned semantic index.
CATEGORY_LABELS = {
    'Document': '文件管理', 'Editing': '文本编辑', 'Navigation': '导航转到',
    'View': '视图', 'Projects': '项目', 'Tools': '工具',
    'Settings': '设置', 'Sessions': '会话', 'Help': '帮助',
}
REF_MODULES = {f'@{c.lower()}.0': tuple(mods) for c, mods in CATEGORIES.items()}


def index_bytes(idx):
    # Empty index is not transmitted.
    return len(json.dumps(idx, ensure_ascii=False, sort_keys=True).encode('utf-8')) if idx else 0


def minimal_index(cap=None):
    """Category -> reference IDs only, with a hard serialized-byte budget."""
    idx = {}
    if cap is not None and cap < 0:
        raise ValueError('negative index budget')
    for cat, label in CATEGORY_LABELS.items():
        trial = {**idx, label: [f'@{cat.lower()}.0']}
        if cap is None or index_bytes(trial) <= cap:
            idx = trial
    assert cap is None or index_bytes(idx) <= cap
    return idx


def module_name_index():
    return {norm(mod): [f'@{cat.lower()}.0']
            for cat, mods in CATEGORIES.items() for mod in mods}


def route_categories(query, idx):
    """No matching bigram means abstain; never choose an arbitrary module."""
    qb = bigrams(norm(query))
    scored = [(len(qb & bigrams(norm(cat))), cat) for cat in idx]
    scored.sort(key=lambda t: (-t[0], t[1]))
    return [c for score, c in scored[:2] if score > 0]


# ------------------------------------------------------------------- retrieval
def search(bm25, recs, query, pool=None, k=K):
    idxs = pool if pool is not None else range(len(recs))
    qb, cands = bm25.search(query, k, idxs)
    # Never expose zero-score padding as observed relevant evidence.
    return qb, [(score, i) for score, i in cands if score > 0]


def memory_lookup(query, mem, threshold=0.34):
    qb = bigrams(norm(query))
    best, sim = None, 0.0
    for m in mem:
        s = len(qb & bigrams(norm(m['query']))) / max(1, len(qb | bigrams(norm(m['query']))))
        if s > sim:
            best, sim = m, s
    return best if sim >= threshold else None


def verify_entry(entry, by_path):
    """Verify a memory hit against the CURRENT snapshot (F6)."""
    r = by_path.get(entry['path'])
    if r is None:
        return False, 'missing'
    if norm(r.get('name')) != norm(entry['name']):
        return False, 'name_changed'
    if r['role'] != entry['role']:
        return False, 'role_changed'
    if isinstance(r.get('states'), list) and (
            'disabled' in r['states'] or 'enabled' not in r['states']):
        return False, 'disabled'
    return True, 'ok'


# ---------------------------------------------------------------------- runner
def run_group(name, recs, bm25, tasks, truth, *, use_memory=False, index_kind=None,
              oracle=False, verify=True, corrupt=0.0, seed=7, cap=None,
              mem_init=None, learn=True):
    by_path = {r['path']: r for r in recs}
    mem = list(mem_init) if mem_init else []
    rows = []
    cum = 0
    idx = (module_name_index() if index_kind == 'module' else
           minimal_index(cap) if index_kind == 'minimal' else {})
    idx_cost = index_bytes(idx)
    if cap is not None:
        assert idx_cost <= cap

    for t in tasks:
        tid = t['task_id']
        gt = truth[tid]
        payload, top1, rank = '', None, ''
        used = {'mem': 0, 'fallback': 0, 'verify_fail': '', 'route_fallback': 0}
        idx_charge = 0
        cands = []  # reset per task, even on memory hits
        paths = set()

        if name == 'R0':
            payload = json.dumps([{k: r.get(k) for k in
                                   ('path', 'role', 'name', 'description', 'states',
                                    'actions', 'text', 'extents')} for r in recs],
                                  ensure_ascii=False)
            paths = {r['path'] for r in recs}
        else:
            hit = memory_lookup(t['query'], mem) if use_memory and mem else None
            if hit:
                ok, why = verify_entry(hit, by_path) if verify else (True, 'unverified')
                if not ok:
                    used['verify_fail'] = why
                    hit = None
                    used['fallback'] = 1
            if hit:
                used['mem'] = 1
                # Use fresh projected data for validated hits, not a stale line.
                payload = (line(by_path[hit['path']]) if verify else
                           hit['path'] + '\t' + hit['line'].split('\t', 1)[1])
                top1 = hit
                paths = {hit['path']}
            else:
                pool = None
                if index_kind and idx:
                    cats = route_categories(t['query'], idx)
                    # Resolve the actual stored reference IDs, not an implicit category map.
                    mods = {m for c in cats for ref in idx[c]
                            for m in REF_MODULES.get(ref, ())}
                    idx_charge = idx_cost
                    if mods and not used['fallback']:
                        pool = [i for i, r in enumerate(recs)
                                if r.get('module') in mods or r.get('module') is None]
                    elif not mods:
                        used['route_fallback'] = 1
                _, cands = search(bm25, recs, t['query'], pool)
                if pool is not None and not cands:
                    used['route_fallback'] = 1
                    _, cands = search(bm25, recs, t['query'])
                if cands:
                    paths = {recs[i]['path'] for _, i in cands}
                    payload = '\n'.join(line(recs[i]) for _, i in cands)
                    top1 = {'path': recs[cands[0][1]]['path'],
                            'name': recs[cands[0][1]].get('name'),
                            'role': recs[cands[0][1]]['role']}

        nbytes = len(payload.encode('utf-8')) + idx_charge
        # Score structured IDs, never parse a JSON snapshot or arbitrary display text.
        ranked_paths = ([top1['path']] if used['mem'] else
                        [recs[i]['path'] for _, i in cands])
        best_rank = next((i for i, p in enumerate(ranked_paths, 1)
                          if p in gt['acceptable_paths']), '')

        # ---- scoring (evaluator only; never visible to the learner) ----
        if gt['kind'] == 'negative':
            success = top1 is None and not (paths & set(gt['acceptable_paths']))
            if name == 'R0':
                success = None  # R0 returns everything; refusal is not a decision it makes
        elif gt['kind'] == 'ambiguous':
            chosen = (top1 or {}).get('path')
            success = (chosen in gt['acceptable_paths'] and
                       chosen not in gt.get('distractors', []))
            if name == 'R0':
                success = None
        else:
            success = bool(paths & set(gt['acceptable_paths']))

        cum += nbytes
        hit1 = int(bool(top1) and top1['path'] in gt['acceptable_paths'])
        if name == 'R0':
            hit1 = None  # R0 has no ranking; only 'payload contains evidence'
        rows.append({'group': name, 'task_id': tid, 'stage': t['stage'], 'kind': gt['kind'],
                     'success': '' if success is None else int(success), 'hit1': hit1,
                     'rank': best_rank, 'top1': f"{(top1 or {}).get('role','')}:{(top1 or {}).get('name','')}",
                     'mem_hit': used['mem'], 'fallback': used['fallback'],
                     'verify_fail': used['verify_fail'], 'route_fallback': used['route_fallback'], 'bytes': nbytes,
                     'index_bytes': idx_charge, 'cum_bytes': cum})

        # ---- learning: only what this task returned; truth never consulted ----
        if learn and not oracle and use_memory and cands:
            for _, i in cands[:3]:
                r = recs[i]
                if not any(m['path'] == r['path'] and m['query'] == t['query'] for m in mem):
                    mem.append({'query': t['query'], 'path': r['path'],
                                'name': r.get('name'), 'role': r['role'],
                                'line': line(r), 'source': tid})
        elif learn and oracle and use_memory:
            for p in gt['acceptable_paths']:
                r = by_path[p]
                if not any(m['path'] == r['path'] and m['query'] == t['query'] for m in mem):
                    mem.append({'query': t['query'], 'path': r['path'],
                                'name': r.get('name'), 'role': r['role'],
                                'line': line(r), 'source': tid})
    return rows, mem


def summarize(rows):
    out = {}
    for g in sorted({r['group'] for r in rows}):
        rs = [r for r in rows if r['group'] == g]
        pos = [r for r in rs if r['kind'] == 'positive']
        neg = [r for r in rs if r['kind'] == 'negative']
        amb = [r for r in rs if r['kind'] == 'ambiguous']
        ranks = [int(r['rank']) for r in pos if r['rank']]
        if g == 'R0':
            out[g] = {'tasks': len(rs),
                      'hit@1': None, 'hit@k': None, 'MRR': None,
                      'evidence_contains': round(sum(int(r['success']) for r in pos) / max(1, len(pos)), 3),
                      'refusal_correct': 'n/a (R0 cannot refuse)',
                      'ambiguous_correct': 'n/a',
                      'mem_hits': 0, 'fallbacks': 0,
                      'bytes': sum(r['bytes'] for r in rs),
                      'bytes_per_task': round(sum(r['bytes'] for r in rs) / len(rs), 1)}
            continue
        out[g] = {
            'tasks': len(rs),
            'hit@1': round(sum(r['hit1'] for r in pos) / max(1, len(pos)), 3),
            'hit@k': round(sum(1 for r in pos if r['rank']) / max(1, len(pos)), 3),
            'MRR': round(sum(1 / int(r['rank']) for r in pos if r['rank']) / max(1, len(pos)), 3),
            'refusal_correct': f"{sum(int(r['success']) for r in neg)}/{len(neg)}",  # no-candidate proxy only
            'ambiguous_correct': f"{sum(int(r['success']) for r in amb)}/{len(amb)}",
            'mem_hits': sum(r['mem_hit'] for r in rs),
            'fallbacks': sum(r['fallback'] for r in rs),
            'route_fallbacks': sum(r['route_fallback'] for r in rs),
            'bytes': sum(r['bytes'] for r in rs),
            'bytes_per_task': round(sum(r['bytes'] for r in rs) / len(rs), 1),
        }
    return out


def write_csv(path, rows):
    target = os.path.join(OUTPUT, os.path.basename(path))
    os.makedirs(OUTPUT, exist_ok=True)
    with open(target, 'w', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print('wrote', target, len(rows))


def cmd_run(_):
    recs = load_tree()
    bm25 = BM25.from_records(recs)
    dev = load_tasks('queries_v2.json')
    truth = load_tasks('truth_v2.json')
    sets = [('diagnostic_v2', dev)]
    all_rows = []
    for label, tasks in sets:
        all_rows += run_group('R0', recs, bm25, tasks, truth)[0]
        all_rows += run_group('R1', recs, bm25, tasks, truth)[0]
        all_rows += run_group('R2', recs, bm25, tasks, truth, use_memory=True)[0]
        all_rows += run_group('R3a', recs, bm25, tasks, truth, use_memory=True, index_kind='module')[0]
        all_rows += run_group('R3b', recs, bm25, tasks, truth, use_memory=True, index_kind='minimal')[0]
        all_rows += run_group('Oracle', recs, bm25, tasks, truth, use_memory=True, oracle=True)[0]
    for r in all_rows:
        r['set'] = 'diagnostic_v2'
    write_csv('results/corrected.csv', all_rows)
    s = summarize(all_rows)
    json.dump(s, open(os.path.join(OUTPUT, 'corrected_summary.json'), 'w'),
              ensure_ascii=False, indent=1)
    print(json.dumps(s, ensure_ascii=False, indent=1))
    return 0


def cmd_budget(_):
    recs = load_tree()
    bm25 = BM25.from_records(recs)
    tasks = load_tasks('queries_v2.json')
    truth = load_tasks('truth_v2.json')
    out = []
    for cap in (0, 1024, 2048, 4096, 8192):
        rows, _ = run_group(f'R3b@{cap}', recs, bm25, tasks, truth, use_memory=True,
                            index_kind='minimal', cap=cap)
        s = summarize(rows)[f'R3b@{cap}']
        out.append({'cap_bytes': cap, 'index_bytes': index_bytes(minimal_index(cap)),
                    'hit@k': s['hit@k'], 'hit@1': s['hit@1'], 'MRR': s['MRR'],
                    'refusal_correct': s['refusal_correct'], 'bytes': s['bytes']})
        print(out[-1])
    write_csv('results/budget_corrected.csv', out)
    return 0


def cmd_corrupt(_):
    import random
    recs = load_tree()
    bm25 = BM25.from_records(recs)
    tasks = load_tasks('queries_v2.json')
    truth = load_tasks('truth_v2.json')
    # Train on the old 003 development queries; never preload the evaluation set.
    with open(os.path.join(UP, 'tasks', 'queries.json'), encoding='utf-8') as fh:
        train = json.load(fh)
    with open(os.path.join(UP, 'tasks', 'truth.json'), encoding='utf-8') as fh:
        train_truth = json.load(fh)
    train_truth = {tid: {**gt, 'kind': ('ambiguous' if tid == 'T27' else
                          'negative' if gt['expect'] == 'unsupported' else 'positive')}
                   for tid, gt in train_truth.items()}
    assert not ({t['query'] for t in train} & {t['query'] for t in tasks})
    _, clean = run_group('R2', recs, bm25, train, train_truth, use_memory=True, learn=True)
    out = []
    for mode in ('semantic', 'structural'):
        for rate in (0.0, 0.1, 0.3):
          for seed in (1, 2, 3, 4, 5):
            rng = random.Random(seed)
            mem = [dict(m) for m in clean]
            n_bad = int(round(len(mem) * rate))
            bad_idx = rng.sample(range(len(mem)), n_bad) if n_bad else []
            for i in bad_idx:
                if mode == 'semantic':
                    wrong = rng.choice([r for r in recs if r['path'] != mem[i]['path']])
                    mem[i].update({'path': wrong['path'], 'name': wrong.get('name'),
                                   'role': wrong['role'], 'line': line(wrong)})
                else:
                    stale = '/stale/' + mem[i]['path']
                    mem[i].update({'path': stale,
                                   'line': stale + '\t' + mem[i]['line'].split('\t', 1)[1]})
            for verify in (False, True):
                rows, _ = run_group('R2', recs, bm25, tasks, truth, use_memory=True,
                                    verify=verify, mem_init=mem, learn=False)
                s = summarize(rows)['R2']
                out.append({'mode': mode, 'rate': rate, 'seed': seed, 'verify': int(verify),
                            'memory_entries': len(mem), 'corrupted': n_bad,
                            'hit@k': s['hit@k'], 'hit@1': s['hit@1'],
                            'refusal_correct': s['refusal_correct'],
                            'mem_hits': s['mem_hits'], 'fallbacks': s['fallbacks'],
                            'train_tasks': len(train),
                            'bytes': s['bytes']})
                print(out[-1])
    write_csv('results/corrupt_corrected.csv', out)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['run', 'budget', 'corrupt'])
    a = ap.parse_args()
    return {'run': cmd_run, 'budget': cmd_budget, 'corrupt': cmd_corrupt}[a.cmd](a)


if __name__ == '__main__':
    sys.exit(main())
