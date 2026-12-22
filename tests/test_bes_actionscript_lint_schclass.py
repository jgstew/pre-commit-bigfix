#!/usr/bin/env python3
"""Tests for pre_commit_bigfix/bes_actionscript_lint_schclass.py.

These exercise the ActionScript line linting (E300-E303, W301-W303), the
lxml-based extraction of every <ActionScript> from BES XML (entity decoding,
merged CDATA sections, sourceline-accurate linenos, MIMEType gating), raw
non-.bes file linting, the skip/opt-out markers, --disable, W300 on
unparsable XML, the mustache-template skip, and main()'s exit codes.
"""

import pytest

from pre_commit_bigfix import bes_actionscript_lint_schclass as linter

WINDOWS_SHELL = "application/x-Fixlet-Windows-Shell"


def bes(actions, marker=None):
    """Build a single-Task BES document.

    `actions` is a list of (body, mimetype) pairs (mimetype None omits the
    attribute); a single string means one Windows-Shell CDATA action.
    `marker` inserts an XML comment right after <BES>.
    """
    if isinstance(actions, str):
        actions = [(actions, WINDOWS_SHELL)]
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            '<BES xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xsi:noNamespaceSchemaLocation="BES.xsd">'
        ),
    ]
    if marker:
        lines.append(f"\t<!-- {marker} -->")
    lines.append("\t<Task>")
    lines.append("\t\t<Title>Example</Title>")
    lines.append('\t\t<Relevance>exists folder "/tmp"</Relevance>')
    for i, (body, mimetype) in enumerate(actions, start=1):
        tag = "DefaultAction" if i == 1 else "Action"
        mime = f' MIMEType="{mimetype}"' if mimetype else ""
        lines.append(f'\t\t<{tag} ID="Action{i}">')
        lines.append(f"\t\t\t<ActionScript{mime}><![CDATA[{body}]]></ActionScript>")
        lines.append(f"\t\t</{tag}>")
    lines.append("\t</Task>")
    lines.append("</BES>")
    return "\n".join(lines) + "\n"


def write(tmp_path, name, content):
    """Write `content` to tmp_path/name with CRLF endings; return the path str."""
    path = tmp_path / name
    crlf = content.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    path.write_bytes(crlf.encode("utf-8"))
    return str(path)


def issues_for(tmp_path, content, name="x.bes", disabled=frozenset()):
    """Return the issue list for `content` written to a file."""
    path = write(tmp_path, name, content)
    issues, fixed = linter.check_file(path, disabled=disabled)
    assert fixed == []
    return issues


def codes(tmp_path, content, name="x.bes", disabled=frozenset()):
    """Return the sorted set of check codes flagged for `content`."""
    return sorted({item[1] for item in issues_for(tmp_path, content, name, disabled)})


# --- the pure lint core -----------------------------------------------------


GOOD_BODY = """
// a comment line
parameter "src" = "http://example.com/f.exe"
prefetch f.exe sha1:da39a3ee5e6b4b0d3255bfef95601890afd80709 size:1 http://example.com/f.exe
begin prefetch block
    add prefetch item name=f.exe sha1=da39a3ee5e6b4b0d3255bfef95601890afd80709 size=1 url=http://example.com/f.exe
    add nohash prefetch item url=https://example.com/g.exe
    collect prefetch items
end prefetch block
if {name of operating system as lowercase starts with "win"}
    waithidden __Download\\f.exe /S
elseif {exists folder "/tmp"}
    wait /bin/sh -c "echo hi"
else
    run notepad.exe
endif
action parameter query "restart" with description "Restart now?"
delete __createfile
createfile until _EOF_
this heredoc is { not " actionscript // at all
badverb inside heredoc is fine
_EOF_
move __createfile "C:\\out.cmd"
setting "x"="1" on "{parameter "action issue date" of action}" for client
setting delete "x" on "{now}" for client
download http://example.com/legacy.exe
download as f.exe https://example.com/f.exe
download now as g.exe http://example.com/g.exe
surrender device id
action uses wow64 redirection {not x64 of operating system}
{if exists true whose (if true then (exists folder "/x") else false) else nothing}run x{endif}
continue if {exists folder "/tmp"}
"""


def test_good_body_is_clean():
    assert linter.lint_actionscript(GOOD_BODY) == []


def test_blank_and_comment_only_body_is_clean():
    assert linter.lint_actionscript("\n\n// just a comment\n\n") == []


def test_unknown_verb_e300():
    issues = linter.lint_actionscript("run x\nbadverb y\n")
    assert [(lineno, code) for lineno, code, _msg in issues] == [(2, "E300")]
    assert '"badverb y"' in issues[0][2]
    assert "did you mean" not in issues[0][2]


def test_e300_line_starting_with_string():
    issues = linter.lint_actionscript('"quoted" is not a verb\n')
    assert issues[0][1] == "E300"
    assert '"quoted" is not a verb' in issues[0][2]
    assert "did you mean" not in issues[0][2]


def test_e300_quotes_the_whole_line_not_just_the_first_word():
    issues = linter.lint_actionscript("action log commands\n")
    assert [(lineno, code) for lineno, code, _msg in issues] == [(1, "E300")]
    assert '"action log commands"' in issues[0][2]


def test_e300_quoted_line_is_stripped():
    issues = linter.lint_actionscript("\t action log commands  \n")
    assert '"action log commands"' in issues[0][2]


def test_e300_quoted_line_is_truncated_with_an_elision_marker():
    issues = linter.lint_actionscript("badverb " + "x" * 80 + "\n")
    assert '"badverb ' + "x" * 32 + '..."' in issues[0][2]


def test_e300_message_is_exact():
    issues = linter.lint_actionscript("action log commands\n")
    assert issues[0][2] == (
        "line does not start with a known ActionScript command, // comment, "
        'or {...} substitution: "action log commands"; did you mean '
        "`action log command` or `action log all`?; add "
        "`actionscript-verb-ok` if intentional"
    )


def test_e300_suggests_completions_for_a_bare_verb_prefix():
    issues = linter.lint_actionscript("action log\n")
    assert "did you mean `action log all` or `action log command`?" in issues[0][2]


def test_e300_suggests_completions_for_a_bare_three_word_prefix():
    issues = linter.lint_actionscript("action launch preference\n")
    assert (
        "did you mean `action launch preference low-priority` or "
        "`action launch preference normal-priority`?"
    ) in issues[0][2]


def test_e300_suggests_the_verb_family_for_an_unknown_tail():
    issues = linter.lint_actionscript("action log none\n")
    assert "did you mean `action log all` or `action log command`?" in issues[0][2]


def test_e300_suggests_both_override_verbs():
    issues = linter.lint_actionscript("override\nrun x\n")
    assert [(lineno, code) for lineno, code, _msg in issues] == [(1, "E300")]
    assert "did you mean `override run` or `override wait`?" in issues[0][2]


def test_e300_suggests_at_most_three_verbs():
    # `module add` / `module commit` / `module delete` are the whole family
    issues = linter.lint_actionscript("module\n")
    assert (
        "did you mean `module add`, `module commit`, or `module delete`?"
    ) in issues[0][2]


def test_e300_has_no_suggestion_when_the_verb_family_is_too_wide():
    # many verbs start with `action`, and none is a close spelling of this line
    issues = linter.lint_actionscript("action foo\n")
    assert issues[0][1] == "E300"
    assert "did you mean" not in issues[0][2]


def test_e300_suggests_a_close_spelling_from_a_wide_family():
    issues = linter.lint_actionscript("action logs all\n")
    assert "did you mean `action log all`?" in issues[0][2]


def test_e300_does_not_suggest_a_verb_the_line_already_spells():
    # a line that exactly spells a verb never reaches E300 (the tokenizer
    # matches it), so this guard is exercised directly against the helper:
    # "setting" is itself a verb, and must not be offered back as a
    # "suggestion" alongside its sibling "setting delete".
    verbs = linter._default_verbs()
    assert linter._verb_suggestions("setting", verbs) == ["setting delete"]


def test_e300_suggestions_come_from_the_grammar_and_are_cached():
    verbs = linter._default_verbs()
    assert verbs is linter._default_verbs()
    assert verbs == tuple(sorted(verbs))
    assert "action log all" in verbs and "action log command" in verbs


def test_uppercase_verb_w302_not_e300():
    issues = linter.lint_actionscript("RUN x\n")
    assert [(lineno, code) for lineno, code, _msg in issues] == [(1, "W302")]
    assert "run" in issues[0][2]


def test_lowercase_mixed_verbs_no_w302():
    assert linter.lint_actionscript("run x\nwaithidden y\n") == []


def test_override_block_options_are_clean():
    body = (
        "override wait\n"
        "hidden=true\n"
        "completion=job\n"
        "runas=currentuser\n"
        "timeout_seconds=300\n"
        "disposition=terminate\n"
        'wait cmd /C echo "hello"\n'
        "override run\n"
        "priority=low\n"
        "detached=true\n"
        "run cmd /C echo "
        '"hello"\n'
    )
    assert linter.lint_actionscript(body) == []


def test_override_run_block_options_are_clean():
    body = (
        "override run\n"
        "priority=low\n"
        "detached=true\n"
        "runas=localuser\n"
        "user=someuser\n"
        "password=impersonate\n"
        "asadmin=interactive\n"
        "targetuser=someoneelse\n"
        'run cmd /C echo "hello"\n'
    )
    assert linter.lint_actionscript(body) == []


def test_override_option_wrong_case_w303():
    issues = linter.lint_actionscript("override wait\nRunAs=currentuser\nwait x\n")
    assert [(lineno, code) for lineno, code, _msg in issues] == [(2, "W303")]
    assert "runas" in issues[0][2]


def test_override_value_wrong_case_w303():
    issues = linter.lint_actionscript("override wait\nhidden=TRUE\nwait x\n")
    assert [(lineno, code) for lineno, code, _msg in issues] == [(2, "W303")]
    assert "true" in issues[0][2]


def test_override_option_without_equals_is_e300():
    # a bare option word is not a command; only `option=value` is an option line
    issues = linter.lint_actionscript("override wait\nhidden\nwait x\n")
    assert [(lineno, code) for lineno, code, _msg in issues] == [(2, "E300")]


def test_unknown_override_option_e303():
    issues = linter.lint_actionscript("override wait\nbogus_option=true\nwait x\n")
    assert [(lineno, code) for lineno, code, _msg in issues] == [(2, "E303")]
    assert "not a known override option" in issues[0][2]


def test_invalid_override_value_e303_lists_allowed():
    issues = linter.lint_actionscript("override wait\ncompletion=jobs\nwait x\n")
    assert [(lineno, code) for lineno, code, _msg in issues] == [(2, "E303")]
    assert "job, none, process" in issues[0][2]


def test_override_option_with_no_value_e303():
    issues = linter.lint_actionscript("override wait\nhidden=\nwait x\n")
    assert [(lineno, code) for lineno, code, _msg in issues] == [(2, "E303")]
    assert "has no value" in issues[0][2]


def test_override_timeout_seconds_accepts_integers():
    for value in ("300", "0"):
        body = f"override wait\ntimeout_seconds={value}\nwait x\n"
        assert linter.lint_actionscript(body) == [], value


def test_override_timeout_seconds_rejects_non_integers():
    for value in ("abc", "-5", "1.5"):
        body = f"override wait\ntimeout_seconds={value}\nwait x\n"
        issues = linter.lint_actionscript(body)
        assert [(lineno, code) for lineno, code, _msg in issues] == [(2, "E303")], value
        assert "non-negative integer" in issues[0][2]


def test_override_value_may_be_a_substitution():
    # "the values can be enclosed in {curly brackets} for Relevance
    # substitution", so an enumerated set cannot be checked against one
    body = (
        "override wait\n"
        'hidden={if x then "true" else "false"}\n'
        'timeout_seconds={parameter "t" of action}\n'
        "wait x\n"
    )
    assert linter.lint_actionscript(body) == []


def test_override_option_outside_block_e303():
    issues = linter.lint_actionscript("run x\nhidden=true\n")
    assert [(lineno, code) for lineno, code, _msg in issues] == [(2, "E303")]
    assert "outside an" in issues[0][2]


def test_command_line_closes_the_override_block():
    issues = linter.lint_actionscript(
        "override wait\nhidden=true\nwait x\ncompletion=job\n"
    )
    assert [(lineno, code) for lineno, code, _msg in issues] == [(4, "E303")]
    assert "outside an" in issues[0][2]


def test_comment_inside_override_block_does_not_close_it():
    body = "override wait\n// why this is hidden\nhidden=true\nwait x\n"
    assert linter.lint_actionscript(body) == []


def test_override_value_trailing_comment_ignored():
    assert linter.lint_actionscript("override wait\nhidden=true // yes\nwait x\n") == []


def test_override_quoted_free_value_ok():
    body = 'override run\nrunas=localuser\nuser="DOMAIN\\someone"\nrun x\n'
    assert linter.lint_actionscript(body) == []


def test_command_with_equals_argument_is_not_an_override_option():
    # a real verb always wins over the option shape, in or out of a block
    assert linter.lint_actionscript("wait setup.exe /S ARG=1\ndos set X=1\n") == []


def test_override_marker_suppresses_e303(tmp_path):
    content = bes(
        "\noverride wait\ncompletion=jobs\nwait x\n", marker=linter.OVERRIDE_MARKER
    )
    assert codes(tmp_path, content) == []


def test_override_case_marker_suppresses_w303(tmp_path):
    content = bes(
        "\noverride wait\nRunAs=agent\nwait x\n", marker=linter.OVERRIDE_CASE_MARKER
    )
    assert codes(tmp_path, content) == []


def test_uppercase_word_mid_line_is_not_w302():
    # only the line-opening verb is case-checked; arguments are free text
    assert linter.lint_actionscript("wait setup.exe /VERYSILENT RESTART=0\n") == []


def test_unterminated_substitution_e301():
    issues = linter.lint_actionscript("run {pathname of client folder\n")
    assert [(lineno, code) for lineno, code, _msg in issues] == [(1, "E301")]


def test_closed_substitution_ok():
    assert linter.lint_actionscript("run {pathname of client folder}\\x.exe\n") == []


def test_substitution_continued_with_backslash_newline_ok():
    body = 'run {pathname of client folder \\\n & "x"}\n'
    assert linter.lint_actionscript(body) == []
    # ...and the continuation line itself is not an E300


def test_substitution_at_line_start_ok():
    assert linter.lint_actionscript('{parameter "x" of action}\n') == []


def test_unterminated_string_w301():
    issues = linter.lint_actionscript('run "abc\n')
    assert [(lineno, code) for lineno, code, _msg in issues] == [(1, "W301")]


# --- W301: ActionScript has no escape character (jgstew/pre-commit-bigfix#16) --


@pytest.mark.parametrize(
    "line",
    [
        'folder create "C:\\Bes\\"',
        'parameter "baseFolder" =  "__Download\\"',
        'parameter "sep"="\\"',
        'parameter "p" = "{pathname of parent folder of client}\\BPS-Scans\\"',
        'run "a\\" b "c"',  # two strings, each closed
    ],
)
def test_trailing_backslash_does_not_escape_the_closing_quote(line):
    """The console's display grammar treats `\\"` as an escaped quote, but
    ActionScript has no escape character: `"C:\\Bes\\"` is closed.
    """
    assert linter.lint_actionscript(line + "\n") == []


def test_backslash_quote_mid_line_closes_the_string():
    """`"a\\"b"` is the string `"a\\"`, then `b`, then an unclosed `"`."""
    issues = linter.lint_actionscript('run "a\\"b"\n')
    assert [code for _, code, _ in issues] == ["W301"]


@pytest.mark.parametrize(
    "line",
    [
        'folder create "{parameter "root_dir"}',  # closing quote forgotten
        'copy "{parameter "f"}" "{parameter "f"}.bak',
    ],
)
def test_genuinely_unclosed_string_is_still_w301(line):
    issues = linter.lint_actionscript(line + "\n")
    assert [code for _, code, _ in issues] == ["W301"]


@pytest.mark.parametrize(
    "line",
    [
        'appendfile He said "hi',
        'appendfile objStartFolder = "C:\\dir\\" & subFolder',
        'appendfile FOR /F "skip=3" %%I IN (\'powershell.exe "Get-DiskImage """x',
        'appendfile Set objShell = CreateObject("WScript.Shell"',
    ],
)
def test_appendfile_content_quotes_are_not_w301(line):
    """Everything after `appendfile` is one line of raw file content (a
    batch file, a VBScript, JSON...), not ActionScript quoting.
    """
    assert linter.lint_actionscript(line + "\n") == []


@pytest.mark.parametrize("verb", ["regset", "regset64"])
@pytest.mark.parametrize(
    "value",
    [
        # from real content: .reg syntax escapes the quotes inside a value
        '"Shell"="cmd.exe /c \\"cd /d \\"%USERPROFILE%\\" & start cmd.exe /k '
        'runonce.exe /AlternateShellStartup"',
        '"Path"="C:\\\\Program Files\\\\"',  # an escaped trailing backslash
        '"Name"="plain"',
    ],
)
def test_regset_value_uses_reg_file_escapes(verb, value):
    """A regset value is written in .reg-file syntax, where `\\"` is an
    escaped quote and `\\\\` an escaped backslash -- unlike the rest of.

    ActionScript.
    """
    line = f'{verb} "[HKEY_LOCAL_MACHINE\\SOFTWARE\\X]" {value}\n'
    assert linter.lint_actionscript(line) == []


def test_regset_value_left_open_is_still_w301():
    line = 'regset "[HKEY_LOCAL_MACHINE\\SOFTWARE\\X]" "Name"="unclosed\n'
    issues = linter.lint_actionscript(line)
    assert [code for _, code, _ in issues] == ["W301"]


def test_appendfile_exemption_does_not_leak_to_other_lines():
    body = 'appendfile echo "x\nrun "abc\n'
    issues = linter.lint_actionscript(body)
    assert [(lineno, code) for lineno, code, _ in issues] == [(2, "W301")]


def test_heredoc_masks_content():
    body = 'createfile until EOF\n{garbage " // not actionscript\nEOF\nrun x\n'
    assert linter.lint_actionscript(body) == []


def test_heredoc_unterminated_e302():
    body = "createfile until EOF\nsome content\n"
    issues = linter.lint_actionscript(body)
    assert [(lineno, code) for lineno, code, _msg in issues] == [(1, "E302")]


def test_heredoc_indented_marker_does_not_terminate():
    body = "createfile until EOF\n  EOF\nEOF\nbadverb x\n"
    issues = linter.lint_actionscript(body)
    # line 2 is masked (indented marker does not close), line 3 closes,
    # line 4 resumes linting and is a bad verb
    assert [(lineno, code) for lineno, code, _msg in issues] == [(4, "E300")]


def test_lint_resumes_after_heredoc_with_correct_lineno():
    body = "createfile until _END_\nraw stuff\n_END_\nbadverb y\nrun x\n"
    issues = linter.lint_actionscript(body)
    assert [(lineno, code) for lineno, code, _msg in issues] == [(4, "E300")]


def test_indented_verbs_ok():
    assert linter.lint_actionscript("if {true}\n\trun x\n endif\n") == []


# --- extraction from BES XML -------------------------------------------------


def test_good_bes_file_is_clean(tmp_path):
    assert codes(tmp_path, bes("\nrun x\nwait y\n")) == []


def test_bad_verb_in_bes_has_file_lineno(tmp_path):
    content = bes("\nrun x\nbadverb y\n")
    issues = issues_for(tmp_path, content)
    assert [(code, "badverb" in msg) for _l, code, msg in issues] == [("E300", True)]
    # the ActionScript open tag is on file line 7; body local line 3 -> file 9
    lineno = issues[0][0]
    lines = content.split("\n")
    assert lines[lineno - 1] == "badverb y"


def test_all_actionscripts_are_linted(tmp_path):
    content = bes(
        [
            ("\nbadverb one\n", WINDOWS_SHELL),
            ("\nbadverb two\n", WINDOWS_SHELL),
        ]
    )
    issues = issues_for(tmp_path, content)
    assert [code for _l, code, _m in issues] == ["E300", "E300"]
    lines = content.split("\n")
    assert lines[issues[0][0] - 1] == "badverb one"
    assert lines[issues[1][0] - 1] == "badverb two"


def test_non_actionscript_mimetypes_are_skipped(tmp_path):
    shell = "#!/bin/sh\necho hi\nls -la\n"
    for mimetype in (
        "application/x-sh",
        "application/x-AppleScript",
        "application/x-Fixlet-Windows-PowerShell",
        "text/x-uri",
    ):
        assert codes(tmp_path, bes([(shell, mimetype)])) == []


def test_missing_mimetype_is_linted(tmp_path):
    assert codes(tmp_path, bes([("\nbadverb x\n", None)])) == ["E300"]


def test_entity_escaped_body_is_decoded_before_linting(tmp_path):
    # not CDATA: entities must decode to the real ActionScript text
    content = bes("placeholder").replace(
        "<![CDATA[placeholder]]>",
        "\nif {name of operating system as lowercase starts with &quot;win&quot;}"
        "\nrun x\nendif\n",
    )
    assert codes(tmp_path, content) == []


def test_multiple_cdata_sections_merge(tmp_path):
    content = bes("placeholder").replace(
        "<![CDATA[placeholder]]>",
        "<![CDATA[\nrun x]]><![CDATA[\nwait y\n]]>",
    )
    assert codes(tmp_path, content) == []


def test_unparsable_xml_w300(tmp_path):
    issues = issues_for(tmp_path, "<BES><Task>not closed\n")
    assert [code for _l, code, _m in issues] == ["W300"]


def test_mustache_template_skipped(tmp_path):
    content = bes("\nbadverb {{template_var}}\n")
    assert codes(tmp_path, content) == []


def test_literal_double_braces_in_a_heredoc_are_not_a_mustache_template(tmp_path):
    # `{{` is also the ActionScript escape for a literal `{`; a heredoc payload
    # containing it is real content, not a template, so linting still runs
    content = bes(
        '\ncreatefile until _EOF_\n{{\n  "key": "value"\n}}\n_EOF_\nbadverb x\n'
    )
    assert codes(tmp_path, content) == ["E300"]


# --- raw (non-.bes) files ----------------------------------------------------


def test_raw_actionscript_file(tmp_path):
    issues = issues_for(tmp_path, "run x\nbadverb y\n", name="script.actionscript")
    assert [(lineno, code) for lineno, code, _m in issues] == [(2, "E300")]


def test_raw_actionscript_clean(tmp_path):
    assert codes(tmp_path, "run x\n// done\n", name="script.actionscript") == []


# --- markers / disable -------------------------------------------------------


def test_file_skip_marker(tmp_path):
    content = bes("\nbadverb x\n", marker=linter.SKIP_MARKER)
    assert codes(tmp_path, content) == []


def test_verb_marker_suppresses_e300(tmp_path):
    content = bes("\nbadverb x\n", marker="actionscript-verb-ok")
    assert codes(tmp_path, content) == []


def test_case_marker_suppresses_w302(tmp_path):
    content = bes("\nRUN x\n", marker="actionscript-case-ok")
    assert codes(tmp_path, content) == []


def test_disable_e300(tmp_path):
    content = bes("\nbadverb x\n")
    assert codes(tmp_path, content, disabled={"E300"}) == []


def test_markers_do_not_hide_other_codes(tmp_path):
    content = bes("\nbadverb x\nrun {oops\n", marker="actionscript-verb-ok")
    assert codes(tmp_path, content) == ["E301"]


# --- main() ------------------------------------------------------------------


def test_main_exit_1_on_e300(tmp_path, capsys):
    path = write(tmp_path, "x.bes", bes("\nbadverb x\n"))
    assert linter.main([path]) == 1
    assert "E300" in capsys.readouterr().out


def test_main_exit_0_on_clean(tmp_path):
    path = write(tmp_path, "x.bes", bes("\nrun x\n"))
    assert linter.main([path]) == 0


def test_main_warning_only_exit_0(tmp_path, capsys):
    path = write(tmp_path, "x.bes", bes("\nRUN x\n"))
    assert linter.main(["--auto-fix=no", path]) == 0
    assert "W302" in capsys.readouterr().out


def test_main_warning_strict_exit_1(tmp_path):
    path = write(tmp_path, "x.bes", bes("\nRUN x\n"))
    assert linter.main(["--auto-fix=no", "--strict", path]) == 1


def test_main_disable_flag(tmp_path):
    path = write(tmp_path, "x.bes", bes("\nbadverb x\n"))
    assert linter.main(["--disable", "E300", path]) == 0


def test_main_unknown_disable_warns(tmp_path, capsys):
    path = write(tmp_path, "x.bes", bes("\nrun x\n"))
    assert linter.main(["--disable", "E999", path]) == 0
    assert "E999" in capsys.readouterr().out


def test_repo_example_files_lint_clean():
    issues, fixed = linter.check_file("tests/examples/example-test.bes")
    assert fixed == []
    assert [code for _l, code, _m in issues if code.startswith("E")] == []


# --- E301: `{{` / `}}` are literal-brace escapes, not substitution bounds ------


@pytest.mark.parametrize(
    "line",
    [
        "appendfile preserve_BES_symlinks() {{",  # real export shape
        "wait cmd /c echo a {{ b",
        "appendfile }",  # a lone `}` is literal
        'wait cmd /c echo {{"k":"v"}',  # escaped JSON brace, then a literal }
        'wait cmd /c echo {"a" & "}}" & "b"}',  # `}}` inside a substitution
    ],
)
def test_escaped_braces_are_not_an_unclosed_substitution(line):
    assert "E301" not in [code for _, code, _ in linter.lint_actionscript(line + "\n")]


def test_real_unclosed_substitution_is_still_e301():
    issues = linter.lint_actionscript("wait cmd /c echo {name of computer\n")
    assert [code for _, code, _ in issues] == ["E301"]


def test_unclosed_substitution_after_an_escape_is_still_e301():
    issues = linter.lint_actionscript("wait cmd /c echo {{ {name of computer\n")
    assert [code for _, code, _ in issues] == ["E301"]


# --- W302 / W303 auto-fix -----------------------------------------------------


def _texts(path):
    from lxml import etree

    with open(path, "rb") as handle:
        return [el.text for el in etree.fromstring(handle.read()).iter("ActionScript")]


def test_w302_auto_fix_lowercases_verbs(tmp_path):
    body = '\nRUN x\n  Add Prefetch Item name=a sha1=b size=1 url=https://e/a\nWaitHidden cmd /c "A B"\n'
    path = write(tmp_path, "x.bes", bes(body))
    issues, fixed = linter.check_file(path, auto_fix=True)
    assert [code for _l, code, _m in fixed] == ["W302", "W302", "W302"]
    assert "W302" not in {code for _l, code, _m in issues}
    assert _texts(path) == [
        '\nrun x\n  add prefetch item name=a sha1=b size=1 url=https://e/a\nwaithidden cmd /c "A B"\n'
    ]


def test_w302_auto_fix_keeps_the_arguments_case(tmp_path):
    path = write(tmp_path, "x.bes", bes("\nRUN RUN.EXE\n"))
    linter.check_file(path, auto_fix=True)
    assert _texts(path) == ["\nrun RUN.EXE\n"]


def test_w303_auto_fix_lowercases_keyword_and_value(tmp_path):
    body = "\noverride wait\nRunAs=currentuser\nhidden=TRUE\nCompletion={x}\nwait x\n"
    path = write(tmp_path, "x.bes", bes(body))
    issues, fixed = linter.check_file(path, auto_fix=True)
    assert [code for _l, code, _m in fixed] == ["W303", "W303", "W303"]
    assert not issues
    assert _texts(path) == [
        "\noverride wait\nrunas=currentuser\nhidden=true\ncompletion={x}\nwait x\n"
    ]


def test_w303_auto_fix_leaves_substitution_values(tmp_path):
    body = "\noverride wait\nhidden={TRUE}\nwait x\n"
    path = write(tmp_path, "x.bes", bes(body))
    _issues, fixed = linter.check_file(path, auto_fix=True)
    assert fixed == [] and _texts(path) == [body]


def test_auto_fix_preserves_crlf_and_is_idempotent(tmp_path):
    path = write(tmp_path, "x.bes", bes("\nRUN x\n"))
    linter.check_file(path, auto_fix=True)
    first = open(path, "rb").read()
    assert b"\r\n" in first and b"\n" not in first.replace(b"\r\n", b"")
    _issues, fixed = linter.check_file(path, auto_fix=True)
    assert fixed == [] and open(path, "rb").read() == first


def test_auto_fix_respects_disable_and_markers(tmp_path):
    body = "\nRUN x\noverride wait\nHidden=true\nwait x\n"
    path = write(tmp_path, "d.bes", bes(body))
    _issues, fixed = linter.check_file(path, {"W302", "W303"}, auto_fix=True)
    assert fixed == []
    for marker, code in (
        (linter.CASE_MARKER, "W302"),
        (linter.OVERRIDE_CASE_MARKER, "W303"),
    ):
        path = write(tmp_path, "m.bes", bes(body, marker=marker))
        _issues, fixed = linter.check_file(path, auto_fix=True)
        assert code not in {c for _l, c, _m in fixed} and fixed


def test_auto_fix_raw_actionscript_file(tmp_path):
    path = tmp_path / "x.txt"
    path.write_text("RUN x\n", encoding="utf-8")
    _issues, fixed = linter.check_file(str(path), auto_fix=True)
    assert [c for _l, c, _m in fixed] == ["W302"]
    assert path.read_text(encoding="utf-8") == "run x\n"


def test_main_auto_fixes_by_default_and_exits_1(tmp_path, capsys):
    path = write(tmp_path, "x.bes", bes("\nRUN x\n"))
    assert linter.main([path]) == 1
    assert "auto-fixed" in capsys.readouterr().out
    assert _texts(path) == ["\nrun x\n"]


def test_main_does_not_auto_fix_when_discovering(tmp_path, monkeypatch):
    path = write(tmp_path, "x.bes", bes("\nRUN x\n"))
    monkeypatch.chdir(tmp_path)
    assert linter.main([]) == 0
    assert _texts(path) == ["\nRUN x\n"]


def test_w302_auto_fix_on_the_tag_line(tmp_path):
    content = bes("x").replace("<![CDATA[x]]>", "<![CDATA[Wait x]]>")
    path = write(tmp_path, "x.bes", content)
    _issues, fixed = linter.check_file(path, auto_fix=True)
    assert [c for _l, c, _m in fixed] == ["W302"]
    assert "<![CDATA[wait x]]>" in open(path, encoding="utf-8").read()


# --- characterization (#79): _mask_heredocs, pinned as it behaves today -----


@pytest.mark.parametrize(
    "lines",
    [
        # no marker after the verb
        ["createfile until", "x", "x"],
        # the marker must be separated from the verb by a space or tab
        ["createfile untilEOF", "x", "EOF"],
    ],
)
def test_mask_heredocs_needs_a_separated_marker(lines):
    assert linter._mask_heredocs(lines) == (lines, [])


def test_mask_heredocs_blanks_the_body_and_the_marker_line():
    lines = ["createfile until EOF", "a", "EOF", "b"]
    assert linter._mask_heredocs(lines) == (["createfile until EOF", "", "", "b"], [])


def test_mask_heredocs_tab_separated_marker_never_closed_is_e302():
    masked, issues = linter._mask_heredocs(["createfile until\tEOF", "a"])
    assert masked == ["createfile until\tEOF", ""]
    assert [(line, code) for line, code, _msg in issues] == [(1, "E302")]
