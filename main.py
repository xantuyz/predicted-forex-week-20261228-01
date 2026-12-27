#!/usr/bin/env python3
"""Sandbox entrypoint: copy PREDICTED.json to the output directory.

The grader runs this twice with no network and no secrets and expects
byte-identical output, so the copy is verbatim and nothing else is
written.  The live trading itself happens in bot.py, run by the
entrant against predicted.gg across the five forex trading days.
"""
import os
import sys


def source_path():
    candidates = [
        "/bot/PREDICTED.json",
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "PREDICTED.json"),
        os.path.join(os.getcwd(), "PREDICTED.json"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    raise FileNotFoundError("PREDICTED.json not found next to the entry")


def output_path():
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or (
        sys.argv[1] if len(sys.argv) > 1 else "/output")
    os.makedirs(out_dir, exist_ok=True)
    return os.path.join(out_dir, "PREDICTED.json")


def main():
    src = source_path()
    with open(src, "rb") as fh:
        payload = fh.read()
    if not payload.strip().startswith(b"{"):
        raise ValueError("PREDICTED.json is not a JSON object")
    dst = output_path()
    with open(dst, "wb") as fh:
        fh.write(payload)
    print(f"copied {len(payload)} bytes to {dst}")


if __name__ == "__main__":
    main()
