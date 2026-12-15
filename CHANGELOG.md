# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and
versions follow [Semantic Versioning](https://semver.org/). Before 1.0, a minor
version may change commands or the storage format; a migration will be provided.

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
  peer "tunnel", and unused modules.

[0.9.0]: https://github.com/GalHillel/Deep/releases/tag/v0.9.0
