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

Its layout follows real repository-site FXFs gathered by a BigFix 11 root
(a private site, kept out of this repo) and the BES Support FXFs. On
2026-12-17 `build_site_fxf` wrote both FXFs of that site byte for byte: 15
items, among them Tasks, a Fixlet, Analyses and a Baseline. Three more edge
items were gathered the same day (a MIMEField Value of two lines, a
MIMEField named `x-fixlet-source`, characters windows-1252 cannot hold),
and it wrote the result byte for byte again. The rules they confirmed:

- the top digest is the folder (`Subject: Examples`) and carries the
  `site.xml` relevance; sub-folders are nested digests, written before the
  folder's own items (items by ID, sub-folders by name); a sub-folder's
  `digest.xml` gives its digest relevance and periods; a folder of only
  `digest.xml` gets no digest;
- boundaries are `D<n>D` (digests, numbered in order across the whole site,
  one top folder after another), `F<ID>` (an item) and `AF<ID>` (an
  analysis's property parts);
- `X-Fixlet-ID` is the file name's numeric prefix (before a space or a
  hyphen); `<Domain>` is dropped; `X-Fixlet-Category:` is always written;
  dates become `dd Mon yyyy` and evaluation periods `H:M:S`;
- an empty element is written as an empty header and an absent one is not,
  except that an empty `SANSID` writes no header, a Task or Baseline
  without `DownloadSize` writes an empty one, and a Task without
  `SourceSeverity` writes an empty one; `SuccessCriteriaLocked` is not
  written;
- MIMEFields are written in name order, not source order; a line break in
  a MIMEField Value becomes a space; a MIMEField named like a field's
  header is written after that field's header, and the root reads the last
  of the two, so the MIMEField's value replaces the field (its REST export
  shows it);
- a character windows-1252 cannot hold is written as `?` (seen in a
  Description, whose part keeps `charset=us-ascii`; E1022, W1020);
- the Description and every action's link text share one `text/html` part,
  delimited by `<!-- StartBESFixlet... -->` markers; the Description is put
  on one line (a line break becomes a space) and trimmed;
- `ActionSettings:` headers come before `SuccessCriteria:` headers, after
  `X-Fixlet-CVE` and before the MIMEFields; relevance is stripped of
  surrounding whitespace;
- action scripts are written as they are, with CRLF line endings, and every
  action part but an item's last ends with a blank line; `/* */` comments
  are removed from Property relevance;
- a Baseline carries its components in a one-line `componentsxml:` header
  and adds a relevance made from its `IncludeInRelevance` components; its
  default action is an empty `BaselineActionLinkContentID` part.

### Assumptions not yet confirmed by real root output

These are the writer's choices where no sample showed the answer:

- a top folder's `digest.xml` is not applied (the top digest carries the
  `site.xml` relevance and the default periods); an empty Relevance in a
  sub-folder's `digest.xml` writes no header;
- top folders are numbered in plain name order (how a root sorts names that
  differ only in case is not known);
- a `/* */` inside a string is not a comment; the text is trimmed only when
  a comment was removed; comments in item relevance and SuccessCriteria are
  kept (no sample had one);
- a Fixlet without `DownloadSize`, and a Fixlet or Baseline without
  `SourceSeverity`, writes an empty header, as a Task does;
- MIMEFields sort with case not counting, and fields of one name keep their
  order (every sampled name was lowercase and unique);
- of a field's repeated headers the last that is not empty wins: an empty
  MIMEField named like the field does not replace it;
- tabs at the ends of a Description are trimmed, as spaces and line breaks
  are;
- a Baseline's added relevance joins its included components across all of
  its component groups, and an included component with no Relevance adds no
  term (the sample had one group, every component with a Relevance);
- in `componentsxml`, a component's Relevance is split into CDATA lines as
  an ActionScript is, and `]]>` splits its CDATA section;
- a line break in an action's Settings text (a multi-line PreAction
  message, say) becomes one space.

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
