import glob
import hashlib
import os
import shutil
import tarfile
from pathlib import Path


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


def sha256_of_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def compute_copy_file_hashes(context_dir, src_pattern):
    src_glob = os.path.join(context_dir, src_pattern)
    matches = sorted(glob.glob(src_glob, recursive=True))
    if not matches:
        raise FileNotFoundError(f"COPY source does not exist: {src_pattern}")

    file_hashes = {}
    for src in matches:
        sp = Path(src)
        if sp.is_file():
            file_hashes[str(sp.resolve())] = sha256_of_file(sp)
        else:
            for p in sp.rglob("*"):
                if p.is_file():
                    file_hashes[str(p.resolve())] = sha256_of_file(p)
    return file_hashes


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
            target_root = root_dir / (dest_abs / src_p.name if dest_is_dir else dest_abs).relative_to("/")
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
