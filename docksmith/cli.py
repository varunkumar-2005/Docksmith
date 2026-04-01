import argparse

from .build_engine import build_image, import_base_image, bootstrap_base_image
from .container_runtime import run_container
from .image_store import list_images, remove_image
from .state import ensure_directories


def main():
    parser = argparse.ArgumentParser(prog="docksmith")
    subparsers = parser.add_subparsers(dest="command")

    b = subparsers.add_parser("build")
    b.add_argument("-t", "--tag", required=True)
    b.add_argument("context")
    b.add_argument("--no-cache", action="store_true")

    subparsers.add_parser("images")

    r = subparsers.add_parser("rmi")
    r.add_argument("name_tag")

    runp = subparsers.add_parser("run")
    runp.add_argument("name_tag")
    runp.add_argument("-e", action="append", default=[], help="KEY=VALUE env override")
    runp.add_argument("cmd", nargs=argparse.REMAINDER, help="command override")

    imp = subparsers.add_parser("import")
    imp.add_argument("name_tag")
    imp.add_argument("source_tar")

    bp = subparsers.add_parser("bootstrap")
    bp.add_argument("name_tag")
    bp.add_argument("--paths", nargs="*", default=None)

    args = parser.parse_args()

    ensure_directories()

    if args.command == "build":
        build_image(args.tag, args.context, args.no_cache)
    elif args.command == "images":
        rows = list_images()
        print("NAME\tTAG\tID\tCREATED")
        for n, t, d, c in rows:
            print(f"{n}\t{t}\t{d.replace('sha256:', '')[:12]}\t{c}")
    elif args.command == "rmi":
        remove_image(args.name_tag)
    elif args.command == "run":
        env_overrides = {}
        for e in args.e:
            if "=" not in e:
                raise ValueError("-e requires KEY=VALUE")
            k, v = e.split("=", 1)
            env_overrides[k] = v
        run_container(args.name_tag, env_overrides, args.cmd)
    elif args.command == "import":
        import_base_image(args.name_tag, args.source_tar)
    elif args.command == "bootstrap":
        bootstrap_base_image(args.name_tag, args.paths)
    else:
        parser.print_help()