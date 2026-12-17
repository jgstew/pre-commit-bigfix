#!/usr/bin/env python3
"""Pre-commit hook: check BigFix BES files for opinionated conventions.

This is the BES-content companion to the `bes-schema-validate` hook, which
only checks that a file is well-formed XML that satisfies the BES.xsd schema --
it says nothing about the *content* being conventional or correct. This tool
goes further, with PICKY, OPINIONATED checks (several AUTO-FIXABLE) that the XSD
cannot express.

A BES file is XML rooted at <BES> holding one or more content objects: Task,
Fixlet, Analysis, ComputerGroup, Baseline, SingleAction, ... The checks are
scoped by what actually makes sense for each: value-format checks apply wherever
the field appears; presence checks apply only to Task/Fixlet (the "publishable"
content -- Analysis and ComputerGroup legitimately have no SourceReleaseDate or
modification time).

Checks:
    E200  an <ActionScript> MIMEType is missing or not one of the allowed set
          (fixable -> a missing one is added as the default
          application/x-Fixlet-Windows-Shell, and an allowed one in the
          wrong case is respelled; any other value is left alone)
    E201  a <SourceReleaseDate> is present but not in YYYY-MM-DD format
          (fixable only when unambiguous -> a year-first `2026-7-4`,
          `2026/07/14`, `2026.07.14`, or `2026-07-14T10:20:30Z` is rewritten
          as YYYY-MM-DD; a month/day-first date is never guessed at)
    E202  an x-fixlet-modification-time value is not a valid RFC 5322 date-time
          (e.g. `Tue, 14 Jul 2026 18:32:35 +0000`, or `14 Jul 2026 18:32:35
          +0000` without the optional day-of-week) -- see "Timestamp fields"
          below for exactly what that requires (fixable when only the
          formatting is off -> day/hour zero-padded, month and weekday
          capitalized or abbreviated, a GMT/UTC/UT/Z zone or `+HH:MM` offset
          written `+0000`/`+HHMM`, and a day-of-week that is wrong for the
          date DROPPED, not recomputed; an unparsable value is left alone)
    E203  a <DownloadSize> is not empty and not 0-or-a-positive-integer (fixable
          -> 0)
    E204  a content object's <Description> still contains the boilerplate
          placeholder "enter a description of the" (case-insensitive), e.g.
          "Enter a description of the Task here." or "...of the Analysis here."
    E205  an x-fixlet-cpe23-item-name value is not a valid CPE 2.3 string
    E206  an action-ui-metadata value is not well-formed
    E207  a Description / Relevance / ActionScript entity-escapes a character
          (< > &) that requires <![CDATA[ ... ]]> instead (fixable -> unescaped
          and CDATA-wrapped)
    E208  the file is not CRLF throughout -- BES files must use CRLF line
          endings (fixable -> the whole file is normalized to CRLF)
    E209  a <CVENames> value is not a valid CVE id (e.g. CVE-2021-44228), or
          more than one <CVENames> element is present in a single content
          object -- multiple CVE ids in one <CVENames> may be separated by
          commas, semicolons, and/or whitespace, and a lone `Unspecified` is
          accepted as the "no CVEs" sentinel (fixable -> a lowercase or
          mixed-case `cve-` prefix is uppercased; several <CVENames> are NOT
          merged, and any other bad value is left alone)
    E210  two <MIMEField> entries in one content object share the same <Name>
    E211  a <Title> is a default placeholder ("Custom Fixlet"/"Custom Task"/
          "Custom Baseline"/"Custom Analysis")
    E212  a <Relevance> is the literal `true` (case-insensitive) -- it targets
          every endpoint. Comments and wrapping parentheses are ignored, and
          a top-level `true OR ...` operand counts too: it is always true,
          whatever the rest says (typically a test hack left in)
    E213  a <Relevance> is empty or whitespace only
    E214  the file has no XML declaration, or its declaration does not specify
          encoding="UTF-8" (fixable -> declaration inserted / encoding set)
    E215  an <ActionScript> has whitespace before its close tag, e.g. an
          indented `]]></ActionScript>` (CDATA body) or a bare indented
          `</ActionScript>` (non-CDATA body) -- that whitespace is inside the
          ActionScript and becomes a bogus whitespace-only last line of the
          action (fixable -> stripped to a flush `]]></ActionScript>` or
          `</ActionScript>`)
    E216  an x-fixlet-first-propagation value is not a valid RFC 5322 date-time
          -- the same rule E202 applies to x-fixlet-modification-time, applied
          to this separate field (see "Timestamp fields" below; fixable the
          same way as E202)
    E217  a <SuccessCriteria Option="CustomRelevance"> body is empty or the
          literal `false` (can never succeed), or a non-CustomRelevance
          <SuccessCriteria> has a non-empty body (silently ignored by BigFix)
    E218  two <Action ID="..."> / <DefaultAction ID="..."> in one content
          object share the same ID
    E219  an x-relevance-evaluation-period value is not a valid HH:MM:SS
          duration (matched case-insensitively; MM and SS must each be 00-59;
          fixable -> zero-padded, `6:5:0` -> `06:05:00`, when MM and SS are
          already below 60)
    E220  two <Property> entries in one <Analysis> share a Name or an ID --
          reporting cannot tell two same-named properties apart, and the API
          addresses a property by its ID
    E221  a <Description>'s <script> block uses a `// comment` style
          JavaScript comment (fixable -> rewritten as `/* comment */`). When a
          BES file is converted to FXF (the path Prop-tool / Git-based sites
          take), newlines inside the Description are collapsed onto one line;
          everything after a `//` on that collapsed line -- including real
          code that follows it -- is then silently swallowed as part of the
          comment. A `/* ... */` block comment survives the collapse. Only
          `//` outside a string/template literal, regex literal, and existing
          `/* */` block comment is flagged; a comment whose text itself
          contains `*/` cannot be wrapped in a single block comment and is
          left as an unfixed error
    E222  a group of auto-fixes was not written, because it would make a
          schema-valid file fail BES.xsd validation; the groups are all the
          per-block fixes, the trailing-whitespace strip, and the XML
          declaration, and the other groups are still written (--disable
          E222 writes it anyway)
    E223  the file declares a DTD (<!DOCTYPE ...> before the root element):
          the BigFix Console refuses to import it ("invalid document
          structure"), and BES.xsd cannot catch it, since the DTD is gone by
          the time the schema sees the document
    W200  the file is not parseable BES XML; skipped (advisory --
          bes-schema-validate is the authority on file validity)
    W201  a Task/Fixlet has no x-fixlet-modification-time MIMEField (fixable ->
          the moment the linter ran)
    W202  a Task/Fixlet has no <SourceReleaseDate> (fixable -> today)
    W203  a Task/Fixlet has DownloadSize > 0 but no download/prefetch keyword in
          any ActionScript
    W204  an <ActionScript> body is not wrapped in <![CDATA[ ... ]]> (fixable,
          but ONLY under --strict, since wrapping already-escaped content can
          change its meaning)
    W205  an <ActionScript> has more than one blank line before </ActionScript>
          (fixable -> collapsed to one)
    W206  a prefetch / "add prefetch item" line does not match the expected
          shape; a prefetch statement's sha1 is optional when it has a sha256
          (current BigFix clients accept a sha256-only statement). The URL
          scheme must be one of http/https/SWDProtocol/RedHatProtocol
          (case-insensitive) -- override with --prefetch-url-schemes
    W207  a prefetch / "add prefetch item" URL is not https
    W208  an <ActionScript> body is empty (only blank lines and //-comments)
    W209  a <Title> has leading/trailing whitespace/newlines, embedded tabs,
          or an internal run of 2+ spaces -- the last is usually where a
          substitution expanded to nothing (fixable -> trimmed, tabs replaced
          with spaces, repeated spaces collapsed to one)
    W210  a line has trailing whitespace (fixable -> stripped)
    W211  an <ActionScript> uses a dynamic `download` statement (a line whose
          first non-whitespace token is `download`); prefer a static prefetch
    W212  a <Relevance> is the literal `false` (case-insensitive) -- it never
          applies to any endpoint; likewise a top-level `false AND ...`
    W213  a <Relevance> has leading/trailing whitespace (fixable -> trimmed;
          a CDATA-wrapped Relevance is left untouched, as with Title/W209)
    W214  a <Title> contains a TODO or FIXME marker
    W215  a Task/Fixlet <Description> is empty or missing (distinct from
          E204's boilerplate-placeholder check)
    W216  a non-empty <SourceSeverity> is not one of Low/Moderate/Important/
          High/Critical (exact case) -- override with --severity-values.
          `Unspecified` (any case, or the console's bracketed
          `<Unspecified>`) carries no information (fixable -> emptied),
          unless --severity-values lists it; a value that differs from an
          allowed one only in case is fixable too (`HIGH` -> `High`)
    W217  (only with --check-filename) a file's basename does not match its
          first content object's <Title>, sanitized for filename-illegal
          characters (/, backslash, :, *, ?, ", <, >, | -> _)
    W218  a <PreLink>/<Link>/<PostLink> contains a run of 2+ spaces; the three
          are assembled into one console sentence, and the gap is almost
          always where a generator substituted an empty product name (e.g.
          "<PostLink> to deploy  v11.3.2.</PostLink>"). Not auto-fixed: the
          missing word is what needs restoring, not the space
    W219  a <SourceReleaseDate> later than the x-fixlet-modification-time:
          content cannot be released after it was last modified, so one of
          the two was likely missed in a hand edit or copied from another
          file (compared with the later of the timestamp's local and UTC
          dates, so a late-evening edit is not flagged)
    W220  a <DownloadSize> that does not match the total of the prefetches'
          sizes (the unzip.exe utility may be left out) -- a stale value,
          often copied from another fixlet. Checked only when the total is
          knowable: one action prefetches, none of its prefetches sits in an
          `if`, every size is a literal, and there is no dynamic `download`
          (fixable -> set to that total, the unzip utility left out)
    W221  a Relevance that is true *until* a client setting has value V --
          `not exists settings "N" whose ("V" = value of it) of client`, or
          `value of setting "N" of client != "V"` -- while the action sets N
          to something else, so the content stays relevant after it runs (a
          typo, or a value edited in one place only). A positive test of the
          current value, and a value set from a substitution, are not compared

Timestamp fields (E202, E216): x-fixlet-modification-time and
x-fixlet-first-propagation are both RFC 5322 date-times, e.g.
`Tue, 14 Jul 2026 18:32:35 +0000`:
  - the leading day-of-week + comma is OPTIONAL (RFC 5322 itself makes it so),
    but if present it must be the REAL day of week for the date given --
    `Fri, 06 Aug 2026 12:43:34 +0000` is rejected because 6 Aug 2026 is a
    Thursday, not a Friday
  - the day of month is exactly 2 digits (zero-padded: `06`, not `6`)
  - the month is exactly 3 letters with RFC 5322's exact capitalization
    (`Aug`, not `aug` or `AUG`)
  - the year is exactly 4 digits
  - the time is `HH:MM:SS`, each exactly 2 digits
  - a `+HHMM`/`-HHMM` UTC offset is required and must be a real one (a bare
    zone name like `GMT`/`UTC`/`Z` is not accepted, and neither is an
    out-of-range offset like `+9999` or one at/beyond 24 hours)
SourceReleaseDate (E201) is unrelated to the two above: it is a plain
YYYY-MM-DD date (e.g. `2026-07-14`), no time or timezone component at all.

The allowed <ActionScript> MIMETypes are:
    application/x-Fixlet-Windows-Shell     (the DEFAULT BigFix ActionScript type
                                            for ALL platforms -- despite the name
                                            it is not Windows-specific)
    application/x-sh                       (shell, e.g. macOS / Linux)
    application/x-AppleScript              (macOS AppleScript)
    application/x-Fixlet-Windows-PowerShell  (Windows-specific PowerShell)
    text/x-uri                             (open a URL)

E-codes are real issues and fail the hook. W-codes are advisory and do NOT fail
the hook unless --strict is given; wire the hook with `verbose: true` to surface
them. W200 is how the tool stays out of bes-schema-validate's lane: an
unparsable file is skipped, not failed, here.

--auto-fix rewrites the fixable conventions in place: an invalid/empty
DownloadSize -> 0 (E203), then a DownloadSize that disagrees with a knowable
prefetch total -> that total (W220); a missing ActionScript MIMEType -> the
default, or an allowed one's case (E200); an unambiguous year-first
SourceReleaseDate -> YYYY-MM-DD (E201); a loosely-formatted modification /
first-propagation timestamp -> RFC 5322 (E202/E216, a wrong day-of-week
dropped); a lowercase `cve-` prefix -> `CVE-` (E209); an unpadded evaluation
period -> HH:MM:SS (E219); a case-only SourceSeverity mismatch -> the allowed
spelling (W216); a missing SourceReleaseDate -> today (W202); a missing
x-fixlet-modification-time -> the moment the linter ran (W201); collapsed blank
lines before </ActionScript> (W205); a Title trimmed with tabs replaced by
spaces (W209); a Relevance trimmed of leading/trailing whitespace (W213);
trailing whitespace stripped from every line (W210); whitespace
around an ActionScript CDATA terminator stripped (E215); a missing or
non-UTF-8 XML declaration inserted / normalized (E214); a
Description/Relevance/ActionScript that entity-escapes < > & is unescaped and
CDATA-wrapped (E207); and a `// comment` in a Description <script> block
rewritten as `/* comment */` (E221, applied after E207 in the same pass so an
entity-escaped Description is unescaped first). One fix is gated behind
--strict: wrapping an otherwise-plain ActionScript body in <![CDATA[ ... ]]>
(W204). The file-level
fixers (W210 then E214) run after the per-block ones. Finally, CRLF
normalization runs LAST: whenever --auto-fix is on, the whole file is rewritten
with CRLF line endings (E208), so any fix -- and any file that was not already
all-CRLF -- ends up entirely CRLF rather than preserving a mix. --auto-fix
defaults to yes when files are given
explicitly, but to no when auto-discovering, so a bare run is read-only. An
auto-fixed file fails the hook so the change is reviewed and re-staged.

Usage:
    bes_conventions_check.py [--strict] [--errors-only] [--auto-fix=yes|no]
        [--disable E200,W201] [--check-filename]
        [--severity-values Low,Moderate,Important,High,Critical]
        [--prefetch-url-schemes http,https,RedHatProtocol,SWDProtocol]
        [file.bes ...]

--check-filename is OFF by default: it enables W217 (a file's basename must
match its first content object's Title, sanitized for filename-illegal
characters). It is opt-in because many repos deliberately version or
otherwise diverge a Title from its filename.

--severity-values overrides the vocabulary W216 accepts for a non-empty
<SourceSeverity> (default: Low, Moderate, Important, High, Critical, matched
exact-case). Pass a comma-separated list of the values
this repo considers valid, e.g. --severity-values "low,medium,high,critical";
an empty value in the list is ignored, and an empty <SourceSeverity> is always
allowed regardless of this setting.

--prefetch-url-schemes overrides the URL schemes W206 accepts in a prefetch
statement or `add prefetch item` line (default: http, https, RedHatProtocol,
SWDProtocol, matched case-insensitively). It replaces the default rather than
extending it, like --severity-values.

With no file arguments, all *.bes files in the current folder and below are
checked. --disable takes a comma-separated list of check IDs to skip entirely.
--errors-only keeps every check (and every auto-fix) running but leaves W-codes
out of the report, so only E-codes and auto-fix lines are printed; unlike
--disable it does not turn off the W-code fixers.

A file can opt out of all checks with an XML comment anywhere in it:
    <!-- pre-commit-skip: bes-conventions-check -->
or out of a single check family with the matching marker (also anywhere in the
file, e.g. in an XML comment):
    mimetype-ok             (E200)
    source-release-date-ok  (E201, W202, and W219)
    modification-time-ok     (E202 and W201)
    first-propagation-ok    (E216)
    download-size-ok        (E203, W203, and W220)
    setting-value-ok        (W221)
    description-ok          (E204)
    cpe-ok                  (E205)
    action-ui-metadata-ok   (E206)
    cdata-ok                (W204 and E207)
    cdata-close-ok          (E215 -- CDATA terminator or bare ActionScript close)
    action-blank-lines-ok   (W205)
    prefetch-ok             (W206)
    prefetch-https-ok       (W207)
    actionscript-empty-ok   (W208)
    title-ok                (E211, W209, and W214)
    relevance-ok            (E212, E213, W212, and W213)
    xml-declaration-ok      (E214)
    trailing-whitespace-ok  (W210)
    download-ok             (W211)
    cve-names-ok            (E209)
    mimefield-name-ok       (E210)
    analysis-property-ok    (E220)
    link-text-ok            (W218)
    success-criteria-ok    (E217)
    action-id-ok            (E218)
    evaluation-period-ok   (E219)
    severity-ok             (W216)
    filename-ok             (W217, only relevant with --check-filename)
    script-comment-ok       (E221)

description-ok also covers W215 (an empty/missing Task/Fixlet Description) --
it is the same marker as E204 since both describe a Description problem.

Files that look like mustache templates (containing a `{{ placeholder }}`,
e.g. the `*.bes.mustache` sources that ContentFromTemplate renders) are skipped
silently: they are not valid BES XML until rendered, and their own output is
what should be linted. Only an identifier-like placeholder counts -- `{{` is
also the ActionScript escape for a literal `{`, so a heredoc payload (YARA,
JSON, C#) containing it is real content and is still checked.

Exit codes:
    0  no E-code issues and nothing auto-fixed (and, without --strict, regardless
       of warnings)
    1  an E-code issue was found, a file was auto-fixed, or a warning was found
       while --strict is set (--errors-only suppresses the warnings, so they
       cannot fail the run even under --strict)
"""

import argparse
import functools
import json
import os
import re
import sys
from datetime import date, datetime, timezone
from xml.etree import ElementTree

if __package__ in (None, ""):  # run directly as a script, not as a module
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pre_commit_bigfix import bes_common
from pre_commit_bigfix.bes_common import MUSTACHE_RE, read_source

# the fixers' name for the shared helper
_lineno = bes_common.lineno

SKIP_MARKER = "pre-commit-skip: bes-conventions-check"

# per-check opt-out markers (matched anywhere in the file text)
MIMETYPE_MARKER = "mimetype-ok"  # E200
SOURCE_RELEASE_DATE_MARKER = "source-release-date-ok"  # E201, W202, W219
MODIFICATION_TIME_MARKER = "modification-time-ok"  # E202, W201
FIRST_PROPAGATION_MARKER = "first-propagation-ok"  # E216
DOWNLOAD_SIZE_MARKER = "download-size-ok"  # E203, W203, W220
SETTING_VALUE_MARKER = "setting-value-ok"  # W221
DESCRIPTION_MARKER = "description-ok"  # E204
CPE_MARKER = "cpe-ok"  # E205
ACTION_UI_METADATA_MARKER = "action-ui-metadata-ok"  # E206
CDATA_MARKER = "cdata-ok"  # W204
CDATA_CLOSE_MARKER = "cdata-close-ok"  # E215 (CDATA terminator or bare close)
ACTION_BLANK_LINES_MARKER = "action-blank-lines-ok"  # W205
PREFETCH_MARKER = "prefetch-ok"  # W206
PREFETCH_HTTPS_MARKER = "prefetch-https-ok"  # W207
ACTIONSCRIPT_EMPTY_MARKER = "actionscript-empty-ok"  # W208
TITLE_MARKER = "title-ok"  # E211, W209
RELEVANCE_MARKER = "relevance-ok"  # E212, E213
XML_DECL_MARKER = "xml-declaration-ok"  # E214
TRAILING_WS_MARKER = "trailing-whitespace-ok"  # W210
DOWNLOAD_MARKER = "download-ok"  # W211
CVE_NAMES_MARKER = "cve-names-ok"  # E209
MIMEFIELD_DUP_MARKER = "mimefield-name-ok"  # E210
ANALYSIS_PROPERTY_MARKER = "analysis-property-ok"  # E220
LINK_TEXT_MARKER = "link-text-ok"  # W218
SUCCESS_CRITERIA_MARKER = "success-criteria-ok"  # E217
ACTION_ID_MARKER = "action-id-ok"  # E218
EVALUATION_PERIOD_MARKER = "evaluation-period-ok"  # E219
SEVERITY_MARKER = "severity-ok"  # W216
FILENAME_MARKER = "filename-ok"  # W217 (only with --check-filename)
SCRIPT_COMMENT_MARKER = "script-comment-ok"  # E221

BES_EXTENSIONS = (".bes",)

# the ActionScript MIMETypes BigFix supports (and this repo allows). The
# "Windows-Shell" one is the platform-agnostic default despite its name; only
# "Windows-PowerShell" is genuinely Windows-only.
ALLOWED_MIMETYPES = frozenset(
    [
        "application/x-Fixlet-Windows-Shell",
        "application/x-sh",
        "application/x-AppleScript",
        "application/x-Fixlet-Windows-PowerShell",
        "text/x-uri",
    ]
)

# content objects that live directly under <BES>
CONTENT_TAGS = frozenset(
    ["Task", "Fixlet", "Analysis", "ComputerGroup", "Baseline", "SingleAction"]
)
# only these are expected to carry a SourceReleaseDate / modification time and a
# download action; the description placeholder check (E204) applies to every
# content object, since Analysis/Baseline/... carry the same boilerplate
DATED_CONTENT_TAGS = frozenset(["Task", "Fixlet"])

MODIFICATION_TIME_NAME = "x-fixlet-modification-time"
FIRST_PROPAGATION_NAME = "x-fixlet-first-propagation"
DESCRIPTION_PLACEHOLDER = "enter a description of the"

# An RFC 5322 date-time, e.g. "Tue, 14 Jul 2026 18:32:35 +0000" -- shared by
# x-fixlet-modification-time (E202) and x-fixlet-first-propagation (E216). The
# day-of-week + comma is an optional group (RFC 5322 makes it so); `rest` is
# everything after it, captured separately so _valid_timestamp() can re-parse
# just that part with strptime without re-deriving the split index.
TIMESTAMP_RE = re.compile(
    r"^(?:(?P<dow>[A-Za-z]{3}), )?"
    r"(?P<rest>\d{2} (?P<mon>[A-Za-z]{3}) \d{4} \d{2}:\d{2}:\d{2} [+-]\d{4})$"
)
# index 0 = Monday, matching datetime.weekday() -- used to cross-check a
# SUPPLIED day-of-week against the one the date actually falls on, not just
# that it is spelled like a real weekday.
WEEKDAY_ABBREVS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
WEEKDAYS = frozenset(WEEKDAY_ABBREVS)
MONTHS = frozenset(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
)

SOURCE_RELEASE_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DOWNLOAD_SIZE_RE = re.compile(r"^\d+$")

# a CPE 2.3 formatted string: cpe:2.3: then 11 colon-separated components
# (part vendor product version update edition language sw_edition target_sw
# target_hw other); colons inside a component are backslash-escaped.
CPE23_RE = re.compile(r"^cpe:2\.3:[aho*\-](:([^:\\]|\\.)+){10}$", re.IGNORECASE)

# action-ui-metadata: the JSON object BigFixSetupTemplateDictionary emits. The
# value is real JSON, so whitespace and key order carry no meaning and it is
# parsed rather than pattern-matched; only the keys and their shapes are checked.
ACTION_UI_METADATA_KEYS = frozenset(["version", "size", "icon"])
ACTION_UI_METADATA_VERSION_RE = re.compile(r"^\d+(\.\d+)*$")
# an inline data URI, e.g. data:image/png;base64,iVBORw0KGgo... -- the payload
# (usually a base64-encoded icon) is not inspected beyond being non-empty.
DATA_URI_RE = re.compile(r"^data:[\w.+-]+/[\w.+-]+(?:;[\w.+-]+)*,.+$", re.DOTALL)
# how much of an offending value to quote in a message; an action-ui-metadata
# icon is a base64 blob that would otherwise bury the rest of the report.
VALUE_QUOTE_LIMIT = 120

# a prefetch statement or an "add prefetch item" line (user-supplied shape).
# A statement's sha1 is optional -- but only when it has a sha256, current
# BigFix clients accept a sha256-only statement (bes-actionscript-validate-
# prefetch's W405 is the same judgement); a block item's sha1 is unaffected
# here, that is W402's business in the sibling hook, not a shape issue.
# The URL schemes a well-formed prefetch may use (case-insensitive, like URL
# schemes themselves); override with --prefetch-url-schemes. SWDProtocol is
# the console's own upload scheme (`SWDProtocol://127.0.0.1:52311/Uploads/...`)
# and RedHatProtocol the RHEL patching plug-in's -- both common in real
# content. http stays allowed here; W207 separately nudges it toward https.
DEFAULT_PREFETCH_URL_SCHEMES = frozenset(
    ["http", "https", "SWDProtocol", "RedHatProtocol"]
)


# compiled W206 shapes, keyed by frozenset of schemes (a plain dict rather
# than functools.cache, which needs Python 3.9+)
_PREFETCH_OK_RES = {}


def _prefetch_ok_re(schemes):
    """Compile the W206 prefetch-line shape for a frozenset of URL schemes.

    An empty set matches no URL at all (`(?!)`), rather than an empty
    alternation that would accept a scheme-less `://host/x`.
    """
    if schemes in _PREFETCH_OK_RES:
        return _PREFETCH_OK_RES[schemes]
    alternatives = "|".join(re.escape(item) for item in sorted(schemes, key=str.lower))
    scheme = f"(?i:{alternatives})" if alternatives else "(?!)"
    _PREFETCH_OK_RES[schemes] = re.compile(
        rf"(^prefetch \S+ (sha1:\S{{40}} )?size:\d+ {scheme}:\/\/\S+ sha256:\S{{64}}$"
        rf"|^\s+add prefetch item name=\S+ sha1=\S{{40}} size=\d+ url={scheme}:\/\/\S+"
        r" sha256=\S{64}$)"
    )
    return _PREFETCH_OK_RES[schemes]


DOWNLOAD_KEYWORD_RE = re.compile(r"prefetch|download|add prefetch item", re.IGNORECASE)

# a line whose first non-whitespace token is the `download` action verb (a
# dynamic download); a `download` appearing later on a line, or in a comment,
# is not matched -- only a real statement is.
DOWNLOAD_STMT_RE = re.compile(r"^[ \t]*download\b", re.IGNORECASE)
# the URL inside a prefetch / add-prefetch-item line (used to check the scheme)
PREFETCH_URL_RE = re.compile(r"\b(?:url=|https?://)", re.IGNORECASE)
PREFETCH_URL_SCHEME_RE = re.compile(r"(?:url=)?(https?)://", re.IGNORECASE)

# <Title>, <Relevance>, and <CVENames> element bodies
# a run of 2+ spaces, the visible trace of a substitution that expanded to
# nothing (e.g. "<PostLink> to deploy  v11.3.2.</PostLink>")
DOUBLE_SPACE_RE = re.compile(r"  +")
# the three action link-text elements, checked together for that same trace
LINK_TEXT_RE = re.compile(
    r"<(PreLink|Link|PostLink)>(.*?)</\1>", re.DOTALL | re.IGNORECASE
)
TITLE_TAG_RE = re.compile(r"<Title>(.*?)</Title>", re.DOTALL)
RELEVANCE_TAG_RE = re.compile(r"<Relevance>(.*?)</Relevance>", re.DOTALL)
CVENAMES_TAG_RE = re.compile(r"<CVENames>(.*?)</CVENames>", re.DOTALL)

# a single CVE identifier, e.g. CVE-2021-44228 (4-digit year, 4+ digit sequence)
CVE_RE = re.compile(r"^CVE-\d{4}-\d{4,}$")
# the sentinel BigFix content uses for "this object has no associated CVEs";
# the same word the console writes into SourceID/SourceSeverity/SANSID, so it
# is accepted as a whole CVENames value (exact case) rather than as a token --
# "CVE-2021-44228 Unspecified" is still a malformed list.
CVE_UNSPECIFIED = "Unspecified"

# the default placeholder titles the BigFix console emits for new content
DEFAULT_TITLES = frozenset(
    ["custom fixlet", "custom task", "custom baseline", "custom analysis"]
)
# a TODO/FIXME marker left in a Title, e.g. "... TODO:testing" or "... FIXME"
TODO_RE = re.compile(r"\bTODO\b|\bFIXME\b", re.IGNORECASE)

# a <SuccessCriteria Option="..."> ... </SuccessCriteria> action element; the
# body is a RelevanceString, meaningful only when Option="CustomRelevance"
SUCCESS_CRITERIA_RE = re.compile(
    r"<SuccessCriteria\b([^>]*)>(.*?)</SuccessCriteria>", re.DOTALL
)
SUCCESS_CRITERIA_OPTION_RE = re.compile(r'Option\s*=\s*"([^"]*)"')

# an <Action ID="..."> or <DefaultAction ID="..."> open tag
ACTION_ID_RE = re.compile(r'<(?:Default)?Action\s+ID\s*=\s*"([^"]*)"')

# an x-relevance-evaluation-period value: an HH:MM:SS duration (the hour
# component is a plain duration, not a clock hour, so it is not capped at 23)
EVALUATION_PERIOD_RE = re.compile(r"^\d{2,}:[0-5]\d:[0-5]\d$")

# <SourceSeverity> body
SOURCE_SEVERITY_RE = re.compile(r"<SourceSeverity>(.*?)</SourceSeverity>", re.DOTALL)
# the canonical, exact-case severity vocabulary; empty is always allowed
# "High" is here for third-party application content (Mozilla, Adobe, Zoom,
# ...), which rates that way rather than on the Microsoft patch scale.
CANONICAL_SEVERITIES = frozenset(["Low", "Moderate", "Important", "High", "Critical"])

# characters not allowed in a filename on common filesystems -- used to derive
# the expected filename stem from a content object's Title (W217)
FILENAME_ILLEGAL_RE = re.compile(r'[\\/:*?"<>|]')

# an XML declaration at the very start of the document, and its encoding value
XML_DECL_RE = re.compile("^\\ufeff?\\s*<\\?xml\\b([^>]*)\\?>")
XML_DECL_ENCODING_RE = re.compile(r'encoding\s*=\s*"([^"]*)"', re.IGNORECASE)
XML_DECL_VERSION_RE = re.compile(r'version\s*=\s*"([^"]*)"', re.IGNORECASE)
# a DTD in the prolog only (see bes_common.PROLOG_DOCTYPE_RE), so neither a
# `<!DOCTYPE html>` in a CDATA Description nor a plist's DOCTYPE in an action
# matches
DOCTYPE_RE = bes_common.PROLOG_DOCTYPE_RE
# trailing spaces/tabs at the end of any line (LF-normalized text)

# an entity reference for a character that requires CDATA (or escaping): < > &
# -- either the named entity or a decimal/hex numeric reference to it. A literal
# `>` is valid XML text and does NOT require CDATA, so it is deliberately absent.
SPECIAL_ENTITY_RE = re.compile(
    r"&(?:lt|gt|amp|#0*(?:60|62|38)|#x0*(?:3c|3e|26));", re.IGNORECASE
)
# text elements whose content should be CDATA-wrapped when it has special chars
CDATA_ELEMENT_RE = re.compile(
    r"<(Description|Relevance|ActionScript)\b[^>]*>(.*?)</\1>", re.DOTALL
)
# a real child element open tag (distinguishes an action <Description>, whose
# body is <PreLink>/<Link>/<PostLink> markup, from an entity-escaped text body)
CHILD_ELEMENT_RE = re.compile(r"<[A-Za-z]")

# a <Description> element (content-object or action), used to scope E221 to
# Description bodies only -- Relevance/ActionScript are not scanned for it
DESCRIPTION_ELEMENT_RE = re.compile(
    r"<Description\b[^>]*>(.*?)</Description>", re.DOTALL
)
# a <script> block within a (possibly CDATA-wrapped, possibly entity-escaped)
# Description body
SCRIPT_BLOCK_RE = re.compile(
    r"<script\b[^>]*>(.*?)</script>", re.IGNORECASE | re.DOTALL
)
SCRIPT_OPEN_RE = re.compile(r"<script\b", re.IGNORECASE)

ACTIONSCRIPT_OPEN_RE = re.compile(r"<ActionScript\b([^>]*)>")
ACTIONSCRIPT_FULL_RE = re.compile(
    r"<ActionScript\b([^>]*)>(.*?)</ActionScript>", re.DOTALL
)
MIMETYPE_ATTR_RE = re.compile(r'MIMEType\s*=\s*"([^"]*)"')
SRD_RE = re.compile(r"<SourceReleaseDate>(.*?)</SourceReleaseDate>", re.DOTALL)
DOWNLOAD_SIZE_TAG_RE = re.compile(r"<DownloadSize>(.*?)</DownloadSize>", re.DOTALL)
MODTIME_VALUE_RE = re.compile(
    r"<Name>\s*"
    + re.escape(MODIFICATION_TIME_NAME)
    + r"\s*</Name>\s*<Value>(.*?)</Value>",
    re.DOTALL,
)
FIRST_PROP_VALUE_RE = re.compile(
    r"<Name>\s*"
    + re.escape(FIRST_PROPAGATION_NAME)
    + r"\s*</Name>\s*<Value>(.*?)</Value>",
    re.DOTALL,
)
# an Analysis <Property>, with its Name and (optional) ID attributes; the two
# may appear in either order, so ID is looked for across the whole tag
ANALYSIS_PROPERTY_RE = re.compile(
    r'<Property\b[^>]*?\bName="([^"]*)"(?:[^>]*?\bID="([^"]*)")?[^>]*>',
    re.IGNORECASE,
)
NAMED_MIMEFIELD_RE = re.compile(
    r"<Name>\s*([^<]*?)\s*</Name>\s*<Value>(.*?)</Value>", re.DOTALL
)
CONTENT_OPEN_RE = re.compile(r"<(" + "|".join(sorted(CONTENT_TAGS)) + r")\b")
CONTENT_BLOCK_RE = re.compile(r"(<(Task|Fixlet)\b[^>]*>)(.*?)(</\2>)", re.DOTALL)
# a whole content object (open tag through matching close), used to split a <BES>
# into the independent entities it contains so each is checked/fixed on its own.
CONTENT_OBJECT_SPAN_RE = re.compile(
    r"<(" + "|".join(sorted(CONTENT_TAGS)) + r")\b[^>]*>.*?</\1>", re.DOTALL
)
CDATA_RE = re.compile(r"^<!\[CDATA\[(.*)\]\]>$", re.DOTALL)
# An ActionScript close tag -- either the CDATA terminator `]]>` or, for a
# non-CDATA body, the bare close itself -- with the whitespace that may
# surround it: [ \t]*(?:\]\]>)?[ \t]*</ActionScript>. Whitespace before `]]>`
# (or before a bare close) is INSIDE the ActionScript (so it is action
# content), and whitespace after `]]>` is element text that BigFix appends to
# the same body -- either way it is a spurious whitespace-only last line of
# the action (E215). W205 is 2+ blank lines right before that:
# (\n)(?:[ \t]*\n){2,} then the close. _close_tags reads both back from each
# </ActionScript>, as searching for them along the file with those patterns
# is cubic in a run of spaces and quadratic in a run of blank lines.
ACTIONSCRIPT_CLOSE = "</ActionScript>"
CDATA_CLOSE_CANONICAL = "]]></ActionScript>"
CDATA_CLOSE_CANONICAL_PLAIN = "</ActionScript>"

# where a new SourceReleaseDate / modification-time MIMEField may be inserted so
# the result still satisfies the BES.xsd element ordering
SRD_ANCHORS = (
    "<SourceSeverity",
    "<CVENames",
    "<SANSID",
    "<MIMEField",
    "<Domain",
    "<DefaultAction",
    "<Action",
)
MODTIME_ANCHORS = ("<Domain", "<DefaultAction", "<Action", "<SingleAction")

KNOWN_CODES = frozenset(
    [
        "E200",  # ActionScript MIMEType missing / not allowed
        "E201",  # SourceReleaseDate not YYYY-MM-DD
        "E202",  # modification-time value not in expected format
        "E203",  # DownloadSize not 0-or-positive-integer
        "E204",  # Description contains the boilerplate placeholder
        "E205",  # x-fixlet-cpe23-item-name not a valid CPE 2.3 string
        "E206",  # action-ui-metadata not well-formed
        "E207",  # entity-escaped special chars where CDATA is required
        "E208",  # file is not entirely CRLF-terminated
        "E209",  # CVENames value invalid or multiple CVENames elements
        "E210",  # duplicate MIMEField Name within one content object
        "E220",  # duplicate Analysis <Property> Name or ID
        "W218",  # action link text has a run of 2+ spaces
        "W219",  # SourceReleaseDate later than x-fixlet-modification-time
        "W220",  # DownloadSize does not match the prefetches' total
        "W221",  # relevance's target setting value differs from what is set
        "E211",  # Title is a default placeholder value
        "E212",  # Relevance is the literal `true`
        "E213",  # Relevance is empty / whitespace only
        "E214",  # XML declaration missing or not encoding="UTF-8"
        "E215",  # whitespace around an ActionScript CDATA terminator
        "E216",  # x-fixlet-first-propagation value not a valid RFC 5322 date-time
        "E217",  # SuccessCriteria body/Option consistency
        "E218",  # duplicate Action ID within one content object
        "E219",  # x-relevance-evaluation-period value not a valid HH:MM:SS duration
        "E221",  # Description <script> block uses a `//` line comment
        "E222",  # auto-fix not written: it would break BES.xsd validity
        "E223",  # file declares a DTD (<!DOCTYPE ...>)
        "W200",  # not parseable BES XML; skipped
        "W201",  # Task/Fixlet missing x-fixlet-modification-time
        "W202",  # Task/Fixlet missing SourceReleaseDate
        "W203",  # DownloadSize > 0 but no download keyword in an ActionScript
        "W204",  # ActionScript body not wrapped in CDATA
        "W205",  # more than one blank line before </ActionScript>
        "W206",  # prefetch / add-prefetch-item line malformed
        "W207",  # prefetch / add-prefetch-item URL is not https
        "W208",  # ActionScript body empty (only blank lines and //-comments)
        "W209",  # Title has leading/trailing whitespace or embedded tabs
        "W210",  # a line has trailing whitespace
        "W211",  # ActionScript uses a dynamic `download` statement
        "W212",  # Relevance is the literal `false`
        "W213",  # Relevance has leading/trailing whitespace
        "W214",  # Title contains a TODO/FIXME marker
        "W215",  # Task/Fixlet Description is empty or missing
        "W216",  # SourceSeverity not in the canonical vocabulary
        "W217",  # (--check-filename only) filename does not match Title
    ]
)


def _now():
    """Return the current UTC time (isolated so tests can monkeypatch it)."""
    return datetime.now(timezone.utc)


def _today_str(now=None):
    """Return today's date as YYYY-MM-DD."""
    return (now or _now()).strftime("%Y-%m-%d")


def _modtime_str(now=None):
    """Return the current time as e.g. `Tue, 14 Jul 2026 18:32:35 +0000`."""
    return (now or _now()).strftime("%a, %d %b %Y %H:%M:%S %z")


def _is_all_crlf(raw):
    """True if the raw bytes use CRLF throughout (no lone LF and no lone CR).

    A file with no line breaks at all is trivially CRLF-consistent.
    """
    crlf = raw.count(b"\r\n")
    return raw.count(b"\n") == crlf and raw.count(b"\r") == crlf


def _to_crlf(text):
    """Return `text` with every line ending normalized to CRLF."""
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")


def _strip_cdata(text):
    """Return `text` trimmed, with a wrapping <![CDATA[ ... ]]> removed if present."""
    text = text.strip()
    match = CDATA_RE.match(text)
    return match.group(1).strip() if match else text


def _xml_unescape(text):
    """Decode XML entity references (named and numeric) to their characters.

    `&amp;` is decoded last so `&amp;lt;` becomes the literal text `&lt;`, not `<`.
    """
    text = (
        text.replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&apos;", "'")
    )
    text = re.sub(r"&#x([0-9a-fA-F]+);", lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"&#(\d+);", lambda m: chr(int(m.group(1))), text)
    return text.replace("&amp;", "&")


def _valid_source_release_date(value):
    """True if `value` is a real YYYY-MM-DD date."""
    if not SOURCE_RELEASE_DATE_RE.match(value):
        return False
    try:
        date.fromisoformat(value)  # parsed only to reject impossible dates
    except ValueError:
        return False
    return True


def _valid_timestamp(value):
    """True if `value` is a valid RFC 5322 date-time (E202 / E216)."""
    return _parse_timestamp(value) is not None


def _parse_timestamp(value):
    """Return `value` as an aware datetime if it is a valid RFC 5322 date-time.

    `Tue, 14 Jul 2026 18:32:35 +0000` and `14 Jul 2026 18:32:35 +0000` (no
    day-of-week) are both valid; `Fri, 14 Jul 2026 18:32:35 +0000` is not,
    because 14 Jul 2026 is actually a Tuesday. See the module docstring's
    "Timestamp fields" section for the full rule.
    """
    match = TIMESTAMP_RE.match(value)
    if not match:
        return None
    if match.group("mon") not in MONTHS:
        return None
    dow = match.group("dow")
    if dow is not None and dow not in WEEKDAYS:
        return None
    try:
        # Parsed from `rest` (the day-of-week, if any, already matched and
        # verified above) so a correctly-spelled but wrong-for-the-date
        # weekday can't slip past strptime, which does not check that.
        # %z also rejects a bare zone name (no "GMT"/"UTC"/"Z") and an
        # out-of-range offset (magnitude >= 24 hours), which is exactly the
        # "must represent a valid offset" requirement.
        parsed = datetime.strptime(match.group("rest"), "%d %b %Y %H:%M:%S %z")
    except ValueError:
        return None
    if dow is not None and WEEKDAY_ABBREVS[parsed.weekday()] != dow:
        return None
    return parsed


def _valid_cpe23(value):
    """True if `value` is a CPE 2.3 formatted string."""
    return bool(CPE23_RE.match(value))


def _valid_action_ui_metadata(value):
    """True if `value` is a well-formed action-ui-metadata object.

    It must be a JSON object with a dotted-numeric `version` string and a
    non-negative integer `size` (quoted or bare -- the console emits both),
    plus an optional `icon` data URI. Whitespace and key order are
    insignificant; keys outside that set are not recognised.
    """
    try:
        data = json.loads(value)
    except ValueError:
        return False
    if not isinstance(data, dict) or not ACTION_UI_METADATA_KEYS.issuperset(data):
        return False

    version = data.get("version")
    if not isinstance(version, str) or not ACTION_UI_METADATA_VERSION_RE.match(version):
        return False

    size = data.get("size")
    if isinstance(size, str):
        if not DOWNLOAD_SIZE_RE.match(size):
            return False
    elif not isinstance(size, int) or isinstance(size, bool) or size < 0:
        return False

    icon = data.get("icon")
    return icon is None or (isinstance(icon, str) and bool(DATA_URI_RE.match(icon)))


def _quote(value, limit=VALUE_QUOTE_LIMIT):
    """`value` shortened for use in a message, with an elision marker if cut."""
    value = value.strip()
    if len(value) <= limit:
        return value
    return value[:limit] + "..."


# --------------------------------------------------------------------------
# checks (each returns a list of (lineno, code, message))
# --------------------------------------------------------------------------


def check_action_mimetypes(src):
    """E200: every <ActionScript> must carry a MIMEType from the allowed set."""
    issues = []
    for match in ACTIONSCRIPT_OPEN_RE.finditer(src):
        attrs = match.group(1)
        lineno = _lineno(src, match.start())
        mime_match = MIMETYPE_ATTR_RE.search(attrs)
        if mime_match is None:
            issues.append(
                (
                    lineno,
                    "E200",
                    (
                        "ActionScript has no MIMEType; add one of "
                        f"{sorted(ALLOWED_MIMETYPES)}; add `{MIMETYPE_MARKER}` if intentional"
                    ),
                )
            )
        elif mime_match.group(1) not in ALLOWED_MIMETYPES:
            issues.append(
                (
                    lineno,
                    "E200",
                    (
                        f'ActionScript MIMEType "{mime_match.group(1)}" is not one of '
                        f"{sorted(ALLOWED_MIMETYPES)}; add `{MIMETYPE_MARKER}` if intentional"
                    ),
                )
            )
    return issues


def check_source_release_date_format(src):
    """E201: every <SourceReleaseDate> present must be YYYY-MM-DD (empty allowed)."""
    issues = []
    for match in SRD_RE.finditer(src):
        value = _strip_cdata(match.group(1))
        if value == "":
            continue
        if not _valid_source_release_date(value):
            issues.append(
                (
                    _lineno(src, match.start()),
                    "E201",
                    (
                        f'SourceReleaseDate "{value}" is not in YYYY-MM-DD format; '
                        f"add `{SOURCE_RELEASE_DATE_MARKER}` if intentional"
                    ),
                )
            )
    return issues


def check_modification_time_format(src):
    """E202: every x-fixlet-modification-time value must be a valid RFC 5322 date-
    time.
    """
    issues = []
    for match in MODTIME_VALUE_RE.finditer(src):
        value = _strip_cdata(match.group(1))
        if not _valid_timestamp(value):
            issues.append(
                (
                    _lineno(src, match.start()),
                    "E202",
                    (
                        f'x-fixlet-modification-time "{value}" is not a valid RFC 5322 '
                        "date-time (e.g. `Tue, 14 Jul 2026 18:32:35 +0000`); add "
                        f"`{MODIFICATION_TIME_MARKER}` if intentional"
                    ),
                )
            )
    return issues


def check_release_after_modification(src):
    """W219: <SourceReleaseDate> is later than x-fixlet-modification-time.

    Content cannot be released after it was last modified, so the two
    disagreeing is a sign the file was hand-edited or its metadata copied
    from another file with a field missed. Only two valid values are compared
    (malformed ones are E201/E202's). SourceReleaseDate has no time zone, so
    it is compared with the later of the modification time's local and UTC
    dates -- a late-evening timestamp is never flagged for a next-day date.
    """
    srd_match = SRD_RE.search(src)
    mod_match = MODTIME_VALUE_RE.search(src)
    if not srd_match or not mod_match:
        return []
    srd = _strip_cdata(srd_match.group(1))
    modified = _parse_timestamp(_strip_cdata(mod_match.group(1)))
    if not srd or not _valid_source_release_date(srd) or modified is None:
        return []
    latest = max(modified.date(), modified.astimezone(timezone.utc).date())
    if date.fromisoformat(srd) <= latest:
        return []
    return [
        (
            _lineno(src, srd_match.start()),
            "W219",
            (
                f"SourceReleaseDate {srd} is later than x-fixlet-modification-time "
                f"{_strip_cdata(mod_match.group(1))}; one of them was likely "
                "missed in an edit; add "
                f"`{SOURCE_RELEASE_DATE_MARKER}` if intentional"
            ),
        )
    ]


def check_first_propagation_format(src):
    """E216: every x-fixlet-first-propagation value must be a valid RFC 5322 date-
    time.
    """
    issues = []
    for match in FIRST_PROP_VALUE_RE.finditer(src):
        value = _strip_cdata(match.group(1))
        if not _valid_timestamp(value):
            issues.append(
                (
                    _lineno(src, match.start()),
                    "E216",
                    (
                        f'x-fixlet-first-propagation "{value}" is not a valid RFC 5322 '
                        "date-time (e.g. `Tue, 14 Jul 2026 18:32:35 +0000`); add "
                        f"`{FIRST_PROPAGATION_MARKER}` if intentional"
                    ),
                )
            )
    return issues


# W220: a prefetch statement / block item, its size, and if-structure lines
PREFETCH_LINE_RE = re.compile(
    r"^[ \t]*(?:prefetch\s|add\s+(?:nohash\s+)?prefetch\s+item\b)", re.IGNORECASE
)
PREFETCH_SIZE_RE = re.compile(r"\bsize[:=](\S+)", re.IGNORECASE)
PREFETCH_HASH_RE = re.compile(r"\bsha(?:1|256)[:=]([0-9A-Fa-f]+)", re.IGNORECASE)
IF_OPEN_RE = re.compile(r"^[ \t]*if\b", re.IGNORECASE)
IF_CLOSE_RE = re.compile(r"^[ \t]*endif\b", re.IGNORECASE)
# the BigFix unzip utility, which the console leaves out of DownloadSize
UNZIP_PREFETCH_RE = re.compile(r"\bunzip[\w.-]*\.exe\b", re.IGNORECASE)


def _prefetch_total(body):
    """Return (total, unzip_total) of a body's prefetch sizes, or None.

    None when the total is unknowable: no prefetch at all, a prefetch inside
    an `if` (which one runs depends on the endpoint), a size that is not a
    literal integer, or a dynamic `download` statement. A prefetch with the
    same sha1/sha256 and size as one already counted is a mirror URL for the same file and
    is not counted again.
    """
    depth, total, unzip, seen = 0, 0, 0, False
    counted = set()  # (hashes, size) already summed: a mirror URL is the same file
    for line in body.split("\n"):
        if IF_OPEN_RE.match(line):
            depth += 1
        elif IF_CLOSE_RE.match(line):
            depth = max(depth - 1, 0)
        elif DOWNLOAD_STMT_RE.match(line):
            return None
        elif PREFETCH_LINE_RE.match(line):
            size = PREFETCH_SIZE_RE.search(line)
            if depth or not size or not size.group(1).isdigit():
                return None
            seen = True
            hashes = frozenset(h.lower() for h in PREFETCH_HASH_RE.findall(line))
            key = (hashes, size.group(1))
            if hashes and key in counted:
                continue  # the same file (hashes and size) from another URL
            counted.add(key)
            total += int(size.group(1))
            if UNZIP_PREFETCH_RE.search(line):
                unzip += int(size.group(1))
    return (total, unzip) if seen else None


def check_download_size_total(src):
    """W220: <DownloadSize> does not match the prefetches' total size.

    Only when the total is knowable: exactly one action prefetches, none of
    its prefetches is conditional, and every size is a literal integer. The
    unzip.exe utility may be counted or left out (the console leaves it
    out). A stale value -- often copied from another fixlet -- shows the
    wrong download size in the console.
    """
    mismatch = _download_size_mismatch(src)
    if mismatch is None:
        return []
    size_match, declared, total, _unzip = mismatch
    return [
        (
            _lineno(src, size_match.start()),
            "W220",
            (
                f"DownloadSize {declared} does not match the prefetches' total of "
                f"{total} bytes; add `{DOWNLOAD_SIZE_MARKER}` if intentional"
            ),
        )
    ]


def _download_size_mismatch(src):
    """Return (size_match, declared, total, unzip) when W220 applies, else None.

    Shared by check_download_size_total and fix_download_size_total so the
    fixer rewrites exactly what the check reports.
    """
    size_match = DOWNLOAD_SIZE_TAG_RE.search(src)
    if not size_match:
        return None
    declared = _strip_cdata(size_match.group(1))
    if not DOWNLOAD_SIZE_RE.match(declared):
        return None  # E203's business
    totals = []
    for match in ACTIONSCRIPT_FULL_RE.finditer(src):
        body = match.group(2)
        cdata = CDATA_RE.match(body.strip())
        body = cdata.group(1) if cdata else _xml_unescape(body)
        if PREFETCH_LINE_RE.search(body) or any(
            PREFETCH_LINE_RE.match(line) for line in body.split("\n")
        ):
            totals.append(_prefetch_total(body))
    if len(totals) != 1 or totals[0] is None:
        return None
    total, unzip = totals[0]
    if int(declared) in (total, total - unzip):
        return None
    return size_match, declared, total, unzip


# W221: an action `setting "N"="V" on ...` line, and the two relevance shapes
# that mean "relevant until setting N is V"
SETTING_SET_RE = re.compile(
    r'^[ \t]*setting\s+"([^"]+)"\s*=\s*"([^"]*)"\s+on\b', re.IGNORECASE | re.MULTILINE
)
_VALUE_IT = r"value\s+of\s+it"
SETTING_UNTIL_RES = (
    re.compile(
        r'\bnot\s+exists\s+settings?\s+"([^"]+)"\s+whose\s*\(\s*'
        r'(?:"([^"]*)"\s*=\s*' + _VALUE_IT + r"|" + _VALUE_IT + r'\s*=\s*"([^"]*)")'
        r"\s*\)\s+of\s+client\b",
        re.IGNORECASE,
    ),
    re.compile(
        r'\bvalue\s+of\s+setting\s+"([^"]+)"\s+of\s+client\s*!=\s*"([^"]*)"',
        re.IGNORECASE,
    ),
    re.compile(
        r'(?<![\w"])"([^"]*)"\s*!=\s*value\s+of\s+setting\s+"([^"]+)"\s+of\s+client\b',
        re.IGNORECASE,
    ),
)


def _setting_targets(relevance):
    """Yield (setting name, value) for each "relevant until N is V" test."""
    first, second, third = SETTING_UNTIL_RES
    for match in first.finditer(relevance):
        yield match.group(1), (
            match.group(2) if match.group(2) is not None else match.group(3)
        )
    for match in second.finditer(relevance):
        yield match.group(1), match.group(2)
    for match in third.finditer(relevance):
        yield match.group(2), match.group(1)


def check_setting_value_target(src):
    """W221: the relevance waits for a setting value the action never sets.

    `not exists settings "N" whose ("V" = value of it) of client` (or
    `value of setting "N" of client != "V"`) is relevant *until* N is V, so
    the action that fixes it must set exactly V; an action setting N to
    anything else leaves the content relevant forever after it runs --
    usually a typo or a value edited in one place only. Relevance branches
    may wait for several values; it is enough that the action sets one of
    them (e.g. each under its own `if`). A positive test of
    the current value (`exists setting ... = "bad"`) is legitimate and not
    compared, nor is a value set from a `{...}` substitution.
    """
    targets = {}
    for match in RELEVANCE_TAG_RE.finditer(src):
        inner = match.group(1)
        cdata = CDATA_RE.match(inner.strip())
        relevance = cdata.group(1) if cdata else _xml_unescape(inner)
        for name, value in _setting_targets(relevance):
            entry = targets.setdefault(
                name.lower(), [name, set(), _lineno(src, match.start())]
            )
            entry[1].add(value)
    if not targets:
        return []
    set_values = {}  # lowercased name -> values the actions set
    for match in ACTIONSCRIPT_FULL_RE.finditer(src):
        body = match.group(2)
        cdata = CDATA_RE.match(body.strip())
        body = cdata.group(1) if cdata else _xml_unescape(body)
        for set_match in SETTING_SET_RE.finditer(body):
            set_values.setdefault(set_match.group(1).lower(), set()).add(
                set_match.group(2)
            )
    issues = []
    for key, (name, wanted, lineno) in targets.items():
        values = set_values.get(key)
        # set from a substitution: unknowable; any match: some branch fixes it
        if not values or any("{" in value for value in values) or values & wanted:
            continue
        issues.append(
            (
                lineno,
                "W221",
                (
                    f'Relevance is true until setting "{name}" is '
                    f'{" or ".join(sorted(repr(v) for v in wanted))}, but the '
                    f'action sets it to {" or ".join(sorted(repr(v) for v in values))}, '
                    "so the content stays relevant after it runs; add "
                    f"`{SETTING_VALUE_MARKER}` if intentional"
                ),
            )
        )
    return issues


def check_download_size_value(src):
    """E203: every <DownloadSize> present must be 0 or a positive integer."""
    issues = []
    for match in DOWNLOAD_SIZE_TAG_RE.finditer(src):
        value = _strip_cdata(match.group(1))
        if value == "" or not DOWNLOAD_SIZE_RE.match(value):
            issues.append(
                (
                    _lineno(src, match.start()),
                    "E203",
                    (
                        f'DownloadSize "{value}" is not 0 or a positive integer; '
                        f"add `{DOWNLOAD_SIZE_MARKER}` if intentional"
                    ),
                )
            )
    return issues


def check_action_ui_metadata(src):
    """E206: an action-ui-metadata value must be well-formed."""
    issues = []
    for match in NAMED_MIMEFIELD_RE.finditer(src):
        if match.group(1).strip() != "action-ui-metadata":
            continue
        raw = match.group(2)
        value = _strip_cdata(raw)
        # outside CDATA the JSON's quotes are written as `&quot;`; parse the
        # decoded text the agent actually reads (inside CDATA it is literal)
        decoded = value if CDATA_RE.match(raw.strip()) else _xml_unescape(value)
        if not _valid_action_ui_metadata(decoded):
            issues.append(
                (
                    _lineno(src, match.start()),
                    "E206",
                    (
                        f'action-ui-metadata "{_quote(value)}" is not well-formed; add '
                        f"`{ACTION_UI_METADATA_MARKER}` if intentional"
                    ),
                )
            )
    return issues


def check_cpe23(src):
    """E205: an x-fixlet-cpe23-item-name value must be a valid CPE 2.3 string."""
    issues = []
    for match in NAMED_MIMEFIELD_RE.finditer(src):
        if match.group(1).strip().lower() != "x-fixlet-cpe23-item-name":
            continue
        value = _strip_cdata(match.group(2))
        if not _valid_cpe23(value):
            issues.append(
                (
                    _lineno(src, match.start()),
                    "E205",
                    (
                        f'x-fixlet-cpe23-item-name "{value}" is not a valid CPE 2.3 '
                        f"string; add `{CPE_MARKER}` if intentional"
                    ),
                )
            )
    return issues


def check_cdata_required(src):
    """E207: a Description/Relevance/ActionScript that entity-escapes < > &.

    Such content should use <![CDATA[ ... ]]> instead. Elements already wrapped in
    CDATA are fine, and elements whose body is real child markup (an action's
    <Description> of <PreLink>/<Link>/<PostLink>) are not text bodies at all, so
    both are skipped.
    """
    issues = []
    for match in CDATA_ELEMENT_RE.finditer(src):
        tag, inner = match.group(1), match.group(2)
        if "<![CDATA[" in inner or CHILD_ELEMENT_RE.search(inner):
            continue
        if SPECIAL_ENTITY_RE.search(inner):
            issues.append(
                (
                    _lineno(src, match.start()),
                    "E207",
                    (
                        f"{tag} entity-escapes a character (< > &) that requires "
                        f"<![CDATA[ ... ]]>; add `{CDATA_MARKER}` if intentional"
                    ),
                )
            )
    return issues


def _js_line_comments(js):
    """Find `//` end-of-line comments in `js` outside strings/templates/regex
    literals/block comments; return [(start, end, body), ...].

    `start`/`end` are offsets into `js` spanning the comment from its opening
    `//` up to (not including) the line terminator or end of string; `body` is
    the text after `//` on that line. This is a lightweight tokenizer, good
    enough for typical BigFix Description scripts -- not a full ECMAScript
    parser. A `/` starts a regex literal unless the previous significant token
    was a value (an identifier/number, a closing string/template/regex, or `)`
    / `]`); this is the standard division-vs-regex heuristic and can misjudge
    a keyword-suffixed regex literal (e.g. `return /x/`) as division, which is
    not expected to appear in a BES Description script. The legacy `<!-- ... `
    / `//-->` HTML-comment-hiding idiom is recognized (a comment whose body,
    stripped, is exactly `-->`) and is not reported -- rewriting it would
    break the hiding trick, and it is boilerplate, not content.
    """
    hits = []
    i = 0
    n = len(js)
    prev_value = False
    while i < n:
        c = js[i]
        if c in ("'", '"'):
            i += 1
            while i < n and js[i] != c:
                i += 2 if js[i] == "\\" and i + 1 < n else 1
            i += 1
            prev_value = True
            continue
        if c == "`":
            i += 1
            while i < n and js[i] != "`":
                i += 2 if js[i] == "\\" and i + 1 < n else 1
            i += 1
            prev_value = True
            continue
        if c == "/" and i + 1 < n and js[i + 1] == "*":
            end = js.find("*/", i + 2)
            i = end + 2 if end != -1 else n
            continue
        if c == "/" and i + 1 < n and js[i + 1] == "/":
            eol = js.find("\n", i)
            if eol == -1:
                eol = n
            body = js[i + 2 : eol]
            if body.strip() != "-->":
                hits.append((i, eol, body))
            i = eol
            prev_value = False
            continue
        if c == "/":
            if prev_value:
                i += 1
                prev_value = True
                continue
            j = i + 1
            in_class = False
            while j < n:
                ch = js[j]
                if ch == "\\" and j + 1 < n:
                    j += 2
                    continue
                if ch == "\n":
                    break
                if ch == "[":
                    in_class = True
                elif ch == "]":
                    in_class = False
                elif ch == "/" and not in_class:
                    j += 1
                    break
                j += 1
            while j < n and js[j].isalpha():
                j += 1
            i = j
            prev_value = True
            continue
        if c.isalnum() or c in "_$":
            j = i
            while j < n and (js[j].isalnum() or js[j] in "_$"):
                j += 1
            i = j
            prev_value = True
            continue
        if c in ")]":
            prev_value = True
            i += 1
            continue
        if c.isspace():
            i += 1
            continue
        prev_value = False
        i += 1
    return hits


def check_script_comments(src):
    """E221: a `//` line comment inside a Description <script> block.

    <script> may appear as literal (CDATA-wrapped or plain) markup, in which
    case it is scanned directly for an exact file line number, or hidden
    behind entity escapes (a Description that should have been CDATA-wrapped,
    per E207), in which case it is unescaped first -- newline count is
    unaffected by entity decoding, so the reported line stays accurate. Only
    <script> blocks are scanned: ordinary Description prose (a bare
    `http://...` URL, a `//`-prefixed protocol-relative href) is never
    special-cased away because it is never scanned in the first place.
    """
    issues = []
    for desc_match in DESCRIPTION_ELEMENT_RE.finditer(src):
        body = desc_match.group(1)
        body_start = desc_match.start(1)
        if SCRIPT_OPEN_RE.search(body):
            for script_match in SCRIPT_BLOCK_RE.finditer(body):
                script_body = script_match.group(1)
                script_body_start = body_start + script_match.start(1)
                for start, _end, _comment_body in _js_line_comments(script_body):
                    issues.append(_e221_issue(_lineno(src, script_body_start + start)))
            continue
        decoded = _xml_unescape(body)
        if not SCRIPT_OPEN_RE.search(decoded):
            continue
        base_line = _lineno(src, body_start)
        for script_match in SCRIPT_BLOCK_RE.finditer(decoded):
            script_body = script_match.group(1)
            script_base_line = base_line + decoded.count("\n", 0, script_match.start(1))
            for start, _end, _comment_body in _js_line_comments(script_body):
                lineno = script_base_line + script_body.count("\n", 0, start)
                issues.append(_e221_issue(lineno))
    return issues


def _e221_issue(lineno):
    return (
        lineno,
        "E221",
        (
            "Description <script> uses a `//` comment, which is lost when the "
            "file is converted to FXF (Description newlines are collapsed); "
            f"use `/* ... */` instead; add `{SCRIPT_COMMENT_MARKER}` if intentional"
        ),
    )


def check_actionscript_cdata(src):
    """W204: an ActionScript body should be wrapped in <![CDATA[ ... ]]>.

    Bodies that entity-escape special chars are owned by E207, not warned here.
    """
    issues = []
    for match in ACTIONSCRIPT_FULL_RE.finditer(src):
        body = match.group(2)
        if "<![CDATA[" in body or SPECIAL_ENTITY_RE.search(body):
            continue
        issues.append(
            (
                _lineno(src, match.start()),
                "W204",
                (
                    "ActionScript body is not wrapped in <![CDATA[ ... ]]>; add "
                    f"`{CDATA_MARKER}` if intentional (auto-fixable under --strict)"
                ),
            )
        )
    return issues


def check_actionscript_blank_lines(src):
    """W205: no more than one blank line before </ActionScript>."""
    return [
        (
            _lineno(src, blank_lines),
            "W205",
            (
                "more than one blank line before </ActionScript>; add "
                f"`{ACTION_BLANK_LINES_MARKER}` if intentional"
            ),
        )
        for _close, blank_lines, _end in _close_tags(src)
        if blank_lines is not None
    ]


def check_cdata_close(src):
    """E215: no whitespace may surround an ActionScript close tag.

    Applies to both the CDATA terminator (`]]></ActionScript>`) and, for a
    non-CDATA body, the bare close (`</ActionScript>`).
    """
    return [
        (
            _lineno(src, close),
            "E215",
            (
                "whitespace before the ActionScript close tag (it becomes "
                f"a whitespace-only last action line); add `{CDATA_CLOSE_MARKER}` "
                "if intentional"
            ),
        )
        for close, _blank_lines, end in _close_tags(src)
        if src[close:end] != _canonical_close(src[close:end])
    ]


def _canonical_close(text):
    """The close tag `text` (a close with its whitespace) should be."""
    return CDATA_CLOSE_CANONICAL if "]]>" in text else CDATA_CLOSE_CANONICAL_PLAIN


def _close_tags(src):
    """[(close, blank_lines, end)] for each </ActionScript> in `src`.

    src[close:end] is the close tag with the whitespace and `]]>` before it
    (what E215 checks); blank_lines is where the 2+ blank lines before that
    start (at a newline; what W205 checks), or None. Each is read back from
    the tag, never across the previous one.
    """
    found = []
    end = 0
    while True:
        tag = src.find(ACTIONSCRIPT_CLOSE, end)
        if tag < 0:
            return found
        close = _blanks_back(src, tag, end)
        if close - 3 >= end and src.startswith("]]>", close - 3):
            close = _blanks_back(src, close - 3, end)
        found.append(
            (close, _blank_lines_back(src, close, end), tag + len(ACTIONSCRIPT_CLOSE))
        )
        end = found[-1][2]


def _blanks_back(src, pos, floor):
    """Move `pos` back over the spaces and tabs before it, not past `floor`."""
    while pos > floor and src[pos - 1] in " \t":
        pos -= 1
    return pos


def _blank_lines_back(src, pos, floor):
    """The first newline of 3+ ending at `pos` with only blanks between, or None."""
    first = None
    newlines = 0
    while pos > floor and src[pos - 1] == "\n":
        newlines += 1
        first = pos - 1
        pos = _blanks_back(src, pos - 1, floor)
    return first if newlines >= 3 else None


def _replace_spans(src, replacements):
    """`src` with each (start, end, text) of `replacements` (in order) put in."""
    pieces = []
    last = 0
    for start, end, text in replacements:
        pieces.append(src[last:start])
        pieces.append(text)
        last = end
    pieces.append(src[last:])
    return "".join(pieces)


def check_prefetch_lines(src, schemes=DEFAULT_PREFETCH_URL_SCHEMES):
    """W206: a prefetch / add-prefetch-item line must match the expected shape.

    `schemes` is the set of URL schemes the URL may use (see
    --prefetch-url-schemes); matched case-insensitively.
    """
    prefetch_ok_re = _prefetch_ok_re(frozenset(schemes))
    issues = []
    for match in ACTIONSCRIPT_FULL_RE.finditer(src):
        body = match.group(2)
        base = _lineno(src, match.start(2))
        for offset, raw in enumerate(body.splitlines()):
            line = raw.rstrip("\r")
            stripped = line.strip()
            is_prefetch = stripped.startswith("prefetch ")
            is_add = "add prefetch item" in stripped
            if not (is_prefetch or is_add):
                continue
            if prefetch_ok_re.fullmatch(line) or prefetch_ok_re.fullmatch(stripped):
                continue
            issues.append(
                (
                    base + offset,
                    "W206",
                    (
                        f'prefetch line "{stripped[:60]}" does not match the expected '
                        f"shape; add `{PREFETCH_MARKER}` if intentional"
                    ),
                )
            )
    return issues


def check_prefetch_https(src):
    """W207: a prefetch / add-prefetch-item URL should use https, not http."""
    issues = []
    for match in ACTIONSCRIPT_FULL_RE.finditer(src):
        body = match.group(2)
        base = _lineno(src, match.start(2))
        for offset, raw in enumerate(body.splitlines()):
            line = raw.rstrip("\r")
            stripped = line.strip()
            is_prefetch = stripped.startswith("prefetch ")
            is_add = "add prefetch item" in stripped
            if not (is_prefetch or is_add):
                continue
            scheme = PREFETCH_URL_SCHEME_RE.search(line)
            if scheme is not None and scheme.group(1).lower() == "http":
                issues.append(
                    (
                        base + offset,
                        "W207",
                        (
                            f'prefetch URL in "{stripped[:60]}" uses http, not https; '
                            f"add `{PREFETCH_HTTPS_MARKER}` if intentional"
                        ),
                    )
                )
    return issues


def _actionscript_is_empty(body):
    """True if an ActionScript body has only blank lines and //-comment lines."""
    content = _strip_cdata(body)
    for raw in content.splitlines():
        line = raw.strip()
        if line and not line.startswith("//"):
            return False
    return True


def check_empty_actionscript(src):
    """W208: an ActionScript body must contain more than blank/// lines.

    Skipped when the item's Title contains "warning" or "test"
    (case-insensitive): warning-only and test content commonly has no
    actionable ActionScript body.
    """
    issues = []
    title_match = TITLE_TAG_RE.search(src)
    if title_match:
        title_lower = _strip_cdata(title_match.group(1)).lower()
        if "warning" in title_lower or "test" in title_lower:
            return issues
    for match in ACTIONSCRIPT_FULL_RE.finditer(src):
        if _actionscript_is_empty(match.group(2)):
            issues.append(
                (
                    _lineno(src, match.start()),
                    "W208",
                    (
                        "ActionScript body is empty (only blank lines and "
                        f"//-comments); add `{ACTIONSCRIPT_EMPTY_MARKER}` if intentional"
                    ),
                )
            )
    return issues


def check_dynamic_download(src):
    """W211: warn on a dynamic `download` statement (prefer a static prefetch)."""
    issues = []
    for match in ACTIONSCRIPT_FULL_RE.finditer(src):
        body = match.group(2)
        base = _lineno(src, match.start(2))
        for offset, raw in enumerate(body.splitlines()):
            line = raw.rstrip("\r")
            if DOWNLOAD_STMT_RE.match(line):
                issues.append(
                    (
                        base + offset,
                        "W211",
                        (
                            f'ActionScript uses a dynamic download statement "'
                            f'{line.strip()[:60]}"; prefer a static prefetch; add '
                            f"`{DOWNLOAD_MARKER}` if intentional"
                        ),
                    )
                )
    return issues


def check_cve_names(src):
    """E209: each <CVENames> value must be a valid CVE id; only one CVENames.

    A single <CVENames> may hold several comma/semicolon/space-separated CVE
    ids, but a content object must not carry more than one <CVENames>
    element. The lone value `Unspecified` is accepted as the "no CVEs"
    sentinel; `N/A` and friends are not.
    """
    issues = []
    matches = list(CVENAMES_TAG_RE.finditer(src))
    if len(matches) > 1:
        issues.append(
            (
                _lineno(src, matches[1].start()),
                "E209",
                (
                    "more than one <CVENames> element in a content object; combine "
                    f"into one comma-separated CVENames; add `{CVE_NAMES_MARKER}` "
                    "if intentional"
                ),
            )
        )
    for match in matches:
        value = _strip_cdata(match.group(1))
        if value.strip() == CVE_UNSPECIFIED:
            continue
        for token in re.split(r"[,;\s]+", value):
            if token and not CVE_RE.match(token):
                issues.append(
                    (
                        _lineno(src, match.start()),
                        "E209",
                        (
                            f'CVENames value "{token}" is not a valid CVE id (e.g. '
                            f"CVE-2021-44228); add `{CVE_NAMES_MARKER}` if intentional"
                        ),
                    )
                )
    return issues


def check_duplicate_mimefield_names(src):
    """E210: two <MIMEField> entries in one object must not share a <Name>."""
    issues = []
    seen = {}
    for match in NAMED_MIMEFIELD_RE.finditer(src):
        name = match.group(1).strip()
        if name in seen:
            issues.append(
                (
                    _lineno(src, match.start()),
                    "E210",
                    (
                        f'duplicate MIMEField <Name> "{name}" in one content object; '
                        f"add `{MIMEFIELD_DUP_MARKER}` if intentional"
                    ),
                )
            )
        else:
            seen[name] = match.start()
    return issues


def check_link_text(src):
    """W218: action link text should not contain a run of 2+ spaces.

    `<PreLink>Click </PreLink><Link>here</Link><PostLink> to deploy this
    action.</PostLink>` is assembled into one sentence shown in the console.
    A double space in it is almost always where a generator substituted an
    empty product name, so the sentence reads "to deploy  v11.3.2." -- the
    gap is the symptom, and there is nothing to auto-fix: the missing word
    is what needs restoring.
    """
    issues = []
    for match in LINK_TEXT_RE.finditer(src):
        tag, inner = match.group(1), match.group(2)
        if "<![CDATA[" in inner:
            continue
        if DOUBLE_SPACE_RE.search(inner):
            issues.append(
                (
                    _lineno(src, match.start()),
                    "W218",
                    (
                        f"<{tag}> has a run of 2+ spaces, usually where a "
                        "substitution expanded to nothing; add "
                        f"`{LINK_TEXT_MARKER}` if intentional"
                    ),
                )
            )
    return issues


def check_duplicate_analysis_properties(src):
    """E220: <Property> entries in one Analysis must not share a Name or ID.

    The console lets an edit introduce a second property with an existing
    name, and reporting then cannot tell the two apart; a repeated ID is the
    same collision in the field the API addresses properties by. Runs per
    content object, so two analyses may each carry the same property name.
    """
    issues = []
    seen_names = set()
    seen_ids = set()
    for match in ANALYSIS_PROPERTY_RE.finditer(src):
        lineno = _lineno(src, match.start())
        name = match.group(1).strip()
        prop_id = (match.group(2) or "").strip()
        if name in seen_names:
            issues.append(
                (
                    lineno,
                    "E220",
                    (
                        f'duplicate Analysis <Property> Name "{name}" in one '
                        f"Analysis; add `{ANALYSIS_PROPERTY_MARKER}` if intentional"
                    ),
                )
            )
        else:
            seen_names.add(name)
        if prop_id and prop_id in seen_ids:
            issues.append(
                (
                    lineno,
                    "E220",
                    (
                        f'duplicate Analysis <Property> ID "{prop_id}" in one '
                        f"Analysis; add `{ANALYSIS_PROPERTY_MARKER}` if intentional"
                    ),
                )
            )
        elif prop_id:
            seen_ids.add(prop_id)
    return issues


def check_success_criteria(src):
    """E217: a <SuccessCriteria> body/Option combination must be consistent.

    A CustomRelevance body must be real relevance (not empty, not the literal
    `false`, which can never succeed); a non-CustomRelevance SuccessCriteria
    (OriginalRelevance, RunToCompletion, or no Option at all) must have an
    empty body, since BigFix silently ignores anything else there.
    """
    issues = []
    for match in SUCCESS_CRITERIA_RE.finditer(src):
        attrs, body = match.group(1), match.group(2)
        lineno = _lineno(src, match.start())
        option_match = SUCCESS_CRITERIA_OPTION_RE.search(attrs)
        option = option_match.group(1) if option_match else None
        value = _strip_cdata(body).strip()
        if option == "CustomRelevance":
            if value == "":
                issues.append(
                    (
                        lineno,
                        "E217",
                        (
                            'SuccessCriteria Option="CustomRelevance" has an empty '
                            f"relevance body; add `{SUCCESS_CRITERIA_MARKER}` if "
                            "intentional"
                        ),
                    )
                )
            elif value.lower() == "false":
                issues.append(
                    (
                        lineno,
                        "E217",
                        (
                            'SuccessCriteria Option="CustomRelevance" body is the '
                            "literal `false`; it can never succeed; add "
                            f"`{SUCCESS_CRITERIA_MARKER}` if intentional"
                        ),
                    )
                )
        elif value != "":
            issues.append(
                (
                    lineno,
                    "E217",
                    (
                        f'SuccessCriteria has a relevance body but Option is "{option}"'
                        ', not "CustomRelevance"; the body is silently ignored; add '
                        f"`{SUCCESS_CRITERIA_MARKER}` if intentional"
                    ),
                )
            )
    return issues


def check_duplicate_action_ids(src):
    """E218: two Action/DefaultAction elements in one object must not share an ID."""
    issues = []
    seen = {}
    for match in ACTION_ID_RE.finditer(src):
        action_id = match.group(1)
        if action_id in seen:
            issues.append(
                (
                    _lineno(src, match.start()),
                    "E218",
                    (
                        f'duplicate Action ID "{action_id}" in one content object; '
                        f"add `{ACTION_ID_MARKER}` if intentional"
                    ),
                )
            )
        else:
            seen[action_id] = match.start()
    return issues


def check_evaluation_period(src):
    """E219: an x-relevance-evaluation-period value must be a valid HH:MM:SS."""
    issues = []
    for match in NAMED_MIMEFIELD_RE.finditer(src):
        if match.group(1).strip().lower() != "x-relevance-evaluation-period":
            continue
        value = _strip_cdata(match.group(2))
        if not EVALUATION_PERIOD_RE.match(value):
            issues.append(
                (
                    _lineno(src, match.start()),
                    "E219",
                    (
                        f'x-relevance-evaluation-period "{value}" is not a valid '
                        f"HH:MM:SS duration; add `{EVALUATION_PERIOD_MARKER}` if "
                        "intentional"
                    ),
                )
            )
    return issues


def _is_unspecified_severity(inner):
    """True if a <SourceSeverity>'s raw text is `Unspecified` in any spelling.

    Matches case-insensitively, CDATA-wrapped or not, and in the console's
    bracketed `<Unspecified>` form (entity-escaped outside CDATA).
    """
    value = _strip_cdata(inner)
    if not CDATA_RE.match(inner.strip()):
        value = _xml_unescape(value)
    value = value.strip()
    if value.startswith("<") and value.endswith(">"):
        value = value[1:-1].strip()
    return value.lower() == "unspecified"


def check_source_severity(src, allowed=CANONICAL_SEVERITIES):
    """W216: a non-empty <SourceSeverity> must be in the allowed vocabulary.

    `allowed` defaults to CANONICAL_SEVERITIES but can be overridden (see
    --severity-values) to whatever exact-case values a repo wants to permit.
    `Unspecified` (any case, bracketed or not) says nothing an empty
    SourceSeverity does not, so unless `allowed` lists it, it is reported as
    auto-fixable to empty (see fix_source_severity).
    """
    issues = []
    for match in SOURCE_SEVERITY_RE.finditer(src):
        value = _strip_cdata(match.group(1)).strip()
        if value == "" or value in allowed:
            continue
        if _is_unspecified_severity(match.group(1)):
            issues.append(
                (
                    _lineno(src, match.start()),
                    "W216",
                    (
                        f'SourceSeverity "{value}" carries no information; '
                        "leave it empty instead (auto-fixable); add "
                        f"`{SEVERITY_MARKER}` if intentional"
                    ),
                )
            )
            continue
        issues.append(
            (
                _lineno(src, match.start()),
                "W216",
                (
                    f'SourceSeverity "{value}" is not one of '
                    f"{sorted(allowed)}; add `{SEVERITY_MARKER}` if intentional"
                ),
            )
        )
    return issues


def check_title(src):
    """E211/W209/W214: a <Title> placeholder, stray whitespace, or TODO marker."""
    issues = []
    for match in TITLE_TAG_RE.finditer(src):
        inner = match.group(1)
        lineno = _lineno(src, match.start())
        value = _strip_cdata(inner)
        if value.strip().lower() in DEFAULT_TITLES:
            issues.append(
                (
                    lineno,
                    "E211",
                    (
                        f'Title "{value.strip()}" is a default placeholder; give it a '
                        f"real title; add `{TITLE_MARKER}` if intentional"
                    ),
                )
            )
        if "<![CDATA[" not in inner and (inner != inner.strip() or "\t" in inner):
            issues.append(
                (
                    lineno,
                    "W209",
                    (
                        "Title has leading/trailing whitespace or embedded tabs; add "
                        f"`{TITLE_MARKER}` if intentional"
                    ),
                )
            )
        if "<![CDATA[" not in inner and DOUBLE_SPACE_RE.search(inner.strip()):
            issues.append(
                (
                    lineno,
                    "W209",
                    (
                        f'Title "{value.strip()}" has a run of 2+ spaces, usually '
                        "where a substitution expanded to nothing; add "
                        f"`{TITLE_MARKER}` if intentional"
                    ),
                )
            )
        if TODO_RE.search(value):
            issues.append(
                (
                    lineno,
                    "W214",
                    (
                        f'Title "{value.strip()}" contains a TODO/FIXME marker; add '
                        f"`{TITLE_MARKER}` if intentional"
                    ),
                )
            )
    return issues


# a relevance `/* ... */` comment (relevance has no line comments)
RELEVANCE_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)


def _relevance_literal(value):
    """Return `value` lowercased with comments and wrapping parens removed.

    `true /* old clause */` and `((TRUE))` are still the literal `true`, so
    E212/W212 compare this rather than the raw text. Only parentheses that
    wrap the whole expression are removed: `(true) and (false)` is kept.
    """
    return _unwrap_parens(RELEVANCE_COMMENT_RE.sub(" ", value).strip()).lower()


def _unwrap_parens(value):
    """Return stripped `value` without the parentheses that wrap all of it.

    A layer goes while the text starts with `(` and ends with `)` and that
    first `(` does not close before the end. Parens are matched once up
    front, so deep nesting stays linear. Quotes are not special here.
    """
    closer, opened = {}, []
    for index, char in enumerate(value):
        if char == "(":
            opened.append(index)
        elif char == ")" and opened:
            closer[opened.pop()] = index
    start, end = 0, len(value)
    while value.startswith("(", start, end) and value.endswith(")", start, end):
        if closer.get(start, end) < end - 1:
            break  # the first `(` closes before the end
        start, end = start + 1, end - 1
        while start < end and value[start].isspace():
            start += 1
        while end > start and value[end - 1].isspace():
            end -= 1
    return value[start:end]


def _decoded_relevance(inner):
    """A Relevance element's text as the evaluator sees it (CDATA or not)."""
    cdata = CDATA_RE.match(inner.strip())
    return cdata.group(1) if cdata else _xml_unescape(inner)


def _top_level_operands(value, keyword):
    """Split relevance on a top-level `and`/`or` (outside parens and strings).

    Returns the operand texts, or a single-item list when `keyword` does not
    occur at the top level. Comments are removed and wrapping parentheses
    dropped first (see _relevance_literal).
    """
    text = _unwrap_parens(RELEVANCE_COMMENT_RE.sub(" ", value).strip())
    operands, depth, quoted, start = [], 0, False, 0
    pattern = re.compile(r"\s" + keyword + r"\s", re.IGNORECASE)
    index = 0
    while index < len(text):
        char = text[index]
        if char == '"':
            quoted = not quoted
        elif not quoted and char == "(":
            depth += 1
        elif not quoted and char == ")":
            depth -= 1
        elif not quoted and not depth:
            match = pattern.match(text, index)
            if match:
                operands.append(text[start:index])
                index = start = match.end()
                continue
        index += 1
    operands.append(text[start:])
    return operands


def _short_circuit(value):
    """Return "true"/"false" if a top-level literal operand decides `value`.

    `true OR x` is always true and `false AND x` always false, whatever x is
    -- typically a test hack or a leftover that silently disables the real
    condition. `true AND x` / `x OR false` are just x and not reported.
    """
    operands = _top_level_operands(value, "or")
    if len(operands) > 1:
        return (
            "true" if any(_relevance_literal(op) == "true" for op in operands) else None
        )
    operands = _top_level_operands(value, "and")
    if len(operands) > 1 and any(_relevance_literal(op) == "false" for op in operands):
        return "false"
    return None


def check_relevance(src):
    """E212/E213/W212/W213: Relevance empty/`true`/`false`, or stray whitespace."""
    issues = []
    for match in RELEVANCE_TAG_RE.finditer(src):
        inner = match.group(1)
        value = _strip_cdata(inner).strip()
        lineno = _lineno(src, match.start())
        if value == "":
            issues.append(
                (
                    lineno,
                    "E213",
                    (
                        "Relevance is empty; give it a real relevance clause; add "
                        f"`{RELEVANCE_MARKER}` if intentional"
                    ),
                )
            )
        elif _relevance_literal(value) == "true":
            issues.append(
                (
                    lineno,
                    "E212",
                    (
                        "Relevance is the literal `true`; it targets every endpoint; "
                        f"add `{RELEVANCE_MARKER}` if intentional"
                    ),
                )
            )
        elif _short_circuit(_decoded_relevance(inner)) == "true":
            issues.append(
                (
                    lineno,
                    "E212",
                    (
                        "Relevance is always true: a top-level `true OR ...` "
                        "operand decides it whatever the rest says, so it targets "
                        f"every endpoint; add `{RELEVANCE_MARKER}` if intentional"
                    ),
                )
            )
        elif _short_circuit(_decoded_relevance(inner)) == "false":
            issues.append(
                (
                    lineno,
                    "W212",
                    (
                        "Relevance is always false: a top-level `false AND ...` "
                        "operand decides it, so it never applies; add "
                        f"`{RELEVANCE_MARKER}` if intentional"
                    ),
                )
            )
        elif _relevance_literal(value) == "false":
            issues.append(
                (
                    lineno,
                    "W212",
                    (
                        "Relevance is the literal `false`; it never applies to any "
                        f"endpoint; add `{RELEVANCE_MARKER}` if intentional"
                    ),
                )
            )
        if "<![CDATA[" not in inner and inner != inner.strip():
            issues.append(
                (
                    lineno,
                    "W213",
                    (
                        "Relevance has leading/trailing whitespace; add "
                        f"`{RELEVANCE_MARKER}` if intentional"
                    ),
                )
            )
    return issues


def _content_object_blocks(root, src):
    """Return ordered [(start, end, element)] for the content objects in `src`.

    The regex spans (in document order) are zipped with the ElementTree
    content-tag children (same order) so each block carries its parsed element.
    Each block is an independent entity: it is checked and fixed on its own, and
    a marker only governs the block it sits in (see `_outside_text`).
    """
    spans = [(m.start(), m.end()) for m in CONTENT_OBJECT_SPAN_RE.finditer(src)]
    children = [
        child
        for child in list(root)
        if isinstance(child.tag, str) and child.tag in CONTENT_TAGS
    ]
    return [
        (start, end, children[i] if i < len(children) else None)
        for i, (start, end) in enumerate(spans)
    ]


def _outside_text(src, blocks):
    """Return `src` with every content-object block removed.

    A marker appearing here is outside all objects, so it is file-level and
    governs every object; a marker inside a block governs only that block.
    """
    parts = []
    cursor = 0
    for start, end, _ in blocks:
        parts.append(src[cursor:start])
        cursor = end
    parts.append(src[cursor:])
    return "".join(parts)


def _has_modification_time(element):
    """True if `element` has a MIMEField named x-fixlet-modification-time."""
    for mimefield in element.findall("MIMEField"):
        name = mimefield.find("Name")
        if name is not None and (name.text or "").strip() == MODIFICATION_TIME_NAME:
            return True
    return False


def _action_scripts_text(element):
    """Return the concatenated text of every ActionScript under `element`."""
    return "\n".join((a.text or "") for a in element.iter("ActionScript"))


def _check_element(tag, element, disabled):
    """E204 for any content object plus W201/W202/W203 for a Task/Fixlet.

    Issues are reported at local line 1 -- the block's open tag; the caller
    offsets it to the file line.
    """
    if element is None or tag not in CONTENT_TAGS:
        return []
    issues = []
    title = element.find("Title")
    label = (title.text or "").strip() if title is not None else ""
    where = f' ("{label}")' if label else ""

    if "E204" not in disabled:
        description = element.find("Description")
        text = "".join(description.itertext()) if description is not None else ""
        if DESCRIPTION_PLACEHOLDER in text.lower():
            issues.append(
                (
                    1,
                    "E204",
                    (
                        f"{tag}{where} Description contains the placeholder "
                        f'"{DESCRIPTION_PLACEHOLDER}"; add `{DESCRIPTION_MARKER}` '
                        "if intentional"
                    ),
                )
            )
    if tag not in DATED_CONTENT_TAGS:
        return issues

    if "W215" not in disabled:
        description = element.find("Description")
        text = (
            "".join(description.itertext()).strip() if description is not None else ""
        )
        if text == "":
            issues.append(
                (
                    1,
                    "W215",
                    (
                        f"{tag}{where} has an empty or missing Description; add "
                        f"`{DESCRIPTION_MARKER}` if intentional"
                    ),
                )
            )
    if "W201" not in disabled and not _has_modification_time(element):
        issues.append(
            (
                1,
                "W201",
                (
                    f"{tag}{where} has no x-fixlet-modification-time MIMEField; add "
                    f"`{MODIFICATION_TIME_MARKER}` if intentional"
                ),
            )
        )
    if "W202" not in disabled and element.find("SourceReleaseDate") is None:
        issues.append(
            (
                1,
                "W202",
                (
                    f"{tag}{where} has no SourceReleaseDate; add "
                    f"`{SOURCE_RELEASE_DATE_MARKER}` if intentional"
                ),
            )
        )
    if "W203" not in disabled:
        download = element.find("DownloadSize")
        raw = _strip_cdata(download.text or "") if download is not None else ""
        size = int(raw) if DOWNLOAD_SIZE_RE.match(raw) else 0
        if size > 0 and not DOWNLOAD_KEYWORD_RE.search(_action_scripts_text(element)):
            issues.append(
                (
                    1,
                    "W203",
                    (
                        f"{tag}{where} has DownloadSize > 0 but no download/prefetch "
                        f"keyword in any ActionScript; add `{DOWNLOAD_SIZE_MARKER}` "
                        "if intentional"
                    ),
                )
            )
    return issues


# (codes, opt-out marker, check function) for the checks that scan element text;
# each function scans a single content-object block and returns local linenos.
# `codes` is the tuple of check IDs the function can emit: the check is skipped
# only when its marker is present or ALL of its codes are disabled, and an
# individually-disabled code is dropped from the results afterward.
VALUE_CHECKS = (
    (("E200",), MIMETYPE_MARKER, check_action_mimetypes),
    (("E201",), SOURCE_RELEASE_DATE_MARKER, check_source_release_date_format),
    (("E202",), MODIFICATION_TIME_MARKER, check_modification_time_format),
    (("W219",), SOURCE_RELEASE_DATE_MARKER, check_release_after_modification),
    (("E216",), FIRST_PROPAGATION_MARKER, check_first_propagation_format),
    (("E203",), DOWNLOAD_SIZE_MARKER, check_download_size_value),
    (("W220",), DOWNLOAD_SIZE_MARKER, check_download_size_total),
    (("W221",), SETTING_VALUE_MARKER, check_setting_value_target),
    (("E205",), CPE_MARKER, check_cpe23),
    (("E206",), ACTION_UI_METADATA_MARKER, check_action_ui_metadata),
    (("E207",), CDATA_MARKER, check_cdata_required),
    (("E209",), CVE_NAMES_MARKER, check_cve_names),
    (("E210",), MIMEFIELD_DUP_MARKER, check_duplicate_mimefield_names),
    (("E220",), ANALYSIS_PROPERTY_MARKER, check_duplicate_analysis_properties),
    (("E211", "W209", "W214"), TITLE_MARKER, check_title),
    (("E212", "E213", "W212", "W213"), RELEVANCE_MARKER, check_relevance),
    (("E215",), CDATA_CLOSE_MARKER, check_cdata_close),
    (("E217",), SUCCESS_CRITERIA_MARKER, check_success_criteria),
    (("E218",), ACTION_ID_MARKER, check_duplicate_action_ids),
    (("E219",), EVALUATION_PERIOD_MARKER, check_evaluation_period),
    (("W216",), SEVERITY_MARKER, check_source_severity),
    (("W204",), CDATA_MARKER, check_actionscript_cdata),
    (("W205",), ACTION_BLANK_LINES_MARKER, check_actionscript_blank_lines),
    (("W206",), PREFETCH_MARKER, check_prefetch_lines),
    (("W207",), PREFETCH_HTTPS_MARKER, check_prefetch_https),
    (("W208",), ACTIONSCRIPT_EMPTY_MARKER, check_empty_actionscript),
    (("W211",), DOWNLOAD_MARKER, check_dynamic_download),
    (("W218",), LINK_TEXT_MARKER, check_link_text),
    (("E221",), SCRIPT_COMMENT_MARKER, check_script_comments),
)

# (presence code, opt-out marker) -- markers scoped like the value checks
PRESENCE_MARKERS = (
    ("W201", MODIFICATION_TIME_MARKER),
    ("W202", SOURCE_RELEASE_DATE_MARKER),
    ("W203", DOWNLOAD_SIZE_MARKER),
    ("E204", DESCRIPTION_MARKER),
    ("W215", DESCRIPTION_MARKER),
)


def _value_checks(severities=None, prefetch_url_schemes=None):
    """Return VALUE_CHECKS with the configurable checks bound to their options.

    `severities` (check_source_severity, see --severity-values) and
    `prefetch_url_schemes` (check_prefetch_lines, see --prefetch-url-schemes)
    are None for the built-in default; every other entry is passed through
    unchanged.
    """
    bound = {}
    if severities is not None:
        bound[check_source_severity] = {"allowed": severities}
    if prefetch_url_schemes is not None:
        bound[check_prefetch_lines] = {"schemes": prefetch_url_schemes}
    if not bound:
        return VALUE_CHECKS
    return tuple(
        (
            (codes, marker, functools.partial(check, **bound[check]))
            if check in bound
            else (codes, marker, check)
        )
        for codes, marker, check in VALUE_CHECKS
    )


def _run_checks(src, root, disabled, severities=None, prefetch_url_schemes=None):
    """Run every check on each content object independently; return sorted issues.

    Each block's checks see only that block's text, and a marker governs a block
    only if it sits inside it or outside all objects (file-level). Local line
    numbers from the per-block scans are offset back to the file's line numbers.
    `severities` overrides the W216 vocabulary (see --severity-values), and
    `prefetch_url_schemes` the W206 URL schemes (see --prefetch-url-schemes).
    """
    blocks = _content_object_blocks(root, src)
    outside = _outside_text(src, blocks)
    value_checks = _value_checks(severities, prefetch_url_schemes)
    issues = []
    for start, _end, element in blocks:
        block = src[start:_end]
        start_line = _lineno(src, start)
        marker_text = block + outside
        for codes, marker, check in value_checks:
            if marker in marker_text or all(code in disabled for code in codes):
                continue
            for lineno, found_code, message in check(block):
                if found_code in disabled:
                    continue
                issues.append((start_line + lineno - 1, found_code, message))
        presence_disabled = set(disabled)
        for code, marker in PRESENCE_MARKERS:
            if marker in marker_text:
                presence_disabled.add(code)
        tag = element.tag if element is not None else None
        for lineno, found_code, message in _check_element(
            tag, element, presence_disabled
        ):
            issues.append((start_line + lineno - 1, found_code, message))
    return sorted(issues)


def _fix_block(block, marker_text, disabled, strict, now, severities=None):
    """Apply the auto-fixers to one content-object block; return (new, fixed).

    Marker gating is the same per-block scoping used by the checks.
    `severities` overrides the W216 vocabulary (see --severity-values).
    """
    fixed = []
    if "W216" not in disabled and SEVERITY_MARKER not in marker_text:
        block, got = fix_source_severity(
            block, CANONICAL_SEVERITIES if severities is None else severities
        )
        fixed += got
    if "E203" not in disabled and DOWNLOAD_SIZE_MARKER not in marker_text:
        block, got = fix_download_size(block)
        fixed += got
    # after E203, so an invalid DownloadSize reset to 0 still gets the real total
    if "W220" not in disabled and DOWNLOAD_SIZE_MARKER not in marker_text:
        block, got = fix_download_size_total(block)
        fixed += got
    if "E200" not in disabled and MIMETYPE_MARKER not in marker_text:
        block, got = fix_action_mimetypes(block)
        fixed += got
    if "E201" not in disabled and SOURCE_RELEASE_DATE_MARKER not in marker_text:
        block, got = fix_source_release_date_format(block)
        fixed += got
    # before fix_missing_dates, which dates an inserted SourceReleaseDate from
    # a valid modification time
    if "E202" not in disabled and MODIFICATION_TIME_MARKER not in marker_text:
        block, got = fix_timestamp_format(
            block, MODTIME_VALUE_RE, "E202", MODIFICATION_TIME_NAME
        )
        fixed += got
    if "E216" not in disabled and FIRST_PROPAGATION_MARKER not in marker_text:
        block, got = fix_timestamp_format(
            block, FIRST_PROP_VALUE_RE, "E216", FIRST_PROPAGATION_NAME
        )
        fixed += got
    if "E209" not in disabled and CVE_NAMES_MARKER not in marker_text:
        block, got = fix_cve_names(block)
        fixed += got
    if "E219" not in disabled and EVALUATION_PERIOD_MARKER not in marker_text:
        block, got = fix_evaluation_period(block)
        fixed += got
    if "W209" not in disabled and TITLE_MARKER not in marker_text:
        block, got = fix_title(block)
        fixed += got
    if "W213" not in disabled and RELEVANCE_MARKER not in marker_text:
        block, got = fix_relevance_whitespace(block)
        fixed += got
    if "W205" not in disabled and ACTION_BLANK_LINES_MARKER not in marker_text:
        block, got = fix_blank_lines(block)
        fixed += got
    if "E207" not in disabled and CDATA_MARKER not in marker_text:
        block, got = fix_cdata_required(block)
        fixed += got
    # runs after E207 so an entity-escaped Description is unescaped and
    # CDATA-wrapped first, revealing its literal <script> body to rewrite
    if "E221" not in disabled and SCRIPT_COMMENT_MARKER not in marker_text:
        block, got = fix_script_comments(block)
        fixed += got
    # runs after the W205 collapse, which preserves the terminator's indentation
    if "E215" not in disabled and CDATA_CLOSE_MARKER not in marker_text:
        block, got = fix_cdata_close(block)
        fixed += got
    if strict and "W204" not in disabled and CDATA_MARKER not in marker_text:
        block, got = fix_actionscript_cdata(block)
        fixed += got
    fix_srd = "W202" not in disabled and SOURCE_RELEASE_DATE_MARKER not in marker_text
    fix_modtime = "W201" not in disabled and MODIFICATION_TIME_MARKER not in marker_text
    if fix_srd or fix_modtime:
        block, got = fix_missing_dates(
            block, now, fix_srd=fix_srd, fix_modtime=fix_modtime
        )
        fixed += got
    return block, fixed


def _autofix(src, root, disabled, strict, now, severities=None):
    """Rewrite each content object independently; return (new_src, fixed).

    Text outside the content objects is left untouched. Fixed line numbers are
    offset back to the file's line numbers.
    """
    blocks = _content_object_blocks(root, src)
    outside = _outside_text(src, blocks)
    result = []
    fixed = []
    cursor = 0
    for start, end, _element in blocks:
        result.append(src[cursor:start])
        block = src[start:end]
        start_line = _lineno(src, start)
        new_block, block_fixed = _fix_block(
            block, block + outside, disabled, strict, now, severities
        )
        fixed += [
            (start_line + lineno - 1, code, message)
            for lineno, code, message in block_fixed
        ]
        result.append(new_block)
        cursor = end
    result.append(src[cursor:])
    return "".join(result), fixed


# --------------------------------------------------------------------------
# auto-fixers (each mutates `src` text and returns (new_src, fixed_list))
# --------------------------------------------------------------------------


def fix_download_size(src):
    """E203: rewrite an empty/invalid <DownloadSize> to 0."""
    fixed = []

    def repl(match):
        value = _strip_cdata(match.group(1))
        if value == "" or not DOWNLOAD_SIZE_RE.match(value):
            fixed.append(
                (
                    _lineno(src, match.start()),
                    "E203",
                    f'DownloadSize "{value}" set to 0',
                )
            )
            return "<DownloadSize>0</DownloadSize>"
        return match.group(0)

    return DOWNLOAD_SIZE_TAG_RE.sub(repl, src), fixed


def fix_source_severity(src, allowed=CANONICAL_SEVERITIES):
    """W216: rewrite an `Unspecified` <SourceSeverity> to an empty one, and a
    case-only mismatch (`HIGH`, `critical`) to its allowed spelling.

    Only the `Unspecified` spellings check_source_severity reports as
    auto-fixable are cleared; a value listed in `allowed` (a repo that opts
    `Unspecified` back in via --severity-values) is kept. A value that matches
    exactly one allowed spelling ignoring case is rewritten to it; any other
    out-of-vocabulary value (`Medium`, `N/A`) is left for a human.
    """
    fixed = []
    by_lower = {}
    for item in allowed:
        by_lower.setdefault(item.lower(), []).append(item)

    def repl(match):
        value = _strip_cdata(match.group(1)).strip()
        if value in allowed:
            return match.group(0)
        if not _is_unspecified_severity(match.group(1)):
            # a case-only mismatch (`HIGH`) has exactly one intended spelling
            spellings = by_lower.get(value.lower(), [])
            if "<![CDATA[" in match.group(1) or len(spellings) != 1:
                return match.group(0)
            fixed.append(
                (
                    _lineno(src, match.start()),
                    "W216",
                    f'SourceSeverity "{value}" set to "{spellings[0]}"',
                )
            )
            return f"<SourceSeverity>{spellings[0]}</SourceSeverity>"
        fixed.append(
            (
                _lineno(src, match.start()),
                "W216",
                f'cleared SourceSeverity "{value}" to empty',
            )
        )
        return "<SourceSeverity></SourceSeverity>"

    return SOURCE_SEVERITY_RE.sub(repl, src), fixed


# E200: the MIMEType the ActionScript hooks already assume when none is given
DEFAULT_MIMETYPE = "application/x-Fixlet-Windows-Shell"
_MIMETYPES_BY_LOWER = {item.lower(): item for item in ALLOWED_MIMETYPES}
CDATA_SECTION_RE = re.compile(r"<!\[CDATA\[.*?\]\]>", re.DOTALL)


def fix_action_mimetypes(src):
    """E200: add a missing MIMEType, or fix the case of an allowed one.

    A missing MIMEType becomes DEFAULT_MIMETYPE, which is what every
    ActionScript hook in this repo already treats a missing one as. A value
    that differs from an allowed MIMEType only in case is rewritten to the
    allowed spelling. Any other value is left for a human.
    """
    fixed = []
    # an `<ActionScript ...>` inside a CDATA section is text (e.g. relevance
    # that generates BES XML), not an element, and must never be edited
    cdata_spans = [m.span() for m in CDATA_SECTION_RE.finditer(src)]

    def repl(match):
        if any(start < match.start() < end for start, end in cdata_spans):
            return match.group(0)
        attrs = match.group(1)
        mime_match = MIMETYPE_ATTR_RE.search(attrs)
        if mime_match is None:
            new_attrs = f' MIMEType="{DEFAULT_MIMETYPE}"' + attrs
            message = f"added missing ActionScript MIMEType {DEFAULT_MIMETYPE}"
        else:
            value = mime_match.group(1)
            canonical = _MIMETYPES_BY_LOWER.get(value.lower())
            if canonical is None or canonical == value:
                return match.group(0)
            new_attrs = (
                attrs[: mime_match.start(1)] + canonical + attrs[mime_match.end(1) :]
            )
            message = f'ActionScript MIMEType "{value}" set to "{canonical}"'
        fixed.append((_lineno(src, match.start()), "E200", message))
        return f"<ActionScript{new_attrs}>"

    return ACTIONSCRIPT_OPEN_RE.sub(repl, src), fixed


# E201: a year-first date whose parts are unambiguous, with `-`, `/`, or `.`
# separators, unpadded parts, and an optional time part to drop. A
# month/day-first date (07/14/2026 or 14/07/2026) is never guessed at.
LOOSE_SRD_RE = re.compile(
    r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[T ]\d{1,2}:\d{2}(?::\d{2})?\S*)?$"
)


def fix_source_release_date_format(src):
    """E201: reformat an unambiguous year-first SourceReleaseDate as YYYY-MM-DD."""
    fixed = []

    def repl(match):
        inner = match.group(1)
        if "<![CDATA[" in inner:
            return match.group(0)
        value = inner.strip()
        loose = LOOSE_SRD_RE.match(value)
        if not value or _valid_source_release_date(value) or not loose:
            return match.group(0)
        year, month, day = (int(part) for part in loose.groups())
        try:
            new_value = date(year, month, day).isoformat()
        except ValueError:
            return match.group(0)
        fixed.append(
            (
                _lineno(src, match.start()),
                "E201",
                f'SourceReleaseDate "{value}" set to {new_value}',
            )
        )
        return f"<SourceReleaseDate>{new_value}</SourceReleaseDate>"

    return SRD_RE.sub(repl, src), fixed


# E202/E216: an RFC 5322-ish date-time with fixable formatting -- any case,
# full or abbreviated day/month names, unpadded day/hour, a UTC zone name, or
# a `+HH:MM` offset. Only these spellings are rewritten; anything else (a
# missing field, EST, ISO 8601) is left for a human.
LOOSE_TIMESTAMP_RE = re.compile(
    r"^(?:(?P<dow>[A-Za-z]{3,9}),?\s+)?"
    r"(?P<day>\d{1,2})\s+(?P<mon>[A-Za-z]{3,9})\s+(?P<year>\d{4})\s+"
    r"(?P<hour>\d{1,2}):(?P<minute>\d{2}):(?P<second>\d{2})\s*"
    r"(?P<zone>[+-]\d{2}:?\d{2}|GMT|UTC|UT|Z)$",
    re.IGNORECASE,
)
_FULL_WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
_FULL_MONTHS = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)
_UTC_ZONE_NAMES = frozenset(["gmt", "utc", "ut", "z"])


def _abbreviation(word, full_names):
    """`word` as a title-case 3-letter abbreviation, or None if it is not one.

    Accepts the abbreviation or the full English name in any case.
    """
    lowered = word.lower()
    if len(lowered) == 3 and any(name[:3] == lowered for name in full_names):
        return lowered.title()
    if lowered in full_names:
        return lowered[:3].title()
    return None


def _normalize_timestamp(value):
    """Return the valid RFC 5322 spelling of a loosely-formatted `value`, or None.

    A day-of-week that is not the date's real one is dropped rather than
    recomputed: RFC 5322 makes it optional, and the date is what the author
    wrote down deliberately.
    """
    match = LOOSE_TIMESTAMP_RE.match(value)
    if not match:
        return None
    month = _abbreviation(match.group("mon"), _FULL_MONTHS)
    if month is None:
        return None
    zone = match.group("zone")
    zone = "+0000" if zone.lower() in _UTC_ZONE_NAMES else zone.replace(":", "")
    rest = (
        f"{int(match.group('day')):02d} {month} {match.group('year')} "
        f"{int(match.group('hour')):02d}:{match.group('minute')}:"
        f"{match.group('second')} {zone}"
    )
    parsed = _parse_timestamp(rest)
    if parsed is None:
        return None
    dow = match.group("dow")
    if dow is not None:
        abbreviation = _abbreviation(dow, _FULL_WEEKDAYS)
        if abbreviation is None:
            return None  # not a weekday at all: something else is wrong
        if abbreviation == WEEKDAY_ABBREVS[parsed.weekday()]:
            return f"{abbreviation}, {rest}"
    return rest


def fix_timestamp_format(src, value_re, code, field):
    """E202/E216: normalize the formatting of a loosely-written timestamp.

    `value_re` is MODTIME_VALUE_RE or FIRST_PROP_VALUE_RE and `code` the code
    its check reports. A CDATA-wrapped value is left untouched.
    """
    fixed = []

    def repl(match):
        inner = match.group(1)
        if "<![CDATA[" in inner:
            return match.group(0)
        value = inner.strip()
        if _valid_timestamp(value):
            return match.group(0)
        new_value = _normalize_timestamp(value)
        if new_value is None:
            return match.group(0)
        fixed.append(
            (
                _lineno(src, match.start()),
                code,
                f'{field} "{value}" set to "{new_value}"',
            )
        )
        return _sub_capture(match, new_value)

    return value_re.sub(repl, src), fixed


def fix_cve_names(src):
    """E209: uppercase a lowercase/mixed-case `cve-` prefix in <CVENames>.

    Only that prefix is touched; several <CVENames> elements are NOT merged
    into one, and any other malformed value is left for a human.
    """
    fixed = []

    def repl(match):
        inner = match.group(1)
        new_inner = re.sub(
            r"(?<![\w-])cve-(?=\d{4}-\d{4,}(?![\w-]))",
            "CVE-",
            inner,
            flags=re.IGNORECASE,
        )
        if new_inner == inner:
            return match.group(0)
        fixed.append(
            (
                _lineno(src, match.start()),
                "E209",
                "uppercased the CVE- prefix of a CVENames value",
            )
        )
        return f"<CVENames>{new_inner}</CVENames>"

    return CVENAMES_TAG_RE.sub(repl, src), fixed


# E219: an HH:MM:SS duration missing zero-padding (6:5:0)
LOOSE_EVALUATION_PERIOD_RE = re.compile(r"^(\d{1,}):(\d{1,2}):(\d{1,2})$")


def fix_evaluation_period(src):
    """E219: zero-pad an x-relevance-evaluation-period (6:00:00 -> 06:00:00).

    Only when the minutes and seconds are already below 60; an out-of-range
    part is left for a human.
    """
    fixed = []

    def repl(match):
        if match.group(1).strip().lower() != "x-relevance-evaluation-period":
            return match.group(0)
        inner = match.group(2)
        if "<![CDATA[" in inner:
            return match.group(0)
        value = inner.strip()
        loose = LOOSE_EVALUATION_PERIOD_RE.match(value)
        if EVALUATION_PERIOD_RE.match(value) or not loose:
            return match.group(0)
        hours, minutes, seconds = (int(part) for part in loose.groups())
        if minutes > 59 or seconds > 59:
            return match.group(0)
        new_value = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        fixed.append(
            (
                _lineno(src, match.start()),
                "E219",
                f'x-relevance-evaluation-period "{value}" set to "{new_value}"',
            )
        )
        full = match.group(0)
        start = match.start(2) - match.start(0)
        end = match.end(2) - match.start(0)
        return full[:start] + new_value + full[end:]

    return NAMED_MIMEFIELD_RE.sub(repl, src), fixed


def fix_download_size_total(src):
    """W220: set <DownloadSize> to the prefetches' total, unzip.exe left out.

    Rewrites only what check_download_size_total reports (same helper), so an
    unknowable total -- a conditional prefetch, a runtime size, a dynamic
    download -- is never touched. The unzip utility is left out of the total
    the way the console computes it.
    """
    mismatch = _download_size_mismatch(src)
    if mismatch is None:
        return src, []
    size_match, declared, total, unzip = mismatch
    new_size = total - unzip
    fixed = [
        (
            _lineno(src, size_match.start()),
            "W220",
            f"DownloadSize {declared} set to the prefetches' total, {new_size}",
        )
    ]
    new_src = (
        src[: size_match.start()]
        + f"<DownloadSize>{new_size}</DownloadSize>"
        + src[size_match.end() :]
    )
    return new_src, fixed


def fix_title(src):
    """W209: trim a <Title>, detab it, and collapse internal space runs.

    A CDATA-wrapped title is left untouched (its content is opaque here).
    """
    fixed = []

    def repl(match):
        inner = match.group(1)
        if "<![CDATA[" in inner:
            return match.group(0)
        new_inner = DOUBLE_SPACE_RE.sub(" ", inner.replace("\t", " ").strip())
        if new_inner == inner:
            return match.group(0)
        fixed.append(
            (
                _lineno(src, match.start()),
                "W209",
                "normalized Title whitespace (trim, tabs, repeated spaces)",
            )
        )
        return f"<Title>{new_inner}</Title>"

    return TITLE_TAG_RE.sub(repl, src), fixed


def fix_relevance_whitespace(src):
    """W213: trim leading/trailing whitespace from a <Relevance> body.

    A CDATA-wrapped Relevance is left untouched (its content is opaque here),
    mirroring fix_title's treatment of a CDATA-wrapped Title.
    """
    fixed = []

    def repl(match):
        inner = match.group(1)
        if "<![CDATA[" in inner:
            return match.group(0)
        new_inner = inner.strip()
        if new_inner == inner:
            return match.group(0)
        fixed.append(
            (
                _lineno(src, match.start()),
                "W213",
                "trimmed Relevance whitespace",
            )
        )
        return f"<Relevance>{new_inner}</Relevance>"

    return RELEVANCE_TAG_RE.sub(repl, src), fixed


def fix_blank_lines(src):
    """W205: collapse 2+ blank lines before </ActionScript> to one."""
    fixed = []
    replacements = []
    for close, blank_lines, end in _close_tags(src):
        if blank_lines is None:
            continue
        fixed.append(
            (
                _lineno(src, blank_lines),
                "W205",
                "collapsed blank lines before </ActionScript>",
            )
        )
        replacements.append((blank_lines, end, "\n\n" + src[close:end]))
    return _replace_spans(src, replacements), fixed


def fix_cdata_close(src):
    """E215: strip the whitespace before an ActionScript close tag.

    Applies to both the CDATA terminator (`]]></ActionScript>`) and, for a
    non-CDATA body, the bare close (`</ActionScript>`).
    """
    fixed = []
    replacements = []
    for close, _blank_lines, end in _close_tags(src):
        canonical = _canonical_close(src[close:end])
        if src[close:end] == canonical:
            continue
        fixed.append(
            (
                _lineno(src, close),
                "E215",
                "stripped whitespace before the ActionScript close tag",
            )
        )
        replacements.append((close, end, canonical))
    return _replace_spans(src, replacements), fixed


def fix_cdata_required(src):
    """E207: unescape a Description/Relevance/ActionScript body and CDATA-wrap it.

    Skips a body whose unescaped text would contain `]]>`, which cannot sit
    inside a single CDATA section -- that one is left to error.
    """
    fixed = []

    def repl(match):
        tag, inner = match.group(1), match.group(2)
        if "<![CDATA[" in inner or CHILD_ELEMENT_RE.search(inner):
            return match.group(0)
        if not SPECIAL_ENTITY_RE.search(inner):
            return match.group(0)
        decoded = _xml_unescape(inner)
        if "]]>" in decoded:
            return match.group(0)
        fixed.append(
            (
                _lineno(src, match.start()),
                "E207",
                f"wrapped {tag} body in <![CDATA[ ... ]]>",
            )
        )
        open_tag = match.group(0)[: match.start(2) - match.start()]
        return f"{open_tag}<![CDATA[{decoded}]]></{tag}>"

    return CDATA_ELEMENT_RE.sub(repl, src), fixed


def _sub_capture(match, new_inner):
    """Return match.group(0) with its capture group 1 replaced by `new_inner`."""
    full = match.group(0)
    start = match.start(1) - match.start(0)
    end = match.end(1) - match.start(0)
    return full[:start] + new_inner + full[end:]


def fix_script_comments(src):
    """E221: rewrite a `//` line comment inside a Description <script> block
    as `/* ... */`.

    Operates on the literal <script> markup already in `src` -- run this
    after fix_cdata_required (E207) in the same pass so an entity-escaped
    Description is unescaped and CDATA-wrapped first, revealing its literal
    <script> body for this fixer to rewrite. A comment whose text contains
    `*/` cannot be safely wrapped in a single block comment and is left alone
    (still reported by check_script_comments).
    """
    fixed = []

    def rewrite_body(body_text):
        pieces = []
        cursor = 0
        hits = []
        for start, end, comment_body in _js_line_comments(body_text):
            if "*/" in comment_body:
                continue
            pieces.append(body_text[cursor:start])
            pieces.append("/*" + comment_body.rstrip(" \t") + " */")
            cursor = end
            hits.append(start)
        pieces.append(body_text[cursor:])
        return "".join(pieces), hits

    def repl_description(desc_match):
        body = desc_match.group(1)
        body_abs_start = desc_match.start(1)
        if not SCRIPT_OPEN_RE.search(body):
            return desc_match.group(0)

        def repl_script(script_match):
            script_body = script_match.group(1)
            script_abs_start = body_abs_start + script_match.start(1)
            new_script_body, hit_offsets = rewrite_body(script_body)
            for offset in hit_offsets:
                fixed.append(
                    (
                        _lineno(src, script_abs_start + offset),
                        "E221",
                        (
                            "rewrote a `//` comment as `/* ... */` in a Description "
                            "<script> block"
                        ),
                    )
                )
            return _sub_capture(script_match, new_script_body)

        new_body = SCRIPT_BLOCK_RE.sub(repl_script, body)
        return _sub_capture(desc_match, new_body)

    new_src = DESCRIPTION_ELEMENT_RE.sub(repl_description, src)
    return new_src, fixed


def fix_actionscript_cdata(src):
    """W204: wrap an un-wrapped ActionScript body in <![CDATA[ ... ]]>.

    The body is XML-unescaped before wrapping: inside CDATA an entity is
    literal text, so wrapping `&quot;x&quot;` as-is would hand the agent
    `&quot;x&quot;` instead of `"x"`. Skips a body whose unescaped text
    contains a `]]>` sequence, which cannot be placed inside a CDATA section
    without splitting -- that one is left to warn.
    """
    fixed = []

    def repl(match):
        attrs, body = match.group(1), match.group(2)
        if "<![CDATA[" in body:
            return match.group(0)
        body = _xml_unescape(body)
        if "]]>" in body:
            return match.group(0)
        fixed.append(
            (
                _lineno(src, match.start()),
                "W204",
                "wrapped ActionScript body in <![CDATA[ ... ]]>",
            )
        )
        return f"<ActionScript{attrs}><![CDATA[{body}]]></ActionScript>"

    return ACTIONSCRIPT_FULL_RE.sub(repl, src), fixed


def _detect_indent(inner):
    """Return the indentation of the first element inside a content block."""
    match = re.search(r"\n([ \t]+)<\w", inner)
    return match.group(1) if match else "\t\t"


def _insert_ordered(inner, new_text, anchors):
    """Insert `new_text` (a full indented line) before the first anchor found."""
    for anchor in anchors:
        pos = inner.find(anchor)
        if pos != -1:
            line_start = inner.rfind("\n", 0, pos) + 1
            return inner[:line_start] + new_text + inner[line_start:]
    stripped = inner.rstrip()
    trailing = inner[len(stripped) :]
    return stripped + "\n" + new_text + (trailing or "\n")


def fix_missing_dates(src, now=None, fix_srd=True, fix_modtime=True):
    """W201/W202: insert a missing SourceReleaseDate / modification time.

    Values use the moment the linter ran -- except that a SourceReleaseDate
    inserted into content that already carries a valid modification time
    takes that timestamp's date, so the fix never makes the release date
    later than the last modification (W219). Insertion positions keep the BES.xsd
    element ordering (SourceReleaseDate in the metadata block; the modification
    time MIMEField before <Domain>). `fix_srd` / `fix_modtime` gate each insert
    independently so a single per-field opt-out marker only suppresses its own.
    """
    fixed = []
    date_now = _today_str(now)
    modtime = _modtime_str(now)

    def repl(match):
        open_tag, _tag, inner, close = match.groups()
        indent = _detect_indent(inner)
        lineno = _lineno(src, match.start())
        if fix_srd and "<SourceReleaseDate" not in inner:
            release = date_now
            existing = MODTIME_VALUE_RE.search(inner)
            modified = existing and _parse_timestamp(_strip_cdata(existing.group(1)))
            if modified:
                release = modified.date().isoformat()
            inner = _insert_ordered(
                inner,
                f"{indent}<SourceReleaseDate>{release}</SourceReleaseDate>\n",
                SRD_ANCHORS,
            )
            fixed.append((lineno, "W202", f"inserted SourceReleaseDate {release}"))
        if fix_modtime and MODIFICATION_TIME_NAME not in inner:
            block = (
                f"{indent}<MIMEField>\n"
                f"{indent}\t<Name>{MODIFICATION_TIME_NAME}</Name>\n"
                f"{indent}\t<Value>{modtime}</Value>\n"
                f"{indent}</MIMEField>\n"
            )
            inner = _insert_ordered(inner, block, MODTIME_ANCHORS)
            fixed.append((lineno, "W201", "inserted x-fixlet-modification-time"))
        return open_tag + inner + close

    return CONTENT_BLOCK_RE.sub(repl, src), fixed


# --------------------------------------------------------------------------
# file-level checks / fixers (E214 XML declaration, E223 DTD, W210 trailing
# whitespace)
# --------------------------------------------------------------------------


def _xml_declaration_encoding(src):
    """Return (has_decl, encoding_or_None) for the leading XML declaration."""
    match = XML_DECL_RE.match(src)
    if match is None:
        return False, None
    enc = XML_DECL_ENCODING_RE.search(match.group(1))
    return True, (enc.group(1) if enc else None)


def check_xml_declaration(src):
    """E214: the file must open with an <?xml ... encoding="UTF-8"?> declaration."""
    has_decl, encoding = _xml_declaration_encoding(src)
    if not has_decl:
        message = "file has no XML declaration"
    elif encoding is None:
        message = 'XML declaration has no encoding (expected encoding="UTF-8")'
    elif encoding.lower() != "utf-8":
        message = f'XML declaration encoding "{encoding}" is not UTF-8'
    else:
        return []
    return [(1, "E214", f"{message}; add `{XML_DECL_MARKER}` if intentional")]


def check_doctype(src):
    """E223: a DTD, which the BigFix Console refuses to import."""
    match = DOCTYPE_RE.match(src)
    if match is None:
        return []
    return [
        (
            bes_common.lineno(src, match.start(1)),
            "E223",
            (
                "file declares a DTD (<!DOCTYPE ...>); the BigFix Console "
                'refuses to import it ("invalid document structure"); remove '
                "it, writing out any entities it declares"
            ),
        )
    ]


def check_trailing_whitespace(src):
    """W210: no line may have trailing spaces or tabs."""
    issues = []
    for lineno, line in enumerate(src.split("\n"), start=1):
        if line != line.rstrip(" \t"):
            issues.append(
                (
                    lineno,
                    "W210",
                    (
                        "line has trailing whitespace; add "
                        f"`{TRAILING_WS_MARKER}` if intentional"
                    ),
                )
            )
    return issues


def fix_xml_declaration(src):
    """E214: insert a UTF-8 XML declaration, or set encoding="UTF-8" on it."""
    has_decl, encoding = _xml_declaration_encoding(src)
    if has_decl and encoding is not None and encoding.lower() == "utf-8":
        return src, []
    if not has_decl:
        # preserve a leading BOM if one is present
        bom = "\ufeff" if src.startswith("\ufeff") else ""
        body = src[len(bom) :]
        new_src = f'{bom}<?xml version="1.0" encoding="UTF-8"?>\n{body}'
        return new_src, [(1, "E214", "inserted XML declaration")]
    match = XML_DECL_RE.match(src)
    version = XML_DECL_VERSION_RE.search(match.group(1))
    version_value = version.group(1) if version else "1.0"
    new_decl = f'<?xml version="{version_value}" encoding="UTF-8"?>'
    new_src = src[: match.start()] + new_decl + src[match.end() :]
    return new_src, [(1, "E214", 'set XML declaration encoding to "UTF-8"')]


def fix_trailing_whitespace(src):
    """W210: strip trailing spaces/tabs from every line.

    Line by line, not with [ \\t]+$ (MULTILINE), which is tried from every
    space of a run that does not end its line.
    """
    lines = src.split("\n")
    stripped = [line.rstrip(" \t") for line in lines]
    fixed = [
        (lineno, "W210", "stripped trailing whitespace")
        for lineno, (line, new_line) in enumerate(zip(lines, stripped), start=1)
        if line != new_line
    ]
    if not fixed:
        return src, []
    return "\n".join(stripped), fixed


# --------------------------------------------------------------------------
# driver
# --------------------------------------------------------------------------


def check_filename_matches_title(path, src):
    """W217: the file's basename must match its first content object's Title.

    The Title is sanitized for filename-illegal characters the same way an
    author would when saving the file (/ \\ : * ? " < > | -> _) before it is
    compared against the basename (extension stripped). Only checked when
    --check-filename is passed.
    """
    match = TITLE_TAG_RE.search(src)
    if match is None:
        return []
    title = _strip_cdata(match.group(1)).strip()
    if title == "":
        return []
    expected = FILENAME_ILLEGAL_RE.sub("_", title)
    basename = os.path.basename(path)
    stem, _ext = os.path.splitext(basename)
    if stem == expected:
        return []
    return [
        (
            1,
            "W217",
            (
                f'filename "{basename}" does not match Title "{title}" (expected '
                f'stem "{expected}"); add `{FILENAME_MARKER}` if intentional'
            ),
        )
    ]


def check_file(
    path,
    disabled=frozenset(),
    strict=False,
    auto_fix=False,
    now=None,
    check_filename=False,
    severities=None,
    prefetch_url_schemes=None,
):
    """Check one BES file; return (issues, fixed).

    Each of `issues` and `fixed` is a list of (lineno, code, message). A file is
    skipped (returns [], []) when it carries the file-level skip marker or looks
    like a mustache template. A file that will not parse as XML yields a single
    advisory W200 (bes-schema-validate owns file validity) and no other checks.

    When `auto_fix` is set, the fixable conventions are rewritten in place and
    reported under `fixed`; the CDATA wrap (W204) is applied only when `strict`
    is also set, and CRLF normalization (E208) is applied last so the written
    file is entirely CRLF. Read-only, a file that is not all-CRLF is an E208
    error. The file is read as raw bytes and normalized to LF in memory so the
    checks are line-ending agnostic. `check_filename` enables W217 (off by
    default, matching --check-filename). `severities`, if given, overrides
    W216's allowed SourceSeverity vocabulary (see --severity-values), and
    `prefetch_url_schemes` W206's allowed URL schemes (see
    --prefetch-url-schemes).
    """
    if not os.path.isfile(path):
        return [(1, "W200", "file not found; skipping")], []

    # normalize to LF in memory so the checks/fixers are line-ending agnostic;
    # `raw` is kept to inspect (and, on auto-fix, rewrite) the real endings.
    raw, src, _was_crlf = read_source(path)

    if SKIP_MARKER in src:
        return [], []
    if MUSTACHE_RE.search(src):
        return [], []

    try:
        root = ElementTree.fromstring(src)
    except ElementTree.ParseError as err:
        return [(1, "W200", f"not parseable BES XML ({err}); skipping")], []

    check_e208 = "E208" not in disabled
    crlf_ok = _is_all_crlf(raw)

    fixed = []
    refusals = []
    if auto_fix:
        # each fix stage is kept only if it leaves a schema-valid file valid
        # (E222); the per-block fixers in _autofix are one stage
        guard = bes_common.SchemaGuard(
            src, "E222", path, validate="E222" not in disabled
        )
        guard.apply(*_autofix(src, root, disabled, strict, now, severities))
        # file-level fixers run on the whole document (after the per-block ones):
        # strip trailing whitespace, then ensure the XML declaration.
        if "W210" not in disabled and TRAILING_WS_MARKER not in src:
            guard.apply(*fix_trailing_whitespace(guard.src))
        if "E214" not in disabled and XML_DECL_MARKER not in src:
            guard.apply(*fix_xml_declaration(guard.src))
        new_src, fixed, refusals = guard.src, guard.fixed, guard.refused
        # CRLF normalization runs LAST: BES files must be entirely CRLF, so any
        # auto-fix leaves the whole file CRLF (rather than preserving endings).
        # If the CRLF rule is disabled, write whatever endings resulted (LF).
        if check_e208:
            final_bytes = _to_crlf(new_src).encode("utf-8")
            if not crlf_ok:
                fixed.append((1, "E208", "normalized line endings to CRLF"))
        else:
            final_bytes = new_src.encode("utf-8")
        if final_bytes != raw:
            with open(path, "wb") as handle:
                handle.write(final_bytes)
        src = new_src
        try:
            root = ElementTree.fromstring(src)
        except ElementTree.ParseError as err:
            return [(1, "W200", f"not parseable BES XML after fixes ({err})")], fixed

    issues = _run_checks(
        src,
        root,
        disabled,
        severities=severities,
        prefetch_url_schemes=prefetch_url_schemes,
    )
    # file-level checks on the final src (after any fixes); in auto-fix mode
    # these come back clean unless the specific fix was disabled.
    if "E214" not in disabled and XML_DECL_MARKER not in src:
        issues += check_xml_declaration(src)
    if "E223" not in disabled:
        issues += check_doctype(src)
    if "W210" not in disabled and TRAILING_WS_MARKER not in src:
        issues += check_trailing_whitespace(src)
    if check_filename and "W217" not in disabled and FILENAME_MARKER not in src:
        issues += check_filename_matches_title(path, src)
    issues += refusals
    if not auto_fix and check_e208 and not crlf_ok:
        lone_lf = raw.count(b"\n") - raw.count(b"\r\n")
        lone_cr = raw.count(b"\r") - raw.count(b"\r\n")
        issues.append(
            (
                1,
                "E208",
                (
                    f"BES file must use CRLF line endings throughout (found {lone_lf} "
                    f"lone LF, {lone_cr} lone CR); enable --auto-fix to normalize"
                ),
            )
        )
    return sorted(issues), fixed


def is_bes_file(path):
    """True if `path` has a recognized BES extension."""
    return path.endswith(BES_EXTENSIONS)


def check_files(
    paths,
    disabled=frozenset(),
    strict=False,
    auto_fix=False,
    check_filename=False,
    severities=None,
    prefetch_url_schemes=None,
):
    """Check several BES files; return a list of (path, issues, fixed) tuples.

    Non-BES paths are skipped. Disabled codes are filtered from the results.
    This is the programmatic entry point: it does no printing.
    """
    results = []
    for path in paths:
        if not is_bes_file(path):
            continue
        issues, fixed = check_file(
            path,
            disabled=disabled,
            strict=strict,
            auto_fix=auto_fix,
            check_filename=check_filename,
            severities=severities,
            prefetch_url_schemes=prefetch_url_schemes,
        )
        issues = [item for item in issues if item[1] not in disabled]
        fixed = [item for item in fixed if item[1] not in disabled]
        results.append((path, issues, fixed))
    return results


def discover_bes_files(root="."):
    """Return all BES files under `root`, pruning hidden and noise directories."""
    return bes_common.discover_bes_files(root, BES_EXTENSIONS)


def main(argv=None):
    """Execution starts here.

    argv defaults to None so this works both as a console_scripts entry point
    (pre-commit calls it with no arguments; argparse then reads sys.argv) and
    when called directly as `main(sys.argv[1:])`.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--strict",
        action="store_true",
        help=(
            "treat warnings as failures (non-zero exit) and enable the CDATA "
            "auto-fix (W204); default: advisory"
        ),
    )
    parser.add_argument(
        "--errors-only",
        action="store_true",
        help=(
            "report only E-codes: warnings are left out of the output and cannot "
            "fail the run (even with --strict), but every check and W-code "
            "auto-fix still runs -- unlike --disable"
        ),
    )
    parser.add_argument(
        "--auto-fix",
        choices=["yes", "no"],
        default=None,
        help=(
            "rewrite fixable conventions in place (default: yes when files are "
            "given, no when auto-discovering)"
        ),
    )
    parser.add_argument(
        "--disable",
        default="",
        metavar="CODES",
        help="comma-separated check IDs to skip entirely, e.g. --disable W204",
    )
    parser.add_argument(
        "--check-filename",
        action="store_true",
        help=(
            "enable W217: a file's basename must match its first content "
            "object's Title, sanitized for filename-illegal characters "
            "(off by default)"
        ),
    )
    parser.add_argument(
        "--severity-values",
        default=None,
        metavar="VALUES",
        help=(
            "comma-separated SourceSeverity values W216 accepts (exact case), "
            "overriding the default vocabulary: "
            f"{','.join(sorted(CANONICAL_SEVERITIES))}"
        ),
    )
    parser.add_argument(
        "--prefetch-url-schemes",
        default=None,
        metavar="SCHEMES",
        help=(
            "comma-separated URL schemes a W206 prefetch line may use "
            "(case-insensitive), overriding the default: "
            f"{','.join(sorted(DEFAULT_PREFETCH_URL_SCHEMES, key=str.lower))}"
        ),
    )
    parser.add_argument(
        "files",
        nargs="*",
        help=(
            "BES files to check; if omitted, all *.bes files in the current "
            "folder and below are checked"
        ),
    )
    args = parser.parse_args(argv)

    disabled = {
        code.strip().upper() for code in args.disable.split(",") if code.strip()
    }
    unknown = disabled - KNOWN_CODES
    if unknown:
        print(
            f"warning: ignoring unknown --disable code(s): {', '.join(sorted(unknown))}"
        )

    severities = None
    if args.severity_values is not None:
        severities = frozenset(
            value.strip() for value in args.severity_values.split(",") if value.strip()
        )
    prefetch_url_schemes = None
    if args.prefetch_url_schemes is not None:
        prefetch_url_schemes = frozenset(
            value.strip()
            for value in args.prefetch_url_schemes.split(",")
            if value.strip()
        )

    # auto-fix defaults to yes for explicit files, no when auto-discovering; an
    # explicit --auto-fix always wins.
    discovering = not args.files
    if args.auto_fix is not None:
        auto_fix = args.auto_fix == "yes"
    else:
        auto_fix = not discovering
    paths = args.files if args.files else discover_bes_files(".")

    # --errors-only drops warnings from the report only; the checks and their
    # fixers already ran (see --disable for skipping them)
    issue_count, warning_count, fix_count = bes_common.report(
        check_files(
            paths,
            disabled=disabled,
            strict=args.strict,
            auto_fix=auto_fix,
            check_filename=args.check_filename,
            severities=severities,
            prefetch_url_schemes=prefetch_url_schemes,
        ),
        errors_only=args.errors_only,
    )

    if fix_count:
        print(f"\nauto-fixed {fix_count} issue(s); review and re-stage the changes.")
    if warning_count:
        print(f"{warning_count} BES-convention warning(s).")
    if issue_count:
        print(f"{issue_count} BES-convention issue(s).")
    # E-codes and any fix always fail; warnings fail only under --strict
    return 1 if (issue_count or fix_count or (warning_count and args.strict)) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
