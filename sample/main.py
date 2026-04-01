#!/usr/bin/env python3
import os

def main():
    greeting = os.getenv("GREETING", "Hello")
    print(f"{greeting} from Docksmith sample app")

if __name__ == "__main__":
    main()
