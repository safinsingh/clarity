"""Small private workspace utilities shared by the player and worker."""

import hashlib
import json
import os
import tempfile
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / ".clarity"
LIBRARY = DATA / "library"
ENV = ROOT / ".env.local"


class Problem(Exception):
    """A failure that can be described to a listener without exposing private data."""


class Stopped(Exception):
    pass


def secret(name):
    return (os.environ.get(name) or dotenv_values(ENV, interpolate=False).get(name) or "").strip()


def read(path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text())


def write(path, value, *, pretty=False):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        try:
            if pretty:
                json.dump(value, f, ensure_ascii=False, allow_nan=False, indent=2)
                f.write("\n")
            else:
                json.dump(value, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def digest(*items):
    return hashlib.sha256(json.dumps(items, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]


def noop(*args):
    pass
