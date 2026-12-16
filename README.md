<p align="center">
  <img src="https://raw.githubusercontent.com/GalHillel/Deep/main/assets/logo.PNG" width="100%" alt="Deep">
</p>

<p align="center">
  <a href="https://github.com/GalHillel/Deep/actions/workflows/ci.yml"><img src="https://github.com/GalHillel/Deep/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/GalHillel/Deep/releases/latest"><img src="https://img.shields.io/github/v/release/GalHillel/Deep" alt="Latest release"></a>
  <a href="https://github.com/GalHillel/Deep/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License"></a>
</p>

Deep is a distributed version control system written in pure Python. It has its
own storage engine and its own implementation of Git's object format and network
protocol, so it can clone from and push to GitHub without a `git` program on
the machine. It is not a wrapper: no Git program or library is started, loaded or
needed, and [every release is checked for that](https://github.com/GalHillel/Deep/blob/main/docs/architecture.md#independence-from-git).

- **Same objects as Git.** A commit made with Deep has the same ID as the same
  commit made with Git. Histories survive a round trip byte for byte.
- **Interrupted commands recover.** Operations that move a branch are recorded
  in a write-ahead log first. The next command finishes or undoes what a crash
  left half done.
- **Local changes are not overwritten.** Checkout, merge, rebase, stash, pull and
  recovery share one code path, which refuses to run over uncommitted work.
- **Includes a local web interface**, pull requests, issues and pipelines that
  are stored in the repository directory and work offline.

> **Status: beta (0.10).** The suite covers crash recovery, concurrency and round
> trips with Git on Windows, Linux and macOS, but the project has little real-world
> mileage yet. Keep a Git remote or another backup of anything you care about.

## Install

Python 3.9 or newer is the only requirement.

```console
pipx install https://github.com/GalHillel/Deep/releases/download/v0.10.0/deep_vcs-0.10.0-py3-none-any.whl
deep version
```

`pip install` and `uv tool install` accept the same address. `deep-vcs` is the
package, `deep` is the command. [More ways to install](https://github.com/GalHillel/Deep/blob/main/docs/INSTALL.md).

## Quick start

```console
deep config --global user.name "Ada"
deep config --global user.email ada@example.com

mkdir project && cd project
deep init
echo "hello" > notes.txt
deep add .
deep commit -m "First commit"

deep checkout -b idea
echo "world" >> notes.txt
deep commit -a -m "Second line"
deep checkout main
deep merge idea
deep log --oneline --graph
```

### With GitHub

```console
deep clone https://github.com/GalHillel/Deep.git
deep clone git@github.com:you/project.git          # SSH, uses your existing keys

deep remote add origin git@github.com:you/project.git
deep push -u origin main
deep pull
```

For private repositories over HTTPS, put a token in `GH_TOKEN`. Deep sends it to
GitHub only, and never over plain HTTP.

### From an existing Git repository

```console
deep clone path/to/git-repository copy
```

This reads the Git repository and does not change it. See the
[migration guide](https://github.com/GalHillel/Deep/blob/main/docs/migrating-from-git.md)
for a gradual way to move a project, and how to move back.

### When something goes wrong

```console
deep rollback              # undo the last commit, merge, reset or rebase
deep revert <id>           # undo a commit that others already have
deep reset --hard <id>     # go to any commit; IDs are in "deep log"
deep fsck                  # check every object, reference and the index
deep doctor --fix          # move damaged objects out of the way
```

## What is in it

| Area | Commands |
|---|---|
| Daily work | `init` `add` `status` `diff` `commit` `log` `show` `blame` `rm` `mv` `reset` `stash` `tag` |
| Branches | `branch` `checkout` `merge` `rebase` `cherry-pick` `revert` `graph` |
| Remotes | `clone` `fetch` `pull` `push` `sync` `remote` `ls-remote` `mirror` `daemon` |
| Integrity | `fsck` `verify` `doctor` `rollback` `gc` `repack` `maintenance` `commit-graph` `audit` |
| Platform | `studio` `pr` `issue` `pipeline` `server` `repo` `user` `auth` |
| Extras | `search` `batch` `ai` `sandbox` `benchmark` `ultra` |
| Experimental | `p2p` (finds repositories on the local network) |

`deep <command> -h` explains each one. The
[command reference](https://github.com/GalHillel/Deep/blob/main/docs/CLI_REFERENCE.md)
has them all on one page.

`deep ai` applies fixed rules to your changes. No language model is involved and
nothing leaves your machine.

## Known limits

- **Slower than Git.** Every command starts a Python interpreter. Expect about
  half a second where Git takes a few hundredths. Comfortable up to a few
  thousand files; not meant for very large repositories. Files are held in
  memory while they are read and written.
- **Line endings are stored as they are.** There is no `core.autocrlf` and no
  `.gitattributes`. On Windows, use an editor that keeps LF in shared projects.
- **Not implemented:** submodules (the reference is kept, the content is not
  fetched), Git LFS, interactive rebase, `add -p`, `bisect`, worktrees,
  deleting a remote branch, SHA-256 repositories.
- **Signatures are HMACs.** `commit --sign` proves that nobody without the shared
  key altered a commit. It is not a GPG signature and GitHub does not show it as
  verified. Existing GPG signatures are kept but not checked.
- **`sandbox` and pipelines are not a security boundary.** They run with your
  rights. Do not run code that you do not trust.
- **Studio loads its editor and fonts from a CDN**, so it needs internet access.

## How it works

```
cli/main.py ─▶ commands/*_cmd.py ─▶ core/      refs, merge, diff, status, worktree, gc
                                      │
                       ┌──────────────┼───────────────┐
                    storage/       network/          web/
                    objects, odb   smart protocol    Studio
                    pack, delta    SSH and HTTPS
                    index, txlog   daemon, p2p
```

[Architecture](https://github.com/GalHillel/Deep/blob/main/docs/architecture.md)
follows a commit through these layers and describes the file formats.
[Security](https://github.com/GalHillel/Deep/blob/main/SECURITY.md) lists what is
protected and what is not.

## Development

```console
git clone https://github.com/GalHillel/Deep.git && cd Deep
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest -n auto
```

See [CONTRIBUTING](https://github.com/GalHillel/Deep/blob/main/CONTRIBUTING.md) and
the [changelog](https://github.com/GalHillel/Deep/blob/main/CHANGELOG.md).

## License

[MIT](https://github.com/GalHillel/Deep/blob/main/LICENSE)
