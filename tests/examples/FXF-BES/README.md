# FXF-BES examples for `bes-gather-check`

FXF is the MIME `multipart/digest` format BigFix uses to publish site content
(a root server compiles each first-level folder of a repository site into one
`<Folder>.fxf`) and to store gathered sites on clients (`__BESData/<site>/`).
These examples back the tests in `tests/test_fxf.py` and
`tests/test_bes_gather_check.py`.

Everything here is either this repo's own content or written for it. Nothing is
copied from BES Support, from any organization's custom sites, or from
CommunityContent: those are used only by the opt-in local corpus test
(`PRE_COMMIT_BIGFIX_FXF_CORPUS`), which never writes or commits them.

`.fxf` files are byte-significant (CRLF line endings, a meaningful trailing
space in `X-Fixlet-Category: `), so `.gitattributes` marks them `-text` and the
whitespace hooks in `.pre-commit-config.yaml` skip them.

## `site/` - hand-built repository site

- `Source/` is a repository site as a root server would clone it
  (`siteConfig.xml`, `site.xml`, `Fixlets/<Folder>/<Sub>/<ID> <Title>.bes`).
  `Tasks/1 Nothing - Example.bes` is a copy of `tests/examples/example-test.bes`.
- `Archive/Examples.fxf` is the FXF a root server is expected to publish for
  `Source/Fixlets/Examples/`, written by hand. It is the golden file for
  `bes_to_fxf`, and parsing it back with `fxf_to_bes` must give `Source/`
  again (after the known-lossy normalization).

Its layout follows a real repository-site FXF gathered by a BigFix 11 root
(a private site, kept out of this repo) and the BES Support FXFs:

- the top digest is the folder (`Subject: Examples`) and carries the
  `site.xml` relevance; sub-folders are nested digests; boundaries are
  `D<n>D` (digests, numbered in order), `F<ID>` (an item), `AF<ID>` (an
  analysis's property parts);
- `X-Fixlet-ID` is the file name's numeric prefix (before a space or a
  hyphen); `<Domain>` is dropped; `X-Fixlet-Category:` is always written; dates become `dd Mon yyyy` and
  evaluation periods `H:M:S`;
- the Description and every action's link text share one `text/html` part,
  delimited by `<!-- StartBESFixlet... -->` markers.

### Assumptions not yet confirmed by real root output

These are the writer's choices where no sample showed the answer. Phase 0b
(below) replaces them with evidence:

- a line break in Description, Relevance or an action's Settings text (a
  multi-line PreAction message, say) becomes one space (the Description is
  known to be collapsed to one line; how is not);
- `ActionSettings:` headers come before `SuccessCriteria:` headers (every
  BES Support and client FXF with both has them that way), both after
  `X-Fixlet-SANS` and before the MIMEFields, in action order (BES Support
  places MIMEFields inconsistently, so that part is a guess);
- the site relevance and each item relevance are stripped of surrounding
  whitespace (the private site's `site.xml` relevance is, item relevance
  showed no case);
- items come before sub-folders within a folder, items by ID, sub-folders
  by name;
- a character windows-1252 cannot hold is written as `?` (E1022, W1020);
- an element that is present but empty (`<SourceSeverity></SourceSeverity>`)
  is written as an empty header; an absent one is not written (except
  `X-Fixlet-Category`);
- ActionScript bodies are written verbatim (CRLF line endings).

## `client/` - synthetic client-flavour FXF

The shape of `__BESData/<custom site>/Fixlet <ID>.fxf` and `Group <ID>.fxf`:
an `x-bes-textfields-hash: sha256,<64 hex>` first line, `Character-Set:
windows-1252`, the Description replaced by `<custom>`, no action parts, and
boundaries full of `'(),=:?+` written as `boundary = "..."`. The hashes are
the SHA-256 of each file's name: well-formed, not real (the algorithm is not
documented). Client files are parsed and validated but not round-tripped.

## `bad/` - one minimal file per finding code

Each file is named `<code>-<what>.fxf` or `.bes` and must report that code.
Cases that need non-ASCII bytes (E1009, E1022, W1020) are built inline in the
tests instead, because this repo's ASCII-only hooks reject such files.

## `real/` - Phase 0b, not collected yet

Real golden data: a public repository site gathered by a real root server.
For each item, `Source/` (the git checkout), `Archive/<Folder>.fxf` (pulled
byte-for-byte from a subscribed client's `__BESData`), and `Exported/<ID>.bes`
(the root's own REST export, `GET /api/fixlet/external/<site>/<ID>`). Until it
exists the tests that need it are skipped with a reason. When adding it, record
the root version, the date, the source commit SHA, and how the files were
pulled here.
