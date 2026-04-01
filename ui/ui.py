#!/usr/bin/env python3
import os
import subprocess
import sys

MENU = '''
Docksmith UI
===========
1) Build image
2) Run image
3) List images
4) Remove image
5) Import base image
6) Bootstrap base image
7) Exit
'''


def prompt(msg):
    return input(msg).strip()


def run_cmd(args):
    proc = subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), '..', 'docksmith.py')] + args)
    return proc.returncode


def main():
    while True:
        print(MENU)
        choice = prompt('Select option: ')

        if choice == '1':
            tag = prompt('Image name:tag: ')
            ctx = prompt('Context dir (sample): ') or 'sample'
            no_cache = prompt('No cache? [y/N]: ').lower() == 'y'
            args = ['build', '-t', tag, ctx] + (['--no-cache'] if no_cache else [])
            run_cmd(args)

        elif choice == '2':
            tag = prompt('Image name:tag: ')
            overrides = prompt('CMD override (optional): ')
            environment = prompt('Env overrides KEY=VALUE (comma): ')
            args = ['run', tag]
            if environment:
                for pair in environment.split(','):
                    if '=' in pair.strip():
                        args += ['-e', pair.strip()]
            if overrides:
                args += ['--cmd'] + overrides.split()
            run_cmd(args)

        elif choice == '3':
            run_cmd(['images'])

        elif choice == '4':
            tag = prompt('Image name:tag: ')
            run_cmd(['rmi', tag])

        elif choice == '5':
            tag = prompt('Base image name:tag: ')
            tar = prompt('Path to tarball: ')
            run_cmd(['import', tag, tar])

        elif choice == '6':
            tag = prompt('Bootstrap image name:tag: ')
            run_cmd(['bootstrap', tag])

        elif choice == '7':
            print('bye')
            break

        else:
            print('Invalid choice')


if __name__ == '__main__':
    main()
