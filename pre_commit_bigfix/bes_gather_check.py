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
import os
import sys

from lxml import etree

if __package__ in (None, ""):  # run directly as a script, not as a module
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pre_commit_bigfix import bes_common, fxf

SKIP_MARKER = "pre-commit-skip: bes-gather-check"

# FXF structure (E1000-E1016, W1000) and the round trip: BES that FXF cannot
# hold (E1020-E1022, W1020-W1022), BES that passes BES.xsd but that a root's
# repository-site validation rejects (E1021, E1023, E1026), BES.xsd on
# converted items (E1024), and differences the round trip makes (E1025).
ROUND_TRIP_CODES = frozenset(
    {
        *("E1020", "E1021", "E1022", "E1023", "E1024", "E1025", "E1026"),
        *("W1020", "W1021", "W1022"),
    }
)
KNOWN_CODES = frozenset(fxf.STRUCTURE_CODES) | ROUND_TRIP_CODES

_XML_PARSER = etree.XMLParser(resolve_entities=False, no_network=True)


def _split_codes(text):
    return {code.strip().upper() for code in text.split(",") if code.strip()}


def check_file(path):
    """Check one .bes or .fxf file; return (issues, skip_note).

    `issues` are (line, code, message) tuples. `skip_note` says why a file was
    not checked (unreadable, or BES that is malformed or fails BES.xsd, which
    bes-schema-validate reports), else None. A file holding SKIP_MARKER gives ([], None).
    """
    try:
        raw, src, _crlf = bes_common.read_source(path)
    except OSError as exc:
        return [], f"skipped, could not be read: {exc}"
    if SKIP_MARKER in src:
        return [], None
    if path.lower().endswith(".fxf"):
        found = fxf.validate_fxf(raw)
        # A round trip of a broken file only repeats its structure errors.
        if not any(issue.code.startswith("E") for issue in found):
            found += fxf.check_fxf_round_trip(raw)
    else:
        try:
            etree.fromstring(raw, _XML_PARSER)
        except etree.XMLSyntaxError:
            return [], "skipped, not well-formed XML (bes-schema-validate reports it)"
        # The round trip assumes valid BES: a missing ActionScript or a
        # misplaced element is bes-schema-validate's finding, not a loss.
        if bes_common.schema_errors(raw, path):
            return (
                [],
                "skipped, not valid against BES.xsd (bes-schema-validate reports it)",
            )
        found = fxf.check_bes_round_trip(raw, path)
    found.sort(key=lambda issue: (issue.line, issue.code))
    return [(issue.line, issue.code, issue.message) for issue in found], None


def check_files(paths, disabled=frozenset()):
    """Check `paths`; return bes_common.report's results list, notes printed."""
    results = []
    for path in paths:
        issues, note = check_file(path)
        if note:
            print(f"{path}: {note}")
        issues = [issue for issue in issues if issue[1] not in disabled]
        results.append((path, issues, []))
    return results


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
    results = check_files(files, disabled - unknown)
    error_count, warning_count, _fixes = bes_common.report(results)
    if warning_count:
        print(f"{warning_count} warning(s).")
    if error_count:
        print(f"{error_count} issue(s).")
    failures = error_count + (warning_count if args.strict else 0)
    return min(failures, 255)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
