#!/usr/bin/env python3
"""Versioned snapshot deltas with identical projection/serialization for both costs."""
import hashlib
import json

FIELDS = ('path', 'role', 'name', 'description', 'states', 'actions', 'text', 'extents')


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':')).encode('utf-8')


def project(records):
    result = {}
    for record in records:
        path = record['path']
        if path in result:
            raise ValueError('duplicate node path')
        result[path] = {f: record.get(f) for f in FIELDS}
    return result


def digest(snapshot):
    return hashlib.sha256(encode(snapshot)).hexdigest()


def make_diff(base, current):
    return {
        'base_sha256': digest(base),
        'target_sha256': digest(current),
        'removed': sorted(base.keys() - current.keys()),
        'added': {p: current[p] for p in current.keys() - base.keys()},
        'changed': {p: current[p] for p in base.keys() & current.keys()
                    if base[p] != current[p]},
    }


def apply_diff(base, delta):
    if digest(base) != delta['base_sha256']:
        raise ValueError('wrong base: request a full snapshot')
    rebuilt = dict(base)
    for path in delta['removed']:
        del rebuilt[path]
    for path, record in delta['changed'].items():
        if path not in rebuilt:
            raise ValueError('changed node missing')
        rebuilt[path] = record
    for path, record in delta['added'].items():
        if path in rebuilt:
            raise ValueError('duplicate added node')
        rebuilt[path] = record
    if digest(rebuilt) != delta['target_sha256']:
        raise ValueError('target mismatch: request a full snapshot')
    return rebuilt


def measure(base_records, current_records):
    base, current = project(base_records), project(current_records)
    delta = make_diff(base, current)
    assert apply_diff(base, delta) == current
    full_bytes, diff_bytes = len(encode(current)), len(encode(delta))
    return {'full_bytes': full_bytes, 'diff_bytes': diff_bytes,
            'ratio': diff_bytes / full_bytes, 'changed': len(delta['changed']),
            'added': len(delta['added']), 'removed': len(delta['removed']),
            'reconstruction_equal': True,
            'scope': '8-field path-keyed projection; not full AX state or token usage'}
