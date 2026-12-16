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

import re
from dataclasses import dataclass, field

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

    def walk_items(self):
        """Yield (item, ancestors) for every item, ancestors the digests above it."""
        if self.root.content_type != "multipart/digest":
            return
        yield from _walk(self.root, [self.root])


def _walk(digest, ancestors):
    for child in digest.children:
        if child.content_type == "multipart/digest":
            yield from _walk(child, [*ancestors, child])
        else:
            yield child, ancestors


class _Lines:
    """The decoded lines of a file, with their 1-based numbers."""

    def __init__(self, raw, issues):
        self.text = []
        self.endings = {"crlf": 0, "lf": 0}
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
    root = _parse_entity(lines, 0, len(lines), "", issues, boundaries)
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
    return FxfDocument(root, flavour, issues, lines.endings, boundaries)


def _parse_entity(lines, start, end, parent_type, issues, boundaries):
    """Parse lines[start:end] as one MIME entity."""
    text = lines.text
    headers = []
    index = start
    while index < end and text[index] != "":
        line = text[index]
        if line[0] in " \t" and headers:
            last = headers[-1]
            headers[-1] = Header(last.name, last.value + line, last.line)
        else:
            match = HEADER_RE.match(line)
            if match:
                headers.append(
                    Header(match.group(1), match.group(2), lines.number(index))
                )
            elif not headers:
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
    body_start = index + 1 if index < end and text[index] == "" else index
    part = Part(
        headers=headers,
        line=lines.number(start),
        body_line=lines.number(body_start),
    )
    media_type = part.content_type
    if parent_type == "multipart/digest" and not headers and body_start < end:
        # a digest part defaults to message/rfc822: the message is the item
        return _parse_entity(lines, body_start, end, "", issues, boundaries)
    if media_type.startswith("multipart/"):
        _parse_multipart(part, lines, body_start, end, issues, boundaries)
    elif media_type in ENTITY_BODY_TYPES:
        part.body = "\n".join(text[body_start:end])
        part.inner = _parse_entity(lines, body_start, end, "", issues, boundaries)
    else:
        part.body = "\n".join(text[body_start:end])
    return part


def _parse_multipart(part, lines, start, end, issues, boundaries):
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
        _parse_entity(lines, seg_start, seg_end, part.content_type, issues, boundaries)
        for seg_start, seg_end in segments
    ]


STRUCTURE_CODES = {}


def check_fxf(document):
    """Check a parsed FxfDocument beyond what parsing finds; return issues."""
    raise NotImplementedError


def validate_fxf(raw):
    """Parse and check FXF bytes; return every issue, sorted by line."""
    raise NotImplementedError
