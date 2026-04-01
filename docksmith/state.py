from pathlib import Path

HOME = Path.home()
DOCKSMITH_ROOT = HOME / ".docksmith"
IMAGES_DIR = DOCKSMITH_ROOT / "images"
LAYERS_DIR = DOCKSMITH_ROOT / "layers"
CACHE_DIR = DOCKSMITH_ROOT / "cache"
CACHE_INDEX = CACHE_DIR / "index.json"


def ensure_directories():
    for path in (IMAGES_DIR, LAYERS_DIR, CACHE_DIR):
        path.mkdir(parents=True, exist_ok=True)
