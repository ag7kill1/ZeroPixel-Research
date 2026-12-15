import hashlib
import json
from pathlib import Path


def canonical(value):
    """JSON objects use string keys. Arrays (including ranked results) keep order."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf8")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def read(path):
    return json.loads(Path(path).read_bytes().decode("utf-8-sig"))


def save(path, value):
    with Path(path).open("xb") as stream:
        stream.write(json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                                indent=2).encode("utf8") + b"\n")


def selected(chosen, acceptable):
    return chosen is not None and chosen in acceptable
