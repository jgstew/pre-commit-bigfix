#!/usr/bin/env python3
"""Pre-commit hook: lint the relevance inside BES files.

Every other hook in this repo treats relevance as opaque -- `{...}` is a lexer
state mechanically identical to a string literal, and the most any check proves
about a condition is that it starts with a brace. This hook is where that stops:
it hands each relevance statement to `bigfix-relevance-analyzer`, which parses
it, binds `it`, resolves every inspector against the dumps, type-checks the
result, and scores what it costs to evaluate.

Every relevance site the analyzer's extractor recognizes is checked -- <Relevance>
bodies, <SuccessCriteria Option="CustomRelevance"> bodies, Analysis <Property>
bodies, and the `{...}` substitutions inside <ActionScript> -- so a defect in a
substitution is reported at the line it lives on, not at the top of the file.

Checks:
    E600  the statement could not be parsed
    E601  the statement contains text that could not be lexed
    E602  `it` is used where there is no context to bind it to
    E603  the type checker reported a problem beyond an unbound `it`
    E604  the complexity score is above the ceiling (raise with --max-score)
    E605  the evaluation cost is above the ceiling (raise with
          --max-evaluation-cost)
    E606  a directory tree was deeper than the walk's limit, so it was not
          fully scanned. Only reachable when auto-discovering -- pre-commit
          always passes filenames
    E607  a path given to the linter does not exist, could not be read, or
          is not a file type the analyzer's extractor recognizes (under
          pre-commit the hook's `files:` pattern keeps those away)
    E608  the value does not fit the kind of site it was extracted from -- a
          non-boolean <Relevance>, or an `if`/`elseif`/`continue if`
          condition that is not a boolean or string
    E609  inspectors exclusive to client relevance and to session relevance in
          one statement, which no engine can answer
    E610  an ActionScript command word used as a relevance name -- usually an
          ActionScript line pasted or doubled into relevance
    E611  a plural operand where the engine requires a single value, which it
          refuses before evaluating anything. Split out of E603; where the
          analyzer can work out `unique value of` or the singular spelling of
          an aggregate, it is printed as a suggested fix
    E612  an ActionScript `{` with anything after it on its line and no `}` to
          close it there, which fails the action
    E613  a `<?Relevance` with no closing `?>`, so its relevance was not linted
    E614  a BES file that is not well-formed XML, so nothing in it was linted.
          Off by default -- bes-schema-validate owns file validity -- and
          switched back on with --enable E614
    E615  an --auto-fix was not written, because it would turn a BES.xsd-valid
          file invalid; fix by hand, or --disable E615 to write it anyway
    W600  a name no inspector dump defines. A warning rather than an error
          because a repo running a newer client than the analyzer's snapshot
          legitimately uses names it has never heard of
    W601  a property written singular over an object that may be plural.
          Disabled by default: it fires ~6 times per file across real content,
          which drowns everything else. Enable it deliberately with
          --enable W601
    W602  a singular spelling mid-chain -- under a `whose` filter, or where a
          plural is built from it -- where the plural reads safer
    W603  two version-looking strings compared as strings, not as versions
    W604  a version comparison that truncates to the shorter operand's
          components
    W605  an ordinary ActionScript `{...}` substitution (in a `run`, `wait`,
          `parameter`, ...) whose value is an opaque object with no text form
          -- a `bes *`, `dmi *`, `smbios *`, `xml dom *`, `active directory *`
          or `sqlite *` object, or a bare `registry`, `process`, `wmi
          object`, ... -- so there is nothing to embed in the command line.
          A warning rather than an E608 error because which types cannot
          render is the analyzer's curated inference, not a confirmed engine
          fact
    W606  an ordinary ActionScript `{...}` substitution whose value may be
          more than one value. The client joins a plural with no separator,
          so the action runs but probably not as meant; use
          `concatenation "<sep>" of (...)` or a tighter filter
    W607  a relevance-tagged markdown code fence that is never closed, so its
          relevance was not linted (markdown only; never from a BES file)
    E699  an analyzer error rule this hook has no code for (the installed
          analyzer is newer than this release); the analyzer's own rule name
          is still printed at the end of the line
    W699  the same, for an analyzer warning rule. --disable E699/W699 drops
          them until a release maps the rule

E-codes fail the hook; warnings fail only under --strict.

Unparsable XML is skipped, not reported (E614 is off by default) --
bes-schema-validate owns file validity, and this hook must not duplicate its
findings. That does mean a
truncated file passes here: a clean run says the relevance the extractor could
see is sound, not that the file parses.

A file opts out of every check here with `pre-commit-skip: bes-relevance-lint`
anywhere in it, the same marker the sibling hooks honor. There is no per-rule
marker: --disable takes the code repo-wide, and a single file that legitimately
needs relevance this complex is what --max-score is for.

Where the analyzer can work out a safe rewrite of a statement (the singular
spellings behind W602, and the `unique value of` / singular-aggregate rewrites
behind E611), the fixed statement is printed once under that statement's first
finding as `suggested fix: ...`. Everything else needs a human to decide what
the relevance was meant to say.

--auto-fix=yes writes those fixes in place. It defaults to no in every mode,
files given or auto-discovering -- unlike the sibling hooks, because a
relevance fix changes what a statement says, not just how it is formatted, so
a repo opts in with `args: [--auto-fix=yes]`. The analyzer plans each file
(plan_fix): every fix is written as the smallest edit that makes it, and
one it cannot prove safe -- one that would add a finding, or one under a rule
--disable turned off -- is refused, site by site, so a file can come back
partly fixed. The plan is written (write_fix) unless it would turn a
BES.xsd-valid file invalid, which is reported as E615 with the original
findings; a file no schema applies to (.rel, .bsr, ...) is written unchecked.
Each written edit prints `path:line: [CODE] auto-fixed: old -> new (rule)`; a
fix not written keeps its `suggested fix:` line, with `(not auto-fixed:
<reason>)`. An auto-fixed file fails the hook so the change is reviewed and
re-staged.

Usage:
    bes-relevance-lint [--strict] [--auto-fix=yes|no] [--disable E604]
                       [--enable W601] [FILES...]

Exit status:
    0  no E-code findings and nothing auto-fixed (and, without --strict, no
       warnings either), or the interpreter is older than 3.11, where the
       analyzer cannot be installed and the hook skips with a notice rather
       than failing a build that has no way to go green
    1  an E-code fired, a file was auto-fixed, a warning fired under
       --strict, or the analyzer is missing on a 3.11+ interpreter, where it
       should have been installed
"""

import argparse
import itertools
import re
import sys

from pre_commit_bigfix import bes_common

try:
    from bigfix_relevance_analyzer import (
        LintConfig,
        Severity,
        lint_directory,
        lint_paths,
        plan_fix,
        write_fix,
    )

    IMPORT_ERROR = None
except ImportError as exc:  # pragma: no cover - exercised only on an old Python
    LintConfig = lint_directory = lint_paths = Severity = None
    plan_fix = write_fix = None
    IMPORT_ERROR = exc

__all__ = ["main"]

# Every rule the analyzer can report, mapped to this repo's code vocabulary.
# Two spellings exist because a repo configures hooks by E-code (--disable E604,
# same as every sibling hook) while the analyzer names its rules in prose; the
# analyzer's own name is printed in the message tail so either one greps to the
# same line.
#
# tests/test_bes_relevance_lint.py fails if a key of the analyzer's RULES is
# missing here -- that is what turns "the library added a rule" from a silent
# dropped finding into a red build.
CODES = {
    "parse-error": "E600",
    "error-token": "E601",
    "unbound-it": "E602",
    "type-error": "E603",
    "complexity": "E604",
    "evaluation-cost": "E605",
    "max-depth-exceeded": "E606",
    "file-error": "E607",
    "site-type-mismatch": "E608",
    "mixed-dialect": "E609",
    "actionscript-keyword": "E610",
    "singular-required": "E611",
    "unterminated-substitution": "E612",
    "unterminated-processing-instruction": "E613",
    "xml-parse-error": "E614",
    "unknown-inspector": "W600",
    "non-unique-risk": "W601",
    "plural-preferred": "W602",
    "version-like-string-compare": "W603",
    "version-truncating-compare": "W604",
    "non-renderable-substitution": "W605",
    "plural-substitution": "W606",
    "unterminated-code-fence": "W607",
}

# What a rule CODES does not name is reported under, by its severity: a newer
# analyzer than this hook was released against can report one.
# test_every_analyzer_rule_is_mapped keeps that out of this repo's releases;
# downstream it is still printed (with the analyzer's own name in the tail)
# rather than crashing the hook partway through a batch. (#59)
UNKNOWN_ERROR_CODE = "E699"
UNKNOWN_WARNING_CODE = "W699"


def _code(rule, severity=None):
    """The E-/W-code to print for analyzer `rule`, with a fallback for a rule
    CODES does not name: W699 for a warning, else E699.
    """
    if rule in CODES:
        return CODES[rule]
    if severity is Severity.WARNING:
        return UNKNOWN_WARNING_CODE
    return UNKNOWN_ERROR_CODE


# The hook's own code, not an analyzer rule: an --auto-fix the analyzer
# planned that was not written because it would turn a BES.xsd-valid file
# invalid -- the guard every rewriting sibling hook has under its own code.
GUARD_CODE = "E615"

KNOWN_CODES = frozenset(CODES.values()) | {
    GUARD_CODE,
    UNKNOWN_ERROR_CODE,
    UNKNOWN_WARNING_CODE,
}

# The reverse direction, for --disable/--enable: a repo names an E-code, the
# analyzer's LintConfig wants its own.
ANALYZER_CODES = {code: name for name, code in CODES.items()}

# Off unless a repo names them in --enable. E614 is a BES file that is not
# well-formed XML: bes-schema-validate already reports that, and this hook must
# not duplicate its findings, so unparsable XML stays skipped here. W601 fires
# ~6 times per file across real content, which drowns everything else. It is
# off here rather than as `args: [--disable, W601]` in .pre-commit-hooks.yaml
# because a repo's `args:` replaces the manifest's: one writing
# `args: [--auto-fix=yes]` would have silently switched it back on.
DEFAULT_DISABLED = frozenset({"E614", "W601"})


MIN_ANALYZER_PYTHON = (3, 11)


def _analyzer_unavailable():
    """Explain the missing analyzer and return the exit status to use.

    The two cases are not the same failure. Below 3.11 the dependency cannot
    be installed at all -- setup.cfg holds it back with an environment marker
    on purpose, because this package still supports 3.8 -- so nothing the repo
    writes in its config makes the hook run, and failing would leave it a
    permanently red build with no fix available. There the hook skips: it
    prints why and exits 0. On 3.11+ the analyzer is a hard dependency, so a
    missing one is a broken install and stays a failure.
    """
    running = f"{sys.version_info[0]}.{sys.version_info[1]}"
    if sys.version_info < MIN_ANALYZER_PYTHON:
        print(
            "bes-relevance-lint: skipped. It requires bigfix-relevance-analyzer, "
            f"which needs Python 3.11 or newer; this interpreter is {running}. "
            "To actually run this hook, point pre-commit at a 3.11+ interpreter "
            "with `default_language_version` in your .pre-commit-config.yaml. "
            f"({IMPORT_ERROR})"
        )
        return 0
    print(
        "bes-relevance-lint requires bigfix-relevance-analyzer, which is not "
        f"importable on this Python {running} interpreter even though it is new "
        "enough for it. Reinstall this package's dependencies (pip install "
        "--upgrade pre-commit-bigfix), or drop this hook from your config. "
        f"({IMPORT_ERROR})"
    )
    return 1


def _split_codes(raw):
    """Parse a comma-separated --disable/--enable value into a set of E-codes."""
    return {code.strip().upper() for code in raw.split(",") if code.strip()}


def _severities(disabled, enabled):
    """Per-code overrides for LintConfig, in the analyzer's own vocabulary."""
    severities = {}
    # GUARD_CODE is the hook's own, with no analyzer rule behind it
    for code in disabled & set(ANALYZER_CODES):
        severities[ANALYZER_CODES[code]] = Severity.IGNORE
    for code in enabled & set(ANALYZER_CODES):
        # Restore the analyzer's own default rather than forcing a severity:
        # --enable exists to undo one of this hook's DEFAULT_DISABLED, not to
        # promote a warning into an error. --strict is what does that, for
        # every warning at once.
        severities.pop(ANALYZER_CODES[code], None)
    return severities


SKIP_MARKER = "pre-commit-skip: bes-relevance-lint"


def _opted_out(path):
    """Whether this file carries the marker that skips this hook entirely.

    Read as bytes and matched against bytes: this runs before the analyzer
    touches the file, so it must not care whether the file decodes cleanly.
    An unreadable file is not opted out -- it simply yields no findings once
    the extractor reaches it.
    """
    try:
        with open(path, "rb") as handle:
            return SKIP_MARKER.encode("utf-8") in handle.read()
    except OSError:
        return False


def _drop_opted_out(findings):
    """`findings` without those from files carrying the skip marker.

    For files the analyzer found itself -- auto-discovering, or walking a
    folder named on the command line -- so the marker holds for them too.
    Each file is read once, however many findings it has.
    """
    opted_out = {}
    kept = []
    for finding in findings:
        if finding.path not in opted_out:
            opted_out[finding.path] = _opted_out(finding.path)
        if not opted_out[finding.path]:
            kept.append(finding)
    return kept


def _fix_key(path, line, original):
    """What ties a statement's findings to its fix: (path, site line, text)."""
    return (str(path), line, original)


def _report(findings, not_fixed=None):
    """Print each finding in this repo's format.

    `not_fixed` maps a statement's _fix_key to why --auto-fix did not write
    its fix, which is added to its `suggested fix:` line. Returns (errors,
    warnings).
    """
    not_fixed = not_fixed or {}
    errors = warnings = 0
    # Every fixable finding from one statement carries the same whole-statement
    # rewrite, so print it once per statement rather than once per finding.
    suggested = set()
    for finding in findings:
        code = _code(finding.code, finding.severity)
        where = f"{finding.path}:{finding.line}"
        label = "warning: " if finding.severity is Severity.WARNING else ""
        print(f"{where}: [{code}] {label}{finding.message} ({finding.code})")
        fix = getattr(finding, "autofix", None)
        if fix is not None:
            site_line = finding.site.line if finding.site is not None else None
            key = _fix_key(finding.path, site_line, fix.original)
            if key not in suggested:
                suggested.add(key)
                reason = not_fixed.get(key)
                tail = f" (not auto-fixed: {reason})" if reason else ""
                print(f"    suggested fix: {fix.fixed}{tail}")
        if finding.severity is Severity.WARNING:
            warnings += 1
        else:
            errors += 1
    return errors, warnings


_LINE_BREAK = re.compile(r"\r\n|\r|\n")


def _auto_fix(path, findings, config, guard):
    """Write the analyzer's safe fixes into one file, unless BES.xsd forbids it.

    `findings` are the file's lint findings; a file none of them offers a fix
    for is not read again. Otherwise the analyzer plans every fix (plan_fix,
    which writes nothing and refuses what is unsafe, site by site), and the
    plan is written (write_fix) unless, with `guard`, it would turn a
    schema-valid file invalid. Returns (findings, fixed, refused, not_fixed):
    the findings to report, which are the fixed file's when it was written;
    `fixed` and `refused` as (line, code, message) for bes_common.report; and
    `not_fixed`, each unwritten fix's reason by _fix_key.
    """
    if not any(getattr(finding, "autofix", None) for finding in findings):
        return findings, [], [], {}
    # An edit carries its rule but not its severity; the findings carry both.
    severity = {finding.code: finding.severity for finding in findings}
    plan = plan_fix(path, config)
    applied, unapplied, findings = plan.applied, plan.unapplied, plan.findings
    refused = []
    not_fixed = {}
    if plan.changed:
        # [] for a file no schema applies to (.rel, .bsr, ...), and for one
        # that was not schema-valid to begin with: both are written unchecked.
        errors = (
            bes_common.schema_regression(plan.original, plan.fixed, str(path))
            if guard
            else []
        )
        if errors:
            codes = ", ".join(
                sorted(
                    {
                        _code(edit.rule, severity.get(edit.rule))
                        for fix in applied
                        for edit in fix.autofix.edits
                    }
                )
            )
            refused.append(
                (
                    1,
                    GUARD_CODE,
                    (
                        f"auto-fix ({codes}) not written: it would make the file fail "
                        f"BES.xsd validation ({errors[0]}); fix by hand, or --disable "
                        f"{GUARD_CODE} to write it anyway"
                    ),
                )
            )
            for fix in applied:
                key = _fix_key(fix.path, fix.line, fix.autofix.original)
                not_fixed[key] = f"it would fail BES.xsd validation ({GUARD_CODE})"
            applied, findings = (), plan.original_findings
        else:
            result = write_fix(plan)
            applied, unapplied, findings = (
                result.applied,
                result.unapplied,
                result.findings,
            )
    for fix in unapplied:
        not_fixed.setdefault(
            _fix_key(fix.path, fix.line, fix.autofix.original), fix.reason
        )
    # One line per edit, not per statement: a statement can hold several
    # fixes, each under its own rule (a respelling and a `unique value of`).
    # Each is reported on its own line, as its finding was: a site's `line` is
    # where the statement starts, and its text keeps its line breaks.
    fixed = [
        (
            fix.line + len(_LINE_BREAK.findall(fix.autofix.original, 0, edit.start)),
            _code(edit.rule, severity.get(edit.rule)),
            (
                f"{fix.autofix.original[edit.start : edit.end]} -> {edit.replacement} "
                f"({edit.rule})"
            ),
        )
        for fix in applied
        for edit in fix.autofix.edits
    ]
    return findings, fixed, refused, not_fixed


def main(argv=None):
    """Execution starts here.

    argv defaults to None so this works both as a console_scripts entry point
    (pre-commit calls it with no arguments; argparse then reads sys.argv) and
    when called directly as `main(sys.argv[1:])`.
    """
    if IMPORT_ERROR is not None:
        return _analyzer_unavailable()

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--strict",
        action="store_true",
        help="treat warnings as failures (non-zero exit); default: advisory",
    )
    parser.add_argument(
        "--auto-fix",
        choices=["yes", "no"],
        default="no",
        help=(
            "write the analyzer's safe fixes into the files in place (default: "
            "no, in every mode -- unlike the sibling hooks, a repo opts in)"
        ),
    )
    parser.add_argument(
        "--disable",
        default="",
        metavar="CODES",
        help="comma-separated check IDs to skip entirely, e.g. --disable E604",
    )
    parser.add_argument(
        "--enable",
        default="",
        metavar="CODES",
        help=(
            "comma-separated check IDs to switch back on, undoing one this "
            "hook disables by default, e.g. --enable W601"
        ),
    )
    parser.add_argument(
        "--max-score",
        type=float,
        default=None,
        help=(
            "raise E604's complexity ceiling above the analyzer's default; "
            "content that legitimately needs to be this complex should raise "
            "this rather than disable the check"
        ),
    )
    parser.add_argument(
        "--max-evaluation-cost",
        type=float,
        default=None,
        help="raise E605's evaluation-cost ceiling above the analyzer's default",
    )
    parser.add_argument(
        "--dialect",
        choices=["client", "session"],
        default=None,
        help="force the dialect instead of trusting what extraction says",
    )
    parser.add_argument(
        "--platform",
        default=None,
        help="narrow client inspector lookups to one platform, e.g. windows",
    )
    parser.add_argument(
        "--max-depth",
        type=int,
        default=6,
        help=(
            "how many directory levels to walk when auto-discovering "
            "(no effect when files are given, which is always the case under "
            "pre-commit)"
        ),
    )
    parser.add_argument(
        "files",
        nargs="*",
        help=(
            "files to check; a named file the analyzer's extractor does not "
            "recognize is reported as E607. If omitted, the current folder and "
            "below is walked"
        ),
    )
    args = parser.parse_args(argv)

    disabled = _split_codes(args.disable)
    enabled = _split_codes(args.enable)
    unknown = (disabled | enabled) - KNOWN_CODES
    if unknown:
        print(
            "warning: ignoring unknown --disable/--enable code(s): {}".format(
                ", ".join(sorted(unknown))
            )
        )
    disabled -= unknown
    enabled -= unknown
    disabled |= DEFAULT_DISABLED - enabled

    config_kwargs = {"severities": _severities(disabled, enabled)}
    # The analyzer's ceilings are on by default and these only raise them, so a
    # None here means "keep the built-in default", not "no limit".
    if args.max_score is not None:
        config_kwargs["max_score"] = args.max_score
    if args.max_evaluation_cost is not None:
        config_kwargs["max_evaluation_cost"] = args.max_evaluation_cost
    if args.platform is not None:
        config_kwargs["platform"] = args.platform
    if args.dialect is not None:
        from bigfix_relevance_analyzer.dialect import Dialect

        config_kwargs["dialect"] = Dialect(args.dialect)

    config = LintConfig(**config_kwargs)

    # Filter after the walk rather than before it: the analyzer owns
    # discovery, and re-walking here to drop opted-out files first would mean
    # two definitions of what counts as a file to check. A named file is still
    # dropped before it is linted, which is all pre-commit ever passes.
    if args.files:
        findings = _drop_opted_out(
            lint_paths([path for path in args.files if not _opted_out(path)], config)
        )
    else:
        findings = _drop_opted_out(
            lint_directory(".", config, max_depth=args.max_depth)
        )
    # The analyzer cannot be told to skip a rule this hook has no name for, so
    # --disable E699/W699 drops those findings here instead.
    findings = [
        finding
        for finding in findings
        if finding.code in CODES
        or _code(finding.code, finding.severity) not in disabled
    ]

    if args.auto_fix != "yes":
        error_count, warning_count = _report(findings)
        fix_count = 0
    else:
        error_count = warning_count = fix_count = 0
        guard = GUARD_CODE not in disabled
        # The analyzer reports each file's findings together, in path order.
        # A path named twice comes back as two runs, or one when adjacent:
        # either way it is planned again from what is on disk, so a fix is
        # written once.
        for path, linted in itertools.groupby(findings, key=lambda f: f.path):
            reported, fixed, refused, not_fixed = _auto_fix(
                path, list(linted), config, guard
            )
            issues, _warnings, fixes = bes_common.report([(path, refused, fixed)])
            errors, warnings = _report(reported, not_fixed)
            error_count += issues + errors
            warning_count += warnings
            fix_count += fixes

    if fix_count:
        print(f"\nauto-fixed {fix_count} issue(s); review and re-stage the changes.")
    if warning_count:
        print(f"{warning_count} warning(s).")
    if error_count:
        print(f"{error_count} issue(s).")
    # E-codes and any fix always fail; warnings fail only under --strict
    return 1 if (error_count or fix_count or (warning_count and args.strict)) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
