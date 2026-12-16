#!/usr/bin/env python3
"""Read, write and compare BigFix FXF content (the site format) and BES XML.

FXF is the MIME multipart/digest format a BigFix root server publishes site
content in (one `<Folder>.fxf` per first-level folder of a repository site) and
clients store gathered sites in (`__BESData/<site>/`). Nothing here prints:
problems come back as FxfIssue(line, code, message) for the caller to report.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class FxfIssue:
    """A problem found in FXF or BES content: 1-based line, code, message."""

    line: int
    code: str
    message: str


def parse_fxf(raw):
    """Parse FXF bytes into an FxfDocument; problems are issues, never raised."""
    raise NotImplementedError
