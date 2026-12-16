"""Helpers shared by the BES hooks in this package.

Each of these was once copied into several hooks and kept identical by hand.
They live here so a fix to one is a fix to all: reading a file as LF text while
remembering its line endings, writing it back the same way, finding the BES
files under a folder when no paths are given, and printing the
`path:line: [CODE] message` report the hooks share.

SchemaGuard also lives here. It is what keeps an auto-fix from turning a
schema-valid file into one that fails BES.xsd validation.
"""

import array
import bisect
import functools
import os
import re
import subprocess
import sys

# an unrendered mustache template ({{ placeholder }}) is not real content yet.
# Only an identifier-like placeholder counts: `{{` is also the ActionScript
# escape for a literal `{`, so heredoc payloads (YARA, JSON, C#) contain `{{`
# around arbitrary content and must not be mistaken for a template.
# A GUID-shaped "placeholder" is not one: `msiexec /x{{{GUID}}` escapes a
# literal `{` in front of an MSI product code.
MUSTACHE_RE = re.compile(
    r"\{\{(?!\s*[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\s*\}\})"
    r"\s*[#/^!&>]?\s*[\w.-]+\s*\}\}"
)

# a DTD, which can only come in the prolog: before it there may be only a BOM,
# whitespace, the XML declaration, comments and processing instructions. Each
# comment or PI stops at its own first `-->` / `?>` and whitespace is one
# character at a time, so the pattern cannot stretch past the prolog (to a
# plist's `<?xml ...?><!DOCTYPE plist>` inside an action) or backtrack across
# a file full of comments.
PROLOG_DOCTYPE_RE = re.compile(
    "^\ufeff?(?:\\s|<\\?(?:[^?]|\\?(?!>))*\\?>|<!--(?:[^-]|-(?!->))*-->)*(<!DOCTYPE)\\b"
)

# directories never searched by discover_bes_files (hidden ones are skipped too)
DISCOVERY_SKIP_DIRS = frozenset({"__pycache__", "node_modules"})


def run_git(cwd, *args):
    """Run git in `cwd`; return its stdout bytes, or None if it failed."""
    try:
        result = subprocess.run(
            ["git", *args], cwd=cwd, capture_output=True, check=False
        )
    except OSError:  # git not installed
        return None
    return result.stdout if result.returncode == 0 else None


def read_source(path):
    """Read `path`; return (raw bytes, text with LF line endings, was_crlf).

    The text is decoded as UTF-8 (undecodable bytes replaced) and every CRLF or
    lone CR is turned into LF, so checks need not care about line endings.
    `was_crlf` records whether the file had any CRLF, for encode() to restore.
    """
    with open(path, "rb") as handle:
        raw = handle.read()
    src = (
        raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    )
    return raw, src, b"\r\n" in raw


def encode(src, was_crlf):
    """Turn checked text back into file bytes, restoring CRLF if that is the file."""
    return (src.replace("\n", "\r\n") if was_crlf else src).encode("utf-8")


@functools.lru_cache(maxsize=4)
def _newline_offsets(src):
    """The offset of every LF in `src`, in order (cached per text).

    An array of 8-byte ints rather than a list of int objects, so a text with
    many short lines does not cost several times its own size to index.
    """
    return array.array("q", (match.start() for match in re.finditer("\n", src)))


def lineno(src, pos):
    """Return the 1-based line number of character offset `pos` in `src`.

    Hooks call this once per match, so counting LFs from the start each time
    is quadratic on a large file (a 12 MB file spent most of its time here).
    Instead the LF offsets are found once per text and bisected; a text
    changed by an auto-fix is a new string and gets its own offsets. `pos` is
    meant to be a match offset; one below 0 gives line 1 and one past the end
    the last line.
    """
    return bisect.bisect_left(_newline_offsets(src), pos) + 1


def discover_bes_files(root=".", extensions=(".bes",)):
    """Return the files under `root` ending in `extensions`, sorted.

    Hidden directories and DISCOVERY_SKIP_DIRS are pruned from the walk.
    """
    root = os.path.normpath(root)
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d
            for d in dirnames
            if not d.startswith(".") and d not in DISCOVERY_SKIP_DIRS
        ]
        for name in filenames:
            if name.endswith(extensions):
                found.append(os.path.join(dirpath, name))
    return sorted(found)


def report(results, errors_only=False):
    """Print every fix and issue in `results`; return (issues, warnings, fixes).

    `results` is a list of (path, issues, fixed) tuples, each of `issues` and
    `fixed` a list of (lineno, code, message). A code starting with W is a
    warning; any other is an error. With `errors_only`, warnings are neither
    printed nor counted.
    """
    issue_count = 0
    warning_count = 0
    fix_count = 0
    for path, issues, fixed in results:
        for line, check_id, message in fixed:
            fix_count += 1
            print(f"{path}:{line}: [{check_id}] auto-fixed: {message}")
        for line, check_id, message in issues:
            if check_id.startswith("W"):
                if errors_only:
                    continue
                warning_count += 1
                print(f"{path}:{line}: [{check_id}] warning: {message}")
            else:
                issue_count += 1
                print(f"{path}:{line}: [{check_id}] {message}")
    return issue_count, warning_count, fix_count


def _bundled_schemas(validate_bes_xml):
    """Return the schema files validate_bes_xml ships with, not cwd ones.

    Upstream's SCHEMA_FILES also holds any *.xsd in the current folder, which
    would let a repo-local Foo.xsd make <Foo> checkable, or a repo-local
    BES.xsd stand in for the real one.
    """
    return list(
        _bundled_from(
            validate_bes_xml.__file__, tuple(sorted(validate_bes_xml.SCHEMA_FILES))
        )
    )


@functools.lru_cache(maxsize=4)
def _bundled_from(module_file, schema_files):
    """Find the bundled schemas once per module and schema list (realpath is slow)."""
    bundled = os.path.join(os.path.dirname(os.path.realpath(module_file)), "schemas")
    return tuple(
        path
        for path in schema_files
        if os.path.dirname(os.path.realpath(path)) == bundled
    )


_schema_check_warned = []  # non-empty once the warning below has been printed


def _warn_schema_check_unavailable():
    """Say, once per run, that auto-fixes are written without a schema check.

    It goes to stderr so the `path:line: [CODE]` report on stdout stays clean.
    """
    if _schema_check_warned:
        return
    _schema_check_warned.append(True)
    print(
        "warning: BES.xsd schema check unavailable, so auto-fixes are written "
        'unchecked; install "validate_bes_xml>=2.4.1" to enable it',
        file=sys.stderr,
    )


def schema_errors(raw, path=None):
    """Validate BES XML bytes against the schema bes-schema-validate would pick.

    `path`, if given, is the file's name; validate_bes_xml uses it only for
    its extension (.ojo -> BESOJO.xsd, .BESDomain -> BESDomain.xsd). Returns a
    list of "Line N: message" strings, empty when valid. Returns None when no
    bundled schema applies, meaning validity is unknown. validate_bes_xml
    (and so lxml) is imported only here: importing it scans and compiles every
    schema, which only a fix that writes needs. When it is not installed (the
    stdlib-only bes-conventions-check run as a bare script, say), validity is
    unknown too: a warning says so once, and the fix is written unchecked.
    """
    try:
        import validate_bes_xml  # pylint: disable=import-outside-toplevel
    except ImportError:
        _warn_schema_check_unavailable()
        return None

    schemas = _bundled_schemas(validate_bes_xml)
    if not schemas:  # an empty list would make upstream fall back to the cwd
        return None
    result = validate_bes_xml.validate_bes(
        xml=raw, filename=path, schema_pathnames=schemas
    )
    if result:
        return []
    # compare against the value: every Status member is a non-empty str, so
    # testing `result.status` for truth would always pass.
    if result.status == "no_schema":
        return None
    # an error with no line number (an unreadable file, say) is just its message
    return [
        message if line is None else f"Line {line}: {message}"
        for line, message in result.errors
    ]


def schema_regression(original, new, path=None):
    """Return the schema errors an edit introduced, or [] if it introduced none.

    `original` and `new` are a file's bytes before and after an auto-fix. Only
    a valid-to-invalid change counts: a file that already failed validation
    is bes-schema-validate's to report, and blocking every fix to it would
    help nobody. An unknown schema (see schema_errors) also counts as none.
    """
    if new == original:
        return []
    errors = schema_errors(new, path)
    if not errors:
        return []
    return errors if schema_errors(original, path) == [] else []


class SchemaGuard:
    """Accept a file's auto-fix passes one at a time, keeping it BES.xsd-valid.

    Start it with the file's text, then hand each fix pass's result to
    apply(). A pass that would turn a schema-valid file invalid is held back:
    its fixes are dropped and one issue is recorded under `code` naming them.
    The passes before and after it still apply, so one bad fix does not cost
    the others. A file that already fails validation is never held back,
    since bes-schema-validate reports it regardless -- but once a pass makes
    it valid, the passes after that are checked like any other. Line endings
    do not affect validity, so the text is checked in whatever form it is
    given.

    Afterwards `src` is the accepted text, `fixed` the accepted fixes, and
    `refused` the issues to report.
    """

    def __init__(self, src, code, path=None, validate=True):
        self.src = src
        self.fixed = []
        self.refused = []
        self._code = code
        self._path = path
        self._validate = validate
        self._valid = None  # is the accepted text schema-valid? (checked lazily)

    def _errors(self, new_src):
        """Schema errors `new_src` would introduce over the accepted text."""
        if self._valid is None:
            self._valid = schema_errors(self.src.encode("utf-8"), self._path) == []
        if not self._valid:
            return []
        return schema_errors(new_src.encode("utf-8"), self._path) or []

    def apply(self, new_src, fixes):
        """Take one pass's rewritten text and its fixes; return True if kept."""
        if self._validate and new_src != self.src:
            errors = self._errors(new_src)
            if errors:
                codes = ", ".join(sorted({code for _line, code, _msg in fixes}))
                self.refused.append(
                    (
                        1,
                        self._code,
                        (
                            f"auto-fix ({codes or 'unreported'}) not written: it "
                            "would make the file fail BES.xsd validation "
                            f"({errors[0]}); fix by hand, or --disable "
                            f"{self._code} to write it anyway"
                        ),
                    )
                )
                return False
        if self._valid is False and new_src != self.src:
            # an invalid (or unknown) file may have just been made valid:
            # re-check before the next pass rather than wave it through
            self._valid = None
        self.src = new_src
        self.fixed += fixes
        return True
