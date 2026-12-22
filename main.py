#!/usr/bin/env python3
"""Sandbox entrypoint for the predicted-crypto-race-01 entry.

The grader runs this file inside a sandbox where the bound receipt is
mounted at /bot/PREDICTED.json (falling back to ./PREDICTED.json next
to this file when run locally).  The receipt is copied verbatim to
/output/PREDICTED.json (falling back to ./output/PREDICTED.json when
/output does not exist) so the checker can verify the bind-by-receipt
link between this repo commit and the predicted.gg paper account.

The output file is written directly with open() and chmodded 0o644 so
a grader running under a different uid can read it.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def find_receipt():
    here = os.path.dirname(os.path.abspath(__file__))
    for candidate in ("/bot/PREDICTED.json",
                      os.path.join(here, "PREDICTED.json")):
        if os.path.isfile(candidate):
            return candidate
    return None


def output_path():
    if os.path.isdir("/output"):
        return "/output/PREDICTED.json"
    here = os.path.dirname(os.path.abspath(__file__))
    out_dir = os.path.join(here, "output")
    os.makedirs(out_dir, exist_ok=True)
    return os.path.join(out_dir, "PREDICTED.json")


def main():
    src = find_receipt()
    if src is None:
        print("PREDICTED.json receipt not found "
              "(looked in /bot and next to main.py)", file=sys.stderr)
        return 1
    with open(src, "rb") as fh:
        payload = fh.read()
    dst = output_path()
    with open(dst, "wb") as fh:
        fh.write(payload)
    os.chmod(dst, 0o644)
    print("wrote %s (%d bytes) from %s" % (dst, len(payload), src))
    return 0


if __name__ == "__main__":
    sys.exit(main())
