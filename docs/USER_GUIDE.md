# User guide

If you know Git, you know most of this already. The differences are listed in
[Migrating from Git](migrating-from-git.md#what-is-different).

- [Setting up](#setting-up) · [Committing](#committing) · [Branches](#branches) ·
  [Conflicts](#conflicts) · [Rebase](#rebase) · [Single commits](#single-commits) · [Remotes](#remotes) · [Stash](#stash) ·
  [Undoing](#undoing) · [Looking at history](#looking-at-history) ·
  [Revisions](#naming-a-commit)
- [Upkeep](#upkeep) · [Ignoring files](#ignoring-files) · [Hooks](#hooks) · [Plugins](#plugins) ·
  [Pull requests, issues, pipelines](#pull-requests-issues-and-pipelines) ·
  [Suggestions](#suggestions) · [Configuration](#configuration)

## Setting up

```console
deep config --global user.name "Ada"
deep config --global user.email ada@example.com
deep init project
```

`deep init` creates the directory `.deep`, which holds the whole repository.
Copying the project directory copies its history.

## Committing

```console
deep status
deep add notes.txt src          # files or directories
deep add .                      # everything that is not ignored, deletions too
deep commit -m "Explain the plan"
deep commit -a -m "..."         # stage changed files that are tracked, then commit
deep commit                     # opens your editor
deep commit --amend             # replace the last commit
```

`deep rm` and `deep mv` delete and rename files and stage that. `deep rm`
refuses if a file has changes that are in no commit; `--cached` keeps the file
on disk, `-f` deletes it anyway.

## Branches

```console
deep branch                     # list; -v shows commits, -a includes remote branches
deep checkout -b idea           # create and switch
deep checkout main
deep merge idea
deep branch -d idea             # refuses if it is not merged; -D does not
```

`checkout` takes your uncommitted changes along if they do not touch files that
differ between the branches. Otherwise it stops and changes nothing.

## Conflicts

When both sides changed the same lines, `deep merge` writes both versions into
the file and stops:

```
<<<<<<< OURS
our line
=======
their line
>>>>>>> THEIRS
```

Edit the file, then:

```console
deep add notes.txt
deep commit -m "Merge idea"
```

or go back to the state before the merge with `deep merge --abort`.

## Rebase

```console
deep checkout idea
deep rebase main
```

This replays your commits on top of `main`. It is all or nothing: if a commit
does not apply, Deep names the conflicting files and the branch stays where it
was. Merge instead in that case. There is no interactive rebase.

## Single commits

```console
deep cherry-pick a1b2c3d        # apply what that commit changed, here
deep cherry-pick -x a1b2c3d     # and name the original in the message
deep revert a1b2c3d             # a new commit that takes the change back
deep revert -m 1 HEAD           # take back a merge, seen from the branch it was merged into
```

A conflict works like that of a merge: edit, `deep add`, `deep commit`, or give up
with `--abort`. Several commits are applied in the given order; if one stops, Deep
lists those that are still waiting.

## Remotes

```console
deep remote add origin git@github.com:you/project.git
deep push -u origin main        # -u: remember it for "deep push" and "deep pull"
deep push
deep fetch                      # updates origin/main, not your branch
deep pull                       # fetch and merge; --rebase to rebase
deep push --tags
deep push origin idea:review    # push "idea" as "review"
```

A push that would drop commits on the remote is refused. `--force` overrides it.

| Remote | Address |
|---|---|
| GitHub, GitLab or any Git server | `https://host/user/repo.git`, `git@host:user/repo.git` |
| A directory with a Deep repository | `../other` |
| A directory with a Git repository | `../other` (clone and fetch only) |
| A Deep daemon | `deep://host:9090` |

**Credentials.** SSH uses the system's `ssh` with your keys. For HTTPS, Deep reads
`GH_TOKEN` or `GITHUB_TOKEN` for github.com, `GL_TOKEN` or `GITLAB_TOKEN` for
gitlab.com, and `DEEP_TOKEN` with `DEEP_TOKEN_HOST` for any other host. A token is
sent to its own host only.

**Partial copies.** `deep clone --depth 1 URL` fetches recent history only.
`deep clone --filter blob:none URL` fetches file contents when they are needed.

**Your own server.** `deep daemon --host 0.0.0.0 --port 9090` serves the
repository in the current directory. Traffic is not encrypted, so use it on a
network you trust. See [SECURITY](../SECURITY.md).

## Stash

```console
deep stash                      # put changes aside; untracked files stay
deep stash list
deep stash pop                  # bring them back
deep stash apply stash@{1}      # bring back, but keep the stash
deep stash drop stash@{0}
```

If `pop` runs into a conflict, the stash is kept.

## Undoing

| I want to | Command |
|---|---|
| take a file out of the next commit | `deep reset notes.txt` |
| throw away my edits to a file | `deep checkout -- notes.txt` |
| undo the last commit, keep the changes staged | `deep reset --soft HEAD~1` |
| undo the last commit, merge, reset or rebase | `deep rollback` |
| undo a commit that others already have | `deep revert COMMIT` |
| make everything match a commit, losing local edits | `deep reset --hard COMMIT` |

`rollback` reads the write-ahead log, so it goes back to where the branch was
before the last operation, and it refuses if uncommitted changes are in the way.

Replaced commits are not deleted at once. Find their ID in the output of the
command that replaced them, or with `deep fsck`, and return to them with
`deep reset --hard ID`.

## Looking at history

```console
deep log --oneline -n 10
deep log main..idea             # commits on idea that main does not have
deep log --graph
deep show HEAD~1
deep diff                       # working directory against the index
deep diff --staged              # index against the last commit
deep diff main idea --stat
deep blame src/app.py
deep search "TODO|FIXME"        # every version of every file
```

The output of `deep diff` can be applied with `git apply` or `patch -p1`.

## Naming a commit

| Form | Meaning |
|---|---|
| `a1b2c3d` | an ID, or its first 4 or more characters |
| `HEAD`, `main`, `v1.0`, `origin/main` | the current commit, a branch, a tag, a remote branch |
| `main~3` | three commits back, along first parents |
| `HEAD^2` | the second parent of a merge |
| `ORIG_HEAD` | where HEAD was before the last merge, reset or rebase |

## Upkeep

None of this is needed for daily work. Deep packs its storage by itself once a day.

```console
deep fsck                       # check all objects and references
deep verify --all               # fsck, plus signatures, audit chain and log
deep doctor --fix               # move damaged and unused objects out of the way
deep gc --dry-run               # what would be cleaned up
deep gc
```

`gc` never deletes at once: unused objects stay in `.deep/quarantine` for 14 days.

**Backups.** Push to a remote, or copy the project directory while no `deep`
command runs. `deep mirror URL PATH` keeps a complete copy of a remote.

## Ignoring files

Put patterns in `.deepignore` or `.gitignore`, in any directory. The rules are
Git's. If both files exist, `.deepignore` has the last word. `deep add --force`
adds an ignored file.

## Hooks

Programs in `.deep/hooks` that run at certain moments: `pre-commit`,
`post-commit`, `pre-push` and `post-merge`. If a `pre-` hook fails, the operation
stops. `DEEP_DIR` points to the `.deep` directory.

```sh
#!/bin/sh
python -m pytest -q
```

A hook named with `.py`, such as `pre-commit.py`, runs with Deep's own Python on
every system. Otherwise, on Linux and macOS the file must be executable. Windows
also accepts `.bat`, `.cmd` and `.exe`, and runs a file that starts with
`#!/bin/sh` if a shell is installed; `.py` hooks need nothing else.

Hooks, plugins and pipelines are your programs. Deep still refuses to start
`git` or another version control program from a pipeline.

## Plugins

Python files in `.deep/plugins` can add commands and react to commits. They are
loaded by every `deep` command in that repository, so only install what you trust.
They are not part of the history and are never cloned.

```python
# .deep/plugins/hello.py
def register(manager):
    manager.register_command("hello", lambda args: print("Hello", *args))
    manager.register_hook("post-commit", lambda repo_root, sha, message: print("New:", sha[:7]))
```

## Pull requests, issues and pipelines

These live in `.deep` on your machine. They are a local tool: cloning and
pushing do not transfer them.

```console
deep issue create -t "Crash on empty file" --type bug
deep pr create --head idea --base main -t "New idea"
deep pr review 1 --state approved --comment "Looks good"
deep pr merge 1
deep pr sync                    # open them on GitHub, needs GH_TOKEN
```

A pipeline is a list of commands in `.deepci.yml`:

```yaml
jobs:
  - name: test
    command: python -m pytest
    timeout: 600
```

`deep pipeline run` runs them one after another in the project directory.

[Deep Studio](STUDIO.md) (`deep studio`) shows all of this in the browser.

## Suggestions

`deep ai` derives text from your changes with fixed rules. It contains no
language model and sends nothing anywhere.

```console
deep ai suggest                 # a commit message for the staged changes
deep ai review                  # leftover debug code, secrets, very long functions
deep ai branch-name --description "fix the login page"
deep ai predict-merge --source main --branch idea
```

## Configuration

`deep config KEY VALUE` writes to `.deep/config`, `--global` to `~/.deepconfig`.
Without a value it prints the current one.

| Key | Meaning |
|---|---|
| `user.name`, `user.email` | Author of your commits. If they are not set, Deep reads them from `~/.gitconfig` if that file exists |
| `remote.NAME.url` | Address of a remote |
| `branch.NAME.remote`, `branch.NAME.merge` | What a branch tracks |

| Variable | Meaning |
|---|---|
| `GH_TOKEN`, `GITHUB_TOKEN`, `GL_TOKEN`, `GITLAB_TOKEN` | Tokens for HTTPS |
| `DEEP_TOKEN`, `DEEP_TOKEN_HOST` | Token for another host, and that host |
| `DEEP_AUTHOR_NAME`, `DEEP_AUTHOR_EMAIL` | Author, before the configuration |
| `DEEP_SSH_COMMAND` | Replacement for `ssh` |
| `DEEP_KEYRING_PASSPHRASE` | Encrypts the signing keys |
| `EDITOR`, `VISUAL` | Editor for commit messages |
| `NO_COLOR`, `FORCE_COLOR` | Turn colour off or on |
| `DEEP_DEBUG=1` | Show tracebacks and log messages |
