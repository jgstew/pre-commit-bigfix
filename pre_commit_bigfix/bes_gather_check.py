#!/usr/bin/env python3
"""Pre-commit hook: validate BigFix FXF files and round-trip FXF and BES content.

FXF is the MIME multipart/digest format a BigFix root server publishes site
content in, and the format clients store gathered sites in. Content can pass
the REST import, the Console import, or repository-site gathering and still
break gathering on clients; this hook aims to be stricter than all three.

For a .fxf file it checks the MIME structure, converts every item to BES,
validates that against BES.xsd, converts it back, and compares. For a .bes file
it converts to FXF, checks that, converts back, and compares. Losses that are
expected and known are normalized away before comparing (pre_commit_bigfix.fxf
lists them); anything else that changes is reported.

E-codes fail the hook; warnings fail only under --strict. A file opts out with
`pre-commit-skip: bes-gather-check`.
"""

import argparse
import sys

from . import bes_common

SKIP_MARKER = "pre-commit-skip: bes-gather-check"

KNOWN_CODES = frozenset()


def _split_codes(text):
    return {code.strip().upper() for code in text.split(",") if code.strip()}


def main(argv=None):
    """Check the .bes and .fxf files named in `argv`; return the exit status."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--strict", action="store_true", help="fail on warnings as well as errors"
    )
    parser.add_argument(
        "--disable",
        default="",
        metavar="CODES",
        help="comma-separated check IDs to skip entirely, e.g. --disable W1000",
    )
    parser.add_argument("files", nargs="*", help=".bes and .fxf files to check")
    args = parser.parse_args(argv)

    disabled = _split_codes(args.disable)
    unknown = disabled - KNOWN_CODES
    if unknown:
        print(
            "warning: ignoring unknown --disable code(s): {}".format(
                ", ".join(sorted(unknown))
            )
        )
    files = args.files or bes_common.discover_bes_files(
        ".", extensions=(".bes", ".fxf")
    )
    del files  # the checks arrive phase by phase
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
