#!/usr/bin/env python3
"""Tests for the bes-gather-check hook (FXF and BES round-trip validation, #69).

The hook validates FXF files (the MIME multipart/digest format BigFix publishes
sites in) and round-trips content: .bes -> FXF -> .bes and .fxf -> BES -> .fxf,
staying silent on losses that are expected and known. The converter lives in
pre_commit_bigfix/fxf.py (tests/test_fxf.py); this file covers the hook: its
declaration, its fixtures, the golden comparisons, and its command line.

tests/examples/FXF-BES/README.md says where every fixture came from.
"""

import importlib
import importlib.util
import os
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")  # ships with pre-commit; skip if absent

REPO = Path(__file__).resolve().parent.parent
EXAMPLES = REPO / "tests" / "examples"
GOOD = EXAMPLES / "example-test.bes"
FXF_BES = EXAMPLES / "FXF-BES"
SITE = FXF_BES / "site"
CLIENT = FXF_BES / "client"
REAL = FXF_BES / "real"

HOOK_ID = "bes-gather-check"
MODULE = "pre_commit_bigfix.bes_gather_check"

needs_real = pytest.mark.skipif(
    not REAL.is_dir(),
    reason="Phase 0b: real root-server golden data is not collected yet "
    "(see tests/examples/FXF-BES/README.md)",
)


def hook_module():
    """Import the hook, failing as an assertion (not an ImportError) if absent."""
    assert importlib.util.find_spec(MODULE) is not None, f"{MODULE} does not exist"
    return importlib.import_module(MODULE)


def declared_hooks():
    hooks = yaml.safe_load((REPO / ".pre-commit-hooks.yaml").read_text("utf-8"))
    return {hook["id"]: hook for hook in hooks}


# --- Phase 0: the hook exists, is declared, and passes the good example ---------


def test_hook_module_exists():
    hook_module()


def test_hook_is_declared_for_bes_and_fxf_files():
    hooks = declared_hooks()
    assert HOOK_ID in hooks
    assert hooks[HOOK_ID]["entry"] == HOOK_ID
    assert hooks[HOOK_ID]["files"] == r"\.(bes|fxf)$"
    assert hooks[HOOK_ID].get("pass_filenames", True) is True


def test_hook_comes_last_in_the_declarations():
    """New hooks are appended, so the runner's order stays the YAML's order."""
    assert list(declared_hooks())[-1] == HOOK_ID


def test_good_example_passes(capsys):
    assert hook_module().main([str(GOOD)]) == 0


def test_help_runs(capsys):
    with pytest.raises(SystemExit) as exit_info:
        hook_module().main(["--help"])
    assert exit_info.value.code == 0
    assert "usage:" in capsys.readouterr().out


@pytest.mark.parametrize(
    "relative",
    [
        "README.md",
        "site/Source/siteConfig.xml",
        "site/Source/site.xml",
        "site/Source/Fixlets/Examples/Tasks/1 Nothing - Example.bes",
        "site/Source/Fixlets/Examples/Tasks/2 Two Actions - Example.bes",
        "site/Source/Fixlets/Examples/Tasks/4 Multi-line Relevance - Example.bes",
        "site/Source/Fixlets/Examples/Analyses/3 Inventory - Example.bes",
        "site/Archive/Examples.fxf",
        "client/Fixlet 101.fxf",
        "client/Fixlet 102.fxf",
        "client/Group 103.fxf",
        "client/Fixlet 104.fxf",
    ],
)
def test_fixture_is_present(relative):
    assert (FXF_BES / relative).is_file()


def test_fxf_fixtures_keep_crlf_bytes():
    """.gitattributes marks *.fxf -text, so git must not have normalized them."""
    for path in sorted(FXF_BES.rglob("*.fxf")):
        if path.parent.name == "bad" and path.name.startswith("W1000"):
            continue  # the line-ending finding's own fixture
        raw = path.read_bytes()
        assert raw.count(b"\n") == raw.count(b"\r\n"), path


def test_copied_example_is_identical():
    copy = SITE / "Source/Fixlets/Examples/Tasks/1 Nothing - Example.bes"
    assert copy.read_bytes() == GOOD.read_bytes()


# --- Phase 0b: real golden data (skipped until collected) -----------------------


def real_sites():
    return sorted(p for p in REAL.iterdir() if p.is_dir()) if REAL.is_dir() else []


@needs_real
def test_real_golden_source_to_archive():
    """Our BES -> FXF writer reproduces what the root published, byte for byte."""
    from pre_commit_bigfix import fxf

    for site in real_sites():
        for archive in sorted((site / "Archive").glob("*.fxf")):
            built, issues = fxf.build_site_fxf(site / "Source", archive.stem)
            assert not issues, issues
            assert built == archive.read_bytes(), archive


@needs_real
def test_real_golden_archive_to_exported():
    """Our FXF -> BES reader agrees with the root's own export, normalized."""
    from pre_commit_bigfix import fxf

    for site in real_sites():
        exported = {p.stem: p for p in (site / "Exported").glob("*.bes")}
        for archive in sorted((site / "Archive").glob("*.fxf")):
            document = fxf.parse_fxf(archive.read_bytes())
            for item, ancestors in document.walk_items():
                bes, issues = fxf.fxf_to_bes(item, ancestors)
                assert not issues, issues
                theirs = exported[item.header("X-Fixlet-ID")].read_bytes()
                assert fxf.diff_normalized(bes, theirs) == []


# --- local opt-in corpus (never in CI) ------------------------------------------

CORPUS = [
    Path(p)
    for p in os.environ.get("PRE_COMMIT_BIGFIX_FXF_CORPUS", "").split(os.pathsep)
    if p
]
needs_corpus = pytest.mark.skipif(
    not CORPUS, reason="set PRE_COMMIT_BIGFIX_FXF_CORPUS to run the local corpus"
)
# Folders of a client's __BESData that hold actions and settings, not content:
# their FXF items are action objects (no X-Fixlet-Type), out of this hook's scope.
NON_CONTENT_SITES = ("actionsite", "mailboxsite", "opsite")


def corpus_files():
    for root in CORPUS:
        for path in sorted(root.rglob("*.fxf")):
            if not path.parent.name.lower().startswith(NON_CONTENT_SITES):
                yield path


@needs_corpus
def test_corpus_structure_is_clean():
    """Every content FXF the platform wrote validates with no findings.

    Prints counts and folder names only: corpus content is never shown, copied
    or committed.
    """
    from collections import Counter

    from pre_commit_bigfix import fxf

    found = Counter()
    checked = 0
    for path in corpus_files():
        checked += 1
        for issue in fxf.validate_fxf(path.read_bytes()):
            found[(issue.code, path.parent.name)] += 1
    assert checked, "the corpus folders hold no .fxf files"
    assert not found, dict(found)


@needs_corpus
def test_corpus_items_convert_to_schema_valid_bes():
    """Every Fixlet, Task and Analysis in the corpus rebuilds as valid BES."""
    from collections import Counter

    from pre_commit_bigfix import fxf

    found = Counter()
    converted = 0
    for path in corpus_files():
        for item, ancestors in fxf.parse_fxf(path.read_bytes()).walk_items():
            bes, issues = fxf.fxf_to_bes(item, ancestors)
            converted += bes is not None
            for issue in issues:
                found[(issue.code, path.parent.name)] += 1
    assert converted, "the corpus holds no convertible items"
    assert not found, dict(found)


# A repository site checkout whose gathered FXFs are in the corpus:
# PRE_COMMIT_BIGFIX_FXF_SOURCE=<checkout>[:<checkout>]. Every corpus FXF named
# after a first-level folder of a checkout's BesFileDir must be what
# build_site_fxf writes for that folder, byte for byte.
SOURCES = [
    Path(p)
    for p in os.environ.get("PRE_COMMIT_BIGFIX_FXF_SOURCE", "").split(os.pathsep)
    if p
]


@needs_corpus
@pytest.mark.skipif(
    not SOURCES, reason="set PRE_COMMIT_BIGFIX_FXF_SOURCE to compare with a site repo"
)
def test_corpus_fxf_is_what_its_source_builds():
    from pre_commit_bigfix import fxf

    compared = []
    for source in SOURCES:
        for path in corpus_files():
            try:
                built, issues = fxf.build_site_fxf(source, path.stem)
            except ValueError:
                pytest.fail(f"{source} has no siteConfig.xml BesFileDir")
            if built is None:
                continue
            compared.append(path.name)
            # A warned item still gathers (a root wrote one with W1022), and so
            # does one with a line break in a MIMEField Value (E1020: a root
            # gathered one on 2026-12-17; whether E1020 stays an error there is
            # open on #71). Any other error must not appear in gathered content.
            errors = [
                (p.name, i.code)
                for p, i in issues
                if i.code.startswith("E") and i.code != "E1020"
            ]
            assert not errors, errors
            assert built == path.read_bytes(), path.name
    assert compared, "no corpus FXF matches a folder of the source checkouts"


# --- Phase 6: the hook ----------------------------------------------------------

BAD = FXF_BES / "bad"
MINIMAL = FXF_BES / "minimal.fxf"
GROUP_RELEVANCE = EXAMPLES / "Example-Group-Relevance-Task.bes"
BES_NAME = "7 Item - Example.bes"


def bes_task(
    title="Item - Example",
    description="<P>Example.</P>",
    relevance="exists client",
    extra="",
    action_description=True,
):
    link = (
        "<Description><PreLink>Click </PreLink><Link>here</Link>"
        "<PostLink> to deploy this action.</PostLink></Description>\n"
        if action_description
        else ""
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<BES xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:noNamespaceSchemaLocation="BES.xsd">\n'
        "<Task>\n"
        f"<Title>{title}</Title>\n"
        f"<Description><![CDATA[{description}]]></Description>\n"
        f"<Relevance><![CDATA[{relevance}]]></Relevance>\n"
        "<Source>Internal</Source>\n"
        f"{extra}"
        '<DefaultAction ID="Action1">\n'
        f"{link}"
        '<ActionScript MIMEType="application/x-Fixlet-Windows-Shell">// nothing</ActionScript>\n'
        "</DefaultAction>\n"
        "</Task>\n"
        "</BES>\n"
    ).encode("utf-8")


# passes BES.xsd, but a root's repository-site validation rejects it (E1023)
COMPUTER_GROUP = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<BES xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
    'xsi:noNamespaceSchemaLocation="BES.xsd">\n'
    "<ComputerGroup>\n"
    "<Title>Example Group</Title>\n"
    "<Domain>BESC</Domain>\n"
    "<JoinByIntersection>true</JoinByIntersection>\n"
    '<SearchComponentRelevance Comparison="IsTrue">\n'
    "<Relevance>exists client</Relevance>\n"
    "</SearchComponentRelevance>\n"
    "</ComputerGroup>\n"
    "</BES>\n"
).encode("utf-8")


def minimal_with(old, new):
    raw = MINIMAL.read_bytes()
    assert raw.count(old) == 1, old
    return raw.replace(old, new)


# code -> (file name, bytes) of a minimal file the hook must report it for.
CODE_CASES = {
    path.name.split("-", 1)[0]: (path.name, path.read_bytes())
    for path in sorted(BAD.glob("*.fxf"))
}
CODE_CASES.update(
    {
        "E1009": (
            "E1009.fxf",
            minimal_with(b"Subject: Example Item", b"Subject: Example \x81 Item"),
        ),
        "E1020": (BES_NAME, bes_task(title="Item\nExample")),
        "E1021": (GROUP_RELEVANCE.name, GROUP_RELEVANCE.read_bytes()),
        "E1022": (BES_NAME, bes_task(title="Item \u2603 Example")),
        "E1023": (BES_NAME, COMPUTER_GROUP),
        "E1024": (
            "E1024.fxf",
            minimal_with(
                b"X-Fixlet-Category: ",
                b"X-Fixlet-Download-Size: lots\r\nX-Fixlet-Category: ",
            ),
        ),
        "E1025": (BES_NAME, bes_task(extra="<Delay>PT1H</Delay>\n")),
        "E1026": (BES_NAME, bes_task(action_description=False)),
        "W1020": (BES_NAME, bes_task(description="<P>\u2603</P>")),
        "W1021": (
            BES_NAME,
            bes_task(
                extra="<MIMEField><Name>x-fixlet-source</Name><Value>Wizard</Value></MIMEField>\n"
            ),
        ),
        "W1022": (BES_NAME, bes_task(relevance='exists file "a\nb"')),
    }
)

CLEAN = [
    GOOD,
    MINIMAL,
    SITE / "Archive" / "Examples.fxf",
    *sorted((SITE / "Source").rglob("*.bes")),
    *sorted(CLIENT.glob("*.fxf")),
]


def write_case(tmp_path, code):
    name, raw = CODE_CASES[code]
    path = tmp_path / name
    path.write_bytes(raw)
    return str(path)


def test_every_known_code_has_a_case():
    assert set(CODE_CASES) == set(hook_module().KNOWN_CODES)


def test_known_codes_cover_every_structure_code():
    from pre_commit_bigfix import fxf

    assert set(fxf.STRUCTURE_CODES) <= hook_module().KNOWN_CODES


@pytest.mark.parametrize("code", sorted(CODE_CASES))
def test_case_reports_its_code(tmp_path, capsys, code):
    path = write_case(tmp_path, code)
    status = hook_module().main([path])
    out = capsys.readouterr().out
    assert f"[{code}]" in out, out
    if code.startswith("E"):
        assert status >= 1
    assert hook_module().main(["--strict", path]) >= 1


@pytest.mark.parametrize("code", sorted(CODE_CASES))
def test_disable_turns_a_code_off(tmp_path, capsys, code):
    path = write_case(tmp_path, code)
    hook_module().main(["--disable", code.lower(), path])
    assert f"[{code}]" not in capsys.readouterr().out


@pytest.mark.parametrize("path", CLEAN, ids=lambda p: p.name)
def test_clean_files_give_no_finding(capsys, path):
    assert hook_module().main(["--strict", str(path)]) == 0
    assert capsys.readouterr().out == ""


def test_warnings_fail_only_under_strict(tmp_path, capsys):
    path = write_case(tmp_path, "W1021")
    assert hook_module().main([path]) == 0
    assert hook_module().main(["--strict", path]) == 1
    out = capsys.readouterr().out
    assert ": [W1021] warning: " in out
    assert "1 warning(s)." in out


def test_output_names_file_line_and_code(tmp_path, capsys):
    path = write_case(tmp_path, "E1020")
    assert hook_module().main([path]) == 1
    out = capsys.readouterr().out
    assert out.startswith(f"{path}:4: [E1020] Title has a line break")
    assert "1 issue(s)." in out


def test_exit_status_counts_errors(tmp_path, capsys):
    first = write_case(tmp_path, "E1020")
    second = tmp_path / "E1024.fxf"
    second.write_bytes(CODE_CASES["E1024"][1])
    assert hook_module().main([first, str(second)]) == 2


def test_round_trip_is_not_run_on_a_file_with_structure_errors(tmp_path, capsys):
    path = write_case(tmp_path, "E1008")
    hook_module().main([path])
    out = capsys.readouterr().out
    assert "[E1008]" in out
    assert "[E1025]" not in out


def test_skip_marker_in_bes(tmp_path, capsys):
    path = tmp_path / BES_NAME
    path.write_bytes(
        bes_task(title="Item\nExample").replace(
            b"<Task>", b"<!-- pre-commit-skip: bes-gather-check --><Task>"
        )
    )
    assert hook_module().main([str(path)]) == 0
    assert capsys.readouterr().out == ""


def test_skip_marker_in_fxf(tmp_path, capsys):
    path = tmp_path / "skip.fxf"
    path.write_bytes(
        CODE_CASES["E1024"][1].replace(
            b"X-Fixlet-Type: Task",
            b"X-Note: pre-commit-skip: bes-gather-check\r\nX-Fixlet-Type: Task",
        )
    )
    assert hook_module().main([str(path)]) == 0
    assert capsys.readouterr().out == ""


def test_bes_that_is_not_xml_is_left_to_bes_schema_validate(tmp_path, capsys):
    path = tmp_path / BES_NAME
    path.write_bytes(b"<BES><Task>")
    assert hook_module().main([str(path)]) == 0
    assert (
        "skipped, not well-formed XML (bes-schema-validate reports it)"
        in capsys.readouterr().out
    )


def test_unreadable_file_is_skipped(tmp_path, capsys):
    missing = tmp_path / "gone.fxf"
    assert hook_module().main([str(missing)]) == 0
    assert "skipped, could not be read" in capsys.readouterr().out


def test_unknown_disable_code_warns(capsys):
    hook_module().main(["--disable", "E9999", str(GOOD)])
    assert "ignoring unknown --disable code(s): E9999" in capsys.readouterr().out


def test_no_files_discovers_bes_and_fxf(tmp_path, capsys, monkeypatch):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / BES_NAME).write_bytes(CODE_CASES["E1020"][1])
    (tmp_path / "sub" / "E1024.fxf").write_bytes(CODE_CASES["E1024"][1])
    (tmp_path / "notes.txt").write_text("x")
    monkeypatch.chdir(tmp_path)
    assert hook_module().main([]) == 2
    out = capsys.readouterr().out
    assert "[E1020]" in out and "[E1024]" in out


@pytest.mark.parametrize("path", sorted(BAD.glob("*.fxf")), ids=lambda p: p.name)
def test_bad_fixture_reports_only_its_own_code(capsys, path):
    hook_module().main([str(path)])
    codes = {
        line.split("[", 1)[1].split("]", 1)[0]
        for line in capsys.readouterr().out.splitlines()
        if "[" in line
    }
    assert codes == {path.name.split("-", 1)[0]}


def test_runs_as_a_script_for_the_local_hook():
    """.pre-commit-config.yaml's bes-gather-check-local runs the file directly."""
    import subprocess
    import sys

    script = REPO / "pre_commit_bigfix" / "bes_gather_check.py"
    result = subprocess.run(
        [sys.executable, str(script), str(GOOD)],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(REPO),
    )
    assert result.returncode == 0, result.stderr


def test_repo_runs_the_hook_on_itself():
    config = yaml.safe_load((REPO / ".pre-commit-config.yaml").read_text("utf-8"))
    local = [
        hook
        for repo in config["repos"]
        if repo["repo"] == "local"
        for hook in repo["hooks"]
    ]
    (hook,) = [h for h in local if h["id"] == f"{HOOK_ID}-local"]
    assert hook["entry"] == "python pre_commit_bigfix/bes_gather_check.py"
    assert hook["files"] == r"\.(bes|fxf)$"


# --- Phase 7: documentation and release ----------------------------------------


def readme_section():
    text = (REPO / "README.md").read_text(encoding="utf-8")
    assert f"### {HOOK_ID}\n" in text, "no README section for the hook"
    return (
        text.split(f"### {HOOK_ID}\n", 1)[1].split("\n### ", 1)[0].split("\n## ", 1)[0]
    )


def test_readme_lists_the_hook_in_usage():
    text = (REPO / "README.md").read_text(encoding="utf-8")
    usage = text.split("## Usage", 1)[1].split("\n## ", 1)[0]
    assert f"      - id: {HOOK_ID}\n" in usage


@pytest.mark.parametrize("code", sorted(hook_module().KNOWN_CODES))
def test_readme_table_documents_each_code(code):
    assert f"| `{code}` |" in readme_section()


@pytest.mark.parametrize(
    "rule", sorted(importlib.import_module("pre_commit_bigfix.fxf").KNOWN_LOSSY)
)
def test_readme_documents_each_known_loss(rule):
    assert f"`{rule}`" in readme_section()


def test_release_notes_announce_the_hook_in_the_release_that_added_it():
    """Pinned to v2.6.0, so later version bumps do not break it."""
    notes = (REPO / "RELEASE_NOTES.md").read_text(encoding="utf-8")
    section = notes.split("## v2.6.0\n", 1)[1].split("\n## ", 1)[0]
    assert HOOK_ID in section
    assert "### Added" in section


@pytest.mark.parametrize("code", ["E1023", "E1026"])
def test_bes_that_passes_the_schema_but_a_root_rejects_is_reported(code):
    """Both were seen on a root (2026-12-17) to fail a repository site's sync."""
    from pre_commit_bigfix import bes_common

    name, raw = CODE_CASES[code]
    assert bes_common.schema_errors(raw, name) == []


def test_bes_that_fails_the_schema_is_left_to_bes_schema_validate(tmp_path, capsys):
    """Review: an action with no ActionScript crashed the hook."""
    path = tmp_path / BES_NAME
    path.write_bytes(
        bes_task().replace(
            b'<ActionScript MIMEType="application/x-Fixlet-Windows-Shell">// nothing</ActionScript>\n',
            b"",
        )
    )
    assert hook_module().main([str(path)]) == 0
    assert "skipped, not valid against BES.xsd (bes-schema-validate reports it)" in (
        capsys.readouterr().out
    )
