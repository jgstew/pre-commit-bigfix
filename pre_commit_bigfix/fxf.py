#!/usr/bin/env python3
"""Read, write and compare BigFix FXF content (the site format) and BES XML.

FXF is the MIME multipart/digest format a BigFix root server publishes site
content in (one `<Folder>.fxf` per first-level folder of a repository site) and
clients store gathered sites in (`__BESData/<site>/`). Nothing here prints:
problems come back as FxfIssue(line, code, message) for the caller to report.

Two flavours exist:

- site: what a root server publishes. The top message is a digest named after
  the folder, carrying the site relevance; sub-folders are nested digests;
  every item (Fixlet, Task, Analysis...) is a multipart/related message whose
  text/html part holds the Description and the action links, followed by one
  part per action (or, for an Analysis, an analysis-template part holding one
  part per Property).
- client: what a client keeps for a custom site. One item per file, a first
  line `x-bes-textfields-hash: sha256,<64 hex>`, the Description replaced by
  `<custom>`, and no action parts.

The parser is deliberately strict and hand-written rather than built on the
`email` package, which accepts almost anything and keeps no line numbers.
Header names are matched ignoring case, because the platform itself writes
both `Content-Type` and `content-type`.
"""

import datetime
import re
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

# Bytes windows-1252 leaves undefined; Python's codec raises on them.
CP1252_UNDEFINED = frozenset(b"\x81\x8d\x8f\x90\x9d")

# A header line: a name of printable characters other than ":", up to the first
# colon. RFC 5322 allows no spaces in a name, but the platform writes MIMEField
# names that have them (`Parameter Validator Tag: ...`) and gathers them fine.
HEADER_RE = re.compile(r"^([!-9;-~](?:[ !-9;-~]*[!-9;-~])?):[ \t]*(.*)$")
# One `; name=value` parameter of a Content-Type, the value quoted or not.
PARAM_RE = re.compile(r';\s*([^\s;=]+)\s*=\s*("(?:[^"\\]|\\.)*"|[^;\s]*)')

# Parts whose body is itself a MIME entity (headers, blank line, body).
ENTITY_BODY_TYPES = frozenset(
    {"application/x-bigfix-analysis-template", "message/rfc822"}
)
# How many MIME entities deep the parser goes. Real files nest about six
# (site, folder, item, analysis template, property); the limit keeps a
# crafted file from exhausting the stack.
MAX_DEPTH = 32


@dataclass(frozen=True)
class FxfIssue:
    """A problem found in FXF or BES content: 1-based line, code, message."""

    line: int
    code: str
    message: str


@dataclass(frozen=True)
class Header:
    """One header: its name as written, its unfolded value, its line."""

    name: str
    value: str
    line: int


@dataclass
class Part:
    """A MIME entity: headers, then either a body, child parts, or an inner entity.

    `children` holds the parts of a multipart entity. In a digest a child is
    the embedded message itself (the empty part headers around it are not
    kept), so a digest's children are sub-digests and items. `inner` is the
    entity an analysis-template (or message/rfc822) part's body holds.
    """

    headers: list
    line: int
    body: str = ""
    body_line: int = 0
    children: list = field(default_factory=list)
    inner: "Part | None" = None

    def header(self, name, default=None):
        """Return the first value of header `name` (any case), or `default`."""
        wanted = name.lower()
        for item in self.headers:
            if item.name.lower() == wanted:
                return item.value
        return default

    def header_all(self, name):
        """Return every value of header `name` (any case), in order."""
        wanted = name.lower()
        return [h.value for h in self.headers if h.name.lower() == wanted]

    def header_line(self, name):
        """Return the line of the first header `name` (any case), or None."""
        wanted = name.lower()
        for item in self.headers:
            if item.name.lower() == wanted:
                return item.line
        return None

    @property
    def content_type(self):
        """The media type, lowercased (`multipart/digest`); "" if none is given."""
        value = self.header("Content-Type")
        if value is None:
            return ""
        return value.split(";", 1)[0].strip().lower()

    @property
    def params(self):
        """The Content-Type parameters, names lowercased, quotes removed."""
        value = self.header("Content-Type") or ""
        found = {}
        for name, raw in PARAM_RE.findall(value):
            if raw.startswith('"') and raw.endswith('"') and len(raw) >= 2:
                raw = re.sub(r"\\(.)", r"\1", raw[1:-1])
            found.setdefault(name.lower(), raw)
        return found

    @property
    def boundary(self):
        """The multipart boundary, or None."""
        return self.params.get("boundary") or None

    @property
    def parts(self):
        """Alias for `children`, reading better for an item's related parts."""
        return self.children


@dataclass
class FxfDocument:
    """A parsed FXF file.

    `flavour` is "site", "client" or "signed" (an action-site file, which
    holds no content items). `line_endings` counts CRLF and bare-LF line ends.
    `boundaries` lists every multipart boundary declared anywhere.
    """

    root: Part
    flavour: str
    issues: list
    line_endings: dict
    boundaries: set
    first_lf_line: int = 0

    def walk_items(self):
        """Yield (item, ancestors) for every item, ancestors the digests above it."""
        if self.root.content_type != "multipart/digest":
            return
        yield from _walk(self.root, [self.root])


def _walk(digest, ancestors):
    for child in digest.children:
        if child.content_type == "message/rfc822" and child.inner is not None:
            child = child.inner  # the type a digest part has when it names none
        if child.content_type == "multipart/digest":
            yield from _walk(child, [*ancestors, child])
        else:
            yield child, ancestors


class _Lines:
    """The decoded lines of a file, with their 1-based numbers."""

    def __init__(self, raw, issues):
        self.text = []
        self.endings = {"crlf": 0, "lf": 0}
        self.first_lf = 0  # line number of the first line ending in a bare LF
        start = 0
        number = 0
        length = len(raw)
        while start < length:
            end = raw.find(b"\n", start)
            if end == -1:
                chunk, start = raw[start:], length
            else:
                chunk, start = raw[start:end], end + 1
                if chunk.endswith(b"\r"):
                    chunk = chunk[:-1]
                    self.endings["crlf"] += 1
                else:
                    self.endings["lf"] += 1
                    self.first_lf = self.first_lf or number + 1
            number += 1
            if CP1252_UNDEFINED.intersection(chunk):
                issues.append(
                    FxfIssue(
                        number,
                        "E1009",
                        "byte undefined in windows-1252 (the FXF character set)",
                    )
                )
            self.text.append(chunk.decode("cp1252", errors="replace"))

    def __len__(self):
        return len(self.text)

    def number(self, index):
        """The 1-based line number of line `index` (past the end: the last + 1)."""
        return index + 1


def parse_fxf(raw):
    """Parse FXF bytes into an FxfDocument; problems are issues, never raised."""
    issues = []
    lines = _Lines(bytes(raw), issues)
    boundaries = set()
    root = _parse_entity(lines, 0, len(lines), "", issues, boundaries, 0)
    if not root.headers or not root.content_type.startswith("multipart/"):
        issues.append(
            FxfIssue(
                1,
                "E1000",
                "not an FXF file: no top-level multipart Content-Type header",
            )
        )
    if root.headers and root.headers[0].name.lower() == "x-bes-textfields-hash":
        flavour = "client"
    elif root.content_type == "multipart/signed":
        flavour = "signed"
    else:
        flavour = "site"
    issues.sort(key=lambda issue: issue.line)
    return FxfDocument(root, flavour, issues, lines.endings, boundaries, lines.first_lf)


def _parse_entity(lines, start, end, parent_type, issues, boundaries, depth):
    """Parse lines[start:end] as one MIME entity, `depth` entities down."""
    text = lines.text
    pending = []  # [name, value pieces, line]: folded lines are joined once
    index = start
    while index < end and text[index] != "":
        line = text[index]
        if line[0] in " \t" and pending:
            pending[-1][1].append(line)
        else:
            match = HEADER_RE.match(line)
            if match:
                pending.append([match.group(1), [match.group(2)], lines.number(index)])
            elif not pending:
                break  # no header block at all: the entity is all body
            else:
                issues.append(
                    FxfIssue(
                        lines.number(index),
                        "E1010",
                        f"malformed header line (no `Name:`): {line[:60]!r}",
                    )
                )
        index += 1
    headers = [Header(name, "".join(pieces), line) for name, pieces, line in pending]
    body_start = index + 1 if index < end and text[index] == "" else index
    part = Part(
        headers=headers,
        line=lines.number(start),
        body_line=lines.number(body_start),
    )
    media_type = part.content_type
    nested = depth < MAX_DEPTH
    if (media_type.startswith("multipart/") or media_type in ENTITY_BODY_TYPES) and (
        not nested
    ):
        issues.append(
            FxfIssue(
                part.line,
                "E1000",
                f"MIME parts nested more than {MAX_DEPTH} deep: not an FXF file "
                "the platform writes (the rest is read as text)",
            )
        )
    if parent_type == "multipart/digest" and not headers and body_start < end:
        # a digest part defaults to message/rfc822: the message is the item
        return _parse_entity(lines, body_start, end, "", issues, boundaries, depth + 1)
    if media_type.startswith("multipart/") and nested:
        _parse_multipart(part, lines, body_start, end, issues, boundaries, depth)
    elif media_type in ENTITY_BODY_TYPES and nested:
        part.body = "\n".join(text[body_start:end])
        part.inner = _parse_entity(
            lines, body_start, end, "", issues, boundaries, depth + 1
        )
    else:
        part.body = "\n".join(text[body_start:end])
    return part


def _parse_multipart(part, lines, start, end, issues, boundaries, depth):
    """Split lines[start:end] at `part`'s boundary and parse every segment."""
    boundary = part.boundary
    if not boundary:
        issues.append(
            FxfIssue(part.line, "E1001", f"{part.content_type} with no boundary")
        )
        part.body = "\n".join(lines.text[start:end])
        return
    boundaries.add(boundary)
    delimiter = "--" + boundary
    close = delimiter + "--"
    segments = []
    current = None
    closed = False
    for index in range(start, end):
        line = lines.text[index].rstrip(" \t")
        if line == close:
            if current is not None:
                segments.append((current, index))
            closed = True
            break
        if line == delimiter:
            if current is not None:
                segments.append((current, index))
            current = index + 1
    if not closed:
        if current is not None:
            segments.append((current, end))
        what = "never closed" if segments else "never used"
        issues.append(
            FxfIssue(
                part.line,
                "E1001",
                f'multipart boundary "{boundary}" is {what} '
                f"(no `{close if segments else delimiter}` line)",
            )
        )
    part.children = [
        _parse_entity(
            lines, seg_start, seg_end, part.content_type, issues, boundaries, depth + 1
        )
        for seg_start, seg_end in segments
    ]


# --- structure checks ----------------------------------------------------------

STRUCTURE_CODES = {
    "E1000": "not an FXF file (no top-level multipart Content-Type, or parts "
    "nested too deep)",
    "E1001": "a multipart boundary is missing, never used, or never closed",
    "E1002": "a line in the content equals a boundary, which splits the part",
    "E1003": "an item is missing Subject, X-Fixlet-ID or X-Fixlet-Type",
    "E1004": "an unknown X-Fixlet-Type",
    "E1005": "an X-Fixlet-ID used twice in one FXF",
    "E1006": "X-Fixlet-Default-Action names no action part",
    "E1007": "a cid: link with no action part, or an action part with no link",
    "E1008": "a SuccessCriteria or ActionSettings header that is not valid XML, "
    "has a DTD, or names no action part",
    "E1009": "a byte undefined in windows-1252, the FXF character set",
    "E1010": "a malformed header line, or a control character in a header",
    "E1011": "an evaluation period in none of the forms the platform writes",
    "E1012": "an empty X-Relevant-When",
    "E1013": "an x-bes-textfields-hash not in `sha256,<64 hex>` form",
    "E1014": "a release date in none of the forms the platform writes",
    "E1015": "a Subject (Title) that is empty or longer than 255 characters",
    "E1016": "an X-Fixlet-ID that is not a whole number from 1 to 2147483647",
    "W1000": "bare LF line endings (every FXF the platform writes uses CRLF)",
}

# The object types the platform writes in FXF (seen in a local corpus of
# BES Support and client __BESData files).
FIXLET_TYPES = frozenset({"Fixlet", "Task", "Analysis", "Baseline", "ComputerGroup"})
# `H:M:S` (hours unbounded), `N day(s)` (client files), or empty: all occur in
# real platform output.
PERIOD_RE = re.compile(r"^(?:\d+:[0-5]?\d:[0-5]?\d|\d+ days?)?$")
TEXTFIELDS_HASH_RE = re.compile(r"^sha256,[0-9A-Fa-f]{64}$")
# Release-date forms in real platform output: `16 Dec 2026` (site files),
# `12/16/2026` (client files), `2026-12-16` (rare, passed through), or empty.
RELEASE_DATE_FORMATS = ("%d %b %Y", "%m/%d/%Y", "%Y-%m-%d")
RELEASE_DATE_RE = re.compile(
    r"^(?:\d{1,2} [A-Za-z]{3} \d{4}|\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})$"
)
# A link group in the button area whose target is a URL rather than a cid:
# part (_has_url_link). The HTML patterns here and in _split_html are each
# searched forward only, so crafted markup cannot make a check slower than
# linear (review of PR #70).
A_TAG_RE = re.compile(r"<a\s", re.IGNORECASE)
URL_HREF_RE = re.compile(r"""href\s*=\s*["']https?://""", re.IGNORECASE)
START_LINK_RE = re.compile(r"\s*<!--\s*StartBESFixletLink\s*-->", re.IGNORECASE)
CID_LINK_RE = re.compile(r"""href\s*=\s*["']cid:([^"']+)["']""", re.IGNORECASE)
CONTROL_RE = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")
MAX_ID = 2147483647
MAX_TITLE = 255  # BES.xsd ObjectName and the database's Name varchar(255)

_XML_PARSER = etree.XMLParser(resolve_entities=False, no_network=True)


def validate_fxf(raw):
    """Parse and check FXF bytes; return every issue, sorted by line."""
    document = parse_fxf(raw)
    issues = document.issues + check_fxf(document)
    return sorted(issues, key=lambda issue: issue.line)


def check_fxf(document):
    """Check a parsed FxfDocument beyond what parsing finds; return issues."""
    if document.flavour == "signed":
        return []
    issues = []
    if document.first_lf_line:
        issues.append(
            FxfIssue(
                document.first_lf_line,
                "W1000",
                "bare LF line ending; every FXF the platform writes uses CRLF",
            )
        )
    if not document.root.content_type.startswith("multipart/"):
        return issues  # E1000 already
    _check_parts(document.root, issues)
    textfields = document.root.header("x-bes-textfields-hash")
    if textfields is not None and not TEXTFIELDS_HASH_RE.match(textfields):
        issues.append(
            FxfIssue(
                document.root.header_line("x-bes-textfields-hash"),
                "E1013",
                f"x-bes-textfields-hash {textfields!r} is not `sha256,<64 hex>`",
            )
        )
    first_use = {}
    for item, _ancestors in document.walk_items():
        _check_item(item, document.flavour, first_use, issues)
    return issues


def _check_parts(part, issues):
    """Header-level checks on every part, and E1002 on related parts."""
    for header in part.headers:
        name = header.name.lower()
        if CONTROL_RE.search(header.value):
            issues.append(
                FxfIssue(
                    header.line,
                    "E1010",
                    f"control character in the {header.name} header",
                )
            )
        if name in (
            "x-relevance-evaluation-period",
            "x-relevance-child-evaluation-period",
        ) and not PERIOD_RE.match(header.value):
            issues.append(
                FxfIssue(
                    header.line,
                    "E1011",
                    f"{header.name} {header.value!r} is not H:M:S or `N days`",
                )
            )
        if name == "x-relevant-when" and not header.value.strip():
            issues.append(FxfIssue(header.line, "E1012", "empty X-Relevant-When"))
    for child in part.children:
        if part.content_type == "multipart/related" and child.content_type == "":
            issues.append(
                FxfIssue(
                    child.line,
                    "E1002",
                    f"a part with no Content-Type: a line in the content above "
                    f"equals the boundary `--{part.boundary}`, which splits the "
                    f"part there",
                )
            )
        _check_parts(child, issues)
    if part.inner is not None:
        _check_parts(part.inner, issues)


def _check_item(item, flavour, first_use, issues):
    for name in ("Subject", "X-Fixlet-ID", "X-Fixlet-Type"):
        if item.header(name) is None:
            issues.append(FxfIssue(item.line, "E1003", f"item has no {name} header"))
    subject = item.header("Subject")
    if subject is not None and not (0 < len(subject.strip()) <= MAX_TITLE):
        issues.append(
            FxfIssue(
                item.header_line("Subject"),
                "E1015",
                f"Subject is {'empty' if not subject.strip() else f'{len(subject)} characters'}"
                f"; a Title must be 1 to {MAX_TITLE} characters",
            )
        )
    fixlet_type = item.header("X-Fixlet-Type")
    if fixlet_type is not None and fixlet_type not in FIXLET_TYPES:
        issues.append(
            FxfIssue(
                item.header_line("X-Fixlet-Type"),
                "E1004",
                f"unknown X-Fixlet-Type {fixlet_type!r}; expected one of "
                + ", ".join(sorted(FIXLET_TYPES)),
            )
        )
    _check_id(item, first_use, issues)
    _check_release_date(item, issues)
    if flavour == "site":
        _check_actions(item, issues)
    _check_action_headers(item, flavour, issues)


def _check_id(item, first_use, issues):
    value = item.header("X-Fixlet-ID")
    if value is None:
        return
    line = item.header_line("X-Fixlet-ID")
    if not value.isascii() or not value.isdigit() or not 0 < int(value) <= MAX_ID:
        issues.append(
            FxfIssue(
                line,
                "E1016",
                f"X-Fixlet-ID {value!r} is not a whole number from 1 to {MAX_ID}; "
                "the root does not gather such an item",
            )
        )
        return
    number = int(value)
    if number in first_use:
        issues.append(
            FxfIssue(
                line,
                "E1005",
                f"X-Fixlet-ID {number} is also used at line {first_use[number]}",
            )
        )
    else:
        first_use[number] = line


def _check_release_date(item, issues):
    value = item.header("X-Fixlet-Source-Release-Date")
    if not value:
        return
    if RELEASE_DATE_RE.match(value):
        for form in RELEASE_DATE_FORMATS:
            try:
                # only checks the calendar date exists; no time zone involved
                datetime.datetime.strptime(value, form)  # noqa: DTZ007
                return
            except ValueError:
                continue
    issues.append(
        FxfIssue(
            item.header_line("X-Fixlet-Source-Release-Date"),
            "E1014",
            f"release date {value!r} is not a real date in `16 Dec 2026`, "
            "`12/16/2026` or `2026-12-16` form",
        )
    )


def _action_parts(item):
    return {
        part.header("Content-id"): part
        for part in item.parts
        if part.header("Content-id") is not None
    }


def _check_actions(item, issues):
    """E1006/E1007: links, action parts and the default action agree (site only)."""
    actions = _action_parts(item)
    html = next((p for p in item.parts if p.content_type == "text/html"), None)
    linked = {}
    if html is not None:
        for offset, line in enumerate(html.body.split("\n")):
            for target in CID_LINK_RE.findall(line):
                linked.setdefault(target, html.body_line + offset)
    for target, line in linked.items():
        if target not in actions:
            issues.append(
                FxfIssue(line, "E1007", f"link to cid:{target} has no action part")
            )
    for content_id, part in actions.items():
        if content_id not in linked:
            issues.append(
                FxfIssue(
                    part.header_line("Content-id"),
                    "E1007",
                    f"action part {content_id} has no cid: link in the Description",
                )
            )
    default = item.header("X-Fixlet-Default-Action")
    # A URL action has no part: its link is a plain http(s) href, by ID only.
    url_links = html is not None and _has_url_link(html.body)
    if default is not None and default not in actions and not url_links:
        issues.append(
            FxfIssue(
                item.header_line("X-Fixlet-Default-Action"),
                "E1006",
                f"X-Fixlet-Default-Action {default!r} names no action part",
            )
        )


def _has_url_link(html):
    """Whether `html` has a link group (`<a ...>` then the link marker) to a URL."""
    position = 0
    while True:
        tag = A_TAG_RE.search(html, position)
        if tag is None:
            return False
        close = html.find(">", tag.end())
        if close == -1:
            return False  # no later tag can be closed either
        if URL_HREF_RE.search(html, tag.start(), close) and START_LINK_RE.match(
            html, close + 1
        ):
            return True
        position = close + 1


def _has_dtd(element):
    docinfo = element.getroottree().docinfo
    return bool(docinfo.doctype) or docinfo.internalDTD is not None


def _action_xml_holder(value):
    """Parse a SuccessCriteria/ActionSettings value; None if E1008 reports it."""
    try:
        holder = etree.fromstring(value.encode("utf-8"), _BLANKLESS_PARSER)
    except etree.XMLSyntaxError:
        return None
    return None if _has_dtd(holder) else holder


def _check_action_headers(item, flavour, issues):
    """E1008: SuccessCriteria/ActionSettings headers hold XML for a real action."""
    actions = _action_parts(item)
    for header in item.headers:
        if header.name.lower() not in ("successcriteria", "actionsettings"):
            continue
        try:
            element = etree.fromstring(header.value.encode("utf-8"), _XML_PARSER)
        except etree.XMLSyntaxError as error:
            issues.append(
                FxfIssue(
                    header.line,
                    "E1008",
                    f"{header.name} header is not well-formed XML: {error}",
                )
            )
            continue
        if _has_dtd(element):
            issues.append(
                FxfIssue(
                    header.line,
                    "E1008",
                    f"{header.name} header has a DTD (<!DOCTYPE>), which BigFix "
                    "rejects",
                )
            )
            continue
        content_id = element.get("ContentID")
        if flavour == "site" and content_id not in actions:
            issues.append(
                FxfIssue(
                    header.line,
                    "E1008",
                    f"{header.name} header names ContentID {content_id!r}, "
                    "which is no action part",
                )
            )


# --- FXF -> BES -------------------------------------------------------------------

# Item types fxf_to_bes rebuilds. A Baseline's components and a ComputerGroup's
# membership are not carried in a form v1 maps back, so those give (None, []).
CONVERTED_TYPES = frozenset({"Fixlet", "Task", "Analysis"})

# BES objects that pass BES.xsd but that a root's repository-site validation
# rejects, failing the whole site's sync (seen on a root, 2026-12-17:
# "Object Type Not Supported"). A Baseline and an Analysis gathered.
REPO_SITE_UNSUPPORTED_TYPES = frozenset({"ComputerGroup"})

# FXF headers that become one BES element each, in BES.xsd order after
# Relevance. Every other item header (bar those in STRUCTURAL_HEADERS) becomes
# a MIMEField, keeping its name as written.
HEADER_ELEMENTS = (
    ("X-Fixlet-Category", "Category"),
    ("X-Fixlet-Download-Size", "DownloadSize"),
    ("X-Fixlet-Source", "Source"),
    ("X-Fixlet-Source-ID", "SourceID"),
    ("X-Fixlet-Source-Release-Date", "SourceReleaseDate"),
    ("X-Fixlet-Source-Severity", "SourceSeverity"),
    ("X-Fixlet-CVE", "CVENames"),
    ("X-Fixlet-SANS", "SANSID"),
)
STRUCTURAL_HEADERS = frozenset(
    {
        "subject",
        "x-relevant-when",
        "x-fixlet-id",
        "x-fixlet-type",
        "x-fixlet-default-action",
        "successcriteria",
        "actionsettings",
        "content-type",
        "mime-version",
    }
    | {name.lower() for name, _ in HEADER_ELEMENTS}
)
# FXF header (lowercased) -> the BES element it carries.
FIELD_HEADERS = {header.lower(): element for header, element in HEADER_ELEMENTS}
# Headers FXF uses for the item itself: a MIMEField of one of these names
# cannot be written (E1020).
ITEM_HEADERS = STRUCTURAL_HEADERS - set(FIELD_HEADERS)

# Elements a value that is empty in the FXF is left out for, because BES.xsd
# types them (nonNegativeInteger, a date) and an empty one would not validate.
OMIT_WHEN_EMPTY = frozenset({"DownloadSize", "SourceReleaseDate"})

ANALYSIS_TEMPLATE = "application/x-bigfix-analysis-template"
PROPERTY_TYPE = "application/x-bigfix-itclient-property"
CDATA_ELEMENTS = frozenset({"Description", "Relevance", "ActionScript", "Property"})
XSI = "http://www.w3.org/2001/XMLSchema-instance"


def _marker(name):
    return re.compile(rf"<!--\s*{name}\s*-->", re.IGNORECASE)


MESSAGE_START_RE = _marker("StartBESFixletMessage")
MESSAGE_END_RE = _marker("EndBESFixletMessage")
BUTTON_AREA_RE = _marker("StartFixletButtonArea")
BUTTON_AREA_END_RE = _marker("EndFixletButtonArea")
PRELINK_END_RE = _marker("EndBESFixletPrelink")
LINK_END_RE = re.compile(r"<!--\s*EndBESFixletLink\s*-->\Z", re.IGNORECASE)
POSTLINK_START_RE = _marker("StartBESFixletPostlink")
POSTLINK_END_RE = _marker("EndBESFixletPostlink")
# What starts a link group: its prelink, or the anchor itself.
GROUP_START_RE = re.compile(
    r"<!--\s*StartBESFixletPrelink\s*-->"
    r"|(?P<anchor><a\s+href\s*=\s*[\"'](?P<href>[^\"']*)[\"']\s*>)",
    re.IGNORECASE,
)
ANCHOR_RE = re.compile(
    r"\s*<a\s+href\s*=\s*[\"'](?P<href>[^\"']*)[\"']\s*>", re.IGNORECASE
)
ANCHOR_CLOSE_RE = re.compile(r"</a>", re.IGNORECASE)
HMS_RE = re.compile(r"^(\d+):(\d+):(\d+)$")
DAYS_RE = re.compile(r"^(\d+) days?$")

_BLANKLESS_PARSER = etree.XMLParser(
    resolve_entities=False, no_network=True, remove_blank_text=True
)


def fxf_to_bes(item, ancestors):
    """Rebuild BES XML from one FXF item; return (bytes or None, issues).

    `ancestors` are the digests above the item (from walk_items): relevance an
    item repeats from them, as BES Support's FXFs do, is not its own and is
    dropped. Baselines, ComputerGroups and items of no known type give
    (None, []): check_fxf reports what is wrong with the latter. Problems
    check_fxf already reports (a bad date, SuccessCriteria XML that does not
    parse) leave the element out rather than being reported twice. The one
    finding is E1024: the rebuilt BES fails BES.xsd.
    """
    kind = item.header("X-Fixlet-Type")
    if kind not in CONVERTED_TYPES:
        return None, []
    try:
        root = _build_bes(item, ancestors, kind)
    except ValueError as error:  # lxml refuses control characters in text
        return None, [
            FxfIssue(item.line, "E1024", f"item cannot be written as BES XML: {error}")
        ]
    etree.indent(root, space="\t")
    bes = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        + etree.tostring(root, encoding="UTF-8", xml_declaration=False)
        + b"\n"
    )
    return bes, _schema_issues(bes, item)


def _schema_issues(bes, item):
    from pre_commit_bigfix import bes_common  # pylint: disable=import-outside-toplevel

    errors = bes_common.schema_errors(bes, "item.bes")
    if not errors:
        return []
    more = f" (and {len(errors) - 1} more)" if len(errors) > 1 else ""
    return [
        FxfIssue(
            item.line,
            "E1024",
            f"item converted to BES fails BES.xsd: {errors[0]}{more}",
        )
    ]


def _build_bes(item, ancestors, kind):
    root = etree.Element("BES", nsmap={"xsi": XSI})
    root.set(f"{{{XSI}}}noNamespaceSchemaLocation", "BES.xsd")
    content = etree.SubElement(root, kind)
    _text(content, "Title", item.header("Subject", ""))
    html = next((p.body for p in item.parts if p.content_type == "text/html"), "")
    description, links, _outside = _split_html(html)
    _text(content, "Description", description)
    for relevance in _own_relevance(item, ancestors):
        _text(content, "Relevance", relevance)
    for header, element in HEADER_ELEMENTS:
        # The last value that is not empty, as a root reads a repeated header
        # (seen: a MIMEField named like the header, W1021, which comes after
        # it, wins). An empty header is an absent field, so it never wins.
        values = item.header_all(header)
        value = next(
            (v for v in reversed(values) if v != ""), values[0] if values else None
        )
        if value is None or (value == "" and element in OMIT_WHEN_EMPTY):
            continue
        if element == "SourceReleaseDate":
            value = _iso_date(value)
            if value is None:
                continue
        _text(content, element, value)
    for header in item.headers:
        if header.name.lower() not in STRUCTURAL_HEADERS:
            field_element = etree.SubElement(content, "MIMEField")
            _text(field_element, "Name", header.name)
            _text(field_element, "Value", header.value)
    if kind == "Analysis":
        _add_properties(content, item)
    else:
        _add_actions(content, item, links)
    return root


def _text(parent, tag, value):
    element = etree.SubElement(parent, tag)
    if value:
        element.text = (
            etree.CDATA(value)
            if tag in CDATA_ELEMENTS and "]]>" not in value
            else value
        )
    return element


class _Forward:
    """Search one pattern in one text at positions that only move forward.

    A failed search is remembered, and a match is reused until the position
    passes it, so all the searches together read the text about once.
    """

    def __init__(self, pattern, text):
        self.pattern, self.text = pattern, text
        self.found, self.none_from = None, None

    def search(self, position):
        if self.none_from is not None and position >= self.none_from:
            return None
        if self.found is None or self.found.start() < position:
            self.found = self.pattern.search(self.text, position)
            if self.found is None:
                self.none_from = position
        return self.found


def _split_html(html):
    """Split an item's text/html body; return (description, links, outside).

    `links` maps each cid: target to its (prelink, link, postlink) text.
    `outside` holds the html before the message markers and after the button
    area, which no BES element carries.
    """
    outside = {}
    start = MESSAGE_START_RE.search(html)
    end = start and MESSAGE_END_RE.search(html, start.end())
    if end:
        description = html[start.end() : end.start()]
        rest = html[: start.start()] + html[end.end() :]
        outside["before the message"] = html[: start.start()].strip()
    else:
        area = BUTTON_AREA_RE.search(html)
        description = (html[: area.start()] if area else html).rstrip("\n")
        rest = html[area.start() :] if area else ""
    area_end = BUTTON_AREA_END_RE.search(rest)
    if area_end:
        outside["after the button area"] = rest[area_end.end() :].strip()
    return description, _link_groups(rest), outside


def _link_groups(html):
    """Each cid: link group's (prelink, link, postlink) text, first one kept.

    A group is an optional prelink right before `<a href=...>`, the link text
    up to `</a>` (less the link markers), and an optional postlink right after.
    """
    links = {}
    prelink_end = _Forward(PRELINK_END_RE, html)
    close = _Forward(ANCHOR_CLOSE_RE, html)
    postlink_end = _Forward(POSTLINK_END_RE, html)
    position = 0
    while True:
        token = GROUP_START_RE.search(html, position)
        if token is None:
            return links
        prelink = ""
        anchor = token if token.group("anchor") else None
        if anchor is None:
            pre_end = prelink_end.search(token.end())
            anchor = pre_end and ANCHOR_RE.match(html, pre_end.end())
            if not anchor:
                position = token.end()
                continue
            prelink = html[token.end() : pre_end.start()]
        closed = close.search(anchor.end())
        if closed is None:
            return links  # no later anchor is closed either
        link = html[anchor.end() : closed.start()].lstrip()
        start_link = START_LINK_RE.match(link)
        if start_link:
            link = link[start_link.end() :]
        link = link.rstrip()
        marker = link.rfind("<!--")
        if marker != -1 and LINK_END_RE.match(link, marker):
            link = link[:marker]
        position = closed.end()
        while position < len(html) and html[position] in " \t":
            position += 1
        postlink = ""
        post_start = POSTLINK_START_RE.match(html, position)
        post_end = post_start and postlink_end.search(post_start.end())
        if post_end:
            postlink = html[post_start.end() : post_end.start()]
            position = post_end.end()
        href = anchor.group("href")
        if href.lower().startswith("cid:"):
            links.setdefault(href[4:], (prelink, link, postlink))


def _own_relevance(item, ancestors):
    """The item's relevance, less a prefix that repeats its ancestors' relevance."""
    relevance = item.header_all("X-Relevant-When")
    inherited = [
        value for digest in ancestors for value in digest.header_all("X-Relevant-When")
    ]
    if (
        inherited
        and len(relevance) > len(inherited)
        and relevance[: len(inherited)] == inherited
    ):
        return relevance[len(inherited) :]
    return relevance


def _iso_date(value):
    for form in RELEASE_DATE_FORMATS:
        try:
            # Naive on purpose: a release date is a calendar date, not an instant.
            day = datetime.datetime.strptime(value.strip(), form)  # noqa: DTZ007
        except ValueError:
            continue
        return day.strftime("%Y-%m-%d")
    return None


def period_to_iso(period):
    """Turn an FXF evaluation period (`12:0:0`, `1 day`) into ISO 8601 (`PT12H`).

    Returns None for an empty or unrecognized period (check_fxf reports the
    latter as E1011).
    """
    period = period.strip()
    days = DAYS_RE.match(period)
    if days:
        return f"P{int(days.group(1))}D"
    hms = HMS_RE.match(period)
    if not hms:
        return None
    parts = [
        f"{int(number)}{unit}"
        for number, unit in zip(hms.groups(), "HMS")
        if int(number)
    ]
    return "PT" + ("".join(parts) or "0S")


def _add_properties(content, item):
    for part in item.parts:
        if part.content_type != ANALYSIS_TEMPLATE or part.inner is None:
            continue
        for prop in part.inner.parts:
            if prop.content_type != PROPERTY_TYPE:
                continue
            element = _text(content, "Property", prop.body)
            element.set("Name", prop.header("Subject", ""))
            element.set("ID", prop.header("X-Property-ID", ""))
            period = period_to_iso(prop.header("X-Relevance-Evaluation-Period", ""))
            if period:
                element.set("EvaluationPeriod", period)


def _add_actions(content, item, links):
    parts = {
        content_id: part
        for content_id, part in _action_parts(item).items()
        if part.content_type not in (ANALYSIS_TEMPLATE, "text/html")
    }
    default = item.header("X-Fixlet-Default-Action")
    order = sorted(parts, key=lambda content_id: content_id != default)
    extras = _action_xml(item)
    for content_id in order:
        part = parts[content_id]
        tag = "DefaultAction" if content_id == default else "Action"
        action = etree.SubElement(content, tag, ID=content_id)
        if content_id in links:
            description = etree.SubElement(action, "Description")
            for name, value in zip(("PreLink", "Link", "PostLink"), links[content_id]):
                _text(description, name, value)
        script = _text(action, "ActionScript", part.body)
        mime_type = (part.header("Content-Type") or "").split(";", 1)[0].strip()
        script.set("MIMEType", mime_type)
        for child in extras.get(content_id, []):
            action.append(child)


def _action_xml(item):
    """Map each ContentID to its SuccessCriteria/ActionSettings elements."""
    found = {}
    for header in ("SuccessCriteria", "ActionSettings"):
        for value in item.header_all(header):
            holder = _action_xml_holder(value)
            if holder is None:
                continue  # check_fxf reports it (E1008)
            for child in holder:
                child.tail = None
                found.setdefault(holder.get("ContentID"), []).append(child)
    return found


# --- BES -> FXF -------------------------------------------------------------------
#
# The writer reproduces what a BigFix 11 root publishes for a repository site,
# as far as real output has shown it; tests/examples/FXF-BES/README.md lists
# the choices no sample has confirmed yet.

MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)
# a numeric ID, then a space or a hyphen, as bes-siterepo-validate-layout
# reads it: `42- Name.bes` (the form its E809 writes), `42 Name.bes`
ID_PREFIX_RE = re.compile(r"^([0-9]+)[ -]")
# BES.xsd's default for an ActionScript with no MIMEType ("schema-default").
DEFAULT_SCRIPT_TYPE = "application/x-Fixlet-Windows-Shell"
ISO_PERIOD_RE = re.compile(
    r"^P(?:(\d+)D)?(?:T(?=\d)(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$"
)
STRING_LITERAL_RE = re.compile(r'"[^"]*"')
FXF_CHARSET = "cp1252"
PLACEHOLDER_ID = "1"  # E1016 rejects 0
DIGEST_PERIODS = (
    "X-Relevance-Evaluation-Period: 0:0:1",
    "X-Relevance-Child-Evaluation-Period: 0:0:1",
)
# BES elements written as an item header, after X-Fixlet-Default-Action.
ELEMENT_HEADERS = (
    ("Source", "X-Fixlet-Source"),
    ("SourceSeverity", "X-Fixlet-Source-Severity"),
    ("SourceID", "X-Fixlet-Source-ID"),
    ("SourceReleaseDate", "X-Fixlet-Source-Release-Date"),
    ("DownloadSize", "X-Fixlet-Download-Size"),
    ("CVENames", "X-Fixlet-CVE"),
    ("SANSID", "X-Fixlet-SANS"),
)
# Elements whose text lands on one header line: a line break there is lost.
HEADER_TEXT_ELEMENTS = frozenset({"Title", "Category", "Name", "Value"}) | {
    element for element, _ in ELEMENT_HEADERS
}
# Action children that each one-line XML header carries, in schema order. A
# root writes no SuccessCriteriaLocked (nor does its REST export hold it).
ACTION_XML_HEADERS = (
    ("ActionSettings", "ActionSettings", ("Settings", "SettingsLocks")),
    ("SuccessCriteria", "ActionSuccessCriteria", ("SuccessCriteria",)),
)
# Item types a root writes an empty header for when they lack one of
# EMPTY_HEADER_ELEMENTS. Seen: X-Fixlet-Download-Size for Tasks and a
# Baseline, X-Fixlet-Source-Severity for Tasks; the rest are assumed (a
# Fixlet has a Task's fields). An Analysis gets neither header.
EMPTY_HEADER_TYPES = frozenset({"Fixlet", "Task", "Baseline"})
EMPTY_HEADER_ELEMENTS = frozenset({"DownloadSize", "SourceSeverity"})
# Item types bes_to_fxf writes: those fxf_to_bes rebuilds, and Baselines.
WRITTEN_TYPES = CONVERTED_TYPES | {"Baseline"}
# What a root trims from a Description's ends (seen: spaces and line breaks;
# tabs are assumed).
TRIMMED = " \t\r\n"
# A Baseline's default action, as a root writes it: an empty part.
BASELINE_ACTION = "BaselineActionLinkContentID"
BASELINE_LINK = ("Click ", "here", " to deploy this action group.")
ACTION_LINK = (
    "<!-- StartBESFixletPrelink -->{0}<!-- EndBESFixletPrelink -->"
    '<a href="cid:{3}"><!-- StartBESFixletLink -->{1}<!-- EndBESFixletLink --></a>'
    "<!-- StartBESFixletPostlink -->{2}<!-- EndBESFixletPostlink -->"
)
ANALYSIS_LINK = (
    "<!-- StartBESFixletPrelink -->Click <!-- EndBESFixletPrelink -->"
    '<A href="cid:Action1"><!-- StartBESFixletLink -->here<!-- EndBESFixletLink --></a> '
    "<!-- StartBESFixletPostlink --> to __BESConsole_activate_or_stop this analysis."
    "<!-- EndBESFixletPostlink -->"
)


def bes_to_fxf(bes, path, folder=(), site_relevance=None):
    """Write one BES item as a site-flavour FXF; return (bytes or None, issues).

    `path` is the item's file: its `<ID> ` or `<ID>-` name prefix becomes
    X-Fixlet-ID (PLACEHOLDER_ID when there is none, which
    bes-siterepo-validate-layout reports). `folder` names the digests from
    the top folder down to the item's own; by default it is just the file's
    directory. `site_relevance`
    (the site.xml relevance) goes on the top digest. Issue lines are lines of
    the BES file. Fixlets, Tasks, Analyses and Baselines are written; other
    non-item content gives (None, []), a ComputerGroup gives (None, [E1023]) and GroupRelevance (None, [E1021]),
    as a root's repository-site validation rejects both. Of a file that holds
    several objects, the first is written: how a root numbers the others is
    not known (check_bes_round_trip checks each).
    """
    root = etree.fromstring(bes, _XML_PARSER)
    return _object_fxf(next(iter(_elements(root)), None), path, folder, site_relevance)


def _object_fxf(content, path, folder=(), site_relevance=None):
    """Write one object element of a parsed BES file, as bes_to_fxf does."""
    path = Path(path)
    lines, issues = _object_lines(content, path)
    if lines is None:
        return None, issues
    names = list(folder) or [path.parent.name or "Site"]

    def nest(depth):
        inner = (lambda _counter: lines) if depth == len(names) - 1 else nest(depth + 1)
        relevance = site_relevance if depth == 0 else None
        return lambda counter: _digest_lines(names[depth], relevance, [inner], counter)

    return _encode(nest(0)([0])), issues


def build_site_fxf(source_dir, top):
    """Write `<top>.fxf` for a repository site checkout.

    `source_dir` holds siteConfig.xml (whose BesFileDir names the content
    folder) and, optionally, site.xml. Returns (bytes, [(path, issue)]), or
    (None, []) when `top` holds no .bes file, as a root publishes no FXF for
    a folder of only digest.xml. Raises ValueError without a BesFileDir, or
    for a digest.xml that is not well-formed.

    As a root does, digests are numbered across the site: the top folders
    holding .bes files are taken in name order, so `top`'s numbers follow
    those of the folders before it.
    """
    source_dir = Path(source_dir)
    config = source_dir / "siteConfig.xml"
    content = None
    if config.is_file():
        content = etree.parse(str(config), _XML_PARSER).findtext("BesFileDir")
    if not content or not content.strip():
        raise ValueError(f"{config} names no BesFileDir")
    content_dir = source_dir / content.strip()
    folder = content_dir / top
    if not _has_bes(folder):
        return None, []
    # digests the site's earlier FXFs number first
    start = sum(
        _digest_count(other)
        for other in content_dir.iterdir()
        if other.name < top and _has_bes(other)
    )
    site_xml = source_dir / "site.xml"
    relevance = []
    if site_xml.is_file():
        relevance = [
            r.text or ""
            for r in etree.parse(str(site_xml), _XML_PARSER).findall("Relevance")
        ]
    issues = []
    lines = _folder_lines(folder, top, relevance, issues, top=True)([start])
    return _encode(lines), issues


def _has_bes(folder):
    return folder.is_dir() and any(
        p.suffix.lower() == ".bes" for p in folder.rglob("*")
    )


def _digest_count(folder):
    """How many digests `folder` (which holds .bes files) is written as."""
    return 1 + sum(_digest_count(sub) for sub in folder.iterdir() if _has_bes(sub))


def _digest_settings(folder):
    """The relevance and period header lines a folder's digest.xml gives.

    Returns (relevance list, period lines); a folder without digest.xml, or a
    digest.xml without periods, keeps DIGEST_PERIODS.
    """
    path = folder / "digest.xml"
    if not path.is_file():
        return [], DIGEST_PERIODS
    try:
        digest = etree.parse(str(path), _XML_PARSER).getroot()
    except etree.XMLSyntaxError as exc:
        raise ValueError(f"{path} is not well-formed XML: {exc}") from exc
    periods = list(DIGEST_PERIODS)
    for index, element in enumerate(
        ("DigestRelevanceEvaluationPeriod", "ChildEvaluationPeriod")
    ):
        value = (digest.findtext(element) or "").strip()
        if value:
            name = periods[index].split(":", 1)[0]
            periods[index] = f"{name}: {iso_to_period(value) or value}"
    relevance = [r.text for r in digest.findall("Relevance") if (r.text or "").strip()]
    return relevance, tuple(periods)


def _folder_lines(folder, name, relevance, issues, top=False):
    """A function of the digest counter giving the lines of `folder`'s digest.

    A sub-folder's digest.xml gives its relevance and periods (a top
    folder's is not applied: no root output shows one). As a root writes
    them, sub-digests come before the folder's own items.
    """
    periods = DIGEST_PERIODS
    if not top:
        relevance, periods = _digest_settings(folder)

    def item(path):
        def render(_counter):
            lines, found = _item_lines(path.read_bytes(), path)
            issues.extend((path, issue) for issue in found)
            return lines

        return render

    files = sorted(
        (p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".bes"),
        key=_item_order,
    )
    folders = sorted((p for p in folder.iterdir() if _has_bes(p)), key=lambda p: p.name)
    entries = [_folder_lines(sub, sub.name, None, issues) for sub in folders]
    entries += [item(p) for p in files]
    return lambda counter: _digest_lines(name, relevance, entries, counter, periods)


def _item_order(path):
    prefix = ID_PREFIX_RE.match(path.name)
    return (0, int(prefix.group(1)), path.name) if prefix else (1, 0, path.name)


def _digest_lines(name, relevance, entries, counter, periods=DIGEST_PERIODS):
    """Lines of one digest; `entries` are functions of the counter giving lines.

    A digest takes its number when it starts, before its children, so the
    numbers run in document order. An entry giving None (content v1 does not
    write) is left out.
    """
    counter[0] += 1
    boundary = f"D{counter[0]}D"
    lines = ["MIME-Version: 1.0", f"Subject: {name}"]
    lines += [f"X-Relevant-When: {_flat(r).strip()}" for r in relevance or ()]
    lines += [
        *periods,
        f'Content-Type: multipart/digest; boundary="{boundary}"',
        "",
    ]
    for entry in entries:
        body = entry(counter)
        if body is not None:
            lines += [f"--{boundary}", "", *body]
    lines.append(f"--{boundary}--")
    return lines


def _encode(lines):
    return ("\r\n".join(lines) + "\r\n").encode(FXF_CHARSET, errors="replace")


def _flat(text):
    return (text or "").replace("\r\n", " ").replace("\n", " ").replace("\r", " ")


def _item_lines(bes, path):
    """Lines of the item message for a file's first object (see _object_lines)."""
    root = etree.fromstring(bes, _XML_PARSER)
    return _object_lines(next(iter(_elements(root)), None), path)


def _object_lines(content, path):
    """Lines of one item message; (None, issues) for content v1 does not write."""
    if content is not None and content.tag in REPO_SITE_UNSUPPORTED_TYPES:
        return None, [
            FxfIssue(
                content.sourceline,
                "E1023",
                f"{content.tag} cannot be published to a repository site: the "
                "root's site validation rejects it (\"Object Type Not "
                'Supported") and the whole site fails to sync, though BES.xsd '
                "allows it; create it another way (the Console or the REST API)",
            )
        ]
    if content is None or content.tag not in WRITTEN_TYPES:
        return None, []
    group = content.find("GroupRelevance")
    if group is not None:
        return None, [
            FxfIssue(
                group.sourceline,
                "E1021",
                "GroupRelevance cannot be published to a repository site "
                "(the root's site validation rejects it); use Relevance "
                "(bes-relevance-convert-group converts it)",
            )
        ]
    issues = _writer_issues(content)
    prefix = ID_PREFIX_RE.match(path.name)
    fixlet_id = prefix.group(1) if prefix else PLACEHOLDER_ID
    actions = [e for e in content if e.tag in ("DefaultAction", "Action")]
    actions.sort(key=lambda e: e.tag != "DefaultAction")
    headers = [("Subject", content.findtext("Title"))]
    headers += [
        ("X-Relevant-When", _flat(r.text).strip()) for r in content.findall("Relevance")
    ]
    baseline = content.tag == "Baseline"
    if baseline:
        included = _baseline_relevance(content)
        if included:
            headers.append(("X-Relevant-When", included))
    headers += [
        ("X-Fixlet-ID", fixlet_id),
        ("X-Fixlet-Category", content.findtext("Category") or ""),
    ]
    default = content.find("DefaultAction")
    if baseline:
        headers.append(("X-Fixlet-Default-Action", BASELINE_ACTION))
    elif default is not None:
        headers.append(("X-Fixlet-Default-Action", default.get("ID")))
    for element, header in ELEMENT_HEADERS:
        found = content.find(element)
        if found is None:
            if element in EMPTY_HEADER_ELEMENTS and content.tag in EMPTY_HEADER_TYPES:
                headers.append((header, ""))
            continue
        value = found.text or ""
        if element == "SANSID" and not value.strip():
            continue  # a root writes no X-Fixlet-SANS for an empty SANSID
        headers.append(
            (header, _fxf_date(value) if element == "SourceReleaseDate" else value)
        )
    for header, holder, children in ACTION_XML_HEADERS:
        for action in actions:
            kept = [e for e in action if e.tag in children]
            if kept:
                inner = " ".join(_one_line(e) for e in kept)
                content_id = _attr(action.get("ID"))
                value = (
                    '<?xml version="1.0" encoding="UTF-8"?> '
                    f'<{holder} ContentID="{content_id}"> {inner} </{holder}>'
                )
                headers.append((header, value))
    collection = content.find("BaselineComponentCollection")
    if baseline and collection is not None:
        headers.append(("componentsxml", _components_xml(collection)))
    # A root writes MIMEFields in name order ("mimefield-order"); that case
    # does not count is assumed. The sort is stable: fields of one name keep
    # their order.
    headers += sorted(
        (
            (m.findtext("Name") or "", m.findtext("Value") or "")
            for m in content.findall("MIMEField")
            if (m.findtext("Name") or "").lower() not in ITEM_HEADERS
        ),
        key=lambda field: field[0].lower(),
    )
    boundary = f"F{fixlet_id}"
    headers += [
        ("X-Fixlet-Type", content.tag),
        ("Content-Type", f'multipart/related; boundary="{boundary}"'),
    ]
    lines = [f"{name}: {_flat(value)}" for name, value in headers]
    lines += ["", f"--{boundary}", "Content-Type: text/html; charset=us-ascii", ""]
    lines.append(
        "<!-- StartBESFixletMessage -->"
        f"{_flat(content.findtext('Description')).strip(TRIMMED)}"
        "<!-- EndBESFixletMessage -->"
    )
    lines.append("<!-- StartFixletButtonArea -->")
    if content.tag == "Analysis":
        links = ANALYSIS_LINK
    elif baseline:
        links = ACTION_LINK.format(*BASELINE_LINK, BASELINE_ACTION)
    else:
        links = "".join(
            ACTION_LINK.format(
                *(
                    action.findtext(f"Description/{n}") or ""
                    for n in ("PreLink", "Link", "PostLink")
                ),
                action.get("ID"),
            )
            for action in actions
        )
    lines += [links + "<!-- EndFixletButtonArea -->", ""]
    if content.tag == "Analysis":
        lines += _analysis_template_lines(content, fixlet_id, boundary)
    elif baseline:
        lines += [
            f"--{boundary}",
            f"Content-id: {BASELINE_ACTION}",
            f"Content-Type: {DEFAULT_SCRIPT_TYPE}",
            "",
            "",
        ]
    else:
        for number, action in enumerate(actions, 1):
            # BES.xsd requires an ActionScript, but the writer does not
            # depend on it: bes-schema-validate reports a missing one.
            script = action.find("ActionScript")
            if script is None:
                script = etree.Element("ActionScript")
            mime_type = script.get("MIMEType", DEFAULT_SCRIPT_TYPE)
            lines += [
                f"--{boundary}",
                f"Content-id: {action.get('ID')}",
                f"Content-Type: {mime_type}",
                "",
            ]
            lines += _body_lines(script.text)
            if number < len(actions):
                lines.append("")  # a root ends all but the last with a blank line
    lines.append(f"--{boundary}--")
    return lines, issues


def _baseline_relevance(content):
    """The relevance a root adds to a Baseline: its included components'."""
    terms = []
    for component in content.iter("BaselineComponent"):
        if (component.get("IncludeInRelevance") or "").strip() not in ("true", "1"):
            continue
        relevance = _flat(component.findtext("Relevance")).strip()
        if relevance:  # one with none adds no term (no root output shows one)
            terms.append(f"(exists true whose (if true then ({relevance}) else false))")
    return " OR ".join(terms)


def _components_xml(collection):
    """A Baseline's components as a root writes its componentsxml header."""
    return '<?xml version="1.0" encoding="UTF-8"?>' + _compact_xml(collection)


def _compact_xml(element):
    """One-line XML: attributes in name order, no whitespace between elements."""
    attrs = "".join(
        f' {name}="{_attr(value)}"' for name, value in sorted(element.attrib.items())
    )
    children = _elements(element)
    if children:
        inner = "".join(_compact_xml(child) for child in children)
    elif element.tag in ("ActionScript", "Relevance"):
        inner = _cdata_lines(element.text)
    else:
        inner = (
            (element.text or "")
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )
    return f"<{element.tag}{attrs}>{inner}</{element.tag}>"


def _cdata_lines(text):
    """Each line its own CDATA section, joined by an escaped CR LF.

    Line breaks at either end are trimmed; a ]]> splits its section.
    """
    lines = (text or "").strip("\r\n").replace("\r\n", "\n").split("\n")
    return "&#x0D;&#x0A;".join(
        "<![CDATA[" + line.replace("]]>", "]]]]><![CDATA[>") + "]]>" for line in lines
    )


def _analysis_template_lines(content, fixlet_id, boundary):
    inner = f"AF{fixlet_id}"
    lines = [
        f"--{boundary}",
        "Content-id: Action1",
        f"Content-Type: {ANALYSIS_TEMPLATE}",
        "",
        f'Content-Type: multipart/related; boundary="{inner}"',
        "",
    ]
    for prop in content.findall("Property"):
        lines += [
            f"--{inner}",
            f"Content-Type: {PROPERTY_TYPE}; charset=us-ascii",
            f"Subject: {_flat(prop.get('Name'))}",
            f"X-Property-ID: {prop.get('ID', '')}",
        ]
        period = prop.get("EvaluationPeriod")
        if period is not None:
            lines.append(
                f"X-Relevance-Evaluation-Period: {iso_to_period(period) or period}"
            )
        lines += ["", *_body_lines(strip_relevance_comments(prop.text))]
    lines.append(f"--{inner}--")
    return lines


# A string literal (kept whole) or a /* */ comment, in relevance.
_COMMENT_OR_STRING_RE = re.compile(r'"[^"]*"|/\*.*?\*/', re.DOTALL)


def strip_relevance_comments(text):
    """Remove /* */ comments from relevance, as a root does in Property text.

    Each comment becomes one space, and the text is then trimmed; text with
    no whole comment is returned as is. A comment inside a string is kept
    (no root output shows that case).
    """
    text = text or ""
    if "/*" not in text:
        return text
    found = []

    def replace(match):
        if match.group().startswith('"'):
            return match.group()
        found.append(match)
        return " "

    stripped = _COMMENT_OR_STRING_RE.sub(replace, text)
    return stripped.strip() if found else text


def _body_lines(text):
    return (text or "").replace("\r\n", "\n").split("\n")


def _fxf_date(value):
    try:
        # Naive on purpose: a release date is a calendar date, not an instant.
        day = datetime.datetime.strptime(value.strip(), "%Y-%m-%d")  # noqa: DTZ007
    except ValueError:
        return value  # written as found, so check_fxf's E1014 reports it
    return f"{day.day:02d} {MONTHS[day.month - 1]} {day.year}"


def _one_line(element):
    """Serialize `element` the way FXF's one-line XML headers hold it."""
    attrs = "".join(
        f' {name}="{_attr(value)}"' for name, value in element.attrib.items()
    )
    children = [e for e in element if isinstance(e.tag, str)]
    if children:
        inner = " ".join(_one_line(child) for child in children)
        return f"<{element.tag}{attrs}> {inner} </{element.tag}>"
    text = (
        _flat(element.text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return f"<{element.tag}{attrs}>{text}</{element.tag}>"


def _attr(value):
    return (
        (value or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _writer_issues(content):
    """E1020-E1022, E1026, W1020-W1022: what writing `content` as FXF loses."""
    issues = []
    for action in content:
        if (
            action.tag in ("DefaultAction", "Action")
            and action.find("Description") is None
        ):
            issues.append(
                FxfIssue(
                    action.sourceline,
                    "E1026",
                    f"{action.tag} {action.get('ID')} has no Description: the "
                    "root's repository-site validation fails on it (\"class "
                    'NoSuchChildElement") and the whole site fails to sync, '
                    "though BES.xsd allows it; give it a Description",
                )
            )
    for mime in content.findall("MIMEField"):
        name = mime.findtext("Name") or ""
        if name.lower() in ITEM_HEADERS:
            issues.append(
                FxfIssue(
                    mime.sourceline,
                    "E1020",
                    f"MIMEField {name} has the name of a header FXF uses for the "
                    "item itself, so it cannot be written (it is left out)",
                )
            )
        elif name.lower() in FIELD_HEADERS:
            element = FIELD_HEADERS[name.lower()]
            also = (
                f", replacing the {element} this item also has"
                if content.find(element) is not None
                else ""
            )
            issues.append(
                FxfIssue(
                    mime.sourceline,
                    "W1021",
                    f"MIMEField {name} has the name of the FXF header for "
                    f"{element}: gathered, it is read as the item's {element}"
                    f"{also}, and the MIMEField is gone",
                )
            )
    for element in content.iter():
        if not isinstance(element.tag, str):
            continue
        text = element.text or ""
        if element.tag in HEADER_TEXT_ELEMENTS and re.search(r"[\r\n]", text):
            label = "MIMEField " if element.getparent().tag == "MIMEField" else ""
            issues.append(
                FxfIssue(
                    element.sourceline,
                    "E1020",
                    f"{label}{element.tag} has a line break, which an FXF header "
                    "cannot hold (it is written as a space)",
                )
            )
        if element.tag in ("Relevance", "SuccessCriteria") and any(
            "\n" in literal for literal in STRING_LITERAL_RE.findall(text)
        ):
            issues.append(
                FxfIssue(
                    element.sourceline,
                    "W1022",
                    f"{element.tag} has a line break inside a string: FXF puts "
                    "relevance on one line, so it becomes a space and the string "
                    "changes",
                )
            )
        for value in [text, *element.attrib.values()]:
            bad = (
                None
                if _in_charset(value)
                else next(c for c in value if not _in_charset(c))
            )
            if bad is None:
                continue
            description = (
                element.tag == "Description" and element.getparent() is content
            )
            issues.append(
                FxfIssue(
                    element.sourceline,
                    "W1020" if description else "E1022",
                    f"{element.tag} has U+{ord(bad):04X} {bad!r}, which windows-1252 "
                    "(the FXF charset) cannot hold; it is written as '?'"
                    + (
                        " (HCL documents such characters as allowed only in a Description)"
                        if description
                        else ""
                    ),
                )
            )
            break
    return issues


def _in_charset(text):
    try:
        text.encode(FXF_CHARSET)
    except UnicodeEncodeError:
        return False
    return True


def iso_to_period(iso):
    """Turn an ISO 8601 evaluation period (`PT12H`) into FXF's H:M:S (`12:0:0`).

    Days become hours (`P1D` is `24:0:0`): the root's form for days in a site
    FXF is not known. Returns None for anything else (years, months, "").
    """
    match = ISO_PERIOD_RE.match(iso.strip())
    if not match or not any(match.groups()):
        return None
    days, hours, minutes, seconds = (int(g or 0) for g in match.groups())
    total = ((days * 24 + hours) * 60 + minutes) * 60 + seconds
    return f"{total // 3600}:{total % 3600 // 60}:{total % 60}"


# --- Comparing BES ----------------------------------------------------------------

# Every difference a round trip may make without a finding. normalize_bes and
# diff_fxf_items apply them; the tests hold, for each, a pair that must compare
# equal and a near miss that must not. Anything else a round trip changes is
# E1025.
KNOWN_LOSSY = {
    # BES -> FXF -> BES
    "layout": "the XML declaration, comments, CDATA or escaped text, whitespace "
    "between elements, and the root's schema-location attributes",
    "domain": "<Domain> is not carried by FXF",
    "empty-is-absent": "an empty element equals an absent one (X-Fixlet-Category "
    "is always written; an action with no link text gets an empty link)",
    "line-breaks": "a line break in Description, Relevance, an action's "
    "SuccessCriteria or Settings text, or a field written as a header becomes "
    "one space (E1020 and W1022 report the cases that change meaning)",
    "header-whitespace": "a header field loses leading whitespace, relevance "
    "surrounding whitespace",
    "period-form": "an EvaluationPeriod compares as a duration (PT90M = PT1H30M)",
    "charset": "a character windows-1252 cannot hold compares as '?' (E1022 and "
    "W1020 report it)",
    "description-whitespace": "a Description loses spaces, tabs and line breaks "
    "at its ends (a root trims spaces and line breaks; tabs are assumed)",
    "action-script-line-break": "an action script compares without line breaks "
    "at its end (a root ends all but an item's last action part with a blank "
    "line, which its REST export keeps)",
    "property-comments": "/* */ comments in Property relevance are removed "
    "(a root removes them; the relevance is unchanged)",
    "schema-default": "an ActionScript with no MIMEType compares as "
    f"{DEFAULT_SCRIPT_TYPE}, BES.xsd's default, which FXF writes out",
    "mimefield-header-name": "a MIMEField named like a field's FXF header "
    "compares as that field, replacing the item's own unless the MIMEField is "
    "empty (a root reads the last header); one named like any other FXF "
    "header is left out (W1021 and E1020 report them)",
    "mimefield-order": "MIMEFields compare in name order, case not counting "
    "(a root writes them sorted by name); fields of one name keep their order",
    # FXF -> BES -> FXF
    "fxf-header-order": "the order of an item's headers",
    "fxf-structure": "boundaries, MIME-Version, and Content-Type parameters",
    "fxf-inherited-relevance": "relevance an item repeats from its folders",
    "fxf-description-whitespace": "the Description compares without spaces, "
    "tabs or line breaks at its ends (the writer trims them, as a root does)",
    "fxf-property-comments": "/* */ comments in a property's relevance are "
    "removed before comparing (the writer removes them, as a root does)",
    "fxf-action-part-line-break": "an action part's body compares without line "
    "breaks at its end (a root ends all but an item's last action part with a "
    "blank line, and that line reads back into the action script)",
    "fxf-empty-is-absent": "a header with no value equals an absent one",
    "fxf-date-form": "a release date compares as a date (12/16/2026 = 16 Dec 2026)",
    "fxf-period-form": "a property period compares as a duration (1 day = 24:0:0)",
    "fxf-html-markup": "the text/html part compares by Description and link text, "
    "not markup; the generated Analysis activation link is not compared",
    "fxf-action-xml-layout": "SuccessCriteria and ActionSettings headers compare "
    "as XML, not text",
    "fxf-url-action": "a default action that only opens a URL (no action part) "
    "is not carried: how BES holds one is not known",
    "fxf-repeated-header": "a header repeated with the same value compares once",
}

# Elements whose text the FXF writer puts on one line ("line-breaks"), and
# the action elements it writes as one-line XML headers, all text inside them.
FLATTENED_ELEMENTS = frozenset({"Description", "Relevance", "SuccessCriteria"})
FLATTENED_TREES = frozenset({"SuccessCriteria", "Settings", "SettingsLocks"})
# Elements the FXF format does not carry at all ("domain").
DROPPED_ELEMENTS = frozenset({"Domain"})


def normalize_bes(bes):
    """Reduce BES bytes to {path: value}, KNOWN_LOSSY differences normalized away.

    A path names an element by tag and position among same-tag siblings
    (`Fixlet[1]/Relevance[2]`), plus `/@Name` for an attribute. Only leaf text
    and attributes are kept: whitespace between elements is layout. An empty
    element counts as absent. The root's own attributes and DROPPED_ELEMENTS
    are left out.
    """
    root = etree.fromstring(bes, _XML_PARSER)
    found = {}
    for child, path in _child_paths(root, ""):
        found.update(_normalize_object(child, path))
    return found


def _normalize_object(content, path):
    """Normalize one object element, named `path`, as normalize_bes does.

    The element is folded in place.
    """
    _fold_header_mimefields(content)
    _sort_mimefields(content)
    for script in content.iter("ActionScript"):
        if script.get("MIMEType") is None:  # "schema-default"
            script.set("MIMEType", DEFAULT_SCRIPT_TYPE)
    found = {}
    _flatten(content, path, found)
    return found


def _child_paths(parent, prefix):
    """Yield (child, path) for each element child bar DROPPED_ELEMENTS.

    A path names an element by tag and position among same-tag siblings,
    counted in one pass (looking up each position anew is quadratic).
    """
    counts = {}
    for child in _elements(parent):
        if child.tag in DROPPED_ELEMENTS:
            continue
        counts[child.tag] = counts.get(child.tag, 0) + 1
        yield child, f"{prefix}{child.tag}[{counts[child.tag]}]"


def _fold_header_mimefields(content):
    """Apply "mimefield-header-name": fold MIMEFields named like FXF headers.

    One named like a field's header that is not empty becomes that field,
    replacing the item's own, as the FXF reads back (its header comes after
    the field's, and the last value that is not empty wins). An empty one,
    and one named like a header of the item itself, is dropped (W1021 and
    E1020 report them).
    """
    for mime in content.findall("MIMEField"):
        name = (mime.findtext("Name") or "").lower()
        if name not in STRUCTURAL_HEADERS:
            continue
        element = FIELD_HEADERS.get(name)
        if element is not None and (mime.findtext("Value") or ""):
            target = content.find(element)
            if target is None:
                target = etree.SubElement(content, element)
            target.text = mime.findtext("Value")
        content.remove(mime)


def _sort_mimefields(content):
    """Apply "mimefield-order": put MIMEFields in name order, case not counting.

    Paths count same-tag siblings only, so moving them to the end is enough.
    """
    fields = content.findall("MIMEField")
    for mime in sorted(fields, key=lambda m: (m.findtext("Name") or "").lower()):
        content.append(mime)


def _elements(parent):
    return [child for child in parent if isinstance(child.tag, str)]


def _flatten(element, path, found, flat=False):
    flat = flat or element.tag in FLATTENED_TREES
    for name, value in element.attrib.items():
        value = _charset(value)
        if name == "EvaluationPeriod":
            value = iso_to_period(value) or value
        found[f"{path}/@{name}"] = value
    if _elements(element):  # a Domain child too makes this no leaf
        for child, child_path in _child_paths(element, path + "/"):
            _flatten(child, child_path, found, flat)
        return
    text = _charset(element.text or "")
    if flat or element.tag in FLATTENED_ELEMENTS or element.tag in HEADER_TEXT_ELEMENTS:
        text = _flat(text)
    if element.tag in HEADER_TEXT_ELEMENTS:
        text = text.lstrip(" \t")
    elif element.tag == "Relevance":
        text = text.strip()
    elif element.tag == "Description":  # "description-whitespace"
        text = text.strip(TRIMMED)
    elif element.tag == "ActionScript":  # "action-script-line-break"
        text = text.rstrip("\r\n")
    elif element.tag == "Property":  # "property-comments"
        text = strip_relevance_comments(text)
    if text:
        found[path] = text


def _charset(text):
    if _in_charset(text):  # nearly always: one encode, not one per character
        return text
    return "".join(c if _in_charset(c) else "?" for c in text)


def diff_normalized(first, second):
    """Return [(path, first_value, second_value)] where two BES documents differ.

    A value is None where that document has nothing at the path.
    """
    return _diff(normalize_bes(first), normalize_bes(second))


def _diff(one, two):
    paths = list(one) + [path for path in two if path not in one]
    return [
        (path, one.get(path), two.get(path))
        for path in paths
        if one.get(path) != two.get(path)
    ]


# --- Comparing FXF items ----------------------------------------------------------

# Headers that are structure, or compared some other way, not as headers.
# X-Fixlet-ID travels as the file name, not in the BES, so a round trip hands
# it over rather than carrying it; check_fxf checks it (E1005, E1016).
UNCOMPARED_HEADERS = frozenset(
    {"content-type", "mime-version", "x-relevant-when", "x-fixlet-id"}
)
# Known headers compare by one spelling: the platform writes some in either case.
CANONICAL_HEADER_NAMES = {
    name.lower(): name
    for name in (
        "Subject",
        "X-Fixlet-ID",
        "X-Fixlet-Type",
        "X-Fixlet-Default-Action",
        *(header for header, _ in HEADER_ELEMENTS),
    )
}
ACTION_XML_HEADER_NAMES = {
    "successcriteria": "SuccessCriteria",
    "actionsettings": "ActionSettings",
}


def diff_fxf_items(first, first_ancestors, second, second_ancestors):
    """Return [(path, first_value, second_value)] where two FXF items differ.

    Items compare as content, KNOWN_LOSSY's fxf- differences normalized away:
    headers by name and value, relevance less what is inherited, the
    Description and each action's link text, each part's type and body, and
    each analysis property. Unlike a BES comparison this sees parts that
    fxf_to_bes cannot map, so it catches what that conversion drops.
    """
    return _diff(
        _canonical_item(first, first_ancestors),
        _canonical_item(second, second_ancestors),
    )


def _canonical_item(item, ancestors):
    found = {}
    for index, relevance in enumerate(_own_relevance(item, ancestors), 1):
        found[f"relevance {index}"] = relevance.strip()
    seen = {}
    values = {}
    part_ids = {part.header("Content-id") for part in item.parts}
    html_part = next((p for p in item.parts if p.content_type == "text/html"), None)
    url_link = html_part is not None and _has_url_link(html_part.body)
    # A repeated field header reads back as its last value (see fxf_to_bes):
    # that value compares as the field, and any other as `Name [n]`, n its
    # place among the field's headers, so a difference names the lost one.
    field_values = {}
    for header in item.headers:
        if header.name.lower() in FIELD_HEADERS and header.value != "":
            field_values.setdefault(header.name.lower(), []).append(header.value)
    field_seen = {}
    for header in item.headers:
        name = header.name.lower()
        if name in UNCOMPARED_HEADERS or header.value == "":
            continue
        if name in FIELD_HEADERS:
            field_seen[name] = field_seen.get(name, 0) + 1
            if header.value != field_values[name][-1]:
                label = CANONICAL_HEADER_NAMES.get(name, header.name)
                found[f"header {label} [{field_seen[name]}]"] = header.value
                continue
        if name in ACTION_XML_HEADER_NAMES:
            key, value = _canonical_action_xml(
                ACTION_XML_HEADER_NAMES[name], header.value
            )
        else:
            value = header.value
            if name == "x-fixlet-source-release-date":
                value = _iso_date(value) or value
            key = f"header {CANONICAL_HEADER_NAMES.get(name, header.name)}"
        if name == "x-fixlet-default-action" and value not in part_ids and url_link:
            continue  # "fxf-url-action"
        if value in values.setdefault(key, set()):
            continue  # "fxf-repeated-header"
        values[key].add(value)
        seen[key] = seen.get(key, 0) + 1
        found[key if seen[key] == 1 else f"{key} [{seen[key]}]"] = value
    html = html_part
    description, links, outside = _split_html(html.body if html else "")
    found["description"] = description.strip(TRIMMED)  # "fxf-description-whitespace"
    for where, text in outside.items():
        found[f"html {where}"] = text
    templates = set()
    for index, part in enumerate(item.parts, 1):
        content_id = part.header("Content-id") or f"#{index}"
        label = "html" if part is html else f"part {content_id}"
        for header in part.headers:
            if header.name.lower() not in ("content-type", "content-id"):
                found[f"{label} header {header.name}"] = header.value
        if part is html:
            continue
        if part.content_type == ANALYSIS_TEMPLATE and part.inner is not None:
            templates.add(content_id)
            for number, prop in enumerate(part.inner.parts, 1):
                key = f"property {prop.header('X-Property-ID') or '#' + str(number)}"
                found[f"{key} type"] = prop.content_type
                found[f"{key} name"] = prop.header("Subject", "")
                period = prop.header("X-Relevance-Evaluation-Period", "")
                found[f"{key} period"] = (
                    iso_to_period(period_to_iso(period) or "") or period
                )
                # "fxf-property-comments"
                found[f"{key} body"] = strip_relevance_comments(prop.body)
            continue
        found[f"part {content_id} type"] = part.content_type
        # "fxf-action-part-line-break"
        found[f"part {content_id} body"] = part.body.rstrip("\r\n")
    for content_id, text in links.items():
        if content_id not in templates:
            found[f"link {content_id}"] = " | ".join(text)
    return {key: value for key, value in found.items() if value != ""}


def _canonical_action_xml(header, value):
    holder = _action_xml_holder(value)
    if holder is None:
        return f"{header} (unparsed)", value
    inner = " ".join(_one_line(child) for child in _elements(holder))
    return f"{header} {holder.get('ContentID')}", inner


# --- Round trips ------------------------------------------------------------------

SHORT = 60  # characters of each value an E1025 message shows


def check_bes_round_trip(bes, path):
    """Write BES as FXF and back; return the findings, at lines of the BES file.

    Each object in the file is written as its own item and compared on its
    own: a file may hold several (one in bigfix-content holds 6060 Tasks).
    The findings are the writer's own (E1020-E1022, W1020, W1022), structure
    problems of the FXF it writes (reported at the object's line, since the
    FXF's own lines are not the user's), E1024 when the FXF does not convert
    back to valid BES, and E1025 for each difference KNOWN_LOSSY does not
    allow, at the line of the element that changed.
    """
    root = etree.fromstring(bes, _XML_PARSER)
    issues = []
    for content in _elements(root):
        issues += _object_round_trip(content, path)
    return sorted(issues, key=lambda issue: issue.line)


def _object_round_trip(content, path):
    """Round-trip one object element, as check_bes_round_trip does.

    The element is folded in place.
    """
    raw, issues = _object_fxf(content, path)
    if raw is None:
        return issues
    content_line = content.sourceline
    document = parse_fxf(raw)  # parsed once: checked, then read back
    issues += [
        FxfIssue(
            content_line,
            issue.code,
            f"in the FXF this item is written as: {issue.message}",
        )
        for issue in sorted(
            document.issues + check_fxf(document), key=lambda issue: issue.line
        )
    ]
    # A structure problem can leave no item to read back; then there is
    # nothing more to compare.
    for item, ancestors in list(document.walk_items())[:1]:
        back, found = fxf_to_bes(item, ancestors)
        issues += [FxfIssue(content_line, issue.code, issue.message) for issue in found]
        name = f"{content.tag}[1]"
        # paths count elements after _normalize_object's fold, so lines must too
        changes = (
            _diff(_normalize_object(content, name), normalize_bes(back)) if back else []
        )
        lines = _element_lines(content, name) if changes else {}
        for changed, before, after in changes:
            issues.append(
                FxfIssue(
                    _element_line(lines, changed) or content_line,
                    "E1025",
                    f"{changed} does not survive the FXF round trip: "
                    f"{_short(before)} becomes {_short(after)}",
                )
            )
    return issues


def check_fxf_round_trip(raw):
    """Convert each site FXF item to BES and back; return the findings.

    Client and signed files give []: a client file lacks the parts a round
    trip needs. Each item gives E1024 when it does not convert to valid BES
    and E1025 for each difference KNOWN_LOSSY does not allow between the item
    and the FXF its BES is written as again.
    """
    document = parse_fxf(raw)
    if document.flavour != "site":
        return []
    issues = []
    for item, ancestors in document.walk_items():
        bes, found = fxf_to_bes(item, ancestors)
        issues += found
        if bes is None:
            continue
        fixlet_id = item.header("X-Fixlet-ID", "")
        if not (fixlet_id.isascii() and fixlet_id.isdigit()):
            fixlet_id = PLACEHOLDER_ID
        folder = [digest.header("Subject", "") or "Site" for digest in ancestors]
        # fxf_to_bes writes only types bes_to_fxf writes, and no
        # GroupRelevance, so this always gives an FXF.
        written_raw, found = bes_to_fxf(
            bes, Path(f"{fixlet_id} item.bes"), folder=folder
        )
        issues += [FxfIssue(item.line, issue.code, issue.message) for issue in found]
        again = list(parse_fxf(written_raw).walk_items())
        header_lines = None
        for changed, before, after in diff_fxf_items(item, ancestors, *again[0]):
            line = None
            if changed.startswith("header "):
                if header_lines is None:
                    header_lines = _header_lines(item)
                line = _header_line(header_lines, changed[7:])
            issues.append(
                FxfIssue(
                    line or item.line,
                    "E1025",
                    f"{changed} does not survive the BES round trip: "
                    f"{_short(before)} becomes {_short(after)}",
                )
            )
    return sorted(issues, key=lambda issue: issue.line)


def _header_lines(item):
    """Map each header name, as diff_fxf_items labels it, to its lines."""
    found = {}
    for header in item.headers:
        if header.value:
            name = CANONICAL_HEADER_NAMES.get(header.name.lower(), header.name)
            found.setdefault(name, []).append(header.line)
    return found


def _header_line(header_lines, label):
    """The line of the header a diff_fxf_items label (`Name [2]`) names."""
    name, _, nth = label.partition(" [")
    lines = header_lines.get(name, [])
    index = int(nth.rstrip("]")) - 1 if nth else 0
    return lines[index] if index < len(lines) else None


def _element_lines(content, path):
    """Map each element path under `content` (normalize_bes form) to its line."""
    found = {path: content.sourceline}
    pending = [(content, path)]
    while pending:
        element, element_path = pending.pop()
        for child, child_path in _child_paths(element, element_path + "/"):
            found[child_path] = child.sourceline
            pending.append((child, child_path))
    return found


def _element_line(element_lines, path):
    """The line of the deepest element on `path`; None for one a fold made."""
    while path and path not in element_lines:  # an attribute, or only in the copy
        path = path.rpartition("/")[0]
    return element_lines.get(path)


def _short(value):
    if value is None:
        return "nothing"
    text = repr(value)
    return text if len(text) <= SHORT else text[: SHORT - 4] + "...'"
