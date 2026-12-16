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
            assert not issues, [(p.name, i.code) for p, i in issues]
            assert built == path.read_bytes(), path.name
    assert compared, "no corpus FXF matches a folder of the source checkouts"
