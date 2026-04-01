#!/usr/bin/env python3
from docksmith.cli import main

if __name__ == "__main__":
    main()


def image_manifest_path(name, tag):
    return IMAGES_DIR / f"{name}_{tag}.json"


def load_manifest(name, tag):
    path = image_manifest_path(name, tag)
    if not path.exists():
        return None
    return json.loads(path.read_text())


def write_manifest(manifest):
    manifest = manifest.copy()
    digest = manifest.get("digest", "")

    m = manifest.copy()
    m["digest"] = ""
    data = json.dumps(m, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    current = hashlib.sha256(data).hexdigest()
    manifest["digest"] = "sha256:" + current

    name = manifest["name"]
    tag = manifest["tag"]
    path = image_manifest_path(name, tag)
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    return manifest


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


def sha256_of_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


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


def tar_filter(tarinfo):
    tarinfo.uid = 0
    tarinfo.gid = 0
    tarinfo.uname = ""
    tarinfo.gname = ""
    tarinfo.mtime = 0
    return tarinfo


def write_tar_from_paths(root_path, rel_paths, output_path):
    with tarfile.open(output_path, "w") as tar:
        for rel in sorted(rel_paths):
            fs_path = root_path / rel
            if not fs_path.exists() and not fs_path.is_symlink():
                continue
            tar.add(fs_path, arcname=str(rel), filter=tar_filter, recursive=True)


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
                    snapshot[str(rel)] = ("file", sha256_of_file(p), p.stat().st_mode, p.stat().st_size)
                elif p.is_dir():
                    snapshot[str(rel)] = ("dir",)
            except FileNotFoundError:
                continue
    return snapshot


def diff_snapshots(before, after):
    changed = []
    for path, info in after.items():
        if path not in before:
            changed.append(path)
            continue
        if before[path] != info:
            changed.append(path)
    return sorted(changed)


def ensure_path_in_root(root, path):
    p = root / path.lstrip("/")
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def copy_sources(context_dir, root_dir, src_pattern, dest_path, workdir):
    src_glob = os.path.join(context_dir, src_pattern)
    matches = sorted(glob.glob(src_glob, recursive=True))
    if not matches:
        raise FileNotFoundError(f"COPY source does not exist: {src_pattern}")

    if Path(dest_path).is_absolute():
        dest_abs = Path(dest_path)
    else:
        base = Path(workdir.lstrip("/")) if workdir and workdir != "/" else Path("")
        dest_abs = Path("/") / base / Path(dest_path)

    dest_is_dir = dest_path.endswith("/") or len(matches) > 1
    candidate = root_dir / dest_abs.relative_to("/")
    if candidate.exists() and candidate.is_dir():
        dest_is_dir = True

    copied = set()

    def clone_file(src_file, target_file):
        target_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, target_file)
        copied.add(str(target_file.relative_to(root_dir)))

    for src in matches:
        src_p = Path(src)
        if src_p.is_dir():
            if not dest_is_dir and len(matches) == 1:
                target_root = root_dir / dest_abs.relative_to("/")
            else:
                target_root = root_dir / (dest_abs / src_p.name).relative_to("/")
            shutil.copytree(src_p, target_root, dirs_exist_ok=True)
            for file_path in target_root.rglob("*"):
                copied.add(str(file_path.relative_to(root_dir)))
            continue

        if dest_is_dir:
            target = root_dir / (dest_abs / src_p.name).relative_to("/")
        else:
            target = root_dir / dest_abs.relative_to("/")

        clone_file(src_p, target)

    return sorted(copied)


def run_isolated(root_dir, command, env, workdir):
    if sys.platform != "linux":
        raise RuntimeError("Isolation is only supported on Linux for docksmith run.")

    if not command:
        raise ValueError("No command specified for RUN")

    target_workdir = workdir or "/"
    if target_workdir.startswith("/"):
        inner_wd = target_workdir
    else:
        inner_wd = "/" + target_workdir

    shell_cmd = f"cd {shlex.quote(inner_wd)} && exec {command}"
    unshare_cmd = [
        "unshare",
        "--fork",
        "--pid",
        "--mount",
        "--uts",
        "--ipc",
        "--net",
        "--map-root-user",
        "--mount-proc",
        "--root",
        str(root_dir),
        "--",
        "/bin/sh",
        "-c",
        shell_cmd,
    ]

    merged_env = os.environ.copy()
    merged_env.update(env or {})
    result = subprocess.run(unshare_cmd, env=merged_env)
    return result.returncode


def compute_copy_file_hashes(context_dir, src_pattern):
    src_glob = os.path.join(context_dir, src_pattern)
    matches = sorted(glob.glob(src_glob, recursive=True))
    if not matches:
        raise FileNotFoundError(f"COPY source does not exist: {src_pattern}")

    file_hashes = {}
    for src in matches:
        sp = Path(src)
        if sp.is_file():
            file_hashes[str(Path(src).resolve())] = sha256_of_file(sp)
        else:
            for p in sp.rglob("*"):
                if p.is_file():
                    file_hashes[str(Path(p).resolve())] = sha256_of_file(p)
    return file_hashes


def build_image(target_name_tag, context_dir, no_cache=False):
    name, tag = parse_name_tag(target_name_tag)
    if not Path(context_dir).is_dir():
        raise FileNotFoundError(f"build context not found: {context_dir}")

    dockerfile = Path(context_dir) / "Docksmithfile"
    if not dockerfile.exists():
        raise FileNotFoundError("Docksmithfile not found in build context")

    lines = []
    with dockerfile.open() as f:
        for lineno, raw in enumerate(f, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            lines.append((lineno, line))

    loaded_name_tag = load_manifest(name, tag)
    loaded_created = None
    if loaded_name_tag:
        loaded_created = loaded_name_tag.get("created")

    state = {
        "workdir": "/",
        "env": {},
        "cmd": None,
        "base_layers": [],
        "layer_infos": [],
        "prev_layer_digest": "",
        "base_digest": "",
    }

    cache_index = load_cache_index()
    cascade_miss = False
    step = 0

    for lineno, raw in lines:
        step += 1
        parts = raw.split(None, 1)
        if not parts:
            continue
        instr = parts[0].upper()
        arg = parts[1] if len(parts) > 1 else ""

        if instr == "FROM":
            image_ref = arg.strip()
            base_name, base_tag = parse_name_tag(image_ref)
            base_manifest = load_manifest(base_name, base_tag)
            if not base_manifest:
                raise FileNotFoundError(f"FROM image not found: {image_ref} (line {lineno})")
            state["base_layers"] = [l["digest"].replace("sha256:", "") for l in base_manifest.get("layers", [])]
            state["layer_infos"] = list(base_manifest.get("layers", []))
            state["prev_layer_digest"] = base_manifest["digest"].replace("sha256:", "")
            state["base_digest"] = base_manifest["digest"].replace("sha256:", "")
            print(f"Step {step}/{len(lines)} : FROM {image_ref}")
            continue

        if state["prev_layer_digest"] == "":
            raise RuntimeError(f"No FROM instruction before {instr} (line {lineno})")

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
            try:
                config = json.loads(arg)
                if not isinstance(config, list):
                    raise ValueError()
                state["cmd"] = config
            except Exception:
                raise ValueError(f"CMD must be JSON array (line {lineno})")
            print(f"Step {step}/{len(lines)} : CMD {arg}")
            continue

        if instr not in ("COPY", "RUN"):
            raise ValueError(f"Unknown instruction '{instr}' at line {lineno}")

        if instr == "COPY" and not arg:
            raise ValueError(f"COPY requires src dest (line {lineno})")

        if instr == "RUN" and not arg:
            raise ValueError(f"RUN requires a command (line {lineno})")

        is_cache_hit = False
        cache_status = "[CACHE MISS]"

        copy_source_hashes = None
        if instr == "COPY":
            src, dst = arg.split(None, 1)
            copy_source_hashes = compute_copy_file_hashes(context_dir, src)

        key = compute_cache_key(
            state["prev_layer_digest"],
            raw,
            state["workdir"],
            state["env"],
            copy_source_hashes,
        )

        if no_cache or cascade_miss:
            pass
        else:
            if key in cache_index:
                layer_digest = cache_index[key].replace("sha256:", "")
                layer_path = LAYERS_DIR / f"{layer_digest}"
                if layer_path.exists():
                    is_cache_hit = True
                    cache_status = "[CACHE HIT]"
                    state["layer_infos"].append({
                        "digest": f"sha256:{layer_digest}",
                        "size": layer_path.stat().st_size,
                        "createdBy": raw,
                    })
                    state["prev_layer_digest"] = layer_digest
                else:
                    cascade_miss = True
                    is_cache_hit = False

        if is_cache_hit:
            print(f"Step {step}/{len(lines)} : {instr} {arg} {cache_status} 0.00s")
            continue

        cascade_miss = True
        start = time.time()
        root = assemble_root([s.replace("sha256:", "") for s in state["layer_infos"] and [l["digest"] for l in state["layer_infos"]] or state["base_layers"]])

        if state["workdir"] and state["workdir"] != "/":
            target_wd = root / state["workdir"].lstrip("/")
            target_wd.mkdir(parents=True, exist_ok=True)

        changed_paths = []
        if instr == "COPY":
            src, dst = arg.split(None, 1)
            changed_paths = copy_sources(context_dir, root, src, dst, state["workdir"])
            if not changed_paths:
                raise RuntimeError(f"COPY step produced no files at line {lineno}")
        else:  # RUN
            before = capture_fs_snapshot(root)
            ret = run_isolated(root, arg, state["env"], state["workdir"])
            if ret != 0:
                raise RuntimeError(f"RUN command exited with code {ret} at line {lineno}")
            after = capture_fs_snapshot(root)
            changed_paths = diff_snapshots(before, after)

        if not changed_paths and instr == "RUN":
            changed_paths = []

        tlayer = tempfile.NamedTemporaryFile(delete=False)
        tlayer.close()
        write_tar_from_paths(root, changed_paths, tlayer.name)
        layer_bytes = Path(tlayer.name).read_bytes()
        new_digest = hashlib.sha256(layer_bytes).hexdigest()
        layer_path = LAYERS_DIR / new_digest
        layer_path.write_bytes(layer_bytes)

        layer_entry = {
            "digest": f"sha256:{new_digest}",
            "size": layer_path.stat().st_size,
            "createdBy": raw,
        }
        state["layer_infos"].append(layer_entry)
        state["prev_layer_digest"] = new_digest
        cache_index[key] = f"sha256:{new_digest}"

        elapsed = time.time() - start
        print(f"Step {step}/{len(lines)} : {instr} {arg} {cache_status} {elapsed:.2f}s")

        shutil.rmtree(root, ignore_errors=True)

    if not state["layer_infos"]:
        raise RuntimeError("No build steps produced any layers; check Docksmithfile")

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

    if loaded_name_tag and loaded_created and not cascade_miss:
        manifest["created"] = loaded_created

    manifested = write_manifest(manifest)
    save_cache_index(cache_index)
    print(f"Successfully built {manifested['digest']} {name}:{tag}")


def list_images():
    entries = []
    for f in sorted(IMAGES_DIR.glob("*_*.json")):
        try:
            m = json.loads(f.read_text())
            entries.append((m["name"], m["tag"], m["digest"], m["created"]))
        except Exception:
            continue

    print("NAME\tTAG\tID\tCREATED")
    for (n, t, d, c) in entries:
        print(f"{n}\t{t}\t{d.replace('sha256:', '')[:12]}\t{c}")


def remove_image(name_tag):
    name, tag = parse_name_tag(name_tag)
    m = load_manifest(name, tag)
    if not m:
        raise FileNotFoundError(f"image not found: {name_tag}")
    for layer in m.get("layers", []):
        ld = layer.get("digest", "").replace("sha256:", "")
        path = LAYERS_DIR / ld
        if path.exists():
            path.unlink()
    image_manifest_path(name, tag).unlink()
    print(f"Removed image {name_tag}")


def run_container(name_tag, cmd_override, env_overrides):
    name, tag = parse_name_tag(name_tag)
    m = load_manifest(name, tag)
    if not m:
        raise FileNotFoundError(f"image not found: {name_tag}")

    layers = [l["digest"].replace("sha256:", "") for l in m.get("layers", [])]
    root = assemble_root(layers)

    config = m.get("config", {})
    env = {kv.split("=", 1)[0]: kv.split("=", 1)[1] for kv in config.get("Env", []) if "=" in kv}
    env.update(env_overrides or {})

    workdir = config.get("WorkingDir") or "/"
    if not workdir.startswith("/"):
        workdir = "/" + workdir

    if cmd_override:
        command = " ".join(shlex.quote(c) for c in cmd_override)
    else:
        cmd = config.get("Cmd")
        if not cmd:
            raise RuntimeError("No command specified and image has no CMD")
        command = " ".join(shlex.quote(c) for c in cmd)

    ret = run_isolated(root, command, env, workdir)
    shutil.rmtree(root, ignore_errors=True)
    print(f"Container exited with code {ret}")
    return ret


def import_base_image(name_tag, source_tar):
    name, tag = parse_name_tag(name_tag)
    if not Path(source_tar).exists():
        raise FileNotFoundError(f"base tar not found: {source_tar}")

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        with tarfile.open(source_tar, "r") as tar:
            tar.extractall(td_path)

        changed = [str(p.relative_to(td_path)) for p in td_path.rglob("*")]
        layer_file = LAYERS_DIR / "base_layer.tmp"
        write_tar_from_paths(td_path, sorted(changed), layer_file)
        data = layer_file.read_bytes()
        layer_digest = hashlib.sha256(data).hexdigest()
        final_layer_file = LAYERS_DIR / layer_digest
        final_layer_file.write_bytes(data)
        if layer_file.exists():
            layer_file.unlink()

    manifest = {
        "name": name,
        "tag": tag,
        "digest": "",
        "created": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "config": {"Env": [], "Cmd": ["/bin/sh"], "WorkingDir": "/"},
        "layers": [{"digest": f"sha256:{layer_digest}", "size": final_layer_file.stat().st_size, "createdBy": "IMPORT"}],
    }
    written = write_manifest(manifest)
    print(f"Imported base image {name}:{tag} with digest {written['digest']}")


def bootstrap_base_image(name_tag, include_paths=None):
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
        layer_file = LAYERS_DIR / "bootstrap_layer.tmp"
        write_tar_from_paths(td_path, sorted(changed), layer_file)
        data = layer_file.read_bytes()
        layer_digest = hashlib.sha256(data).hexdigest()
        final_layer_file = LAYERS_DIR / layer_digest
        final_layer_file.write_bytes(data)
        if layer_file.exists():
            layer_file.unlink()

    manifest = {
        "name": name,
        "tag": tag,
        "digest": "",
        "created": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "config": {"Env": [], "Cmd": ["/bin/sh"], "WorkingDir": "/"},
        "layers": [{"digest": f"sha256:{layer_digest}", "size": final_layer_file.stat().st_size, "createdBy": "BOOTSTRAP"}],
    }
    written = write_manifest(manifest)
    print(f"Bootstrapped base image {name}:{tag} with digest {written['digest']}")


def main():
    parser = argparse.ArgumentParser(prog="docksmith")
    subparsers = parser.add_subparsers(dest="command")

    b = subparsers.add_parser("build")
    b.add_argument("-t", "--tag", required=True)
    b.add_argument("context", help="build context path")
    b.add_argument("--no-cache", action="store_true")

    subparsers.add_parser("images")

    rmi = subparsers.add_parser("rmi")
    rmi.add_argument("name_tag")

    runp = subparsers.add_parser("run")
    runp.add_argument("-e", action="append", default=[], help="env override KEY=VALUE")
    runp.add_argument("name_tag")
    runp.add_argument("cmd", nargs=argparse.REMAINDER, help="override CMD")

    imp = subparsers.add_parser("import")
    imp.add_argument("name_tag")
    imp.add_argument("source_tar")

    bp = subparsers.add_parser("bootstrap")
    bp.add_argument("name_tag")
    bp.add_argument("--paths", nargs="*", default=None, help="paths to include for bootstrap base image")

    args = parser.parse_args()

    ensure_directories()

    if args.command == "build":
        build_image(args.tag, args.context, args.no_cache)
    elif args.command == "images":
        list_images()
    elif args.command == "rmi":
        remove_image(args.name_tag)
    elif args.command == "run":
        env_override_dict = {}
        for env in args.e:
            if "=" not in env:
                raise ValueError("-e requires KEY=VALUE")
            k, v = env.split("=", 1)
            env_override_dict[k] = v
        run_container(args.name_tag, args.cmd, env_override_dict)
    elif args.command == "import":
        import_base_image(args.name_tag, args.source_tar)
    elif args.command == "bootstrap":
        bootstrap_base_image(args.name_tag, args.paths)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
