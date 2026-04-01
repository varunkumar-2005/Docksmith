# Docksmith

A simplified Docker-like build/runtime system in Python.

## Structure
- `docksmith.py` CLI tool
- `~/.docksmith/` runtime state
  - `images/` manifests
  - `layers/` content-addressed tar layers
  - `cache/` build cache index
- `sample/` sample app and Docksmithfile

## Quick start

1. Ensure Linux environment (WSL2 or native Linux)
2. Install Python 3.11+ and `unshare` from util-linux
3. From repository root:

Option A: Import a base tarball:
```bash
python docksmith.py import alpine:3.18 ~/Downloads/alpine-minirootfs-3.18.0-aarch64.tar.gz
```

Option B (quick, for local Ubuntu): bootstrap from current host root with minimal paths:
```bash
python docksmith.py bootstrap alpine:3.18
```

4. Build sample app:

```bash
python docksmith.py build -t myapp:latest sample
```

5. Build again (warm cache):

```bash
python docksmith.py build -t myapp:latest sample
```

6. Run container:

```bash
python docksmith.py run myapp:latest
python docksmith.py run -e GREETING=Howdy myapp:latest
```

7. List images:

```bash
python docksmith.py images
```

8. Remove image:

```bash
python docksmith.py rmi myapp:latest
```

## Note
- `COPY`, `RUN`, `WORKDIR`, `ENV`, `CMD`, `FROM` are supported.
- Build cache credits are printed on each layer step.
- RUN uses Linux `unshare` + chroot isolation and is reused by container run.
- This implementation is sufficient for the assignment requirements.

## UI (optional)
Run interactive UI:

```bash
python ui/ui.py
```

It calls the same underlying `docksmith.py` commands and lets you operate without memorizing flags.
