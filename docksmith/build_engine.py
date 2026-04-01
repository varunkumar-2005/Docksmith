import datetime
import hashlib
import json
import shutil
import tarfile
import tempfile
import time
from pathlib import Path

from .cache_manager import compute_cache_key, load_cache_index, save_cache_index
from .container_runtime import assemble_root, capture_fs_snapshot, diff_snapshots
from .image_store import load_manifest, parse_name_tag, write_manifest
from .layer_builder import compute_copy_file_hashes, copy_sources, write_tar_from_paths
from .state import LAYERS_DIR
from .isolation import run_isolated


def build_image(target_name_tag, context_dir, no_cache=False):
    name, tag = parse_name_tag(target_name_tag)
    if not Path(context_dir).is_dir():
        raise FileNotFoundError(f"build context not found: {context_dir}")

    dockerfile = Path(context_dir) / "Docksmithfile"
    if not dockerfile.exists():
        raise FileNotFoundError("Docksmithfile not found in build context")

    lines = []
    for lineno, raw in enumerate(dockerfile.read_text().splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        lines.append((lineno, line))

    old_manifest = load_manifest(name, tag)
    loaded_created = old_manifest.get("created") if old_manifest else None

    state = {
        "workdir": "/",
        "env": {},
        "cmd": None,
        "layer_infos": [],
        "prev_layer_digest": "",
    }

    cache_index = load_cache_index()
    cascade_miss = False
    step = 0

    for lineno, raw in lines:
        step += 1
        parts = raw.split(None, 1)
        instr = parts[0].upper()
        arg = parts[1] if len(parts) > 1 else ""

        if instr == "FROM":
            base_name, base_tag = parse_name_tag(arg.strip())
            base_manifest = load_manifest(base_name, base_tag)
            if not base_manifest:
                raise FileNotFoundError(f"FROM image not found: {arg} (line {lineno})")
            state["layer_infos"] = list(base_manifest.get("layers", []))
            state["prev_layer_digest"] = base_manifest["digest"].replace("sha256:", "")
            print(f"Step {step}/{len(lines)} : FROM {arg}")
            continue

        if instr == "WORKDIR":
            state["workdir"] = arg.strip()
            print(f"Step {step}/{len(lines)} : WORKDIR {state['workdir']}")
            continue

        if instr == "ENV":
            if "=" not in arg:
                raise ValueError(f"ENV must be KEY=value (line {lineno})")
            key, val = arg.split("=", 1)
            state["env"][key] = val
            print(f"Step {step}/{len(lines)} : ENV {key}={val}")
            continue

        if instr == "CMD":
            config = None
            try:
                config = json.loads(arg)
            except Exception:
                raise ValueError(f"CMD must be JSON array (line {lineno})")
            if not isinstance(config, list):
                raise ValueError(f"CMD must be JSON array (line {lineno})")
            state["cmd"] = config
            print(f"Step {step}/{len(lines)} : CMD {arg}")
            continue

        if instr not in ("COPY", "RUN"):
            raise ValueError(f"Unknown instruction '{instr}' at line {lineno}")

        if instr == "COPY":
            src, dst = arg.split(None, 1)
            copy_hashes = compute_copy_file_hashes(context_dir, src)
        else:
            copy_hashes = None

        key = compute_cache_key(
            state["prev_layer_digest"],
            raw,
            state["workdir"],
            state["env"],
            copy_hashes,
        )

        is_cache_hit = False
        cache_status = "[CACHE MISS]"

        if not no_cache and not cascade_miss and key in cache_index:
            layer_digest = cache_index[key].replace("sha256:", "")
            layer_file = LAYERS_DIR / layer_digest
            if layer_file.exists():
                is_cache_hit = True
                cache_status = "[CACHE HIT]"
                state["layer_infos"].append({
                    "digest": f"sha256:{layer_digest}",
                    "size": layer_file.stat().st_size,
                    "createdBy": raw,
                })
                state["prev_layer_digest"] = layer_digest
    
        if is_cache_hit:
            print(f"Step {step}/{len(lines)} : {instr} {arg} {cache_status} 0.00s")
            continue

        cascade_miss = True
        start_ts = time.time()

        active_layers = [l["digest"].replace("sha256:", "") for l in state["layer_infos"]]
        root = assemble_root(active_layers)

        if state["workdir"] and state["workdir"] != "/":
            (root / state["workdir"].lstrip("/")).mkdir(parents=True, exist_ok=True)

        changed_paths = []
        if instr == "COPY":
            src, dst = arg.split(None, 1)
            changed_paths = copy_sources(context_dir, root, src, dst, state["workdir"])
            if not changed_paths:
                raise RuntimeError(f"COPY produced no files (line {lineno})")
        else:  # RUN
            before = capture_fs_snapshot(root)
            rc = run_isolated(root, arg, state["env"], state["workdir"])
            if rc != 0:
                raise RuntimeError(f"RUN returned {rc} (line {lineno})")
            after = capture_fs_snapshot(root)
            changed_paths = diff_snapshots(before, after)

        tmpf = tempfile.NamedTemporaryFile(delete=False)
        tmpf.close()
        write_tar_from_paths(root, changed_paths, tmpf.name)

        with open(tmpf.name, "rb") as f:
            data = f.read()
        digest = hashlib.sha256(data).hexdigest()
        layer_path = LAYERS_DIR / digest
        layer_path.write_bytes(data)

        layer_entry = {
            "digest": f"sha256:{digest}",
            "size": layer_path.stat().st_size,
            "createdBy": raw,
        }
        state["layer_infos"].append(layer_entry)
        state["prev_layer_digest"] = digest
        cache_index[key] = f"sha256:{digest}"

        elapsed = time.time() - start_ts
        print(f"Step {step}/{len(lines)} : {instr} {arg} {cache_status} {elapsed:.2f}s")

        shutil.rmtree(root, ignore_errors=True)

    if not state["layer_infos"]:
        raise RuntimeError("No layers produced")

    manifest = {
        "name": name,
        "tag": tag,
        "digest": "",
        "created": loaded_created or datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "config": {
            "Env": [f"{k}={v}" for k, v in sorted(state["env"].items())],
            "Cmd": state["cmd"],
            "WorkingDir": state["workdir"],
        },
        "layers": state["layer_infos"],
    }

    if old_manifest and loaded_created and not cascade_miss:
        manifest["created"] = loaded_created

    final = write_manifest(manifest)
    save_cache_index(cache_index)
    print(f"Successfully built {final['digest']} {name}:{tag}")


def import_base_image(name_tag, source_tar):
    name, tag = parse_name_tag(name_tag)
    if not Path(source_tar).exists():
        raise FileNotFoundError(f"base tar not found: {source_tar}")

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        with tarfile.open(source_tar, "r") as tar:
            tar.extractall(td_path)

        changed = [str(p.relative_to(td_path)) for p in td_path.rglob("*")]
        temp_layer = LAYERS_DIR / "base_layer.tmp"
        write_tar_from_paths(td_path, sorted(changed), temp_layer)

        data = temp_layer.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        final_layer = LAYERS_DIR / digest
        final_layer.write_bytes(data)
        temp_layer.unlink()

    manifest = {
        "name": name,
        "tag": tag,
        "digest": "",
        "created": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "config": {"Env": [], "Cmd": ["/bin/sh"], "WorkingDir": "/"},
        "layers": [{"digest": f"sha256:{digest}", "size": final_layer.stat().st_size, "createdBy": "IMPORT"}],
    }
    written = write_manifest(manifest)
    print(f"Imported base image {name}:{tag} with digest {written['digest']}")


def bootstrap_base_image(name_tag, include_paths=None):
    from .image_store import parse_name_tag

    name, tag = parse_name_tag(name_tag)
    paths = include_paths or ["/bin/sh", "/usr/bin/python3", "/bin/ls", "/lib", "/usr/lib", "/etc"]
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        for p in paths:
            src = Path(p)
            if not src.exists():
                continue
            dest = td_path / p.lstrip("/")
            if src.is_dir():
                shutil.copytree(src, dest, dirs_exist_ok=True)
            elif src.is_file():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)

        changed = [str(p.relative_to(td_path)) for p in td_path.rglob("*")]
        temp_layer = LAYERS_DIR / "base_layer.tmp"
        write_tar_from_paths(td_path, sorted(changed), temp_layer)
        data = temp_layer.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        final_layer = LAYERS_DIR / digest
        final_layer.write_bytes(data)
        temp_layer.unlink()

    manifest = {
        "name": name,
        "tag": tag,
        "digest": "",
        "created": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "config": {"Env": [], "Cmd": ["/bin/sh"], "WorkingDir": "/"},
        "layers": [{"digest": f"sha256:{digest}", "size": final_layer.stat().st_size, "createdBy": "BOOTSTRAP"}],
    }
    written = write_manifest(manifest)
    print(f"Bootstrapped base image {name}:{tag} with digest {written['digest']}")
