# Contributing

Bug reports with the exact commands and the output are welcome, and so are fixes
with a test. For a new feature, please open an issue first.

## Setup

```console
git clone https://github.com/GalHillel/Deep.git
cd Deep
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
deep version
```

## Tests

```console
pytest -n auto                  # everything, several minutes
pytest tests/storage            # one area
pytest tests/interop            # round trips; needs git on the PATH
ruff check src tests
```

Tests use real repositories in temporary directories. Use mocks for what cannot
run locally, such as the GitHub API, and not to replace the code under test.

## Rules for the code

- `commands/` parses and prints, `core/` decides, `storage/` writes. See
  [Architecture](docs/architecture.md).
- Write files with `AtomicWriter`. Change branches, the index or the working
  directory inside a `TransactionManager`, and rewrite working files only through
  `core/worktree.checkout_tree`.
- Take locks in the order repository, branch, index, packs.
- Raise a `DeepError` with a message that tells the user what to do. Errors go to
  stderr with exit code 1.
- Anything Git has too must produce the same object IDs. Add a case to
  `tests/interop`.
- Python 3.9 is the oldest supported version.

A new command needs a module in `commands/`, a parser and a dispatch entry in
`cli/main.py`, and a run of `python tools/cli_reference.py`, which updates
`docs/CLI_REFERENCE.md`.

## Releases

1. Set the version in `src/deep/_version.py`, add a section to `CHANGELOG.md`, and
   change the addresses in `README.md` and `docs/INSTALL.md`. A test compares them.
2. Merge to `main` and wait for CI.
3. `git tag v0.10.0 && git push origin v0.10.0`

The release workflow runs the tests, builds the packages, installs and tries them
on three systems, checks the independence from Git and creates the GitHub release. It also publishes to PyPI if the
repository variable `PUBLISH_TO_PYPI` is `true`.

By contributing you agree that your work is released under the [MIT License](LICENSE).
