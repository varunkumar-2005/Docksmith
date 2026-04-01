import os
import shlex
import subprocess
import sys


def run_isolated(root_dir, command, env, workdir):
    if sys.platform != "linux":
        raise RuntimeError("Isolation is only supported on Linux for docksmith run.")

    if not command:
        raise ValueError("No command specified for RUN")

    target_workdir = workdir or "/"
    inner_wd = target_workdir if target_workdir.startswith("/") else "/" + target_workdir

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
