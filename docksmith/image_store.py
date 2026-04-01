import hashlib
import json
from pathlib import Path

from .state import IMAGES_DIR


def parse_name_tag(text):
    if ":" not in text:
        raise ValueError(f"invalid name:tag format: {text}")
    name, tag = text.split(":", 1)
    if not name or not tag:
        raise ValueError(f"invalid name:tag format: {text}")
    return name, tag


def image_manifest_path(name, tag):
    return IMAGES_DIR / f"{name}_{tag}.json"


def load_manifest(name, tag):
    path = image_manifest_path(name, tag)
    if not path.exists():
        return None
    return json.loads(path.read_text())


def write_manifest(manifest):
    m = manifest.copy()
    m["digest"] = ""
    data = json.dumps(m, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    digest = hashlib.sha256(data).hexdigest()
    manifest["digest"] = "sha256:" + digest
    path = image_manifest_path(manifest["name"], manifest["tag"])
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    return manifest


def list_images():
    entries = []
    for f in sorted(IMAGES_DIR.glob("*_*.json")):
        try:
            m = json.loads(f.read_text())
            entries.append((m["name"], m["tag"], m["digest"], m["created"]))
        except Exception:
            continue
    return entries


def remove_image(name_tag):
    name, tag = parse_name_tag(name_tag)
    m = load_manifest(name, tag)
    if not m:
        raise FileNotFoundError(f"image not found: {name_tag}")
    for layer in m.get("layers", []):
        ld = layer.get("digest", "").replace("sha256:", "")
        path = Path(IMAGES_DIR.parent, "layers", ld)
        if path.exists():
            path.unlink()
    image_manifest_path(name, tag).unlink()
