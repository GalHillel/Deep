# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and
versions follow [Semantic Versioning](https://semver.org/). Before 1.0, a minor
version may change commands or the storage format; a migration will be provided.

## [0.10.0] - 2026-12-16

### Added

- `deep cherry-pick` and `deep revert`, with `-m`, `-x` and `--abort`.
- `deep --version`.
- A check that runs before every release: the package is used on a machine without
  Git, and every process and module is recorded.

### Changed

- New commits and annotated tags have exactly the ID that Git gives the same commit
  or tag. Deep added a header of its own before, and left out the newline after the
  message. Existing commits are not changed.
- SSH on Windows uses the OpenSSH of Windows. Deep preferred the copy that comes
  with Git for Windows before.
- `deep show` and `deep diff` in a partial clone fetch all missing files at once.
- A command waits 30 seconds for another one that uses the index or the branch, as
  it did for the repository. It was 10.

### Fixed

- Hooks and pipelines failed in a project whose directory is named `git`.
- `deep show` failed on the oldest commit of a shallow clone.
- Large files could not be read in repositories that were packed by a version
  before 0.9.
- The guard against starting Git missed commands inside a shell.
- A push that a Deep daemon refuses shows the reason instead of "Broken pipe".

### Removed

- `deep benchmark --compare-git`. It was the only place where Deep started Git.
  `tools/compare_with_git.py` in the source repository does the same.

## [0.9.0] - 2026-12-15

The first published release. The source code carried the version number 1.0.0
before, but was never released under it. This version is numbered as a beta because
the project has been tested thoroughly and used little.

Repositories made with the earlier code can still be read. `deep migrate` upgrades
them.

### Added

- `deep blame`, and `deep reset FILE` to unstage a file.
- Revisions such as `main~2`, `HEAD^2`, `origin/main` and short IDs in every command.
- `deep clone` and `deep fetch` read Git repositories on disk.
- `push SOURCE:TARGET`, `sync --rebase`, `pr review --state`.
- Executable files, symbolic links and submodule references are kept.
- Line by line merging: only lines that really collide become conflicts.
- Tests that compare results with a real Git, and CI on Windows, Linux and macOS.

### Changed

- Objects have Git's exact format and IDs. Commits from other tools keep every
  byte, GPG signatures included.
- Checkout, reset, merge, rebase, stash, pull and recovery share one implementation
  that refuses to overwrite uncommitted work.
- `gc` and `doctor` move unused and damaged objects to a quarantine for 14 days
  instead of deleting them.
- Packs are verified after writing, before loose objects are removed.
- `deep ai` is described as what it is: fixed rules, without a language model.
- The keyring is encrypted with scrypt and authenticated. The old format is read.
- `deep p2p` is marked as experimental.

### Fixed

- The package could not start after installation because dependencies were missing
  from its metadata.
- `doctor --fix` could remove staged files. `repo delete ..` could delete a
  directory outside the repository store. `branch NAME` silently moved an existing
  branch.
- Push reported success without the server's confirmation, and skipped packed
  objects after `gc`.
- Clones lost tags, guessed the default branch and could mark it wrongly.
- A crash during a checkout or merge could leave files of two commits.
- Hooks written in Python (`pre-commit.py`) were ignored outside Windows.
- Failing pipelines, batch files and invalid configurations returned success.

### Security

- Studio's API could be used by any web site open in the same browser, and showed
  repository text as HTML.
- Access tokens could be sent to other hosts, over plain HTTP and after redirects.
  The token of `deep auth login` is kept for one host.
- Paths from a remote repository could point outside the project.

### Removed

- Simulated features that had no implementation behind them, such as the peer to
  peer "tunnel".
- Modules that no command used: CRDT state, reachability bitmaps, the offline
  queue. Content-defined chunking was replaced, because chunked files had IDs that
  Git does not know.

[0.10.0]: https://github.com/GalHillel/Deep/releases/tag/v0.10.0
[0.9.0]: https://github.com/GalHillel/Deep/releases/tag/v0.9.0
