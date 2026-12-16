#!/usr/bin/env python3
"""Tests for pre_commit_bigfix.fxf, the FXF reader/writer behind bes-gather-check.

Phase 1 (this section): the strict MIME parser. It must map every FXF the
platform writes (site flavour from a root server, client flavour from
__BESData) into a tree of digests (folders) and items (Fixlets, Tasks,
Analyses...), keep line numbers for findings, and never raise on bad input.

tests/examples/FXF-BES/README.md says where every fixture came from.
"""

from pathlib import Path

import pytest

from pre_commit_bigfix import fxf

EXAMPLES = Path(__file__).resolve().parent / "examples" / "FXF-BES"
GOLDEN = EXAMPLES / "site" / "Archive" / "Examples.fxf"
CLIENT = EXAMPLES / "client"


def crlf(*lines):
    return ("\r\n".join(lines) + "\r\n").encode("cp1252")


def minimal_site(*item_headers, html="<P>x</P>", top_headers=()):
    """A one-item site FXF; item_headers replace the default item headers."""
    headers = item_headers or (
        "Subject: An Item",
        "X-Relevant-When: true",
        "X-Fixlet-ID: 7",
        "X-Fixlet-Type: Task",
    )
    return crlf(
        "MIME-Version: 1.0",
        "Subject: Folder",
        *top_headers,
        'Content-Type: multipart/digest; boundary="D1D"',
        "",
        "--D1D",
        "",
        *headers,
        'Content-Type: multipart/related; boundary="F7"',
        "",
        "--F7",
        "Content-Type: text/html; charset=us-ascii",
        "",
        html,
        "--F7--",
        "--D1D--",
    )


def golden():
    return fxf.parse_fxf(GOLDEN.read_bytes())


def items_of(document):
    return [item for item, _ancestors in document.walk_items()]


# --- headers -----------------------------------------------------------------------


def test_top_level_headers_are_read_in_order():
    document = fxf.parse_fxf(minimal_site())
    names = [h.name for h in document.root.headers]
    assert names == ["MIME-Version", "Subject", "Content-Type"]
    assert document.root.header("Subject") == "Folder"


def test_header_lookup_ignores_case():
    """Custom sites write content-type/subject in lowercase; the platform mixes
    both.
    """
    document = fxf.parse_fxf(
        crlf(
            "mime-version: 1.0",
            "subject: Folder",
            'content-type: multipart/digest; boundary="D1D"',
            "",
            "--D1D",
            "",
            "subject: An Item",
            "x-relevant-when: true",
            "X-Fixlet-ID: 7",
            "x-fixlet-type: Task",
            'content-type: multipart/related; boundary="F7"',
            "",
            "--F7",
            "Content-Type: text/html; charset=us-ascii",
            "",
            "<P>x</P>",
            "--F7--",
            "--D1D--",
        )
    )
    assert document.root.header("SUBJECT") == "Folder"
    (item,) = items_of(document)
    assert item.header("X-Relevant-When") == "true"
    assert item.header("X-FIXLET-TYPE") == "Task"


def test_repeated_headers_are_all_kept():
    document = golden()
    item = {i.header("X-Fixlet-ID"): i for i in items_of(document)}["1"]
    assert item.header_all("X-Relevant-When") == ["False", "False"]


def test_missing_header_is_none():
    (item,) = items_of(fxf.parse_fxf(minimal_site()))
    assert item.header("X-Fixlet-Category") is None
    assert item.header_all("X-Fixlet-Category") == []


def test_empty_header_value_is_kept_as_empty_string():
    document = golden()
    item = {i.header("X-Fixlet-ID"): i for i in items_of(document)}["1"]
    assert item.header("X-Fixlet-Category") == ""


def test_folded_header_is_unfolded():
    (item,) = items_of(
        fxf.parse_fxf(
            minimal_site(
                "Subject: An Item",
                "X-Relevant-When: exists file",
                '  "a.txt"',
                "X-Fixlet-ID: 7",
                "X-Fixlet-Type: Task",
            )
        )
    )
    assert item.header("X-Relevant-When") == 'exists file  "a.txt"'


def test_header_names_may_contain_spaces():
    """The platform writes MIMEField names with spaces as-is and gathers them.

    Found by the local corpus run: a vendor site's client FXFs carry headers
    such as `Parameter Validator Tag: ...`. Not malformed, so no E1010.
    """
    document = fxf.parse_fxf(
        minimal_site(
            "Subject: An Item",
            "X-Fixlet-ID: 7",
            "X-Fixlet-Type: Task",
            "Example Field Name: some value: with a colon",
        )
    )
    (item,) = items_of(document)
    assert item.header("example field name") == "some value: with a colon"
    assert not [i for i in document.issues if i.code == "E1010"]


def test_header_line_numbers():
    document = golden()
    assert document.root.header_line("Subject") == 2
    item = {i.header("X-Fixlet-ID"): i for i in items_of(document)}["3"]
    assert item.line == 18  # the item's Subject line
    assert item.header_line("X-Fixlet-ID") == 20


# --- line endings and decoding -------------------------------------------------------


def test_crlf_line_endings_are_counted():
    document = golden()
    assert document.line_endings["lf"] == 0
    assert document.line_endings["crlf"] > 100


def test_lf_and_mixed_line_endings_are_counted_and_parsed():
    lf_only = minimal_site().replace(b"\r\n", b"\n")
    document = fxf.parse_fxf(lf_only)
    assert document.line_endings == {"crlf": 0, "lf": lf_only.count(b"\n")}
    assert [i.header("X-Fixlet-ID") for i in items_of(document)] == ["7"]
    mixed = minimal_site().replace(b"\r\n", b"\n", 3)
    document = fxf.parse_fxf(mixed)
    assert document.line_endings["lf"] == 3
    assert document.line_endings["crlf"] > 0
    assert len(items_of(document)) == 1


def test_cp1252_is_decoded():
    raw = minimal_site(
        "Subject: Item \u00e9 \u2014 Example",
        "X-Fixlet-ID: 7",
        "X-Fixlet-Type: Task",
    )
    assert b"\xe9" in raw and b"\x97" in raw  # windows-1252 bytes, not UTF-8
    (item,) = items_of(fxf.parse_fxf(raw))
    assert item.header("Subject") == "Item \u00e9 \u2014 Example"


def test_undefined_cp1252_byte_does_not_raise():
    raw = minimal_site().replace(b"Subject: An Item", b"Subject: An \x81Item")
    (item,) = items_of(fxf.parse_fxf(raw))
    assert item.header("Subject") == "An \ufffdItem"


# --- boundaries ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "content_type, boundary",
    [
        ('multipart/digest; boundary="D1D"', "D1D"),
        ("multipart/digest; boundary=D1D", "D1D"),
        ('multipart/digest; boundary = "D1D"', "D1D"),
        ('multipart/digest;boundary="Qx\'7(z,=:?B.1"', "Qx'7(z,=:?B.1"),
        (
            "multipart/digest; boundary = \"8sej78eO5'9odY=8O'2:T?+)W6ofxV?I\"",
            "8sej78eO5'9odY=8O'2:T?+)W6ofxV?I",
        ),
        ('MULTIPART/DIGEST; BOUNDARY="D1D"; x=y', "D1D"),
    ],
)
def test_boundary_parameter_forms(content_type, boundary):
    raw = (
        minimal_site()
        .replace(
            b'Content-Type: multipart/digest; boundary="D1D"',
            f"Content-Type: {content_type}".encode(),
        )
        .replace(b"--D1D", f"--{boundary}".encode())
    )
    document = fxf.parse_fxf(raw)
    assert document.root.content_type == "multipart/digest"
    assert document.root.boundary == boundary
    assert [i.header("X-Fixlet-ID") for i in items_of(document)] == ["7"]


def test_boundaries_are_matched_exactly_not_by_prefix():
    """--D1D must not end a part at a --D10D line."""
    raw = minimal_site(html="--D10D is just text here")
    (item,) = items_of(fxf.parse_fxf(raw))
    assert item.parts[0].body == "--D10D is just text here"


# --- tree ----------------------------------------------------------------------------


def test_golden_digest_tree():
    document = golden()
    assert document.flavour == "site"
    assert document.root.content_type == "multipart/digest"
    assert document.root.header("Subject") == "Examples"
    assert [d.header("Subject") for d in document.root.children] == [
        "Analyses",
        "Tasks",
    ]


def test_golden_walk_items_in_order_with_ancestors():
    walked = [
        (item.header("X-Fixlet-ID"), [d.header("Subject") for d in ancestors])
        for item, ancestors in golden().walk_items()
    ]
    assert walked == [
        ("3", ["Examples", "Analyses"]),
        ("1", ["Examples", "Tasks"]),
        ("2", ["Examples", "Tasks"]),
        ("4", ["Examples", "Tasks"]),
    ]


def test_item_parts_content_types_and_ids():
    item = {i.header("X-Fixlet-ID"): i for i in items_of(golden())}["2"]
    assert item.content_type == "multipart/related"
    assert item.boundary == "F2"
    assert [(p.content_type, p.header("Content-id")) for p in item.parts] == [
        ("text/html", None),
        ("application/x-fixlet-windows-shell", "Action1"),
        ("application/x-fixlet-windows-shell", "Action2"),
    ]


def test_part_bodies_are_exact():
    item = {i.header("X-Fixlet-ID"): i for i in items_of(golden())}["1"]
    html, action = item.parts
    assert html.body.startswith("<!-- StartBESFixletMessage -->")
    assert html.body.endswith("<!-- EndFixletButtonArea -->\n")
    assert action.body == "\n// Nothing\n\ndos echo Nothing\n"
    assert action.body_line == action.line + 3  # Content-id, Content-Type, blank


def test_analysis_template_holds_the_property_parts():
    item = {i.header("X-Fixlet-ID"): i for i in items_of(golden())}["3"]
    html, template = item.parts
    assert template.content_type == "application/x-bigfix-analysis-template"
    assert template.header("Content-id") == "Action1"
    inner = template.inner
    assert inner.content_type == "multipart/related"
    assert inner.boundary == "AF3"
    properties = [
        (
            p.header("Subject"),
            p.header("X-Property-ID"),
            p.header("X-Relevance-Evaluation-Period"),
            p.body,
        )
        for p in inner.parts
    ]
    assert properties == [
        ("Operating System Name", "1", "12:0:0", "name of operating system"),
        ("Client Version", "2", "6:0:0", "version of client as string"),
    ]


def test_every_boundary_in_the_document_is_listed():
    assert golden().boundaries == {"D1D", "D2D", "D3D", "F1", "F2", "F3", "F4", "AF3"}


# --- flavours ------------------------------------------------------------------------


@pytest.mark.parametrize("path", sorted(CLIENT.glob("*.fxf")), ids=lambda p: p.name)
def test_client_fixtures_parse_as_client_flavour(path):
    document = fxf.parse_fxf(path.read_bytes())
    assert document.flavour == "client"
    assert document.root.header("x-bes-textfields-hash").startswith("sha256,")
    ((item, ancestors),) = list(document.walk_items())
    assert [a.header("Subject") for a in ancestors] == [item.header("Subject")]
    assert item.parts[0].content_type == "text/html"
    assert item.parts[0].body == "<custom>"


def test_client_analysis_properties():
    document = fxf.parse_fxf((CLIENT / "Fixlet 104.fxf").read_bytes())
    ((item, _ancestors),) = list(document.walk_items())
    (prop,) = item.parts[1].inner.parts
    assert prop.header("X-Relevance-Evaluation-Period") == "1 day"
    assert prop.body == "version of client as string"


def test_signed_files_are_recognized_and_have_no_items():
    raw = crlf(
        "MIME-Version: 1.0",
        'Content-Type: multipart/signed; boundary="S1"; protocol="application/x-pkcs7-signature"',
        "",
        "--S1",
        "Content-Type: text/plain",
        "",
        "action body",
        "--S1",
        "Content-Type: application/x-pkcs7-signature",
        "Content-Transfer-Encoding: base64",
        "",
        "AAAA",
        "--S1--",
    )
    document = fxf.parse_fxf(raw)
    assert document.flavour == "signed"
    assert list(document.walk_items()) == []


# --- robustness ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"\r\n\r\n",
        b"not an fxf file at all\r\n",
        b"Subject: x\r\n\r\nbody without content type\r\n",
        b'Content-Type: multipart/digest; boundary="D1D"\r\n\r\n--D1D\r\n',
        b"Content-Type: multipart/digest\r\n\r\n--D1D\r\n--D1D--\r\n",
        b"\x00\xff\xfe binary \x81\x8d",
    ],
)
def test_malformed_input_never_raises(raw):
    document = fxf.parse_fxf(raw)
    assert document.issues  # something is reported
    assert list(document.walk_items()) == [] or document.issues


def test_every_truncation_of_the_golden_file_parses_without_raising():
    raw = GOLDEN.read_bytes()
    for cut in range(0, len(raw), 37):
        fxf.parse_fxf(raw[:cut])
