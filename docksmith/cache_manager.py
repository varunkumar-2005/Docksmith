import hashlib
import json

from .state import CACHE_INDEX


def load_cache_index():
    if not CACHE_INDEX.exists():
        return {}
    return json.loads(CACHE_INDEX.read_text())


def save_cache_index(index):
    CACHE_INDEX.write_text(json.dumps(index, indent=2, sort_keys=True))


def normalize_env(env):
    if not env:
        return ""
    return "\n".join(f"{k}={env[k]}" for k in sorted(env.keys()))


def compute_cache_key(prev_digest, instr_text, workdir, env, copy_files=None):
    h = hashlib.sha256()
    h.update(prev_digest.encode())
    h.update(b"\n")
    h.update(instr_text.encode())
    h.update(b"\n")
    h.update(workdir.encode())
    h.update(b"\n")
    h.update(normalize_env(env).encode())
    h.update(b"\n")
    if copy_files:
        for p, filehash in sorted(copy_files.items()):
            h.update(p.encode())
            h.update(b"\n")
            h.update(filehash.encode())
            h.update(b"\n")
    return "sha256:" + h.hexdigest()
