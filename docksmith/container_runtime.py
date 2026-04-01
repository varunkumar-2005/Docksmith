import os
import shlex
import shutil
import tarfile
import tempfile
from pathlib import Path

from .image_store import load_manifest, parse_name_tag
from .isolation import run_isolated
from .state import LAYERS_DIR


def assemble_root(layers):
    workdir = Path(tempfile.mkdtemp(prefix="docksmith-root-"))
    for ld in layers:
        layer_path = LAYERS_DIR / ld
        if not layer_path.exists():
            raise RuntimeError(f"layer {ld} is missing (needed by image)")
        with tarfile.open(layer_path, "r") as tar:
            tar.extractall(path=workdir)
    return workdir


def capture_fs_snapshot(root):
    snapshot = {}
    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        for name in sorted(dirnames + filenames):
            p = Path(dirpath) / name
            rel = Path(p).relative_to(root)
            if str(rel).startswith("proc") or str(rel).startswith("sys") or str(rel).startswith("dev"):
                continue
            try:
                if p.is_symlink():
                    snapshot[str(rel)] = ("symlink", os.readlink(p))
                elif p.is_file():
                    snapshot[str(rel)] = ("file", None, p.stat().st_mode, p.stat().st_size)
                elif p.is_dir():
                    snapshot[str(rel)] = ("dir",)
            except FileNotFoundError:
                continue
    return snapshot


def diff_snapshots(before, after):
    changed = []
    for path, info in after.items():
        if path not in before or before[path] != info:
            changed.append(path)
    return sorted(changed)


def run_container(name_tag, env_overrides, cmd_override):
    name, tag = parse_name_tag(name_tag)
    manifest = load_manifest(name, tag)
    if not manifest:
        raise FileNotFoundError(f"image not found: {name_tag}")

    layers = [l["digest"].replace("sha256:", "") for l in manifest.get("layers", [])]
    root = assemble_root(layers)
    try:
        config = manifest.get("config", {})
        env = {kv.split("=", 1)[0]: kv.split("=", 1)[1] for kv in config.get("Env", []) if "=" in kv}
        env.update(env_overrides or {})

        workdir = config.get("WorkingDir") or "/"
        if not workdir.startswith("/"):
            workdir = "/" + workdir

        if cmd_override:
            command = " ".join((cmd_override))
        else:
            cmd = config.get("Cmd")
            if not cmd:
                raise RuntimeError("No command specified and image has no CMD")
            command = " ".join(shlex.quote(c) for c in cmd)

        ret = run_isolated(root, command, env, workdir)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print(f"Container exited with code {ret}")
    return ret
