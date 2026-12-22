#!/usr/bin/env python3
"""Tests for pre_commit_bigfix.fxf, the FXF reader/writer behind bes-gather-check.

Phase 1 (this section): the strict MIME parser. It must map every FXF the
platform writes (site flavour from a root server, client flavour from
__BESData) into a tree of digests (folders) and items (Fixlets, Tasks,
Analyses...), keep line numbers for findings, and never raise on bad input.

tests/examples/FXF-BES/README.md says where every fixture came from.
"""

import re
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


# --- Phase 2: structure checks ---------------------------------------------------------
#
# validate_fxf(raw) returns the parser's issues plus check_fxf()'s, sorted by
# line. Each tests/examples/FXF-BES/bad/<code>-*.fxf is minimal.fxf with one
# change and must report <code>; minimal.fxf, the golden site FXF and the
# client fixtures must report nothing. Accepted value forms come from a local
# corpus run over real platform output (BES Support, a client's __BESData).

BAD = EXAMPLES / "bad"
MINIMAL = EXAMPLES / "minimal.fxf"
BAD_FXF = sorted(BAD.glob("*.fxf"))
INLINE_ONLY = {"E1009"}  # needs non-ASCII bytes, which this repo's hooks reject


def codes_of(raw):
    return [issue.code for issue in fxf.validate_fxf(raw)]


def issue_for(raw, code):
    found = [issue for issue in fxf.validate_fxf(raw) if issue.code == code]
    assert found, f"no {code} in {fxf.validate_fxf(raw)}"
    return found[0]


@pytest.mark.parametrize("path", BAD_FXF, ids=lambda p: p.name)
def test_bad_fixture_reports_its_code(path):
    code = path.name.split("-", 1)[0]
    assert code in codes_of(path.read_bytes())


@pytest.mark.parametrize(
    "path",
    [MINIMAL, GOLDEN, *sorted(CLIENT.glob("*.fxf"))],
    ids=lambda p: p.name,
)
def test_clean_fixture_reports_nothing(path):
    assert fxf.validate_fxf(path.read_bytes()) == []


def test_every_structure_code_has_a_bad_fixture_or_inline_case():
    fixture_codes = {path.name.split("-", 1)[0] for path in BAD_FXF}
    assert set(fxf.STRUCTURE_CODES) == fixture_codes | INLINE_ONLY


def test_structure_codes_are_documented():
    for code, meaning in fxf.STRUCTURE_CODES.items():
        assert code[0] in "EW" and len(code) == 5 and meaning


def test_e1009_undefined_windows_1252_byte_is_reported_at_its_line():
    raw = MINIMAL.read_bytes().replace(b"Subject: Example Item", b"Subject: \x81")
    issue = issue_for(raw, "E1009")
    assert issue.line == 10


def test_cp1252_text_alone_is_clean():
    raw = MINIMAL.read_bytes().replace(
        b"Subject: Example Item", "Subject: Item \u00e9".encode("cp1252")
    )
    assert codes_of(raw) == []


@pytest.mark.parametrize(
    "code, line",
    [
        ("E1003", 10),  # the item's first header
        ("E1004", 18),  # X-Fixlet-Type
        ("E1006", 14),  # X-Fixlet-Default-Action
        ("E1008", 17),  # SuccessCriteria
        ("E1010", 13),  # the line itself
        ("E1011", 4),  # X-Relevance-Evaluation-Period
        ("E1012", 11),  # X-Relevant-When
        ("E1014", 16),  # X-Fixlet-Source-Release-Date
        ("E1015", 10),  # Subject
        ("E1016", 12),  # X-Fixlet-ID
    ],
)
def test_issue_points_at_the_offending_line(code, line):
    (path,) = [p for p in BAD_FXF if p.name.startswith(code)]
    assert issue_for(path.read_bytes(), code).line == line


def test_e1005_points_at_the_second_use_and_names_the_first():
    (path,) = [p for p in BAD_FXF if p.name.startswith("E1005")]
    issue = issue_for(path.read_bytes(), "E1005")
    first = fxf.parse_fxf(path.read_bytes())
    lines = [item.header_line("X-Fixlet-ID") for item, _ in first.walk_items()]
    assert issue.line == lines[1]
    assert f"line {lines[0]}" in issue.message


def test_e1007_both_directions():
    """A link to no action part, and an action part no link points at."""
    raw = MINIMAL.read_bytes().replace(b"Content-id: Action1", b"Content-id: Action9")
    messages = [i.message for i in fxf.validate_fxf(raw) if i.code == "E1007"]
    assert any("cid:Action1" in m for m in messages)
    assert any("Action9" in m for m in messages)


def test_e1008_unknown_content_id():
    raw = MINIMAL.read_bytes().replace(
        b'ActionSuccessCriteria ContentID="Action1"',
        b'ActionSuccessCriteria ContentID="Action5"',
    )
    assert "E1008" in codes_of(raw)


def test_e1010_control_character_in_a_header_value():
    raw = MINIMAL.read_bytes().replace(
        b"Subject: Example Item", b"Subject: Ex\x01ample"
    )
    assert issue_for(raw, "E1010").line == 10


def test_e1015_empty_subject():
    raw = MINIMAL.read_bytes().replace(b"Subject: Example Item", b"Subject: ")
    assert "E1015" in codes_of(raw)


def test_e1015_255_characters_is_fine():
    raw = MINIMAL.read_bytes().replace(b"Example Item", b"x" * 255)
    assert "E1015" not in codes_of(raw)


@pytest.mark.parametrize("value", ["0", "-1", "2147483648", "07x", ""])
def test_e1016_fixlet_id_out_of_range_or_not_a_number(value):
    raw = MINIMAL.read_bytes().replace(
        b"X-Fixlet-ID: 7", f"X-Fixlet-ID: {value}".encode()
    )
    assert "E1016" in codes_of(raw)


@pytest.mark.parametrize("value", ["1", "2147483647", "007"])
def test_fixlet_id_in_range_is_fine(value):
    raw = MINIMAL.read_bytes().replace(
        b"X-Fixlet-ID: 7", f"X-Fixlet-ID: {value}".encode()
    )
    assert "E1016" not in codes_of(raw)


@pytest.mark.parametrize(
    "value", ["0:0:1", "12:0:0", "168:00:00", "", "1 day", "2 days"]
)
def test_evaluation_period_forms_the_platform_writes(value):
    raw = MINIMAL.read_bytes().replace(
        b"X-Relevance-Evaluation-Period: 0:0:1",
        (
            f"X-Relevance-Evaluation-Period: {value}".rstrip().encode()
            if value
            else b"X-Relevance-Evaluation-Period: "
        ),
    )
    assert "E1011" not in codes_of(raw)


@pytest.mark.parametrize("value", ["1 hour", "PT12H", "1:2", "a:b:c", "1:60:0"])
def test_evaluation_period_forms_rejected(value):
    raw = MINIMAL.read_bytes().replace(
        b"X-Relevance-Evaluation-Period: 0:0:1",
        f"X-Relevance-Evaluation-Period: {value}".encode(),
    )
    assert "E1011" in codes_of(raw)


@pytest.mark.parametrize(
    "value", ["", "16 Dec 2026", "9 Jun 2008", "12/16/2026", "8/28/2026", "2026-12-16"]
)
def test_release_date_forms_the_platform_writes(value):
    raw = MINIMAL.read_bytes().replace(
        b"X-Fixlet-Source-Release-Date: 16 Dec 2026",
        f"X-Fixlet-Source-Release-Date: {value}".encode(),
    )
    assert "E1014" not in codes_of(raw)


@pytest.mark.parametrize(
    "value", ["16.12.2026", "31 Feb 2026", "13/45/2026", "2026-13-01", "Dec 2026"]
)
def test_release_date_forms_rejected(value):
    raw = MINIMAL.read_bytes().replace(
        b"X-Fixlet-Source-Release-Date: 16 Dec 2026",
        f"X-Fixlet-Source-Release-Date: {value}".encode(),
    )
    assert "E1014" in codes_of(raw)


def test_w1000_once_per_file_at_the_first_lf_line():
    raw = MINIMAL.read_bytes().replace(b"\r\n", b"\n", 2)
    found = [i for i in fxf.validate_fxf(raw) if i.code == "W1000"]
    assert [i.line for i in found] == [1]


def test_client_flavour_skips_the_action_cross_checks():
    """Client files name a Default-Action but carry no action parts or links."""
    raw = (CLIENT / "Fixlet 101.fxf").read_bytes()
    assert "X-Fixlet-Default-Action: Action1" in raw.decode()
    assert codes_of(raw) == []


def test_signed_files_are_not_checked_as_content():
    raw = crlf(
        "MIME-Version: 1.0",
        'Content-Type: multipart/signed; boundary="S1"',
        "",
        "--S1",
        "Content-Type: text/plain",
        "",
        "x",
        "--S1--",
    )
    assert codes_of(raw) == []


def test_validate_fxf_is_sorted_by_line():
    raw = (
        (BAD / "E1012-empty-relevance.fxf")
        .read_bytes()
        .replace(
            b"X-Relevance-Evaluation-Period: 0:0:1", b"X-Relevance-Evaluation-Period: x"
        )
    )
    lines = [i.line for i in fxf.validate_fxf(raw)]
    assert lines == sorted(lines) and len(lines) >= 2


def test_e1006_accepts_a_url_default_action():
    """A URL action has no part: its link is a plain https:// href, by ID only.

    Found by the local corpus run: vendor Tasks name `X-Fixlet-Default-Action:
    Link1` and carry only the text/html part, whose button area links to an
    https:// URL. The platform writes and gathers these.
    """
    raw = (
        MINIMAL.read_bytes()
        .replace(b"X-Fixlet-Default-Action: Action1", b"X-Fixlet-Default-Action: Link1")
        .replace(b'href="cid:Action1"', b'href="https://example.com/readme.html"')
        .replace(b"Content-id: Action1\r\n", b"")
    )
    # the action part is gone, so is its SuccessCriteria header
    raw = re.sub(rb"SuccessCriteria: [^\r]*\r\n", b"", raw)
    raw = (
        raw[: raw.index(b"--F7\r\nContent-Type: application")]
        + b"--F7--\r\n--D1D--\r\n"
    )
    assert codes_of(raw) == []


def test_e1006_still_fires_when_there_is_no_url_link_either():
    raw = MINIMAL.read_bytes().replace(
        b"X-Fixlet-Default-Action: Action1", b"X-Fixlet-Default-Action: Link1"
    )
    assert "E1006" in codes_of(raw)


# --- Phase 3: fxf_to_bes ---------------------------------------------------------------
#
# fxf_to_bes(item, ancestors) -> (bes_bytes, issues) rebuilds BES XML from one
# FXF item. normalize_bes()/diff_normalized() compare BES documents with the
# known losses normalized away (Phase 5 pins each of those rules). Baselines
# and ComputerGroups are not converted in v1: fxf_to_bes returns (None, []).

from lxml import etree  # noqa: E402

SOURCE = EXAMPLES / "site" / "Source" / "Fixlets" / "Examples"


def source_by_id():
    return {p.name.split(" ", 1)[0]: p for p in SOURCE.rglob("*.bes")}


def golden_items():
    return {
        item.header("X-Fixlet-ID"): (item, ancestors)
        for item, ancestors in golden().walk_items()
    }


def to_bes(raw_or_id, fixlet_id=None):
    """Convert one item: from the golden file by ID, or from raw FXF bytes."""
    if isinstance(raw_or_id, bytes):
        ((item, ancestors),) = list(fxf.parse_fxf(raw_or_id).walk_items())
    else:
        item, ancestors = golden_items()[raw_or_id]
    bes, issues = fxf.fxf_to_bes(item, ancestors)
    return bes, issues


def tree(bes):
    return etree.fromstring(bes)


def first(bes, path):
    found = tree(bes).find(path)
    return None if found is None else found.text


@pytest.mark.parametrize("fixlet_id", ["1", "2", "3", "4"])
def test_golden_item_converts_to_schema_valid_bes(fixlet_id):
    bes, issues = to_bes(fixlet_id)
    assert issues == []
    assert bes.startswith(b'<?xml version="1.0" encoding="UTF-8"?>')
    from pre_commit_bigfix import bes_common

    assert bes_common.schema_errors(bes, "item.bes") in ([], None)


@pytest.mark.parametrize("fixlet_id", ["1", "2", "3", "4"])
def test_golden_item_matches_its_source_after_normalizing(fixlet_id):
    bes, _issues = to_bes(fixlet_id)
    source = source_by_id()[fixlet_id].read_bytes()
    assert fxf.diff_normalized(bes, source) == []


@pytest.mark.parametrize(
    "fixlet_id, element", [("1", "Task"), ("2", "Fixlet"), ("3", "Analysis")]
)
def test_fixlet_type_is_the_element(fixlet_id, element):
    bes, _ = to_bes(fixlet_id)
    (child,) = tree(bes)
    assert child.tag == element


@pytest.mark.parametrize("kind", ["Baseline", "ComputerGroup"])
def test_baselines_and_groups_are_not_converted_in_v1(kind):
    raw = MINIMAL.read_bytes().replace(
        b"X-Fixlet-Type: Task", f"X-Fixlet-Type: {kind}".encode()
    )
    assert to_bes(raw) == (None, [])


def test_title_from_subject():
    bes, _ = to_bes("2")
    assert first(bes, "Fixlet/Title") == "Two Actions - Example"


def test_description_between_the_message_markers():
    bes, _ = to_bes("2")
    assert (
        first(bes, "Fixlet/Description")
        == "<P>Example Fixlet with two actions. It changes nothing.</P>"
    )


def test_description_without_markers_is_the_whole_html_body():
    raw = MINIMAL.read_bytes().replace(
        b"<!-- StartBESFixletMessage --><P>Example.</P><!-- EndBESFixletMessage -->",
        b"<P>Plain.</P>",
    )
    bes, _ = to_bes(raw)
    assert first(bes, "Task/Description").startswith("<P>Plain.</P>")


def test_relevance_in_order():
    bes, _ = to_bes("2")
    assert [r.text for r in tree(bes).findall("Fixlet/Relevance")] == [
        "windows of operating system",
        'not exists file "C:\\Windows\\Temp\\pre-commit-bigfix-example.txt"',
    ]


def test_site_relevance_on_the_top_digest_is_not_added_to_items():
    bes, _ = to_bes("3")
    assert [r.text for r in tree(bes).findall("Analysis/Relevance")] == [
        "exists client"
    ]


def test_inherited_ancestor_relevance_is_stripped():
    """BES Support's FXFs repeat each folder's relevance on every item below it."""
    raw = MINIMAL.read_bytes().replace(
        b"X-Relevant-When: exists client",
        b"X-Relevant-When: true\r\nX-Relevant-When: exists client",
    )
    bes, _ = to_bes(raw)
    assert [r.text for r in tree(bes).findall("Task/Relevance")] == ["exists client"]


def test_relevance_that_only_looks_inherited_is_kept_when_nothing_else_remains():
    raw = MINIMAL.read_bytes().replace(
        b"X-Relevant-When: exists client", b"X-Relevant-When: true"
    )
    bes, _ = to_bes(raw)
    assert [r.text for r in tree(bes).findall("Task/Relevance")] == ["true"]


@pytest.mark.parametrize(
    "path, value",
    [
        ("Fixlet/Category", "Example"),
        ("Fixlet/DownloadSize", "0"),
        ("Fixlet/Source", "Internal"),
        ("Fixlet/SourceID", "jgstew"),
        ("Fixlet/SourceReleaseDate", "2026-12-16"),
        ("Fixlet/SourceSeverity", "Low"),
        ("Fixlet/CVENames", None),
    ],
)
def test_header_to_element(path, value):
    bes, _ = to_bes("2")
    element = tree(bes).find(path)
    assert element is not None, path
    assert element.text == value


def test_no_sans_header_gives_no_sansid():
    """A root writes no X-Fixlet-SANS for an empty SANSID, so none comes back."""
    bes, _ = to_bes("2")
    assert tree(bes).find("Fixlet/SANSID") is None


def test_absent_headers_give_absent_elements():
    bes, _ = to_bes("3")  # the Analysis has no severity, size, CVE or SANS
    for name in ("DownloadSize", "SourceSeverity", "CVENames", "SANSID", "Domain"):
        assert tree(bes).find(f"Analysis/{name}") is None, name


@pytest.mark.parametrize(
    "fxf_date, bes_date",
    [
        ("16 Dec 2026", "2026-12-16"),
        ("9 Jun 2008", "2008-06-09"),
        ("12/16/2026", "2026-12-16"),
        ("8/28/2026", "2026-08-28"),
        ("2026-12-16", "2026-12-16"),
    ],
)
def test_release_date_forms_convert_to_iso(fxf_date, bes_date):
    raw = MINIMAL.read_bytes().replace(b"16 Dec 2026", fxf_date.encode())
    bes, _ = to_bes(raw)
    assert first(bes, "Task/SourceReleaseDate") == bes_date


def test_empty_release_date_is_left_out():
    raw = MINIMAL.read_bytes().replace(
        b"X-Fixlet-Source-Release-Date: 16 Dec 2026", b"X-Fixlet-Source-Release-Date: "
    )
    bes, issues = to_bes(raw)
    assert tree(bes).find("Task/SourceReleaseDate") is None
    assert issues == []


def test_repeated_field_header_reads_as_its_last_value():
    """A root reads the last of two X-Fixlet-Source headers (seen 2026-12-17)."""
    raw = MINIMAL.read_bytes().replace(
        b"X-Fixlet-Type: Task", b"x-fixlet-source: Wizard\r\nX-Fixlet-Type: Task"
    )
    bes, _ = to_bes(raw)
    assert tree(bes).findtext("Task/Source") == "Wizard"
    assert tree(bes).find("Task/MIMEField[Name='x-fixlet-source']") is None


def test_repeated_field_header_that_is_empty_last_keeps_the_earlier_value():
    """Assumed: an empty header is an absent field, so it does not win."""
    raw = MINIMAL.read_bytes().replace(
        b"X-Fixlet-Type: Task", b"x-fixlet-source: \r\nX-Fixlet-Type: Task"
    )
    bes, _ = to_bes(raw)
    assert tree(bes).findtext("Task/Source") == "Internal"


def test_unmapped_headers_become_mimefields_in_order_keeping_case():
    raw = MINIMAL.read_bytes().replace(
        b"X-Fixlet-Type: Task",
        b"x-fixlet-modification-time: Wed, 16 Dec 2026 12:00:00 +0000\r\n"
        b"X-Custom-Thing: A Value\r\nX-Fixlet-Type: Task",
    )
    bes, _ = to_bes(raw)
    fields = [
        (m.findtext("Name"), m.findtext("Value"))
        for m in tree(bes).findall("Task/MIMEField")
    ]
    assert fields == [
        ("x-fixlet-modification-time", "Wed, 16 Dec 2026 12:00:00 +0000"),
        ("X-Custom-Thing", "A Value"),
    ]


def test_default_action_first_then_actions_in_part_order():
    bes, _ = to_bes("2")
    actions = [
        (a.tag, a.get("ID")) for a in tree(bes).find("Fixlet") if "Action" in a.tag
    ]
    assert actions == [("DefaultAction", "Action1"), ("Action", "Action2")]


def test_action_link_text_is_exact():
    bes, _ = to_bes("2")
    action = tree(bes).find("Fixlet/Action")
    assert [
        action.findtext(f"Description/{n}") for n in ("PreLink", "Link", "PostLink")
    ] == ["Click ", "here", " to remove the example file."]


def test_action_script_and_mime_type():
    bes, _ = to_bes("4")
    script = tree(bes).find("Task/DefaultAction/ActionScript")
    assert script.get("MIMEType") == "application/x-sh"
    assert script.text == "#!/bin/sh\necho nothing"


def test_action_script_keeps_blank_lines():
    bes, _ = to_bes("1")
    assert (
        first(bes, "Task/DefaultAction/ActionScript")
        == "\n// Nothing\n\ndos echo Nothing\n"
    )


def test_success_criteria_from_its_header():
    bes, _ = to_bes("1")
    criteria = tree(bes).find("Task/DefaultAction/SuccessCriteria")
    assert criteria.get("Option") == "OriginalRelevance"


def test_custom_success_criteria_keeps_its_relevance():
    raw = MINIMAL.read_bytes().replace(
        b'<SuccessCriteria Option="RunToCompletion"></SuccessCriteria>',
        b'<SuccessCriteria Option="CustomRelevance">exists file "x"</SuccessCriteria>',
    )
    bes, _ = to_bes(raw)
    criteria = tree(bes).find("Task/DefaultAction/SuccessCriteria")
    assert (criteria.get("Option"), criteria.text) == (
        "CustomRelevance",
        'exists file "x"',
    )


def test_action_settings_from_its_header():
    bes, _ = to_bes("2")
    action = tree(bes).find("Fixlet/DefaultAction")
    assert action.findtext("Settings/HasDayOfWeekConstraint") == "false"
    assert action.find("Settings/PostActionBehavior").get("Behavior") == "Nothing"
    assert action.findtext("SettingsLocks/PostActionBehavior/Behavior") == "true"
    assert tree(bes).find("Fixlet/Action/Settings") is None


def test_analysis_properties():
    bes, _ = to_bes("3")
    props = [
        (p.get("Name"), p.get("ID"), p.get("EvaluationPeriod"), p.text)
        for p in tree(bes).findall("Analysis/Property")
    ]
    assert props == [
        ("Operating System Name", "1", "PT12H", "name of operating system"),
        ("Client Version", "2", "PT6H", "version of client as string"),
    ]


def test_analysis_activation_link_is_not_an_action():
    bes, _ = to_bes("3")
    assert tree(bes).find("Analysis/DefaultAction") is None
    assert tree(bes).find("Analysis/Action") is None


@pytest.mark.parametrize(
    "period, iso",
    [
        ("12:0:0", "PT12H"),
        ("0:0:1", "PT1S"),
        ("1:30:15", "PT1H30M15S"),
        ("0:0:0", "PT0S"),
        ("1 day", "P1D"),
        ("2 days", "P2D"),
    ],
)
def test_evaluation_periods_convert_to_iso(period, iso):
    assert fxf.period_to_iso(period) == iso


def test_client_task_converts_to_schema_valid_bes():
    from pre_commit_bigfix import bes_common

    bes, issues = to_bes((CLIENT / "Fixlet 101.fxf").read_bytes())
    assert issues == []
    assert first(bes, "Task/Description") == "<custom>"
    assert bes_common.schema_errors(bes, "item.bes") in ([], None)


def test_client_analysis_converts_with_its_property():
    bes, issues = to_bes((CLIENT / "Fixlet 104.fxf").read_bytes())
    assert issues == []
    (prop,) = tree(bes).findall("Analysis/Property")
    assert (prop.get("Name"), prop.get("EvaluationPeriod")) == ("Client Version", "P1D")


def test_e1024_converted_item_fails_the_schema():
    raw = MINIMAL.read_bytes().replace(
        b"X-Fixlet-Category: ", b"X-Fixlet-Download-Size: lots\r\nX-Fixlet-Category: "
    )
    _bes, issues = to_bes(raw)
    assert [i.code for i in issues] == ["E1024"]
    assert issues[0].line == 10  # the item's first header
    assert "DownloadSize" in issues[0].message


def test_e1024_text_xml_cannot_hold():
    raw = MINIMAL.read_bytes().replace(b"// nothing", b"// bell \x07 here")
    bes, issues = to_bes(raw)
    assert bes is None
    assert [(i.code, i.line) for i in issues] == [("E1024", 10)]
    assert "cannot be written as BES XML" in issues[0].message


def test_unreadable_release_date_is_left_out_for_check_fxf_to_report():
    raw = MINIMAL.read_bytes().replace(b"16 Dec 2026", b"16.12.2026")
    bes, issues = to_bes(raw)
    assert tree(bes).find("Task/SourceReleaseDate") is None
    assert issues == []


@pytest.mark.parametrize("period", ["", "soon", "1:2", "1 week"])
def test_unrecognized_periods_give_none(period):
    assert fxf.period_to_iso(period) is None


def test_template_parts_that_are_not_properties_are_skipped():
    raw = (
        (CLIENT / "Fixlet 104.fxf")
        .read_bytes()
        .replace(
            b"Content-Type: application/x-bigfix-itclient-property\r\n",
            b"Content-Type: application/x-bigfix-itclient-property-reference\r\n",
        )
    )
    bes, _ = to_bes(raw)
    assert tree(bes).findall("Analysis/Property") == []


def test_success_criteria_xml_that_does_not_parse_is_left_out():
    raw = MINIMAL.read_bytes().replace(b"</ActionSuccessCriteria>", b"")
    bes, issues = to_bes(raw)
    assert tree(bes).find("Task/DefaultAction/SuccessCriteria") is None
    assert issues == []


# --- Phase 4: bes_to_fxf ---------------------------------------------------------------
#
# bes_to_fxf(bes, path, folder=(), site_relevance=None) -> (fxf_bytes or None, issues)
# writes one item as a site-flavour FXF the way a root server publishes it;
# build_site_fxf(source_dir, top) -> (fxf_bytes or None, [(path, issue)]) writes a
# whole first-level folder of a repository site. iso_to_period is period_to_iso's
# inverse.

SITE_SOURCE = EXAMPLES / "site" / "Source"
GROUP_RELEVANCE = EXAMPLES.parent / "Example-Group-Relevance-Task.bes"
ITEM_PATH = Path("Fixlets/Examples/Tasks/7 Item - Example.bes")


def source_bes(fixlet_id):
    return source_by_id()[fixlet_id].read_bytes()


def written(bes, path=ITEM_PATH, **kwargs):
    """Run bes_to_fxf; return its bytes, the one item, its ancestors, issues."""
    raw, issues = fxf.bes_to_fxf(bes, path, **kwargs)
    assert raw is not None, f"nothing written: {issues}"
    ((item, ancestors),) = list(fxf.parse_fxf(raw).walk_items())
    return raw, item, ancestors, issues


def task(**fields):
    """A small valid Task, with `fields` replacing element text by name."""
    values = {
        "Title": "Item - Example",
        "Description": "<P>Example.</P>",
        "Relevance": "exists client",
        "MIMEName": "x-fixlet-modification-time",
        "MIMEValue": "Wed, 16 Dec 2026 12:00:00 +0000",
        "ActionScript": "// nothing",
        # the action's Description; None leaves it out (E1026)
        "ActionLink": "here",
    }
    values.update(fields)
    link = values["ActionLink"]
    action_description = (
        ""
        if link is None
        else f"<Description><PreLink>Click </PreLink><Link>{link}</Link>"
        "<PostLink> to deploy this action.</PostLink></Description>\n"
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<BES xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:noNamespaceSchemaLocation="BES.xsd">\n'
        "<Task>\n"
        f"<Title>{values['Title']}</Title>\n"
        f"<Description><![CDATA[{values['Description']}]]></Description>\n"
        f"<Relevance><![CDATA[{values['Relevance']}]]></Relevance>\n"
        "<Source>Internal</Source>\n"
        "<SourceReleaseDate>2026-12-09</SourceReleaseDate>\n"
        f"<MIMEField><Name>{values['MIMEName']}</Name>"
        f"<Value>{values['MIMEValue']}</Value></MIMEField>\n"
        "<Domain>BESC</Domain>\n"
        '<DefaultAction ID="Action1">\n'
        f"{action_description}"
        f'<ActionScript MIMEType="application/x-Fixlet-Windows-Shell"><![CDATA[{values["ActionScript"]}]]></ActionScript>\n'
        "</DefaultAction>\n"
        "</Task>\n"
        "</BES>\n"
    ).encode("utf-8")


def test_site_source_builds_the_golden_archive_byte_for_byte():
    built, issues = fxf.build_site_fxf(SITE_SOURCE, "Examples")
    assert issues == []
    assert built == GOLDEN.read_bytes()


@pytest.mark.parametrize("fixlet_id", ["1", "2", "3", "4"])
def test_written_item_passes_the_structure_checks(fixlet_id):
    raw, issues = fxf.bes_to_fxf(source_bes(fixlet_id), source_by_id()[fixlet_id])
    assert issues == []
    assert fxf.validate_fxf(raw) == []


@pytest.mark.parametrize("fixlet_id", ["1", "2", "3", "4"])
def test_bes_to_fxf_to_bes_round_trips(fixlet_id):
    _raw, item, ancestors, _ = written(source_bes(fixlet_id), source_by_id()[fixlet_id])
    back, issues = fxf.fxf_to_bes(item, ancestors)
    assert issues == []
    assert fxf.diff_normalized(back, source_bes(fixlet_id)) == []


def test_id_comes_from_the_filename_prefix():
    _raw, item, _ancestors, _ = written(task())
    assert item.header("X-Fixlet-ID") == "7"


def test_file_with_no_id_prefix_gets_a_placeholder_and_no_finding():
    """A name with no `<ID> ` prefix is bes-siterepo-validate-layout's E800."""
    raw, item, _ancestors, issues = written(task(), Path("Item - Example.bes"))
    assert item.header("X-Fixlet-ID") == fxf.PLACEHOLDER_ID == "1"
    assert issues == []
    assert fxf.validate_fxf(raw) == []


@pytest.mark.parametrize(
    "name",
    [
        "540 Item - Example.bes",
        "540- Item - Example.bes",  # bes-siterepo-validate-layout E809's form
        "540-Item - Example.bes",
    ],
)
def test_id_prefix_is_read_like_bes_siterepo_validate_layout(name):
    """A numeric ID, then a space or a hyphen, as the layout hook reads it."""
    _raw, item, _ancestors, issues = written(task(), Path("Tasks") / name)
    assert item.header("X-Fixlet-ID") == "540"
    assert issues == []


def test_non_ascii_digits_are_not_an_id_prefix():
    """Only 0-9 make an ID (the layout hook's E800 reports anything else)."""
    _raw, item, _ancestors, _ = written(task(), Path("Tasks/\u0665\u0664 Item.bes"))
    assert item.header("X-Fixlet-ID") == fxf.PLACEHOLDER_ID


def test_build_site_orders_and_numbers_hyphen_prefixed_items_by_id(tmp_path):
    content = tmp_path / "Content" / "Top"
    content.mkdir(parents=True)
    (tmp_path / "siteConfig.xml").write_text(
        "<SiteConfig><BesFileDir>Content</BesFileDir></SiteConfig>"
    )
    (content / "10- B.bes").write_bytes(task())
    (content / "9- A.bes").write_bytes(task())
    built, issues = fxf.build_site_fxf(tmp_path, "Top")
    assert issues == []
    items = [item for item, _ancestors in fxf.parse_fxf(built).walk_items()]
    assert [item.header("X-Fixlet-ID") for item in items] == ["9", "10"]
    assert fxf.validate_fxf(built) == []


def test_default_folder_digest_is_the_parent_directory():
    _raw, _item, ancestors, _ = written(task())
    assert [d.header("Subject") for d in ancestors] == ["Tasks"]


def test_folder_path_makes_nested_digests():
    _raw, _item, ancestors, _ = written(task(), folder=("Examples", "Tasks"))
    assert [d.header("Subject") for d in ancestors] == ["Examples", "Tasks"]
    assert [d.boundary for d in ancestors] == ["D1D", "D2D"]


def test_site_relevance_goes_on_the_top_digest_stripped():
    _raw, item, ancestors, _ = written(
        task(), folder=("Examples", "Tasks"), site_relevance=["\n  true\n "]
    )
    assert ancestors[0].header_all("X-Relevant-When") == ["true"]
    assert ancestors[1].header_all("X-Relevant-When") == []
    assert item.header_all("X-Relevant-When") == ["exists client"]


def test_item_boundary_is_f_and_the_id():
    _raw, item, _ancestors, _ = written(task())
    assert item.boundary == "F7"


def test_output_is_crlf_windows_1252_and_ends_with_a_line_end():
    raw, _item, _ancestors, _ = written(task(Title="Item \u00e9 \u2014 Example"))
    assert b"\n" not in raw.replace(b"\r\n", b"")
    assert raw.endswith(b"--D1D--\r\n")
    assert b"Subject: Item \xe9 \x97 Example\r\n" in raw


def test_release_date_written_day_month_year():
    _raw, item, _ancestors, _ = written(task())
    assert item.header("X-Fixlet-Source-Release-Date") == "09 Dec 2026"


def test_empty_category_always_written():
    raw, item, _ancestors, _ = written(task())
    assert item.header("X-Fixlet-Category") == ""
    assert b"\r\nX-Fixlet-Category: \r\n" in raw


def test_absent_optional_elements_write_no_header():
    _raw, item, _ancestors, _ = written(task())
    for name in ("Source-ID", "CVE", "SANS"):
        assert item.header(f"X-Fixlet-{name}") is None, name


# Header rules seen in a root's gathered FXF (2026-12-17), each pinned here.

AFTER_DATE = b"<SourceReleaseDate>2026-12-09</SourceReleaseDate>\n"


def with_fields(bes, fields):
    """`bes` with `fields` (BES XML) after its SourceReleaseDate."""
    assert bes.count(AFTER_DATE) == 1
    return bes.replace(AFTER_DATE, AFTER_DATE + fields)


def test_empty_sansid_writes_no_sans_header():
    """A root writes no X-Fixlet-SANS for an empty SANSID; CVE stays."""
    bes = with_fields(task(), b"<CVENames></CVENames>\n<SANSID></SANSID>\n")
    raw, item, _ancestors, _ = written(bes)
    assert item.header("X-Fixlet-SANS") is None
    assert b"X-Fixlet-SANS" not in raw
    assert item.header("X-Fixlet-CVE") == ""


def test_sansid_with_a_value_is_written():
    bes = with_fields(task(), b"<SANSID>S-1</SANSID>\n")
    _raw, item, _ancestors, _ = written(bes)
    assert item.header("X-Fixlet-SANS") == "S-1"


@pytest.mark.parametrize("kind", ["Task", "Fixlet"])
def test_item_without_download_size_writes_an_empty_header(kind):
    """A root writes an empty X-Fixlet-Download-Size for a Task without one."""
    raw, item, _ancestors, _ = written(as_kind(task(), kind))
    assert item.header("X-Fixlet-Download-Size") == ""
    assert b"\r\nX-Fixlet-Download-Size: \r\n" in raw


def test_download_size_header_comes_after_the_release_date():
    _raw, item, _ancestors, _ = written(task())
    names = [h.name for h in item.headers]
    assert "X-Fixlet-Download-Size" in names
    assert names.index("X-Fixlet-Download-Size") == (
        names.index("X-Fixlet-Source-Release-Date") + 1
    )


def test_download_size_with_a_value_is_written():
    bes = with_fields(task(), b"<DownloadSize>42</DownloadSize>\n")
    _raw, item, _ancestors, _ = written(bes)
    assert item.header_all("X-Fixlet-Download-Size") == ["42"]


def analysis(property_text="true"):
    """A small Analysis with one Property holding `property_text`."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<BES>\n<Analysis>\n'
        "<Title>Example</Title>\n<Description>x</Description>\n"
        "<Relevance>true</Relevance>\n<Source>Internal</Source>\n"
        f'<Property Name="P" ID="1"><![CDATA[{property_text}]]></Property>\n'
        "</Analysis>\n</BES>\n"
    ).encode()


def test_analysis_without_download_size_writes_no_header():
    _raw, item, _ancestors, _ = written(analysis())
    assert item.header("X-Fixlet-Download-Size") is None


@pytest.mark.parametrize("kind", ["Task", "Fixlet"])
def test_item_without_source_severity_writes_an_empty_header(kind):
    """A root writes an empty X-Fixlet-Source-Severity for a Task without one."""
    raw, item, _ancestors, _ = written(as_kind(task(), kind))
    assert item.header("X-Fixlet-Source-Severity") == ""
    assert b"\r\nX-Fixlet-Source-Severity: \r\n" in raw


def test_baseline_without_source_severity_writes_an_empty_header():
    _raw, item, _ancestors, _ = written(baseline())
    assert item.header("X-Fixlet-Source-Severity") == ""


def test_source_severity_header_comes_after_the_source():
    _raw, item, _ancestors, _ = written(task())
    names = [h.name for h in item.headers]
    assert "X-Fixlet-Source-Severity" in names
    assert names.index("X-Fixlet-Source-Severity") == (
        names.index("X-Fixlet-Source") + 1
    )


def test_source_severity_with_a_value_is_written():
    bes = task().replace(
        b"<Source>Internal</Source>\n",
        b"<Source>Internal</Source>\n<SourceSeverity>Low</SourceSeverity>\n",
    )
    _raw, item, _ancestors, _ = written(bes)
    assert item.header_all("X-Fixlet-Source-Severity") == ["Low"]


def test_analysis_without_source_severity_writes_no_header():
    _raw, item, _ancestors, _ = written(analysis())
    assert item.header("X-Fixlet-Source-Severity") is None


def named_fields(*pairs):
    """BES MIMEField elements for (name, value) pairs."""
    return b"".join(
        b"<MIMEField><Name>%s</Name><Value>%s</Value></MIMEField>\n"
        % (name.encode(), value.encode())
        for name, value in pairs
    )


def test_mimefields_are_written_in_name_order():
    """A root writes MIMEFields sorted by name (seen 2026-12-17); case is assumed
    not to count, and fields of one name keep their order.
    """
    bes = task(MIMEName="x-zeta", MIMEValue="1").replace(
        b"<Domain>",
        named_fields(("X-Beta", "2"), ("x-alpha", "3"), ("x-beta", "4")) + b"<Domain>",
    )
    _raw, item, _ancestors, _ = written(bes)
    fields = [
        (h.name, h.value)
        for h in item.headers
        if h.name.lower() in ("x-zeta", "x-beta", "x-alpha")
    ]
    assert fields == [
        ("x-alpha", "3"),
        ("X-Beta", "2"),
        ("x-beta", "4"),
        ("x-zeta", "1"),
    ]


LOCKED = (
    b'<SuccessCriteria Option="OriginalRelevance"></SuccessCriteria>\n'
    b"<SuccessCriteriaLocked>true</SuccessCriteriaLocked>\n"
)


def locked_task():
    return task().replace(
        b"]]></ActionScript>\n</DefaultAction>",
        b"]]></ActionScript>\n" + LOCKED + b"</DefaultAction>",
    )


def test_success_criteria_locked_is_not_written():
    """A root drops it: neither its gathered FXF nor its REST export has it."""
    raw, item, _ancestors, _ = written(locked_task())
    assert b"Locked" not in raw
    assert 'Option="OriginalRelevance"' in item.header("SuccessCriteria")


def test_success_criteria_locked_alone_writes_no_success_criteria_header():
    bes = locked_task().replace(LOCKED.split(b"\n")[0] + b"\n", b"")
    _raw, item, _ancestors, _ = written(bes)
    assert item.header("SuccessCriteria") is None


# Body rules seen in a root's gathered FXF (2026-12-17), each pinned here.


@pytest.mark.parametrize(
    "description",
    [
        "  <P>Example.</P>  ",
        "\n      <P>Example.</P>\n   ",
        "\n\t\t\t<P>Example.</P>\n\t\t",  # review: tabs at the ends were kept
    ],
)
def test_description_is_trimmed_between_message_markers(description):
    _raw, item, _ancestors, _ = written(task(Description=description))
    assert item.parts[0].body.splitlines()[0] == (
        "<!-- StartBESFixletMessage --><P>Example.</P><!-- EndBESFixletMessage -->"
    )


SECOND_ACTION = (
    b'<Action ID="Action2">\n'
    b"<Description><PreLink>Or </PreLink><Link>this</Link><PostLink>.</PostLink>"
    b"</Description>\n"
    b'<ActionScript MIMEType="application/x-Fixlet-Windows-Shell">// two</ActionScript>\n'
    b"</Action>\n"
)


def two_actions():
    return task().replace(b"</DefaultAction>\n", b"</DefaultAction>\n" + SECOND_ACTION)


def test_each_action_part_but_the_last_ends_with_an_extra_line_break():
    """A root ends every action part but an item's last with a blank line."""
    raw, _item, _ancestors, _ = written(two_actions())
    assert b"\r\n// nothing\r\n\r\n--F7\r\n" in raw
    assert b"\r\n// two\r\n--F7--\r\n" in raw


def test_a_lone_action_part_gets_no_extra_line_break():
    raw, _item, _ancestors, _ = written(task())
    assert b"\r\n// nothing\r\n--F7--\r\n" in raw


@pytest.mark.parametrize(
    "text, body",
    [
        ("480 /* Default value */ else", "480   else"),  # the comment becomes a space
        ('x | /* Default: */ "480"', 'x |   "480"'),
        ("/* A note */ value of it", "value of it"),  # no space left at the start
        ("value of it /* A note */", "value of it"),
        ("a /* one */ b /* two */ c", "a   b   c"),
        ("a /* one\ntwo */ b", "a   b"),
    ],
)
def test_property_relevance_comments_are_removed(text, body):
    """A root removes /* */ comments from Property relevance (as gathered)."""
    raw, _item, _ancestors, _ = written(analysis(text))
    assert f"\r\n\r\n{body}\r\n--AF7--".encode() in raw


@pytest.mark.parametrize(
    "text",
    [
        'exists file "/* not a comment */"',  # chosen: a string is left whole
        "a /* never closed",
        "a */ b",
    ],
)
def test_property_text_without_a_whole_comment_is_written_as_is(text):
    raw, _item, _ancestors, _ = written(analysis(text))
    assert f"\r\n\r\n{text}\r\n--AF7--".encode() in raw


def test_round_trip_of_the_body_rules_is_silent():
    for bes in (
        task(Description="  <P>Example.</P>\n  "),
        two_actions(),
        analysis("480 /* Default value */ else"),
    ):
        assert fxf.check_bes_round_trip(bes, ITEM_PATH) == [], bes


def test_round_trip_reports_success_criteria_locked_as_lost():
    """A real loss: the lock on the criteria is gone once gathered."""
    issues = fxf.check_bes_round_trip(locked_task(), ITEM_PATH)
    assert [i.code for i in issues] == ["E1025"]
    assert "SuccessCriteriaLocked" in issues[0].message


def test_domain_is_dropped():
    raw, _item, _ancestors, _ = written(task())
    assert b"BESC" not in raw
    assert b"Domain" not in raw


def test_mimefields_written_verbatim_as_headers():
    _raw, item, _ancestors, _ = written(
        task(MIMEName="X-Custom Thing", MIMEValue="A Value")
    )
    assert item.header("X-Custom Thing") == "A Value"


def test_description_newlines_become_spaces_between_message_markers():
    _raw, item, _ancestors, _ = written(task(Description="<P>One\ntwo</P>"))
    assert item.parts[0].body.splitlines()[0] == (
        "<!-- StartBESFixletMessage --><P>One two</P><!-- EndBESFixletMessage -->"
    )


def test_multi_line_relevance_flattened_onto_one_header():
    _raw, item, _ancestors, issues = written(task(Relevance="exists\n client"))
    assert item.header_all("X-Relevant-When") == ["exists  client"]
    assert issues == []


def test_action_script_lines_kept():
    _raw, item, _ancestors, _ = written(task(ActionScript="\n// one\n\n// two\n"))
    assert item.parts[1].body == "\n// one\n\n// two\n"


def test_action_without_description_reads_back_without_a_difference():
    bes = task()
    raw, item, ancestors, issues = written(bes)
    assert issues == []
    assert fxf.validate_fxf(raw) == []
    back, _ = fxf.fxf_to_bes(item, ancestors)
    assert fxf.diff_normalized(back, bes) == []


def test_custom_success_criteria_relevance_escaped_and_round_trips():
    bes = source_bes("1").replace(
        b'<SuccessCriteria Option="OriginalRelevance"></SuccessCriteria>',
        b'<SuccessCriteria Option="CustomRelevance">'
        b'<![CDATA[exists file "a" & 1 < 2]]></SuccessCriteria>',
    )
    _raw, item, ancestors, _ = written(bes)
    assert item.header("SuccessCriteria").endswith(
        '<SuccessCriteria Option="CustomRelevance">'
        'exists file "a" &amp; 1 &lt; 2</SuccessCriteria> </ActionSuccessCriteria>'
    )
    back, _ = fxf.fxf_to_bes(item, ancestors)
    assert fxf.diff_normalized(back, bes) == []


@pytest.mark.parametrize(
    "iso, period",
    [
        ("PT12H", "12:0:0"),
        ("PT6H", "6:0:0"),
        ("PT1H30M15S", "1:30:15"),
        ("PT90M", "1:30:0"),
        ("PT0S", "0:0:0"),
        ("P1D", "24:0:0"),
        ("P1DT2H", "26:0:0"),
    ],
)
def test_iso_periods_convert_to_hms(iso, period):
    assert fxf.iso_to_period(iso) == period


@pytest.mark.parametrize("iso", ["", "12 hours", "P1Y", "PT"])
def test_iso_periods_not_understood_give_none(iso):
    assert fxf.iso_to_period(iso) is None


def as_kind(bes, kind):
    return bes.replace(b"<Task>", f"<{kind}>".encode()).replace(
        b"</Task>", f"</{kind}>".encode()
    )


# Baselines, as a root's gathered FXF writes one (2026-12-17).


def baseline(included="true", script="\nwait one\n\n  two\n"):
    """A small Baseline of two components, the second in its relevance."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<BES>\n<Baseline>\n'
        "<Title>Example Baseline</Title>\n"
        "<Description><![CDATA[\n  <P>A baseline.</P>\n]]></Description>\n"
        "<Relevance>exists client</Relevance>\n"
        "<Source>Internal</Source>\n<SourceReleaseDate>2026-12-09</SourceReleaseDate>\n"
        "<SANSID></SANSID>\n<Domain>BESC</Domain>\n"
        "<BaselineComponentCollection>\n<BaselineComponentGroup>\n"
        '<BaselineComponent Name="First &amp; one" IncludeInRelevance="false" '
        'SourceID="5" ActionName="Action1">\n'
        f'<ActionScript MIMEType="application/x-Fixlet-Windows-Shell"><![CDATA[{script}]]></ActionScript>\n'
        '<SuccessCriteria Option="OriginalRelevance"></SuccessCriteria>\n'
        "<Relevance><![CDATA[a < b]]></Relevance>\n"
        "</BaselineComponent>\n"
        f'<BaselineComponent Name="Second" IncludeInRelevance="{included}" '
        'SourceID="6" ActionName="Action1">\n'
        '<ActionScript MIMEType="application/x-sh"><![CDATA[echo two]]></ActionScript>\n'
        '<Relevance>exists file "two"</Relevance>\n'
        "</BaselineComponent>\n"
        "</BaselineComponentGroup>\n</BaselineComponentCollection>\n"
        "</Baseline>\n</BES>\n"
    ).encode()


def test_baseline_is_written_as_an_item():
    raw, item, _ancestors, issues = written(baseline())
    assert issues == []
    assert item.header("X-Fixlet-Type") == "Baseline"
    assert item.header("X-Fixlet-Default-Action") == "BaselineActionLinkContentID"
    assert fxf.validate_fxf(raw) == []


def test_baseline_link_and_its_empty_action_part():
    raw, _item, _ancestors, _ = written(baseline())
    assert (
        b"\r\n<!-- StartBESFixletMessage --><P>A baseline.</P><!-- EndBESFixletMessage -->"
        b"\r\n<!-- StartFixletButtonArea -->\r\n<!-- StartBESFixletPrelink -->Click "
        b'<!-- EndBESFixletPrelink --><a href="cid:BaselineActionLinkContentID">'
        b"<!-- StartBESFixletLink -->here<!-- EndBESFixletLink --></a>"
        b"<!-- StartBESFixletPostlink --> to deploy this action group."
        b"<!-- EndBESFixletPostlink --><!-- EndFixletButtonArea -->\r\n\r\n"
        b"--F7\r\nContent-id: BaselineActionLinkContentID\r\n"
        b"Content-Type: application/x-Fixlet-Windows-Shell\r\n\r\n\r\n--F7--\r\n"
    ) in raw


def test_baseline_headers_in_order():
    _raw, item, _ancestors, _ = written(baseline())
    assert [h.name for h in item.headers] == [
        "Subject",
        "X-Relevant-When",
        "X-Relevant-When",
        "X-Fixlet-ID",
        "X-Fixlet-Category",
        "X-Fixlet-Default-Action",
        "X-Fixlet-Source",
        "X-Fixlet-Source-Severity",
        "X-Fixlet-Source-Release-Date",
        "X-Fixlet-Download-Size",
        "componentsxml",
        "X-Fixlet-Type",
        "Content-Type",
    ]
    assert item.header("X-Fixlet-Download-Size") == ""


def test_baseline_components_are_one_line_xml():
    """Attributes in name order, no whitespace between elements, one CDATA
    per ActionScript line (edge line breaks trimmed) joined by CR LF.
    """
    _raw, item, _ancestors, _ = written(baseline())
    assert item.header("componentsxml") == (
        '<?xml version="1.0" encoding="UTF-8"?><BaselineComponentCollection>'
        "<BaselineComponentGroup>"
        '<BaselineComponent ActionName="Action1" IncludeInRelevance="false" '
        'Name="First &amp; one" SourceID="5">'
        '<ActionScript MIMEType="application/x-Fixlet-Windows-Shell">'
        "<![CDATA[wait one]]>&#x0D;&#x0A;<![CDATA[]]>&#x0D;&#x0A;<![CDATA[  two]]>"
        "</ActionScript>"
        '<SuccessCriteria Option="OriginalRelevance"></SuccessCriteria>'
        "<Relevance><![CDATA[a < b]]></Relevance></BaselineComponent>"
        '<BaselineComponent ActionName="Action1" IncludeInRelevance="true" '
        'Name="Second" SourceID="6">'
        '<ActionScript MIMEType="application/x-sh"><![CDATA[echo two]]></ActionScript>'
        '<Relevance><![CDATA[exists file "two"]]></Relevance></BaselineComponent>'
        "</BaselineComponentGroup></BaselineComponentCollection>"
    )


def test_cdata_end_in_a_baseline_script_is_split():
    """A choice (no root output shows it): the usual way to hold ]]> in CDATA."""
    bes = baseline(script="X").replace(b"<![CDATA[X]]>", b"a ]]&gt; b")
    _raw, item, _ancestors, _ = written(bes)
    assert "<![CDATA[a ]]]]><![CDATA[> b]]>" in item.header("componentsxml")


@pytest.mark.parametrize("included", ["true", "1"])
def test_baseline_relevance_gains_its_included_components(included):
    _raw, item, _ancestors, _ = written(baseline(included=included))
    assert item.header_all("X-Relevant-When") == [
        "exists client",
        '(exists true whose (if true then (exists file "two") else false))',
    ]


def test_included_components_relevance_is_joined_with_or():
    bes = baseline().replace(
        b'IncludeInRelevance="false"', b'IncludeInRelevance="true"'
    )
    _raw, item, _ancestors, _ = written(bes)
    assert item.header_all("X-Relevant-When")[1] == (
        "(exists true whose (if true then (a < b) else false)) OR "
        '(exists true whose (if true then (exists file "two") else false))'
    )


def test_included_component_without_relevance_adds_nothing():
    """Review: it gave `(if true then () else false)`, which is not relevance.

    A choice (no root output shows one): such a component adds no term.
    """
    bes = baseline().replace(b'<Relevance>exists file "two"</Relevance>\n', b"")
    assert b"exists file" not in bes
    raw, item, _ancestors, issues = written(bes)
    assert item.header_all("X-Relevant-When") == ["exists client"]
    assert issues == []
    assert fxf.validate_fxf(raw) == []


def test_included_component_with_empty_relevance_adds_nothing():
    bes = baseline().replace(
        b'<Relevance>exists file "two"</Relevance>', b"<Relevance>  </Relevance>"
    )
    _raw, item, _ancestors, _ = written(bes)
    assert item.header_all("X-Relevant-When") == ["exists client"]


@pytest.mark.parametrize("included", ["false", "0"])
def test_baseline_with_no_included_component_gains_no_relevance(included):
    _raw, item, _ancestors, _ = written(baseline(included=included))
    assert item.header_all("X-Relevant-When") == ["exists client"]


def test_e1023_computer_group_is_not_written():
    """A root's repository-site validation rejects a ComputerGroup.

    Seen on a root (2026-12-17): "Object Type Not Supported", and the whole
    site failed to sync, though the file passes BES.xsd.
    """
    raw, issues = fxf.bes_to_fxf(as_kind(task(), "ComputerGroup"), ITEM_PATH)
    assert raw is None
    assert [(i.code, i.line) for i in issues] == [("E1023", 3)]  # <ComputerGroup>
    assert "ComputerGroup" in issues[0].message
    assert "repository site" in issues[0].message


def test_bes_round_trip_of_a_computer_group_is_e1023_only():
    issues = fxf.check_bes_round_trip(as_kind(task(), "ComputerGroup"), ITEM_PATH)
    assert [i.code for i in issues] == ["E1023"]


def test_bes_round_trip_reports_each_computer_group_of_a_file():
    group = as_kind(task(), "ComputerGroup").split(b"<ComputerGroup>", 1)[1]
    group = b"<ComputerGroup>" + group.split(b"</ComputerGroup>", 1)[0]
    bes = task().replace(b"</Task>\n", b"</Task>\n" + group + b"</ComputerGroup>\n")
    issues = fxf.check_bes_round_trip(bes, ITEM_PATH)
    assert "E1023" in [i.code for i in issues]
    assert all(i.line > 3 for i in issues if i.code == "E1023")


def test_e1026_action_without_description():
    """A root's repository-site validation fails on it: NoSuchChildElement.

    Seen on a root (2026-12-17), though BES.xsd allows it (minOccurs=0): the
    site gathered once that action was given a Description, the only change.
    """
    raw, issues = fxf.bes_to_fxf(task(ActionLink=None), ITEM_PATH)
    assert [(i.code, i.line) for i in issues] == [("E1026", 11)]  # <DefaultAction>
    assert "Action1" in issues[0].message
    assert "Description" in issues[0].message
    assert raw is not None


def test_e1026_reports_each_action_without_description():
    second = (
        b'<Action ID="Action2">\n'
        b'<ActionScript MIMEType="application/x-Fixlet-Windows-Shell">// two</ActionScript>\n'
        b"</Action>\n"
    )
    bes = task().replace(b"</DefaultAction>\n", b"</DefaultAction>\n" + second)
    _raw, issues = fxf.bes_to_fxf(bes, ITEM_PATH)
    assert [(i.code, i.line) for i in issues] == [("E1026", 15)]  # <Action>
    assert "Action2" in issues[0].message


def test_action_with_a_description_is_not_e1026():
    _raw, issues = fxf.bes_to_fxf(task(), ITEM_PATH)
    assert "E1026" not in [i.code for i in issues]


def test_bes_round_trip_reports_e1026():
    issues = fxf.check_bes_round_trip(task(ActionLink=None), ITEM_PATH)
    assert "E1026" in [i.code for i in issues]


def test_e1020_newline_in_title():
    raw, issues = fxf.bes_to_fxf(task(Title="Item\nExample"), ITEM_PATH)
    assert [(i.code, i.line) for i in issues] == [("E1020", 4)]
    assert "Title" in issues[0].message
    assert b"Subject: Item Example\r\n" in raw


def test_e1020_newline_in_mimefield_value():
    _raw, issues = fxf.bes_to_fxf(task(MIMEValue="one\ntwo"), ITEM_PATH)
    assert [(i.code, i.line) for i in issues] == [("E1020", 9)]
    assert "MIMEField" in issues[0].message


def test_e1021_group_relevance_is_not_written():
    raw, issues = fxf.bes_to_fxf(GROUP_RELEVANCE.read_bytes(), GROUP_RELEVANCE)
    assert raw is None
    assert [i.code for i in issues] == ["E1021"]
    assert issues[0].line > 1


def test_e1022_character_outside_windows_1252_in_a_header_field():
    raw, issues = fxf.bes_to_fxf(task(Title="Item \u2603 Example"), ITEM_PATH)
    assert [(i.code, i.line) for i in issues] == [("E1022", 4)]
    assert "U+2603" in issues[0].message
    assert b"Subject: Item ? Example\r\n" in raw


def test_e1022_character_outside_windows_1252_in_the_action_script():
    _raw, issues = fxf.bes_to_fxf(task(ActionScript="// \u4e2d"), ITEM_PATH)
    assert [i.code for i in issues] == ["E1022"]


def test_w1020_character_outside_windows_1252_in_the_description():
    _raw, issues = fxf.bes_to_fxf(task(Description="<P>\u2603</P>"), ITEM_PATH)
    assert [(i.code, i.line) for i in issues] == [("W1020", 5)]


def test_windows_1252_characters_are_fine_everywhere():
    text = "Item \u00e9 \u2014 \u20ac"
    _raw, issues = fxf.bes_to_fxf(task(Title=text, Description=text), ITEM_PATH)
    assert issues == []


def test_w1022_newline_inside_a_relevance_string():
    _raw, issues = fxf.bes_to_fxf(task(Relevance='exists file "a\nb"'), ITEM_PATH)
    assert [(i.code, i.line) for i in issues] == [("W1022", 6)]


def test_newline_outside_relevance_strings_is_fine():
    _raw, issues = fxf.bes_to_fxf(
        task(Relevance='exists file "a"\nor exists file "b"'), ITEM_PATH
    )
    assert issues == []


# Site rules seen in a root's gathered FXFs (2026-12-17), each pinned here.


def make_site(tmp_path, files):
    """A repository site checkout; `files` maps paths under Content to bytes."""
    (tmp_path / "siteConfig.xml").write_text(
        "<SiteConfig><BesFileDir>Content</BesFileDir></SiteConfig>"
    )
    for name, data in files.items():
        path = tmp_path / "Content" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return tmp_path


def digest_xml(relevance=None, period=None, child_period=None):
    parts = ['<?xml version="1.0" encoding="UTF-8"?>\n<Digest>\n']
    if relevance is not None:
        parts.append(f"  <Relevance>{relevance}</Relevance>\n")
    if period is not None:
        parts.append(
            f"  <DigestRelevanceEvaluationPeriod>{period}</DigestRelevanceEvaluationPeriod>\n"
        )
    if child_period is not None:
        parts.append(
            f"  <ChildEvaluationPeriod>{child_period}</ChildEvaluationPeriod>\n"
        )
    parts.append("</Digest>\n")
    return "".join(parts).encode()


def digests(raw):
    """Every digest of an FXF, in document order."""
    found = []

    def walk(part):
        found.append(part)
        for child in part.children:
            if child.content_type == "message/rfc822" and child.inner is not None:
                child = child.inner
            if child.content_type == "multipart/digest":
                walk(child)

    walk(fxf.parse_fxf(raw).root)
    return found


def item_ids(raw):
    return [i.header("X-Fixlet-ID") for i, _a in fxf.parse_fxf(raw).walk_items()]


def test_subfolders_come_before_a_folders_own_items(tmp_path):
    """A root writes a folder's sub-digests first, then its own items."""
    site = make_site(
        tmp_path,
        {"Top/1 A.bes": task(), "Top/Sub/2 B.bes": task(), "Top/3 C.bes": task()},
    )
    built, _issues = fxf.build_site_fxf(site, "Top")
    assert item_ids(built) == ["2", "1", "3"]
    assert [d.header("Subject") for d in digests(built)] == ["Top", "Sub"]


def test_digest_xml_sets_its_folders_relevance_and_periods(tmp_path):
    site = make_site(
        tmp_path,
        {
            "Top/Sub/2 B.bes": task(),
            "Top/Sub/digest.xml": digest_xml(
                "windows of operating system", "PT15M", "PT1H"
            ),
        },
    )
    built, issues = fxf.build_site_fxf(site, "Top")
    assert issues == []
    sub = digests(built)[1]
    assert [(h.name, h.value) for h in sub.headers][:5] == [
        ("MIME-Version", "1.0"),
        ("Subject", "Sub"),
        ("X-Relevant-When", "windows of operating system"),
        ("X-Relevance-Evaluation-Period", "0:15:0"),
        ("X-Relevance-Child-Evaluation-Period", "1:0:0"),
    ]
    assert fxf.validate_fxf(built) == []


def test_digest_xml_relevance_is_flattened_and_stripped(tmp_path):
    site = make_site(
        tmp_path,
        {
            "Top/Sub/2 B.bes": task(),
            "Top/Sub/digest.xml": digest_xml("\n  a\n  OR b\n"),
        },
    )
    built, _issues = fxf.build_site_fxf(site, "Top")
    assert digests(built)[1].header_all("X-Relevant-When") == ["a   OR b"]


def test_digest_xml_without_periods_keeps_the_default_periods(tmp_path):
    site = make_site(
        tmp_path, {"Top/Sub/2 B.bes": task(), "Top/Sub/digest.xml": digest_xml("true")}
    )
    built, _issues = fxf.build_site_fxf(site, "Top")
    sub = digests(built)[1]
    assert sub.header("X-Relevance-Evaluation-Period") == "0:0:1"
    assert sub.header("X-Relevance-Child-Evaluation-Period") == "0:0:1"


def test_a_top_folders_digest_xml_is_not_applied(tmp_path):
    """A choice: no root output shows a top folder with a digest.xml."""
    site = make_site(
        tmp_path, {"Top/1 A.bes": task(), "Top/digest.xml": digest_xml("false", "PT1H")}
    )
    built, _issues = fxf.build_site_fxf(site, "Top")
    top = digests(built)[0]
    assert top.header_all("X-Relevant-When") == []
    assert top.header("X-Relevance-Evaluation-Period") == "0:0:1"


def test_a_folder_of_only_digest_xml_writes_no_digest(tmp_path):
    site = make_site(
        tmp_path,
        {
            "Top/Empty/digest.xml": digest_xml("true"),
            "Top/Sub/2 B.bes": task(),
        },
    )
    built, _issues = fxf.build_site_fxf(site, "Top")
    assert [(d.header("Subject"), d.boundary) for d in digests(built)] == [
        ("Top", "D1D"),
        ("Sub", "D2D"),
    ]


def test_digest_numbers_run_across_the_site_in_folder_order(tmp_path):
    """A root numbers digests across all of a site's FXFs, folder by folder.

    Seen: Fixtures.fxf used D1D-D6D and Universal.fxf then began at D7D.
    """
    site = make_site(
        tmp_path,
        {
            "Fixtures/101 A.bes": task(),
            "Fixtures/Analyses/104 B.bes": task(),
            "Fixtures/Tasks/102 C.bes": task(),
            "Fixtures/OnlyDigest/digest.xml": digest_xml("true"),
            "superseded/digest.xml": digest_xml("true"),
            "Universal/Analyses/1 D.bes": task(),
        },
    )
    fixtures, _ = fxf.build_site_fxf(site, "Fixtures")
    universal, _ = fxf.build_site_fxf(site, "Universal")
    assert [d.boundary for d in digests(fixtures)] == ["D1D", "D2D", "D3D"]
    assert [d.boundary for d in digests(universal)] == ["D4D", "D5D"]


def test_malformed_digest_xml_is_a_value_error(tmp_path):
    """Review: an XMLSyntaxError escaped; the docstring promises ValueError."""
    site = make_site(
        tmp_path, {"Top/Sub/2 B.bes": task(), "Top/Sub/digest.xml": b"<Digest>"}
    )
    with pytest.raises(ValueError, match="digest.xml"):
        fxf.build_site_fxf(site, "Top")


@pytest.mark.parametrize("relevance", ["", "   "])
def test_empty_digest_xml_relevance_writes_no_header(tmp_path, relevance):
    """Review: an empty Relevance wrote `X-Relevant-When: ` (E1012)."""
    site = make_site(
        tmp_path,
        {
            "Top/Sub/2 B.bes": task(),
            "Top/Sub/digest.xml": digest_xml(relevance, "PT1H"),
        },
    )
    built, _issues = fxf.build_site_fxf(site, "Top")
    sub = digests(built)[1]
    assert sub.header_all("X-Relevant-When") == []
    assert sub.header("X-Relevance-Evaluation-Period") == "1:0:0"
    assert fxf.validate_fxf(built) == []


def test_each_fxf_round_trip_adds_a_line_to_all_but_the_last_action():
    """Pinned (review): FXF -> BES -> FXF is not stable, as a root's is not.

    A root ends all but the last action part with a blank line, and its REST
    export keeps it; written again, the part gains one more. The round-trip
    checks stay silent ("action-script-line-break").
    """
    raw = fxf.bes_to_fxf(two_actions(), ITEM_PATH)[0]
    for blank_lines in (1, 2, 3):
        assert b"// nothing" + b"\r\n" * (blank_lines + 1) + b"--F7\r\n" in raw
        assert fxf.check_fxf_round_trip(raw) == []
        item, ancestors = first_item(raw)
        bes, _ = fxf.fxf_to_bes(item, ancestors)
        raw = fxf.bes_to_fxf(bes, ITEM_PATH, folder=("Tasks",))[0]


def test_build_site_skips_folders_with_no_content(tmp_path):
    (tmp_path / "siteConfig.xml").write_text(
        "<SiteConfig><BesFileDir>Content</BesFileDir></SiteConfig>"
    )
    (tmp_path / "Content" / "superseded").mkdir(parents=True)
    (tmp_path / "Content" / "superseded" / "digest.xml").write_text("<x/>")
    assert fxf.build_site_fxf(tmp_path, "superseded") == (None, [])


def test_build_site_needs_a_bes_file_dir(tmp_path):
    (tmp_path / "siteConfig.xml").write_text("<SiteConfig></SiteConfig>")
    with pytest.raises(ValueError, match="BesFileDir"):
        fxf.build_site_fxf(tmp_path, "Top")


def test_build_site_reports_issues_by_file(tmp_path):
    content = tmp_path / "Content" / "Top"
    content.mkdir(parents=True)
    (tmp_path / "siteConfig.xml").write_text(
        "<SiteConfig><BesFileDir>Content</BesFileDir></SiteConfig>"
    )
    (content / "7 Item - Example.bes").write_bytes(task(Title="A\nB"))
    built, issues = fxf.build_site_fxf(tmp_path, "Top")
    assert built is not None
    assert [(p.name, i.code) for p, i in issues] == [("7 Item - Example.bes", "E1020")]


def test_unreadable_source_release_date_is_written_as_found():
    bes = task().replace(b"2026-12-09", b"9.12.2026")
    raw, item, _ancestors, _ = written(bes)
    assert item.header("X-Fixlet-Source-Release-Date") == "9.12.2026"
    assert [i.code for i in fxf.validate_fxf(raw)] == ["E1014"]


def test_xml_comments_in_bes_are_ignored():
    bes = task().replace(b"<Task>", b"<Task><!-- a comment -->")
    raw, issues = fxf.bes_to_fxf(bes, ITEM_PATH)
    assert issues == []
    assert b"comment" not in raw


def test_property_without_evaluation_period_writes_no_period_header():
    bes = source_bes("3").replace(b' EvaluationPeriod="PT6H"', b"")
    _raw, item, ancestors, _ = written(bes)
    template = next(p for p in item.parts if p.content_type == fxf.ANALYSIS_TEMPLATE)
    second = template.inner.parts[1]
    assert second.header("X-Relevance-Evaluation-Period") is None
    back, _ = fxf.fxf_to_bes(item, ancestors)
    assert fxf.diff_normalized(back, bes) == []


# --- Phase 5: known losses and round trips -------------------------------------------
#
# KNOWN_LOSSY names every difference a round trip may make without a finding.
# Each rule has a pair that differs only in that way (silent) and a near miss
# that differs in a similar but unexpected way (reported), so the allowlist
# cannot swallow real changes. BES rules compare with diff_normalized; FXF rules
# with diff_fxf_items. check_bes_round_trip and check_fxf_round_trip turn the
# differences into E1025.


def snowman_title(char):
    return task(Title=f"Item {char} Example")


def analysis_period(period):
    return source_bes("3").replace(
        b'EvaluationPeriod="PT6H"', f'EvaluationPeriod="{period}"'.encode()
    )


def url_action_fxf(raw):
    """`raw` (minimal.fxf) with its default action made a URL link, no part."""
    raw = (
        raw.replace(
            b"X-Fixlet-Default-Action: Action1", b"X-Fixlet-Default-Action: Link1"
        )
        .replace(b'href="cid:Action1"', b'href="https://example.com/readme.html"')
        .replace(b"Content-id: Action1\r\n", b"")
    )
    raw = re.sub(rb"SuccessCriteria: [^\r]*\r\n", b"", raw)
    return (
        raw[: raw.index(b"--F7\r\nContent-Type: application")]
        + b"--F7--\r\n--D1D--\r\n"
    )


def without_line(raw, line):
    assert raw.count(line + b"\r\n") == 1, line
    return raw.replace(line + b"\r\n", b"")


def with_extra_line(raw, after, line):
    assert raw.count(after + b"\r\n") == 1, after
    return raw.replace(after + b"\r\n", after + b"\r\n" + line + b"\r\n")


TASK = task()
TASK_TITLE_AMP = task(Title="A &amp; B")

BES_RULES = {
    # seen in a root's gathered FXF (2026-12-17)
    "description-whitespace": (
        (task(), task(Description="\n   <P>Example.</P>  \n")),
        (task(), task(Description="<P> Example.</P>")),
    ),
    "action-script-line-break": (
        (task(), task(ActionScript="// nothing\n")),
        (task(), task(ActionScript="// nothing \n")),
    ),
    "property-comments": (
        (analysis("true"), analysis("true /* always */")),
        (analysis("true"), analysis("false /* never */")),
    ),
    # review: BES.xsd gives ActionScript a default MIMEType
    "schema-default": (
        (TASK, TASK.replace(b' MIMEType="application/x-Fixlet-Windows-Shell"', b"")),
        (
            TASK.replace(b"application/x-Fixlet-Windows-Shell", b"application/x-sh"),
            TASK.replace(b' MIMEType="application/x-Fixlet-Windows-Shell"', b""),
        ),
    ),
    # corpus: Software Distribution Wizard items carry a MIMEField named
    # x-fixlet-source, which FXF reads back as the Source field (W1021)
    # and a root keeps the MIMEField's value over the Source (2026-12-17)
    "mimefield-header-name": (
        (
            task(MIMEName="x-fixlet-source", MIMEValue="Wizard"),
            TASK.replace(
                b"<MIMEField><Name>x-fixlet-modification-time</Name>"
                b"<Value>Wed, 16 Dec 2026 12:00:00 +0000</Value></MIMEField>\n",
                b"",
            ).replace(b"<Source>Internal</Source>", b"<Source>Wizard</Source>"),
        ),
        (
            task(MIMEName="x-fixlet-sources", MIMEValue="Internal"),
            TASK.replace(
                b"<MIMEField><Name>x-fixlet-modification-time</Name>"
                b"<Value>Wed, 16 Dec 2026 12:00:00 +0000</Value></MIMEField>\n",
                b"",
            ),
        ),
    ),
    # seen in a root's gathered FXF and REST export (2026-12-17)
    "mimefield-order": (
        (
            TASK.replace(b"<Domain>", named_fields(("x-a", "1")) + b"<Domain>"),
            TASK.replace(
                b"<MIMEField><Name>x-fixlet",
                named_fields(("x-a", "1")) + b"<MIMEField><Name>x-fixlet",
            ),
        ),
        (
            TASK.replace(
                b"<Domain>", named_fields(("x-a", "1"), ("x-a", "2")) + b"<Domain>"
            ),
            TASK.replace(
                b"<Domain>", named_fields(("x-a", "2"), ("x-a", "1")) + b"<Domain>"
            ),
        ),
    ),
    "layout": (
        (
            TASK_TITLE_AMP,
            TASK_TITLE_AMP.replace(
                b"<Title>A &amp; B</Title>",
                b"<!-- c --><Title><![CDATA[A & B]]></Title>",
            )
            .replace(b'<?xml version="1.0" encoding="UTF-8"?>\n', b"")
            .replace(b' xsi:noNamespaceSchemaLocation="BES.xsd"', b""),
        ),
        (TASK_TITLE_AMP, TASK_TITLE_AMP.replace(b"A &amp; B", b"A &amp; C")),
    ),
    "domain": (
        (TASK, TASK.replace(b"<Domain>BESC</Domain>\n", b"")),
        (
            TASK,
            TASK.replace(
                b"<Domain>BESC</Domain>", b"<Domain>BESC</Domain><Delay>PT1H</Delay>"
            ),
        ),
    ),
    "empty-is-absent": (
        (TASK, TASK.replace(b"<Source>", b"<Category></Category><Source>")),
        (TASK, TASK.replace(b"<Source>", b"<Category>A</Category><Source>")),
    ),
    "line-breaks": (
        (task(Description="a\nb"), task(Description="a b")),
        (task(Description="a\nb"), task(Description="a  b")),
    ),
    "header-whitespace": (
        (task(Title="  A", Relevance=" true "), task(Title="A", Relevance="true")),
        (task(Title="A  B"), task(Title="A B")),
    ),
    "period-form": (
        (analysis_period("PT90M"), analysis_period("PT1H30M")),
        (analysis_period("PT90M"), analysis_period("PT1H31M")),
    ),
    "charset": (
        (snowman_title("\u2603"), snowman_title("?")),
        (snowman_title("\u00e9"), snowman_title("?")),
    ),
}


def minimal_with(old, new):
    raw = MINIMAL.read_bytes()
    assert raw.count(old) == 1, old
    return raw.replace(old, new)


def swap_lines(raw, first, second):
    return raw.replace(first + b"\r\n" + second, second + b"\r\n" + first)


MIN = MINIMAL.read_bytes()

FXF_RULES = {
    # corpus: BigFix Inventory items whose default action only opens a URL
    "fxf-url-action": (
        (
            url_action_fxf(MIN),
            without_line(url_action_fxf(MIN), b"X-Fixlet-Default-Action: Link1"),
        ),
        (
            minimal_with(
                b"X-Fixlet-Default-Action: Action1", b"X-Fixlet-Default-Action: Action9"
            ),
            without_line(MIN, b"X-Fixlet-Default-Action: Action1"),
        ),
    ),
    # corpus: an SCM Reporting item repeats X-Fixlet-CVE with the same value
    "fxf-repeated-header": (
        (
            MIN,
            with_extra_line(
                MIN, b"X-Fixlet-Source: Internal", b"X-Fixlet-Source: Internal"
            ),
        ),
        (
            MIN,
            with_extra_line(
                MIN, b"X-Fixlet-Source: Internal", b"X-Fixlet-Source: Other"
            ),
        ),
    ),
    "fxf-header-order": (
        (
            MIN,
            swap_lines(
                MIN,
                b"X-Fixlet-Source: Internal",
                b"X-Fixlet-Source-Release-Date: 16 Dec 2026",
            ),
        ),
        (
            MIN,
            minimal_with(b"X-Fixlet-Source: Internal", b"X-Fixlet-Source: Internals"),
        ),
    ),
    "fxf-structure": (
        (MIN, MIN.replace(b"F7", b"Q7").replace(b"MIME-Version: 1.0\r\n", b"")),
        (
            MIN,
            minimal_with(
                b"Content-Type: application/x-Fixlet-Windows-Shell",
                b"Content-Type: application/x-sh",
            ),
        ),
    ),
    "fxf-inherited-relevance": (
        (
            MIN,
            minimal_with(
                b"X-Relevant-When: exists client",
                b"X-Relevant-When: true\r\nX-Relevant-When: exists client",
            ),
        ),
        (
            MIN,
            minimal_with(
                b"X-Relevant-When: exists client",
                b"X-Relevant-When: exists client\r\nX-Relevant-When: true",
            ),
        ),
    ),
    # review: the BES-side rules had no FXF-side partner
    "fxf-description-whitespace": (
        (
            MIN,
            minimal_with(
                b"Message --><P>Example.</P>", b"Message -->   <P>Example.</P>"
            ),
        ),
        (
            MIN,
            minimal_with(b"Message --><P>Example.</P>", b"Message --><P> Example.</P>"),
        ),
    ),
    "fxf-property-comments": (
        (
            written(analysis("true"))[0],
            written(analysis("true"))[0].replace(
                b"\r\n\r\ntrue\r\n--AF7--", b"\r\n\r\ntrue /* always */\r\n--AF7--"
            ),
        ),
        (
            written(analysis("true"))[0],
            written(analysis("true"))[0].replace(
                b"\r\n\r\ntrue\r\n--AF7--", b"\r\n\r\nfalse /* never */\r\n--AF7--"
            ),
        ),
    ),
    "fxf-action-part-line-break": (
        (MIN, minimal_with(b"// nothing\r\n--F7--", b"// nothing\r\n\r\n--F7--")),
        (MIN, minimal_with(b"// nothing\r\n--F7--", b"// nothing \r\n\r\n--F7--")),
    ),
    "fxf-empty-is-absent": (
        (MIN, minimal_with(b"X-Fixlet-Category: \r\n", b"")),
        (MIN, minimal_with(b"X-Fixlet-Category: ", b"X-Fixlet-Category: A")),
    ),
    "fxf-date-form": (
        (MIN, minimal_with(b"16 Dec 2026", b"12/16/2026")),
        (MIN, minimal_with(b"16 Dec 2026", b"12/17/2026")),
    ),
    "fxf-period-form": (
        (
            (CLIENT / "Fixlet 104.fxf").read_bytes(),
            (CLIENT / "Fixlet 104.fxf")
            .read_bytes()
            .replace(b"Period: 1 day", b"Period: 24:0:0"),
        ),
        (
            (CLIENT / "Fixlet 104.fxf").read_bytes(),
            (CLIENT / "Fixlet 104.fxf")
            .read_bytes()
            .replace(b"Period: 1 day", b"Period: 23:0:0"),
        ),
    ),
    "fxf-html-markup": (
        (
            MIN,
            minimal_with(b'<a href="cid:Action1">', b'<A HREF="cid:Action1">').replace(
                b"charset=us-ascii", b"charset=windows-1252"
            ),
        ),
        (MIN, minimal_with(b" to deploy this action.", b" to run this action.")),
    ),
    "fxf-action-xml-layout": (
        (
            MIN,
            minimal_with(b'<?xml version="1.0" encoding="UTF-8"?> <Action', b"<Action"),
        ),
        (MIN, minimal_with(b'Option="RunToCompletion"', b'Option="OriginalRelevance"')),
    ),
}


def first_item(raw):
    return next(iter(fxf.parse_fxf(raw).walk_items()))


def fxf_diff(first, second):
    return fxf.diff_fxf_items(*first_item(first), *first_item(second))


def test_every_known_loss_has_a_silent_and_a_near_miss_case():
    assert set(fxf.KNOWN_LOSSY) == set(BES_RULES) | set(FXF_RULES)
    assert all(text.strip() for text in fxf.KNOWN_LOSSY.values())


@pytest.mark.parametrize("rule", sorted(BES_RULES))
def test_bes_known_loss_is_silent(rule):
    (first, second), _ = BES_RULES[rule]
    assert fxf.diff_normalized(first, second) == []


@pytest.mark.parametrize("rule", sorted(BES_RULES))
def test_bes_near_miss_is_reported(rule):
    _, (first, second) = BES_RULES[rule]
    assert fxf.diff_normalized(first, second) != []


@pytest.mark.parametrize("rule", sorted(FXF_RULES))
def test_fxf_known_loss_is_silent(rule):
    (first, second), _ = FXF_RULES[rule]
    assert fxf_diff(first, second) == []


@pytest.mark.parametrize("rule", sorted(FXF_RULES))
def test_fxf_near_miss_is_reported(rule):
    _, (first, second) = FXF_RULES[rule]
    assert fxf_diff(first, second) != []


def test_fxf_diff_paths_name_what_changed():
    raw = minimal_with(b"X-Fixlet-Source: Internal", b"X-Fixlet-Source: Other")
    assert fxf_diff(MIN, raw) == [("header X-Fixlet-Source", "Internal", "Other")]


def test_fxf_diff_sees_parts_fxf_to_bes_drops():
    """An analysis-template part fxf_to_bes cannot map is still compared."""
    raw = (CLIENT / "Fixlet 104.fxf").read_bytes()
    dropped = raw.replace(
        b"application/x-bigfix-itclient-property\r\n",
        b"application/x-bigfix-itclient-property-reference\r\n",
    )
    assert fxf_diff(raw, dropped) != []


# Round trips over every clean fixture, both directions.


@pytest.mark.parametrize("fixlet_id", ["1", "2", "3", "4"])
def test_bes_round_trip_of_each_source_is_clean(fixlet_id):
    path = source_by_id()[fixlet_id]
    assert fxf.check_bes_round_trip(path.read_bytes(), path) == []


def test_example_test_bes_round_trip_is_clean():
    path = EXAMPLES.parent / "example-test.bes"
    assert fxf.check_bes_round_trip(path.read_bytes(), path) == []


def test_fxf_round_trip_of_the_golden_archive_is_clean():
    assert fxf.check_fxf_round_trip(GOLDEN.read_bytes()) == []


def test_fxf_round_trip_of_minimal_is_clean():
    assert fxf.check_fxf_round_trip(MIN) == []


@pytest.mark.parametrize("path", sorted(CLIENT.glob("*.fxf")), ids=lambda p: p.name)
def test_client_files_are_not_round_tripped(path):
    assert fxf.check_fxf_round_trip(path.read_bytes()) == []


def test_e1025_bes_element_fxf_does_not_carry():
    bes = TASK.replace(
        b"<Domain>BESC</Domain>", b"<Domain>BESC</Domain>\n<Delay>PT1H</Delay>"
    )
    issues = fxf.check_bes_round_trip(bes, ITEM_PATH)
    assert [(i.code, i.line) for i in issues] == [("E1025", 11)]
    assert "Task[1]/Delay[1]" in issues[0].message
    assert "'PT1H'" in issues[0].message


def test_e1025_values_are_truncated():
    bes = TASK.replace(
        b"<Domain>BESC</Domain>",
        b"<Domain>BESC</Domain><Delay>PT" + b"1" * 200 + b"H</Delay>",
    )
    (issue,) = fxf.check_bes_round_trip(bes, ITEM_PATH)
    assert len(issue.message) < 250


def test_e1025_fxf_part_lost_in_the_round_trip():
    raw = minimal_with(
        b"--F7--",
        b"--F7\r\nContent-id: Extra1\r\nContent-Type: text/html\r\n\r\n<P>x</P>\r\n--F7--",
    )
    issues = [i for i in fxf.check_fxf_round_trip(raw) if i.code == "E1025"]
    assert issues and all(i.line == 10 for i in issues)
    assert any("Extra1" in i.message for i in issues)


def test_bes_round_trip_reports_writer_findings():
    issues = fxf.check_bes_round_trip(task(Title="A\nB"), ITEM_PATH)
    assert [i.code for i in issues] == ["E1020"]


def test_bes_round_trip_reports_what_the_written_fxf_breaks():
    """A line of the action script equal to the item boundary cuts the part."""
    issues = fxf.check_bes_round_trip(task(ActionScript="one\n--F7\ntwo"), ITEM_PATH)
    codes = {i.code for i in issues}
    assert "E1002" in codes
    assert all(i.line == 3 for i in issues if i.code == "E1002")  # the <Task> line


def test_bes_round_trip_of_group_relevance_is_e1021_only():
    issues = fxf.check_bes_round_trip(GROUP_RELEVANCE.read_bytes(), GROUP_RELEVANCE)
    assert [i.code for i in issues] == ["E1021"]


def test_bes_round_trip_of_a_baseline_is_skipped():
    bes = TASK.replace(b"<Task>", b"<Baseline>").replace(b"</Task>", b"</Baseline>")
    assert fxf.check_bes_round_trip(bes, ITEM_PATH) == []


def test_fxf_diff_compares_unparsable_action_xml_as_text():
    broken = minimal_with(b"</ActionSuccessCriteria>", b"")
    assert fxf_diff(broken, broken) == []
    assert fxf_diff(MIN, broken) != []


def test_fxf_round_trip_skips_items_v1_does_not_convert():
    raw = minimal_with(b"X-Fixlet-Type: Task", b"X-Fixlet-Type: Baseline")
    assert fxf.check_fxf_round_trip(raw) == []


def test_fxf_round_trip_of_an_item_with_a_bad_id_uses_a_placeholder():
    raw = (BAD / "E1016-fixlet-id-not-a-number.fxf").read_bytes()
    assert [i.code for i in fxf.check_fxf_round_trip(raw)] == []


def test_e1025_attribute_the_writer_does_not_carry_is_at_its_element():
    """How a root writes KeepStatistics is unknown: no FXF or BES corpus has it."""
    bes = source_bes("3").replace(b'ID="2"', b'ID="2" KeepStatistics="true"')
    issues = fxf.check_bes_round_trip(bes, source_by_id()["3"])
    assert [(i.code, i.line) for i in issues] == [("E1025", 16)]
    assert "@KeepStatistics" in issues[0].message


# Corpus findings: each case reduced to a synthetic fixture.


def test_fxf_round_trip_of_a_url_default_action_is_clean():
    assert fxf.check_fxf_round_trip(url_action_fxf(MIN)) == []


def test_e1025_repeated_header_with_another_value_is_at_that_header():
    """A root reads the last value, so the earlier one is what is lost."""
    raw = with_extra_line(MIN, b"X-Fixlet-Source: Internal", b"X-Fixlet-Source: Other")
    issues = fxf.check_fxf_round_trip(raw)
    assert [(i.code, i.line) for i in issues] == [("E1025", 15)]
    assert "header X-Fixlet-Source [1]" in issues[0].message
    assert "'Internal'" in issues[0].message


def test_w1021_mimefield_named_like_a_field_header():
    bes = task(MIMEName="x-fixlet-source", MIMEValue="Software Distribution Wizard")
    bes = bes.replace(b"<Source>Internal</Source>\n", b"")
    issues = fxf.check_bes_round_trip(bes, ITEM_PATH)
    assert [(i.code, i.line) for i in issues] == [("W1021", 8)]
    assert "Source" in issues[0].message


def test_w1021_when_the_field_is_also_there():
    bes = task(MIMEName="X-Fixlet-Source", MIMEValue="Software Distribution Wizard")
    assert [i.code for i in fxf.check_bes_round_trip(bes, ITEM_PATH)] == ["W1021"]


def test_w1021_says_the_mimefield_replaces_the_field_it_also_has():
    bes = task(MIMEName="x-fixlet-source", MIMEValue="Wizard")
    (issue,) = fxf.check_bes_round_trip(bes, ITEM_PATH)
    assert "replacing" in issue.message


def test_mimefield_named_like_a_field_header_replaces_that_field():
    """A root reads the MIMEField's value as the Source (seen 2026-12-17)."""
    bes = task(MIMEName="x-fixlet-source", MIMEValue="Wizard")
    _raw, item, ancestors, _ = written(bes)
    back, _ = fxf.fxf_to_bes(item, ancestors)
    assert tree(back).findtext("Task/Source") == "Wizard"


def test_mimefield_named_like_a_field_header_becomes_that_field():
    bes = task(MIMEName="x-fixlet-category", MIMEValue="Wizard")
    _raw, item, ancestors, _ = written(bes)
    back, _ = fxf.fxf_to_bes(item, ancestors)
    assert tree(back).findtext("Task/Category") == "Wizard"


@pytest.mark.parametrize(
    "name", ["Subject", "content-type", "X-Fixlet-ID", "SuccessCriteria"]
)
def test_e1020_mimefield_named_like_a_structural_header_is_not_written(name):
    raw, issues = fxf.bes_to_fxf(task(MIMEName=name, MIMEValue="x"), ITEM_PATH)
    assert [(i.code, i.line) for i in issues] == [("E1020", 9)]
    assert name in issues[0].message
    assert f"{name}: x".encode() not in raw
    assert (
        fxf.check_bes_round_trip(task(MIMEName=name, MIMEValue="x"), ITEM_PATH)
        == issues
    )


TASK_ELEMENT = TASK[TASK.index(b"<Task>") : TASK.index(b"</BES>")]  # lines 4-14


def with_objects(*elements):
    """TASK, then `elements` as more objects in the same file (line 16 on)."""
    return TASK.replace(b"</BES>", b"".join(elements) + b"</BES>")


def test_a_file_of_several_objects_is_valid():
    """A valid file can hold many objects (one in bigfix-content has 6060)."""
    bes = with_objects(b'<Property Name="P" ID="1">true</Property>\n', TASK_ELEMENT)
    assert fxf.check_bes_round_trip(bes, ITEM_PATH) == []


@pytest.mark.parametrize(
    "old, new, findings",
    [
        (
            b"<Name>x-fixlet",
            b"<Name>a:b</Name><Value>c</Value></MIMEField>\n"
            b"<MIMEField><Name>x-fixlet",
            [("E1025", 23), ("E1025", 23)],  # its Name and its Value
        ),
        (b"<Title>Item - Example", b"<Title>Item\nExample", [("E1020", 18)]),
    ],
)
def test_every_object_of_a_file_is_round_tripped(old, new, findings):
    """Each object is checked as its own item, at its own lines."""
    bes = with_objects(
        b'<Property Name="P" ID="1">true</Property>\n',
        TASK_ELEMENT.replace(old, new),
    )
    issues = fxf.check_bes_round_trip(bes, ITEM_PATH)
    assert [(i.code, i.line) for i in issues] == findings


# Review findings (PR #70), each reduced to a test.

import time  # noqa: E402

AREA = b"<!-- StartFixletButtonArea -->\r\n"
PRE_ACTION = (
    b"<PreActionShowUI>true</PreActionShowUI><PreAction><Text>{text}</Text>"
    b"<AskToSaveWork>false</AskToSaveWork><ShowActionButton>false</ShowActionButton>"
    b"<ShowCancelButton>false</ShowCancelButton><DeadlineBehavior>RunAutomatically"
    b"</DeadlineBehavior><DeadlineType>Interval</DeadlineType><DeadlineInterval>P2D"
    b"</DeadlineInterval><ShowConfirmation>false</ShowConfirmation></PreAction>"
)


def with_pre_action(text):
    return source_bes("2").replace(
        b"<HasDayOfWeekConstraint>false</HasDayOfWeekConstraint>",
        PRE_ACTION.replace(b"{text}", text)
        + b"<HasDayOfWeekConstraint>false</HasDayOfWeekConstraint>",
    )


def test_action_script_without_mime_type_round_trips_clean():
    bes = source_bes("2").replace(
        b'<ActionScript MIMEType="application/x-Fixlet-Windows-Shell"><![CDATA[delete',
        b"<ActionScript><![CDATA[delete",
    )
    assert fxf.check_bes_round_trip(bes, source_by_id()["2"]) == []


def test_action_without_action_script_does_not_crash():
    bes = TASK.replace(
        b'<ActionScript MIMEType="application/x-Fixlet-Windows-Shell"><![CDATA[// nothing]]></ActionScript>\n',
        b"",
    )
    raw, _issues = fxf.bes_to_fxf(bes, ITEM_PATH)
    assert fxf.validate_fxf(raw) == []


def test_multi_line_settings_text_is_a_known_loss():
    """Like the Description, how a root writes it is not confirmed yet (#71)."""
    bes = with_pre_action(b"Line one\nLine two")
    assert fxf.check_bes_round_trip(bes, source_by_id()["2"]) == []


def test_settings_text_change_beyond_line_breaks_is_still_e1025():
    first, second = with_pre_action(b"Line one\nLine two"), with_pre_action(
        b"Line one  Line two"
    )
    assert fxf.diff_normalized(first, second) != []


@pytest.mark.parametrize(
    "old, new, label",
    [
        (
            b"Content-id: Action1\r\n",
            b"Content-id: Action1\r\nX-Extra: important\r\n",
            "X-Extra",
        ),
        (
            b"Content-Type: text/html; charset=us-ascii\r\n",
            b"Content-Type: text/html; charset=us-ascii\r\nX-Extra: important\r\n",
            "X-Extra",
        ),
        (
            b"<!-- EndFixletButtonArea -->",
            b"<!-- EndFixletButtonArea --><P>Trailing note</P>",
            "after the button area",
        ),
        (
            b"<!-- StartBESFixletMessage -->",
            b"<P>Leading note</P><!-- StartBESFixletMessage -->",
            "before the message",
        ),
    ],
)
def test_e1025_fxf_content_fxf_to_bes_drops(old, new, label):
    issues = fxf.check_fxf_round_trip(minimal_with(old, new))
    assert [i.code for i in issues] == ["E1025"], issues
    assert label in issues[0].message


def test_e1025_lines_after_a_folded_mimefield():
    bes = TASK.replace(
        b"<MIMEField><Name>x-fixlet-modification-time</Name>",
        b"<MIMEField><Name>Subject</Name><Value>s</Value></MIMEField>\n"
        b"<MIMEField><Name>x-fixlet-modification-time</Name>",
    ).replace(
        b"<Domain>",
        b"<MIMEField><Name>a:b</Name><Value>c</Value></MIMEField>\n<Domain>",
    )
    issues = fxf.check_bes_round_trip(bes, ITEM_PATH)
    assert {(i.code, i.line) for i in issues} == {("E1020", 9), ("E1025", 11)}


def test_deeply_nested_digests_do_not_recurse_out():
    depth = 400
    head = b"".join(
        b'Subject: f\r\nContent-Type: multipart/digest; boundary="B%d"\r\n\r\n--B%d\r\n\r\n'
        % (i, i)
        for i in range(depth)
    )
    tail = b"".join(b"--B%d--\r\n" % i for i in reversed(range(depth)))
    raw = (
        b"MIME-Version: 1.0\r\n"
        + head
        + b"Subject: x\r\nContent-Type: text/plain\r\n\r\nhi\r\n"
        + tail
    )
    codes = [i.code for i in fxf.validate_fxf(raw)]
    assert "E1000" in codes
    fxf.check_fxf_round_trip(raw)


def test_e1008_dtd_in_an_action_xml_header():
    raw = minimal_with(
        b'SuccessCriteria: <?xml version="1.0" encoding="UTF-8"?> <ActionSuccessCriteria',
        b'SuccessCriteria: <?xml version="1.0"?><!DOCTYPE A [<!ENTITY x "y">]> <ActionSuccessCriteria',
    ).replace(
        b'Option="RunToCompletion"></SuccessCriteria>',
        b'Option="CustomRelevance">&x;</SuccessCriteria>',
    )
    issues = fxf.validate_fxf(raw)
    assert [i.code for i in issues] == ["E1008"]
    assert "DTD" in issues[0].message
    fxf.check_fxf_round_trip(raw)


def test_digest_part_with_explicit_message_rfc822_is_the_item():
    raw = minimal_with(
        b"--D1D\r\n\r\nSubject: Example",
        b"--D1D\r\nContent-Type: message/rfc822\r\n\r\nSubject: Example",
    )
    assert fxf.validate_fxf(raw) == []
    assert fxf.check_fxf_round_trip(raw) == []


@pytest.mark.parametrize(
    "raw",
    [
        minimal_with(AREA, AREA + b'<a  href="http://x" ' * 3000),
        minimal_with(AREA, AREA + b"<!-- StartBESFixletPrelink -->x" * 4000),
        minimal_with(AREA, AREA + b'<a href="x">' * 4000),
        minimal_with(AREA, AREA + b'<a href="cid:x' * 4000),
        MIN.replace(
            b"<!-- StartBESFixletMessage -->", b"<!-- StartBESFixletMessage -->" * 4000
        ).replace(b"<!-- EndBESFixletMessage -->", b""),
    ],
    ids=["url-anchor", "prelink", "anchor", "cid-quote", "message"],
)
def test_crafted_html_is_checked_in_linear_time(raw, time_budget):
    start = time.monotonic()
    fxf.validate_fxf(raw)
    fxf.check_fxf_round_trip(raw)
    assert time.monotonic() - start < time_budget(3)


PRE, END_PRE = "<!-- StartBESFixletPrelink -->", "<!-- EndBESFixletPrelink -->"


@pytest.mark.parametrize(
    "html, links",
    [
        ('<a href="cid:A1">Go', {}),
        (PRE + 'x<a href="cid:A1">Go</a>', {"A1": ("", "Go", "")}),
        (PRE + "x" + PRE + 'y<a href="cid:A1">Go</a>', {"A1": ("", "Go", "")}),
        (PRE + "x" + END_PRE + 'y <a href="cid:A1">Go</a>', {"A1": ("", "Go", "")}),
        (
            PRE + "Click " + END_PRE + ' <A href="cid:A1"> <!-- StartBESFixletLink -->'
            "here <!-- EndBESFixletLink --> </a> \t<!-- StartBESFixletPostlink --> now"
            "<!-- EndBESFixletPostlink -->",
            {"A1": ("Click ", "here ", " now")},
        ),
        (
            '<a href="http://x">Web</a><a href="cid:A1">One</a><a href="cid:A1">Two</a>',
            {"A1": ("", "One", "")},
        ),
    ],
    ids=[
        "unclosed",
        "no-prelink-end",
        "two-open-prelinks",
        "text-after-prelink",
        "full-group",
        "first-kept",
    ],
)
def test_link_groups_are_read_like_the_link_group_markup(html, links):
    assert fxf._link_groups(html) == links


@pytest.mark.parametrize(
    "html, expected",
    [
        ('<a href="http://x"', False),
        ('<a href="http://x">plain</a>', False),
        ('<a href="cid:A1"><!-- StartBESFixletLink -->', False),
        ('<a class="b" href="https://x"> <!-- StartBESFixletLink -->', True),
    ],
)
def test_url_link_is_an_http_anchor_with_the_link_marker(html, expected):
    assert fxf._has_url_link(html) is expected


# Performance: each check reads its input in about linear time. The limits
# are many times what a run takes, and far under what a quadratic path took.

SUBJECT = b"Subject: Example Item\r\n"


def mime_fields(count, name="x-n"):
    return b"".join(
        b"<MIMEField><Name>%s</Name><Value>v%d</Value></MIMEField>\n"
        % (name.encode(), number)
        for number in range(count)
    )


def timed(check, *args):
    start = time.monotonic()
    result = check(*args)
    return result, time.monotonic() - start


def test_many_sibling_elements_compare_in_linear_time(time_budget):
    bes = TASK.replace(b"<Domain>", mime_fields(20000) + b"<Domain>")
    issues, seconds = timed(fxf.check_bes_round_trip, bes, ITEM_PATH)
    assert issues == [] and seconds < time_budget(5)


def test_many_changed_elements_report_in_linear_time(time_budget):
    bes = TASK.replace(b"<Domain>", mime_fields(20000, "a:b") + b"<Domain>")
    issues, seconds = timed(fxf.check_bes_round_trip, bes, ITEM_PATH)
    assert len(issues) == 40000 and seconds < time_budget(5)  # each Name and Value


def test_a_long_description_compares_in_linear_time(time_budget):
    bes = task(Description="<P>" + "word " * 1000000 + "</P>")
    issues, seconds = timed(fxf.check_bes_round_trip, bes, ITEM_PATH)
    assert issues == [] and seconds < time_budget(3)


def test_a_header_folded_over_many_lines_parses_in_linear_time(time_budget):
    raw = minimal_with(SUBJECT, SUBJECT + b" x\r\n" * 1000000)
    issues, seconds = timed(fxf.validate_fxf, raw)
    assert [i.code for i in issues] == ["E1015"] and seconds < time_budget(8)


def test_many_repeated_headers_compare_in_linear_time(time_budget):
    raw = minimal_with(
        SUBJECT, SUBJECT + b"".join(b"Subject: s%d\r\n" % n for n in range(20000))
    )
    issues, seconds = timed(fxf.check_fxf_round_trip, raw)
    assert len(issues) == 20000 and seconds < time_budget(5)


# --- characterization (#79): _baseline_relevance, strip_relevance_comments ---


@pytest.mark.parametrize(
    ("value", "included"),
    [(" true ", True), (" 1 ", True), ("TRUE", False), ("True", False)],
)
def test_baseline_relevance_include_flag_is_stripped_not_case_folded(value, included):
    content = etree.fromstring(
        f'<Baseline><BaselineComponent IncludeInRelevance="{value}">'
        "<Relevance>r</Relevance></BaselineComponent></Baseline>"
    )
    expected = "(exists true whose (if true then (r) else false))" if included else ""
    assert fxf._baseline_relevance(content) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # no whole comment: returned as is, not trimmed
        ("  a /* open ", "  a /* open "),
        # a whole comment: replaced by one space, then trimmed
        (" a /* c */ b ", "a   b"),
    ],
)
def test_strip_relevance_comments_trims_only_when_it_removed_one(text, expected):
    assert fxf.strip_relevance_comments(text) == expected
