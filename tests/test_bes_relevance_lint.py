#!/usr/bin/env python3
"""Tests for pre_commit_bigfix/bes_relevance_lint.py.

These exercise the mapping from bigfix-relevance-analyzer's rule names to this
repo's E600-E606/W600-W601 vocabulary, one fixture per code, the report format,
--disable/--enable, the --strict boundary, the `pre-commit-skip` marker, the
skips this hook inherits from the extractor (unparsable XML, unrecognized
suffixes), and main()'s exit codes.

The completeness test is the important one: it fails when the analyzer grows a
rule this hook does not map, which would otherwise drop that rule's findings on
the floor without a word.
"""

import sys

import pytest

from pre_commit_bigfix import bes_relevance_lint as linter

pytest.importorskip(
    "bigfix_relevance_analyzer",
    reason="bes-relevance-lint's analyzer needs Python 3.11+",
)

# Long enough to clear the analyzer's complexity ceiling; the shape is
# irrelevant, only that there is a lot of it.
TOO_COMPLEX = " and ".join('exists file "x{}"'.format(i) for i in range(120))

# Repeated whose-filters over a folder tree: cheap to write, expensive to run,
# which is exactly what the evaluation-cost rule is watching for.
TOO_COSTLY = " and ".join(
    'exists (files whose (size of it > {}) of folders of folder "/tmp")'.format(i)
    for i in range(8)
)


def bes(relevance, marker=None):
    """Build a single-Task BES document around one <Relevance> body."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            '<BES xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xsi:noNamespaceSchemaLocation="BES.xsd">'
        ),
    ]
    if marker:
        lines.append("<!-- {} -->".format(marker))
    lines += [
        "<Task>",
        "<Title>Example</Title>",
        "<Relevance>{}</Relevance>".format(relevance),
        "</Task>",
        "</BES>",
    ]
    return "\n".join(lines)


def write(tmp_path, content, name="x.bes"):
    """Write `content` to tmp_path/name; return the path as a string."""
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return str(path)


def run(tmp_path, relevance, *args, **kwargs):
    """Lint one relevance body; return (exit status, printed lines)."""
    capsys = kwargs.pop("capsys")
    path = write(tmp_path, bes(relevance, marker=kwargs.pop("marker", None)))
    status = linter.main(list(args) + [path])
    out = capsys.readouterr().out.splitlines()
    return status, out


def codes_in(lines):
    """The hook codes reported, in order."""
    found = []
    for line in lines:
        for code in linter.KNOWN_CODES:
            if "[{}]".format(code) in line:
                found.append(code)
    return found


def test_every_analyzer_rule_is_mapped():
    """Every analyzer rule has a code of its own in CODES.

    An unmapped rule is printed only under the E699/W699 fallback, so a
    release must not ship with one: this fails loudly here first, with the
    name of whatever was added.
    """
    from bigfix_relevance_analyzer.lint import RULES

    assert set(RULES) == set(linter.CODES)


def test_codes_are_unique():
    assert len(set(linter.CODES.values())) == len(linter.CODES)
    assert linter.GUARD_CODE not in linter.CODES.values()


@pytest.mark.parametrize(
    ("relevance", "code"),
    [
        pytest.param("exists (", "E600", id="parse-error"),
        pytest.param('exists file "unterminated', "E601", id="error-token"),
        pytest.param("it", "E602", id="unbound-it"),
        pytest.param('if true then "a" else 1', "E603", id="type-error"),
        pytest.param(TOO_COMPLEX, "E604", id="complexity"),
        pytest.param(TOO_COSTLY, "E605", id="evaluation-cost"),
        pytest.param("exists bogusinspectorname", "W600", id="unknown-inspector"),
        pytest.param(
            'exists (name of files "x") whose (it = "y")',
            "W601",
            id="non-unique-risk",
        ),
        pytest.param('"a"', "E608", id="site-type-mismatch"),
        pytest.param(
            '(exists files of folders "/") and (exists bes computers)',
            "E609",
            id="mixed-dialect",
        ),
        pytest.param("exists prefetch", "E610", id="actionscript-keyword"),
        pytest.param(
            'exists ("a" &amp; names of files "x")', "E611", id="singular-required"
        ),
    ],
)
def test_each_code_fires(tmp_path, capsys, relevance, code):
    # --enable is a no-op for a code that is on by default, and switches W601
    # back on, which DEFAULT_DISABLED turns off
    _, out = run(tmp_path, relevance, "--enable", code, capsys=capsys)
    assert code in codes_in(out)


def test_clean_relevance_says_nothing(tmp_path, capsys):
    status, out = run(tmp_path, 'exists file "x"', capsys=capsys)
    assert status == 0
    assert out == []


def test_report_carries_both_spellings(tmp_path, capsys):
    """The E-code is what a repo configures; the analyzer's own name is what
    its docs and --list-rules use.

    Both are on the line so either greps.
    """
    _, out = run(tmp_path, 'if true then "a" else 1', capsys=capsys)
    assert "[E603]" in out[0]
    assert "(type-error)" in out[0]
    assert ".bes:5:" in out[0]  # the <Relevance> line, not the top of the file


def test_warnings_are_labelled_and_advisory(tmp_path, capsys):
    status, out = run(tmp_path, "exists bogusinspectorname", capsys=capsys)
    assert "warning: " in out[0]
    assert status == 0


def test_strict_fails_on_a_warning(tmp_path, capsys):
    status, _ = run(tmp_path, "exists bogusinspectorname", "--strict", capsys=capsys)
    assert status == 1


def test_an_error_fails_without_strict(tmp_path, capsys):
    status, _ = run(tmp_path, "it", capsys=capsys)
    assert status == 1


def test_disable_silences_a_code(tmp_path, capsys):
    status, out = run(tmp_path, "it", "--disable", "E602", capsys=capsys)
    assert codes_in(out) == []
    assert status == 0


def test_enable_undoes_a_default_disable(tmp_path, capsys):
    """W601 is off in the hook's code (DEFAULT_DISABLED), not in the manifest's
    `args`, so `--enable W601` alone switches it back on.
    """
    relevance = 'exists (name of files "x") whose (it = "y")'
    _, out = run(tmp_path, relevance, capsys=capsys)
    assert "W601" not in codes_in(out)
    _, out = run(tmp_path, relevance, "--enable", "W601", capsys=capsys)
    assert codes_in(out) == ["W601"]


def test_unknown_disable_codes_warn_and_are_ignored(tmp_path, capsys):
    status, out = run(tmp_path, "it", "--disable", "E999,E602", capsys=capsys)
    assert "E999" in out[0]
    assert codes_in(out) == []
    assert status == 0


def test_max_score_raises_the_complexity_ceiling(tmp_path, capsys):
    status, out = run(tmp_path, TOO_COMPLEX, "--max-score", "5000", capsys=capsys)
    assert "E604" not in codes_in(out)
    assert status == 0


def test_unparsable_xml_is_skipped(tmp_path, capsys):
    """Bes-schema-validate owns file validity.

    A clean run here says the
    relevance that could be extracted is sound, not that the file parses.
    """
    path = write(tmp_path, "<BES><Task><Relevance>it</Relevance></Task>")
    status = linter.main([path])
    assert capsys.readouterr().out == ""
    assert status == 0


def test_unparsable_xml_is_e614_when_enabled(tmp_path, capsys):
    """E614 is off by default (see above); --enable E614 restores it for a
    run by hand that wants one tool to say the file did not parse.
    """
    path = write(tmp_path, "<BES><Task><Relevance>it</Relevance></Task>")
    status = linter.main(["--enable", "E614", path])
    assert codes_in(capsys.readouterr().out.splitlines()) == ["E614"]
    assert status == 1


def test_unterminated_substitution_is_e612(tmp_path, capsys):
    """The engine substitutes line by line, so a `{` left open fails the action."""
    document = "\n".join(
        [
            '<?xml version="1.0" encoding="UTF-8"?>',
            "<BES>",
            "<Task>",
            "<Title>Example</Title>",
            "<ActionScript>",
            'waithidden cmd /c echo {name of file "x"',
            "</ActionScript>",
            "</Task>",
            "</BES>",
        ]
    )
    status = linter.main([write(tmp_path, document)])
    assert codes_in(capsys.readouterr().out.splitlines()) == ["E612"]
    assert status == 1


def test_unterminated_processing_instruction_is_e613(tmp_path, capsys):
    document = bes('exists file "x"').replace(
        "<Title>", '<Description>&lt;?Relevance exists file "y"</Description><Title>'
    )
    status = linter.main([write(tmp_path, document)])
    assert codes_in(capsys.readouterr().out.splitlines()) == ["E613"]
    assert status == 1


def test_unterminated_code_fence_is_w607(tmp_path, capsys):
    """Markdown only -- the hook's `files:` pattern never passes one, but a run
    by hand can.
    """
    path = write(tmp_path, '```relevance\nexists file "x"\n', name="x.md")
    status = linter.main([path])
    assert codes_in(capsys.readouterr().out.splitlines()) == ["W607"]
    assert status == 0


def test_a_named_unrecognized_suffix_is_e607(tmp_path, capsys):
    """A file named explicitly is a statement that it should be linted, so
    the analyzer reports one it cannot read rather than passing it silently.

    Under pre-commit the hook's `files:` pattern keeps these away.
    """
    path = write(tmp_path, bes("it"), name="x.txt")
    status = linter.main([path])
    out = capsys.readouterr().out
    assert codes_in(out.splitlines()) == ["E607"]
    assert "unrecognised file type" in out
    assert status == 1


def test_a_missing_file_is_reported_as_a_file_error(tmp_path, capsys):
    """A misspelled path yields no sites, which reads exactly like a clean
    file unless the analyzer reports it -- so this must fail loudly rather.

    than pass having linted nothing.
    """
    missing = tmp_path / "nope.bes"
    status = linter.main([str(missing)])
    out = capsys.readouterr().out
    assert f"{missing}:1: [E607] cannot lint: no such file (file-error)" in out
    assert status == 1


def test_the_skip_marker_opts_a_file_out(tmp_path, capsys):
    status, out = run(
        tmp_path, "it", capsys=capsys, marker="pre-commit-skip: bes-relevance-lint"
    )
    assert out == []
    assert status == 0


def test_a_substitution_is_reported_at_its_own_line(tmp_path, capsys):
    """An ActionScript `{...}` is a relevance site like any other, and its
    line number is the line it lives on.
    """
    document = "\n".join(
        [
            '<?xml version="1.0" encoding="UTF-8"?>',
            "<BES>",
            "<Task>",
            "<Title>Example</Title>",
            "<ActionScript>",
            "waithidden {it}",
            "</ActionScript>",
            "</Task>",
            "</BES>",
        ]
    )
    path = write(tmp_path, document)
    linter.main([path])
    out = capsys.readouterr().out.splitlines()
    assert codes_in(out) == ["E602"]
    assert ".bes:6:" in out[0]


def test_a_plural_substitution_is_w606(tmp_path, capsys):
    """The client joins a plural substitution with no separator: the action
    runs, so this is a warning, not E608.
    """
    document = "\n".join(
        [
            '<?xml version="1.0" encoding="UTF-8"?>',
            "<BES>",
            "<Task>",
            "<Title>Example</Title>",
            "<ActionScript>",
            'waithidden cmd /c echo {("a";"b")}',
            "</ActionScript>",
            "</Task>",
            "</BES>",
        ]
    )
    path = write(tmp_path, document)
    status = linter.main([path])
    out = capsys.readouterr().out.splitlines()
    assert codes_in(out) == ["W606"]
    assert status == 0


def test_the_skip_marker_opts_a_file_out_when_discovering(
    tmp_path, monkeypatch, capsys
):
    """The marker holds on the auto-discovery path too.

    pre-commit always passes filenames, but the sibling hooks all auto-discover
    when run with none and honor the marker either way. The unmarked file
    carries the same defect on purpose: it is what proves the walk ran at all,
    so an empty result cannot pass this test by accident.
    """
    write(tmp_path, bes("it", marker=linter.SKIP_MARKER), name="skipme.bes")
    write(tmp_path, bes("it"), name="checkme.bes")
    monkeypatch.chdir(tmp_path)

    status = linter.main([])
    out = capsys.readouterr().out

    assert "checkme.bes" in out
    assert "skipme.bes" not in out
    assert status == 1


def test_the_import_guard_does_not_recommend_a_per_hook_language_version(
    monkeypatch, capsys
):
    """On an old interpreter the hook must say so and give advice that matches
    the hook declaration.

    `language_version` names an *exact* executable, so pinning 3.11 on the hook
    breaks every machine that has only 3.12 or newer -- which is why
    .pre-commit-hooks.yaml declares no `language_version` and the README says
    not to add one. The guard must not send the reader the other way. Every
    mention here has to be the `default_language_version` form.
    """
    monkeypatch.setattr(linter, "IMPORT_ERROR", ImportError("no analyzer here"))
    monkeypatch.setattr(sys, "version_info", (3, 8, 18, "final", 0))

    status = linter.main([])
    out = capsys.readouterr().out

    assert status == 0
    assert "3.11" in out
    assert out.count("language_version") == out.count("default_language_version")


def test_an_interpreter_too_old_for_the_analyzer_skips_instead_of_failing(
    monkeypatch, capsys
):
    """<3.11 is an environment fact, not a defect in the content.

    setup.cfg's environment marker keeps the analyzer off those interpreters
    on purpose, so a repo whose pre-commit runs on 3.8 cannot install it from
    any config it writes. Failing there is an unfixable red build (which is
    exactly what `pre-commit try-repo` on the 3.8 leg of test_build.yaml hit),
    so the hook skips with a notice.
    """
    monkeypatch.setattr(linter, "IMPORT_ERROR", ImportError("no analyzer here"))
    monkeypatch.setattr(sys, "version_info", (3, 8, 18, "final", 0))

    assert linter.main([]) == 0
    assert "skipped" in capsys.readouterr().out


def test_a_missing_analyzer_on_a_new_enough_interpreter_still_fails(
    monkeypatch, capsys
):
    """On 3.11+ the analyzer is a hard dependency.

    Its absence there means a broken install, which the repo *can* fix -- so
    this one stays an error rather than quietly passing every file unchecked.
    """
    monkeypatch.setattr(linter, "IMPORT_ERROR", ImportError("no analyzer here"))
    monkeypatch.setattr(sys, "version_info", (3, 12, 0, "final", 0))

    assert linter.main([]) == 1
    assert "skipped" not in capsys.readouterr().out


def test_every_code_is_documented():
    """List every code in CODES in all three places it is documented.

    The module docstring, the hook description, and the README table -- so a
    rule the analyzer adds cannot be reported without being documented (W605
    once was).
    """
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent
    # read as text, like tests/test_hook_declarations.py: PyYAML is not a
    # test dependency. The hook's entry runs to the next `- id:` or the end.
    hooks = (root / ".pre-commit-hooks.yaml").read_text()
    description = hooks.split("- id: bes-relevance-lint\n", 1)[1].split("\n- id:")[0]
    readme = (root / "README.md").read_text()
    for code in sorted(linter.CODES.values()):
        assert f"    {code}  " in linter.__doc__, f"{code} missing from the docstring"
        assert code in description, f"{code} missing from .pre-commit-hooks.yaml"
        assert f"| `{code}` |" in readme, f"{code} missing from the README table"


def test_a_fixable_finding_prints_the_suggested_fix(tmp_path, capsys):
    """The analyzer's whole-statement rewrite is printed under the finding."""
    status, out = run(tmp_path, 'exists values of setting "x" of client', capsys=capsys)
    assert "W602" in codes_in(out)
    assert '    suggested fix: exists values of settings "x" of client' in out
    assert status == 0  # a suggestion does not change the exit status


def test_a_suggested_fix_is_printed_once_per_statement(tmp_path, capsys):
    """Every fixable finding in a statement carries the same rewrite."""
    relevance = (
        'exists values of setting "x" of client '
        'and exists values of setting "y" of client'
    )
    _, out = run(tmp_path, relevance, capsys=capsys)
    assert codes_in(out).count("W602") == 2
    assert len([line for line in out if "suggested fix:" in line]) == 1


def test_an_unfixable_finding_prints_no_suggestion(tmp_path, capsys):
    _, out = run(tmp_path, "exists bogusinspectorname", capsys=capsys)
    assert not any("suggested fix:" in line for line in out)


# --- --auto-fix (bigfix-relevance-analyzer#115 Part B) -----------------------

SETTING = 'exists values of setting "x" of client'
SETTINGS = 'exists values of settings "x" of client'

# Two fences, each its own site: a respelling that adds nothing (line 4), and
# a `unique value of` wrap that raises the score from 12 to 20 (line 8). With
# --max-score 15 between the two, the wrap is refused and the respelling is
# still written: a file can come back partly fixed.
TWO_FENCES = (
    "# x\n\n```relevance\n"
    'exists values of setting "x" of client\n'
    "```\n\n```relevance\n"
    'pathnames of files "x" | "y"\n'
    "```\n"
)

FOOTER = "auto-fixed {} issue(s); review and re-stage the changes."


def test_the_default_never_writes_and_prints_what_it_always_did(tmp_path, capsys):
    """Opt-in: without the flag, the file is untouched and the output is
    exactly the suggestion-only report, `suggested fix:` included.
    """
    path = write(tmp_path, bes(SETTING))
    before = (tmp_path / "x.bes").read_bytes()
    status = linter.main([path])
    out = capsys.readouterr().out.splitlines()
    assert (tmp_path / "x.bes").read_bytes() == before
    assert status == 0
    # the analyzer owns the message's wording; everything around it is pinned
    assert out[0].startswith(f"{path}:5: [W602] warning: ")
    assert out[0].endswith(" (plural-preferred)")
    assert out[1:] == [f"    suggested fix: {SETTINGS}", "1 warning(s)."]


def test_auto_fix_no_is_the_default_spelled_out(tmp_path, capsys):
    path = write(tmp_path, bes(SETTING))
    before = (tmp_path / "x.bes").read_bytes()
    assert linter.main(["--auto-fix=no", path]) == 0
    assert (tmp_path / "x.bes").read_bytes() == before
    assert "auto-fixed" not in capsys.readouterr().out


def test_auto_fix_yes_writes_the_fix_and_fails_for_review(tmp_path, capsys):
    path = write(tmp_path, bes(SETTING))
    status = linter.main(["--auto-fix=yes", path])
    out = capsys.readouterr().out.splitlines()
    assert (tmp_path / "x.bes").read_text(encoding="utf-8") == bes(SETTINGS)
    assert status == 1
    assert out == [
        f"{path}:5: [W602] auto-fixed: setting -> settings (plural-preferred)",
        "",
        FOOTER.format(1),
    ]


def test_auto_fix_prints_one_line_per_edit_coded_by_its_rule(tmp_path, capsys):
    """A wrap is an E611 edit: the code comes from the edit's own rule, and the
    findings left after the fix are reported as usual.
    """
    path = write(tmp_path, bes('exists ("a" &amp; names of files "x")'))
    status = linter.main(["--auto-fix=yes", path])
    out = capsys.readouterr().out.splitlines()
    assert status == 1
    assert out[0] == (
        f'{path}:5: [E611] auto-fixed: names of files "x" -> '
        'unique value of names of files "x" (singular-required)'
    )
    assert "unique value of names of files" in (tmp_path / "x.bes").read_text(
        encoding="utf-8"
    )
    assert "E611" not in codes_in(out[1:])


def test_a_partly_fixed_file_keeps_the_refused_suggestion(tmp_path, capsys):
    """Refusals can be per site: the respelling is written, and the wrap that
    would add a complexity finding stays a suggestion with its reason.
    """
    path = write(tmp_path, TWO_FENCES, name="x.md")
    status = linter.main(["--auto-fix=yes", "--max-score", "15", path])
    out = capsys.readouterr().out.splitlines()
    assert (tmp_path / "x.md").read_text(encoding="utf-8") == TWO_FENCES.replace(
        "setting ", "settings "
    )
    assert status == 1
    assert (
        out[0] == f"{path}:4: [W602] auto-fixed: setting -> settings (plural-preferred)"
    )
    assert (
        '    suggested fix: unique value of pathnames of files "x" | "y" '
        "(not auto-fixed: the fix would add a complexity finding)"
    ) in out
    assert FOOTER.format(1) in out


def test_auto_fix_when_discovering_defaults_to_no(tmp_path, monkeypatch, capsys):
    write(tmp_path, bes(SETTING))
    before = (tmp_path / "x.bes").read_bytes()
    monkeypatch.chdir(tmp_path)
    assert linter.main([]) == 0
    assert (tmp_path / "x.bes").read_bytes() == before
    assert "suggested fix:" in capsys.readouterr().out


def test_auto_fix_yes_fixes_the_walked_files(tmp_path, monkeypatch, capsys):
    write(tmp_path, bes(SETTING))
    write(tmp_path, bes("it"), name="broken.bes")  # findings, nothing to fix
    monkeypatch.chdir(tmp_path)
    status = linter.main(["--auto-fix=yes"])
    out = capsys.readouterr().out
    assert (tmp_path / "x.bes").read_text(encoding="utf-8") == bes(SETTINGS)
    assert "x.bes:5: [W602] auto-fixed: setting -> settings" in out
    assert "broken.bes:5: [E602]" in out
    assert status == 1


def test_auto_fix_does_not_switch_w601_back_on(tmp_path, capsys):
    """W601 is off in code, not in the manifest's `args`, so a repo writing
    `args: [--auto-fix=yes]` (which replaces the manifest's) does not get it.
    """
    _, out = run(
        tmp_path,
        'exists (name of files "x") whose (it = "y")',
        "--auto-fix=yes",
        capsys=capsys,
    )
    assert "W601" not in codes_in(out)


def test_disabling_a_rule_disables_its_fix(tmp_path, capsys):
    path = write(tmp_path, bes(SETTING))
    before = (tmp_path / "x.bes").read_bytes()
    status = linter.main(["--auto-fix=yes", "--disable", "W602", path])
    out = capsys.readouterr().out
    assert (tmp_path / "x.bes").read_bytes() == before
    assert "auto-fixed" not in out
    assert status == 0


def test_an_opted_out_file_is_never_written(tmp_path, capsys):
    path = write(tmp_path, bes(SETTING, marker=linter.SKIP_MARKER))
    before = (tmp_path / "x.bes").read_bytes()
    assert linter.main(["--auto-fix=yes", path]) == 0
    assert (tmp_path / "x.bes").read_bytes() == before
    assert capsys.readouterr().out == ""


def test_a_rel_fix_is_written_with_no_schema_to_check(tmp_path, capsys):
    """No schema applies to a .rel, so schema_regression is [] and it is written,
    like every sibling hook's non-BES writes.
    """
    path = write(tmp_path, SETTING + "\n", name="x.rel")
    status = linter.main(["--auto-fix=yes", path])
    out = capsys.readouterr().out
    assert (tmp_path / "x.rel").read_text(encoding="utf-8") == SETTINGS + "\n"
    assert "[E615]" not in out
    assert status == 1


def test_every_fixable_rule_is_mapped():
    """Each auto-fixed line is coded from CODES[edit.rule], so a rule the fixer
    can emit and this hook does not map would be reported only as E699/W699.

    TextEdit.rule
    is the analyzer's checker-code-to-rule table, with anything unlisted
    reported as type-error.
    """
    from bigfix_relevance_analyzer import lint
    from bigfix_relevance_analyzer.autofix import TextEdit

    # private, so read defensively: an analyzer refactor that renames it must
    # not fail this hook's build, only narrow this check to the fallback
    check_rules = getattr(lint, "_CHECK_RULES", {})
    for code in [*check_rules, "an-unlisted-code"]:
        assert TextEdit(0, 0, "", code).rule in linter.CODES


# --- review of #57 -----------------------------------------------------------


def test_an_opted_out_file_inside_a_named_folder_is_never_written(tmp_path, capsys):
    """A named folder is walked by the analyzer, so the marker must be checked
    per file found, not only per path given.
    """
    folder = tmp_path / "d"
    folder.mkdir()
    write(folder, bes(SETTING, marker=linter.SKIP_MARKER), name="skip.bes")
    write(folder, bes(SETTING), name="fix.bes")
    before = (folder / "skip.bes").read_bytes()
    linter.main(["--auto-fix=yes", str(folder)])
    out = capsys.readouterr().out
    assert (folder / "skip.bes").read_bytes() == before
    assert "skip.bes" not in out
    assert (folder / "fix.bes").read_text(encoding="utf-8") == bes(SETTINGS)


def test_an_auto_fixed_line_is_the_line_the_edit_is_on(tmp_path, capsys):
    """A statement can span lines; the auto-fixed line is the edit's own line,
    the same one its finding is reported at, not the statement's first.
    """
    text = '# x\n\n```relevance\nexists values of\nsetting "x" of client\n```\n'
    path = write(tmp_path, text, name="m.md")
    linter.main([path])
    finding = capsys.readouterr().out.splitlines()[0]
    assert finding.startswith(f"{path}:5: [W602] ")
    linter.main(["--auto-fix=yes", path])
    out = capsys.readouterr().out.splitlines()
    assert (
        out[0] == f"{path}:5: [W602] auto-fixed: setting -> settings (plural-preferred)"
    )


def test_auto_fix_yes_over_several_named_files(tmp_path, capsys):
    """Each file is planned on its own; one with nothing to fix is reported as
    lint reports it, between the fixed ones.
    """
    first = write(tmp_path, bes(SETTING), name="a.bes")
    broken = write(tmp_path, bes("it"), name="b.bes")
    last = write(tmp_path, SETTING + "\n", name="c.rel")
    status = linter.main(["--auto-fix=yes", first, broken, last])
    out = capsys.readouterr().out.splitlines()
    assert status == 1
    assert (
        out[0]
        == f"{first}:5: [W602] auto-fixed: setting -> settings (plural-preferred)"
    )
    assert out[1].startswith(f"{broken}:5: [E602] ")
    assert (
        out[2] == f"{last}:1: [W602] auto-fixed: setting -> settings (plural-preferred)"
    )
    assert FOOTER.format(2) in out


# --- an analyzer rule missing from CODES (#59) --------------------------------
# A newer analyzer than this hook was released against can report a rule CODES
# does not name. test_every_analyzer_rule_is_mapped catches that in this repo's
# CI; downstream it must be reported, not crash the hook.


def _unknown_finding(path, severity, rule="some-future-rule", line=5):
    from types import SimpleNamespace

    return SimpleNamespace(
        code=rule,
        path=path,
        line=line,
        severity=severity,
        message="a rule this hook does not know",
        autofix=None,
        site=None,
    )


@pytest.mark.parametrize(
    ("severity", "code", "label"),
    [("WARNING", "W699", "warning: "), ("ERROR", "E699", "")],
)
def test_unknown_rule_is_reported_not_raised(tmp_path, capsys, severity, code, label):
    from bigfix_relevance_analyzer.lint import Severity

    finding = _unknown_finding("x.bes", getattr(Severity, severity))
    errors, warnings = linter._report([finding])
    out = capsys.readouterr().out
    assert out == (
        f"x.bes:5: [{code}] {label}a rule this hook does not know "
        "(some-future-rule)\n"
    )
    assert (errors, warnings) == ((0, 1) if severity == "WARNING" else (1, 0))


def test_findings_after_an_unknown_rule_still_print(tmp_path, capsys, monkeypatch):
    from bigfix_relevance_analyzer.lint import Severity

    path = write(tmp_path, bes('exists file "x"'))
    findings = [
        _unknown_finding(path, Severity.ERROR, line=3),
        _unknown_finding(path, Severity.ERROR, rule="type-error", line=5),
    ]
    monkeypatch.setattr(linter, "lint_paths", lambda paths, config: findings)
    status = linter.main([path])
    out = capsys.readouterr().out.splitlines()
    assert status == 1
    assert out[0].startswith(f"{path}:3: [E699] ")
    assert out[1].startswith(f"{path}:5: [E603] ")


def test_fallback_codes_are_not_analyzer_codes():
    assert {"E699", "W699"}.isdisjoint(linter.CODES.values())


def test_auto_fix_edit_under_an_unknown_rule_is_reported(tmp_path, monkeypatch):
    """--auto-fix reports each written edit under its rule's code: an edit
    whose rule CODES does not name gets the same fallback, not a KeyError.
    """
    from types import SimpleNamespace

    from bigfix_relevance_analyzer.lint import Severity

    path = write(tmp_path, bes('exists file "x"'))
    edit = SimpleNamespace(rule="some-future-rule", start=0, end=1, replacement="y")
    autofix = SimpleNamespace(original="x", fixed="y", edits=[edit])
    fix = SimpleNamespace(path=path, line=5, autofix=autofix)
    finding = _unknown_finding(path, Severity.WARNING)
    finding.autofix = autofix
    plan = SimpleNamespace(
        applied=[fix],
        unapplied=[],
        findings=[finding],
        changed=True,
        original=b"",
        fixed=b"",
        original_findings=[finding],
    )
    monkeypatch.setattr(linter, "plan_fix", lambda path, config: plan)
    monkeypatch.setattr(
        linter,
        "write_fix",
        lambda plan: SimpleNamespace(applied=[fix], unapplied=[], findings=[]),
    )
    _, fixed, refused, _ = linter._auto_fix(path, [finding], None, guard=False)
    assert refused == []
    assert fixed == [(5, "W699", "x -> y (some-future-rule)")]


def test_guard_message_codes_an_unknown_rule(tmp_path, monkeypatch):
    """The E615 refusal names the codes of the fixes it did not write: an
    unknown rule's fix is named by its fallback code, not a KeyError.
    """
    from types import SimpleNamespace

    from bigfix_relevance_analyzer.lint import Severity

    path = write(tmp_path, bes('exists file "x"'))
    edit = SimpleNamespace(rule="some-future-rule", start=0, end=1, replacement="y")
    autofix = SimpleNamespace(original="x", fixed="y", edits=[edit])
    fix = SimpleNamespace(path=path, line=5, autofix=autofix)
    finding = _unknown_finding(path, Severity.ERROR)
    finding.autofix = autofix
    plan = SimpleNamespace(
        applied=[fix],
        unapplied=[],
        findings=[finding],
        changed=True,
        original=b"",
        fixed=b"",
        original_findings=[finding],
    )
    monkeypatch.setattr(linter, "plan_fix", lambda path, config: plan)
    monkeypatch.setattr(
        linter.bes_common, "schema_regression", lambda *args: ["it broke"]
    )
    _, fixed, refused, _ = linter._auto_fix(path, [finding], None, guard=True)
    assert fixed == []
    assert refused[0][1] == linter.GUARD_CODE
    assert refused[0][2].startswith("auto-fix (E699) not written")


@pytest.mark.parametrize(
    ("disable", "status", "left"),
    [
        pytest.param("E699", 1, ["W699"], id="E699"),
        pytest.param("W699", 1, ["E699"], id="W699"),
        pytest.param("E699,W699", 0, [], id="both"),
    ],
)
def test_fallback_codes_can_be_disabled(
    tmp_path, capsys, monkeypatch, disable, status, left
):
    """A downstream repo whose newer analyzer reports a rule this release does
    not know can switch it off until the hook catches up.
    """
    from bigfix_relevance_analyzer.lint import Severity

    path = write(tmp_path, bes('exists file "x"'))
    findings = [
        _unknown_finding(path, Severity.ERROR, line=3),
        _unknown_finding(path, Severity.WARNING, line=4),
    ]
    monkeypatch.setattr(linter, "lint_paths", lambda paths, config: findings)
    assert linter.main([path, "--strict", "--disable", disable]) == status
    out = capsys.readouterr().out
    assert codes_in(out.splitlines()) == left
    assert "ignoring unknown" not in out
