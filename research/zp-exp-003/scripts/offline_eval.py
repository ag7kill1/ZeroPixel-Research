#!/usr/bin/env python3
"""ZP-EXP-003: offline evidence-cost evaluation on a frozen real AT-SPI tree.

No LLM is called. We measure what an LLM *would be given* and at what UTF-8 byte cost:
  evidence_recall  : acceptable evidence present in the delivered payload
  negative_correct : query asks for an unsupported feature -> system refuses (no answer)

Groups
  R0 raw snapshot (whole tree, no retrieval)
  R1 BM25 retrieval over a compressed projection (top-5)
  R2 R1 + persistent memory learned from cold-stage successes
  R3 R2 + bounded expert index (module routing); the routed slice is charged per call
"""
import argparse
import csv
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from retrieval import BM25, bigrams, norm  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
K = 5


def load():
    with open(os.path.join(ROOT, 'logs', 'tree_frozen.json'), encoding='utf-8') as fh:
        recs = json.load(fh)['records']
    with open(os.path.join(ROOT, 'tasks', 'queries.json'), encoding='utf-8') as fh:
        queries = json.load(fh)
    with open(os.path.join(ROOT, 'tasks', 'truth.json'), encoding='utf-8') as fh:
        truth = json.load(fh)
    by_path = {r['path']: r for r in recs}
    for r in recs:
        r['module'] = module_of(r['path'], by_path)
    return recs, queries, truth


def module_of(path, by_path):
    parts = path.split('.')
    for cut in range(len(parts) - 1, 1, -1):
        anc = '.'.join(parts[:cut])
        rec = by_path.get(anc)
        if rec and rec.get('role') == 'menu item' and anc.startswith('0.0.10.') and anc.count('.') == 3:
            return rec.get('name')
    return None


def line(r):
    acts = ','.join(r.get('actions') or [])[:60]
    return f"{r['path']}\t{r['role']}\t{r.get('name') or ''}\t{(r.get('description') or '')[:40]}\t{acts}"


def build_index(recs):
    idx = {}
    for r in recs:
        m = r.get('module')
        if m:
            idx.setdefault(m, {'items': [], 'paths': []})
            if r.get('name') and r['role'] == 'menu item':
                idx[m]['items'].append(r['name'])
                idx[m]['paths'].append(r['path'])
    return idx


def routed_slice(index, modules):
    return {m: index[m] for m in modules if m in index}


def slice_bytes(sl):
    return len(json.dumps(sl, ensure_ascii=False).encode('utf-8'))


def route(query, index, top=2):
    qb = bigrams(norm(query))
    scored = []
    for m, data in index.items():
        bag = bigrams(norm(m + ' ' + ' '.join(data['items'])))
        scored.append((len(qb & bag), m))
    scored.sort(key=lambda t: (-t[0], t[1]))
    return [m for _, m in scored[:top]]


def evaluate(group, recs, bm25, queries, truth, mem=None, index=None):
    rows, cum = [], 0
    pool_all = list(range(len(recs)))
    for q in queries:
        tid, t = q['task_id'], truth[q['task_id']]
        top1, route_used, mem_hit, payload = None, [], False, ''
        idx_cost = 0
        delivered_paths = set()

        if group == 'R0':
            payload = json.dumps(recs, ensure_ascii=False)
            delivered_paths = {r['path'] for r in recs}
        else:
            hit = mem_lookup(q['query'], mem) if (mem and group in ('R2', 'R3')) else None
            if hit:
                mem_hit = True
                payload = hit['line']
                delivered_paths = {hit['path']}
                top1 = {'name': hit['name'], 'role': hit['role'], 'path': hit['path'], 'score': None}
            else:
                pool = pool_all
                if group == 'R3' and index:
                    route_used = route(q['query'], index)
                    idx_cost = slice_bytes(routed_slice(index, route_used))
                    allowed = set()
                    for m in route_used:
                        allowed |= set(index.get(m, {}).get('paths', []))
                    pool = [i for i, r in enumerate(recs)
                            if r['path'] in allowed or r.get('module') is None]
                qb, cands = bm25.search(q['query'], K, pool)
                if cands:
                    best = cands[0][1]
                    overlap = qb & (bigrams(norm(recs[best].get('name'))) |
                                    bigrams(norm(recs[best].get('description'))))
                    if not overlap:
                        cands = []
                if cands:
                    payload = '\n'.join(line(recs[i]) for _, i in cands)
                    delivered_paths = {recs[i]['path'] for _, i in cands}
                    top1 = {'name': recs[cands[0][1]].get('name'),
                            'role': recs[cands[0][1]]['role'],
                            'path': recs[cands[0][1]]['path'],
                            'score': round(cands[0][0], 3)}

        nbytes = len(payload.encode('utf-8')) + idx_cost
        hits = [p for p in t['acceptable_paths'] if p in delivered_paths]
        best_rank = ''
        for rank, ln in enumerate(payload.split('\n'), 1):
            if ln.split('\t')[0] in t['acceptable_paths']:
                best_rank = rank
                break

        if t['expect'] == 'found':
            success = bool(hits)
        elif group == 'R0':
            success = None
        elif tid == 'T27':
            success = bool(hits) and top1 is not None and '保存(S)' not in (top1['name'] or '')
        else:
            success = not hits and top1 is None

        if success is not None:
            cum += nbytes
        rows.append({'group': group, 'task_id': tid, 'stage': q['stage'], 'intent': q['intent'],
                     'expect': t['expect'], 'success': '' if success is None else int(success),
                     'hits': len(hits), 'mem_hit': int(mem_hit), 'route': ','.join(route_used),
                     'bytes': nbytes, 'index_bytes': idx_cost, 'cum_bytes': cum,
                     'top1': f"{top1['role']}:{top1['name']}" if top1 else '',
                     'top1_score': '' if not top1 or top1.get('score') is None else top1['score'],
                     'best_rank': best_rank})
    return rows


def mem_lookup(q, mem, threshold=0.34):
    qb = bigrams(norm(q))
    best, best_sim = None, 0.0
    for m in mem:
        sim = jaccard(qb, bigrams(norm(m['query'])))
        if sim > best_sim:
            best, best_sim = m, sim
    return best if best_sim >= threshold else None


def jaccard(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def learn_memory(recs, queries, truth, bm25):
    mem = []
    for q in queries:
        if q['stage'] != 'cold':
            continue
        _, cands = bm25.search(q['query'], K)
        t = truth[q['task_id']]
        for _, i in cands:
            if recs[i]['path'] in t['acceptable_paths']:
                mem.append({'query': q['query'], 'intent': q['intent'], 'path': recs[i]['path'],
                            'name': recs[i].get('name'), 'role': recs[i]['role'],
                            'line': line(recs[i])})
                break
    return mem


def write_csv(path, rows):
    os.makedirs(os.path.dirname(os.path.join(ROOT, path)), exist_ok=True)
    with open(os.path.join(ROOT, path), 'w', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print('wrote', path, len(rows), 'rows')


def summarize(rows, mem, index):
    out = {'by_group': {}, 'by_stage': {}}
    for g in ('R0', 'R1', 'R2', 'R3'):
        rs = [r for r in rows if r['group'] == g]
        found = [r for r in rs if r['expect'] == 'found']
        neg = [r for r in rs if r['success'] != '' and r['expect'] != 'found']
        out['by_group'][g] = {
            'tasks': len(rs),
            'evidence_recall': round(sum(int(r['success']) for r in found) / max(1, len(found)), 3),
            'negative_correct': (None if g == 'R0' else
                                 round(sum(int(r['success']) for r in neg) / max(1, len(neg)), 3)),
            'mem_hits': sum(r['mem_hit'] for r in rs),
            'total_bytes': sum(r['bytes'] for r in rs),
            'bytes_per_task': round(sum(r['bytes'] for r in rs) / len(rs), 1),
        }
        for stage in ('cold', 'reuse', 'heldout', 'negative', 'ambiguous'):
            ss = [r for r in rs if r['stage'] == stage and r['success'] != '']
            if ss:
                out['by_stage'].setdefault(stage, {})[g] = {
                    'success_rate': round(sum(int(r['success']) for r in ss) / len(ss), 3),
                    'bytes': sum(r['bytes'] for r in ss)}
    out['memory_entries'] = len(mem)
    out['index_modules'] = len(index)
    out['index_bytes_full'] = slice_bytes(index)
    out['k'] = K
    return out


def cmd_run(_):
    recs, queries, truth = load()
    bm25 = BM25.from_records(recs)
    index = build_index(recs)
    mem = learn_memory(recs, queries, truth, bm25)
    rows = []
    rows += evaluate('R0', recs, bm25, queries, truth)
    rows += evaluate('R1', recs, bm25, queries, truth)
    rows += evaluate('R2', recs, bm25, queries, truth, mem=mem)
    rows += evaluate('R3', recs, bm25, queries, truth, mem=mem, index=index)
    write_csv('results/retrieval.csv', rows)
    summary = summarize(rows, mem, index)
    with open(os.path.join(ROOT, 'results', 'summary.json'), 'w', encoding='utf-8') as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=1)
    print(json.dumps(summary['by_group'], ensure_ascii=False, indent=1))
    print(json.dumps(summary['by_stage'], ensure_ascii=False, indent=1))
    return 0


def cmd_budget(_):
    recs, queries, truth = load()
    bm25 = BM25.from_records(recs)
    index = build_index(recs)
    out = []
    for cap in (0, 1024, 2048, 4096, 8192):
        sub, used = {}, 0
        for m, data in index.items():
            if used >= cap:
                break
            sub[m] = data
            used += slice_bytes({m: data})
        rows = evaluate('R3', recs, bm25, queries, truth, mem=[], index=sub)
        found = [r for r in rows if r['expect'] == 'found']
        routed_ok = sum(1 for r in rows
                        if truth[r['task_id']].get('modules') and
                        set(r['route'].split(',')) & set(truth[r['task_id']]['modules']))
        denom = sum(1 for r in rows if truth[r['task_id']].get('modules'))
        out.append({'index_cap_bytes': cap, 'index_used_bytes': slice_bytes(sub) if sub else 0,
                    'modules': len(sub),
                    'route_accuracy': round(routed_ok / max(1, denom), 3),
                    'evidence_recall': round(sum(int(r['success']) for r in found) / max(1, len(found)), 3),
                    'total_bytes': sum(r['bytes'] for r in rows)})
        print(out[-1])
    write_csv('results/budget.csv', out)
    return 0


def cmd_corrupt(_):
    recs, queries, truth = load()
    bm25 = BM25.from_records(recs)
    index = build_index(recs)
    mem = learn_memory(recs, queries, truth, bm25)
    out = []
    for rate in (0.0, 0.1, 0.3):
        rng = random.Random(42)
        cmem = [dict(m) for m in mem]
        n_bad = int(round(len(cmem) * rate))
        if n_bad:
            for i in rng.sample(range(len(cmem)), n_bad):
                wrong = rng.choice([r for r in recs if r['path'] != cmem[i]['path']])
                cmem[i].update({'path': wrong['path'], 'name': wrong.get('name'),
                                'role': wrong['role'], 'line': line(wrong)})
        for g in ('R2', 'R3'):
            rows = evaluate(g, recs, bm25, queries, truth, mem=cmem,
                            index=index if g == 'R3' else None)
            ok = [r for r in rows if r['success'] != '']
            out.append({'group': g, 'corrupt_rate': rate,
                        'success_rate': round(sum(int(r['success']) for r in ok) / len(ok), 3),
                        'stale_hits': sum(1 for r in rows if r['mem_hit'] and not int(r['success'] or 0)),
                        'bytes': sum(r['bytes'] for r in rows)})
            print(out[-1])
    write_csv('results/corrupt.csv', out)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['run', 'budget', 'corrupt'])
    a = ap.parse_args()
    return {'run': cmd_run, 'budget': cmd_budget, 'corrupt': cmd_corrupt}[a.cmd](a)


if __name__ == '__main__':
    sys.exit(main())
