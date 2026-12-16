<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/banner-dark.svg">
    <img src="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/banner-light.svg" width="100%" alt="Deep: version control, written from scratch. Git's object format and protocol, without Git.">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/GalHillel/Deep/actions/workflows/ci.yml"><img src="https://github.com/GalHillel/Deep/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/GalHillel/Deep/releases/latest"><img src="https://img.shields.io/github/v/release/GalHillel/Deep?color=2579ad" alt="Latest release"></a>
  <img src="https://img.shields.io/badge/python-3.9%20to%203.14-2579ad" alt="Python 3.9 to 3.14">
  <a href="https://github.com/GalHillel/Deep/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-2579ad" alt="MIT License"></a>
</p>

<p align="center">
  <a href="#install">Install</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#deep-studio">Studio</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#independent-from-git">Independence</a> ·
  <a href="#numbers">Numbers</a> ·
  <a href="#documentation">Documentation</a>
</p>

Deep is a distributed version control system written in Python. It is an engine, not
a wrapper: the object store, packfiles, delta compression, merging, crash recovery
and Git's network protocol are its own code. You can clone from GitHub, work, and
push back on a machine that has never had Git installed.

<p align="center">
  <img src="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/demo.gif" width="100%" alt="A terminal session. Deep commits a change, reports a merge conflict, and then finishes a checkout of 3,000 files that was killed halfway.">
  <br>
  <sub>A real session with version 0.10.0. The last part kills a checkout after 1,291 of 3,000 files; the next command completes it.</sub>
</p>

| | |
|---|---|
| **Same IDs as Git** | A commit made with Deep has the ID that Git gives the same commit. Histories survive the round trip byte for byte. |
| **Crashes are repaired** | Changes to files, index and branch are logged before they happen. The next command finishes or undoes what was interrupted. |
| **Your work is not overwritten** | Checkout, merge, rebase, stash and pull share one code path, which stops before it would replace an uncommitted change. |
| **A web interface is included** | Deep Studio shows history, changes, pull requests and issues in the browser, from your own machine. |

> **Status: beta (0.10).** The tests cover crash recovery, concurrency and round trips
> with Git on Windows, Linux and macOS, but few people have used Deep for long. Keep a
> remote or another backup of anything you care about.

## Install

Python 3.9 or newer is the only requirement.

```console
uv tool install https://github.com/GalHillel/Deep/releases/download/v0.10.0/deep_vcs-0.10.0-py3-none-any.whl
deep --version
```

`pipx install` and `pip install` accept the same address. The package is called
`deep-vcs`, the command is `deep`. The
[installation guide](https://github.com/GalHillel/Deep/blob/main/docs/INSTALL.md) covers
updates, checksums and the development version.

## Quick start

```console
deep config --global user.name "Ada"
deep config --global user.email ada@example.com

deep init project && cd project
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

**With GitHub or any other Git server**

```console
deep clone git@github.com:you/project.git
deep checkout -b fix
deep push -u origin fix
deep pull
```

SSH uses the keys you already have. For private repositories over HTTPS, put a token in
`GH_TOKEN`. Deep sends it to GitHub only, and never over plain HTTP.

**From a Git repository on your disk**

```console
deep clone path/to/git-repository copy
```

The Git repository is only read. The
[migration guide](https://github.com/GalHillel/Deep/blob/main/docs/migrating-from-git.md)
describes a gradual move, and the way back.

**When something goes wrong**

```console
deep rollback              # undo the last commit, merge, reset or rebase
deep revert HEAD           # undo a commit that others already have
deep merge --abort         # leave a merge with conflicts
deep fsck                  # check every object, reference and the index
```

## Deep Studio

`deep studio` opens the repository in the browser. It runs on 127.0.0.1 and uses the same
engine as the command line.

<table>
  <tr>
    <td width="50%"><img src="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/studio-changes.webp" alt="Deep Studio: the working tree with staged and unstaged files and a tile with the diff of each file"></td>
    <td width="50%"><img src="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/studio-commit.webp" alt="Deep Studio: the commit graph, with author, message and files of the selected commit"></td>
  </tr>
  <tr>
    <td><sub>Review changes side by side, stage files, write the commit.</sub></td>
    <td><sub>Walk the commit graph and open any commit.</sub></td>
  </tr>
  <tr>
    <td><img src="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/studio-editor.webp" alt="Deep Studio: file explorer, editor with Python code, and an outline of the open file"></td>
    <td><img src="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/studio-pull-request.webp" alt="Deep Studio: a pull request with its description, a discussion and the state of the review"></td>
  </tr>
  <tr>
    <td><sub>Browse and edit files. Changed ones are marked.</sub></td>
    <td><sub>Pull requests and issues are stored in the repository directory and work offline.</sub></td>
  </tr>
</table>

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/system-architecture-dark.svg">
  <img src="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/system-architecture-light.svg" width="100%" alt="System architecture: the command line and Studio use one core, which uses the storage and network layers. Storage owns the .deep directory, network talks to Git servers.">
</picture>

### Objects and history

Files, directories and commits are stored under the SHA-1 of their content, in Git's
format. A commit names a tree, a tree names blobs, and whatever did not change is stored
once. Each read compares the content with its ID, so damage is an error and never wrong
data.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/object-storage-dark.svg">
  <img src="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/object-storage-light.svg" width="100%" alt="Object storage: two commits, their trees and blobs with real IDs. The unchanged README is shared by both.">
</picture>

Commits form a graph. The ancestor for a merge is found by walking back from both
branches, which costs as much as the distance between them and not the length of the
history. Merging works line by line; only lines that really collide become a conflict.

### Surviving a crash

A checkout changes hundreds of files, the index and a branch, and no file system can do
that in one step. Deep stores the objects first, writes its intention to a log, and only
then touches the rest. Whatever the moment a process dies, the next command knows what
was meant to happen.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/write-ahead-log-dark.svg">
  <img src="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/write-ahead-log-light.svg" width="100%" alt="Write-ahead log: the five steps of a change, and what the next command does if the process dies after each one.">
</picture>

A test kills seven commands before every single rename and deletion they make, and
requires the state before or the state after, nothing else.

### Packs and deltas

`deep gc` moves thousands of small files into one pack. Objects of a kind are sorted by
path and size, each is compared with the ten before it, and similar versions are stored as
a list of copy and insert instructions. A new pack is read back and verified before any
loose copy is deleted.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/packfiles-and-deltas-dark.svg">
  <img src="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/packfiles-and-deltas-light.svg" width="100%" alt="Packfiles and delta compression: from loose objects to a pack, the two delta instructions, and the lookup of one object.">
</picture>

### Talking to GitHub

Deep implements the client side of Git's smart protocol: negotiation, packfiles in both
directions, thin packs, shallow and partial clones. Received objects are hashed and checked
for gaps before a branch moves, and a push counts as done only when the server has
confirmed it.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/deep-and-github-dark.svg">
  <img src="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/deep-and-github-light.svg" width="100%" alt="The messages between Deep and GitHub during a fetch and a push.">
</picture>

The [architecture guide](https://github.com/GalHillel/Deep/blob/main/docs/architecture.md)
goes through every layer, with diagrams of merging, locking and recovery.

## Independent from Git

Deep shares formats with Git, not code. It does not start a `git` program, load a library
such as libgit2 or Dulwich, or fall back to one when something fails. That is checked, not
promised: before each release the built package is installed on a machine without Git and
works through a full scenario against a Git server on another machine, with failures and
killed processes, while `strace` records every program that starts.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/git-independence-dark.svg">
  <img src="https://raw.githubusercontent.com/GalHillel/Deep/main/docs/media/git-independence-light.svg" width="100%" alt="The Git Independence check: a client without Git, a server with real Git, recorders, and the counts of the 0.10.0 release run.">
</picture>

In the [release run of 0.10.0](https://github.com/GalHillel/Deep/actions/runs/49682624247),
`deep` ran 312 times and Git not once. The server accepted every commit, `git fsck --strict`
found nothing to complain about, and the IDs were the same on both sides. A release cannot
be published if this check fails. Its
[source is in the repository](https://github.com/GalHillel/Deep/tree/main/tools/git_independence).

## In real use

[Network Protocol Simulator](https://github.com/GalHillel/Network-Protocol-Simulator), a
lab for reliable transfer over UDP, is developed with Deep. Its working copy has a `.deep`
directory and no `.git`. Version 1.0 was committed with Deep and pushed to GitHub, where it
looks like any other repository: the commit IDs in the local log are the ones that GitHub
shows.

This README was committed and pushed with Deep as well.

## Numbers

Deep is slower than Git, and most of that is the start of Python: about 0.2 seconds of
every command. Milliseconds on the repository of Deep itself (367 commits, 414 files),
median of nine runs, including the start of the program:

| | `status` | `log` | `add` | `commit` | `diff` | `checkout`, 100 commits away | `clone` from disk |
|---|---:|---:|---:|---:|---:|---:|---:|
| Git | 51 | 31 | 35 | 101 | 41 | 192 | 1,030 |
| Deep | 401 | 427 | 383 | 458 | 285 | 696 | 9,570 |

<sub>Intel Core i7-1165G7, Windows 11, Python 3.13, measured with Deep 0.9.0; `status`, `log` and
`diff` of 0.10.0 are within 11% of it. `clone` ran three times. Compare on your machine with
[`tools/compare_with_git.py`](https://github.com/GalHillel/Deep/blob/main/tools/compare_with_git.py).</sub>

| What | Result |
|---|---|
| Automated tests | 964, on Windows, Linux and macOS with Python 3.9 and 3.14 |
| Random merges compared with `git merge-file` | 1,198 of 1,200 identical |
| Python code | about 20,000 lines, two dependencies (`rich`, `PyYAML`) |

### Limits

- **Slower than Git.** Every command starts a Python interpreter. Comfortable up to a few
  thousand files, not meant for very large repositories. Files over 4 MiB are stored without
  deltas.
- **Line endings are stored as they are.** There is no `core.autocrlf` and no
  `.gitattributes`. On Windows, use an editor that keeps LF in shared projects.
- **Not implemented:** submodules (the reference is kept, the content is not
  fetched), Git LFS, interactive rebase, `add -p`, `bisect`, worktrees,
  deleting a remote branch, SHA-256 repositories.
- **Tools that read `.git` do not see a Deep repository.** GitHub as the remote bridges that.
- **Signatures are HMACs.** `commit --sign` proves that nobody without the shared key altered
  a commit. GitHub does not show it as verified. GPG signatures are kept but not checked.
- **`sandbox` and pipelines are not a security boundary.** They run with your rights.
- **Studio loads its editor and fonts from a CDN**, so it needs internet access.

## Commands

| Area | Commands |
|---|---|
| Daily work | `init` `add` `status` `diff` `commit` `log` `show` `blame` `rm` `mv` `reset` `stash` `tag` |
| Branches | `branch` `checkout` `merge` `rebase` `cherry-pick` `revert` `graph` |
| Remotes | `clone` `fetch` `pull` `push` `sync` `remote` `ls-remote` `mirror` `daemon` |
| Integrity | `fsck` `verify` `doctor` `rollback` `gc` `repack` `maintenance` `commit-graph` `audit` |
| Platform | `studio` `pr` `issue` `pipeline` `server` `repo` `user` `auth` |
| Extras | `search` `batch` `ai` `sandbox` `benchmark` `ultra` |
| Experimental | `p2p` (finds repositories on the local network) |

`deep <command> -h` explains each one. `deep ai` applies fixed rules to your changes: no
language model is involved and nothing leaves your machine.

## Documentation

| | |
|---|---|
| [User guide](https://github.com/GalHillel/Deep/blob/main/docs/USER_GUIDE.md) | Daily work, conflicts, remotes, undoing, hooks, configuration |
| [Command reference](https://github.com/GalHillel/Deep/blob/main/docs/CLI_REFERENCE.md) | Every command and option on one page |
| [Migrating from Git](https://github.com/GalHillel/Deep/blob/main/docs/migrating-from-git.md) | Moving a project, what is different, moving back |
| [Architecture](https://github.com/GalHillel/Deep/blob/main/docs/architecture.md) | Layers, file formats, transactions, protocol |
| [Deep Studio](https://github.com/GalHillel/Deep/blob/main/docs/STUDIO.md) | The web interface |
| [Working with coding agents](https://github.com/GalHillel/Deep/blob/main/docs/agents.md) | Instructions for agents that should use Deep |
| [Troubleshooting](https://github.com/GalHillel/Deep/blob/main/docs/troubleshooting.md) | Messages and what to do about them |
| [Security](https://github.com/GalHillel/Deep/blob/main/SECURITY.md) | What is protected, and what is not |
| [Changelog](https://github.com/GalHillel/Deep/blob/main/CHANGELOG.md) | What changed in each version |

## Development

```console
deep clone https://github.com/GalHillel/Deep.git && cd Deep
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest -n auto
```

The tests compare Deep with a real Git, so install one for development.
[CONTRIBUTING](https://github.com/GalHillel/Deep/blob/main/CONTRIBUTING.md) has the rest.

## License

[MIT](https://github.com/GalHillel/Deep/blob/main/LICENSE)
