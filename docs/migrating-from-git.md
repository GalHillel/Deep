# Migrating from Git

Deep uses Git's object format and protocol, so trying it on a project is not a
one-way step. Commit IDs stay the same, the Git repository is not changed, and
everyone else can continue to use Git.

## 1. Try it on a copy

```console
deep clone path/to/project project-deep
cd project-deep
deep fsck
deep log --oneline -n 5
```

Compare the result with the original:

```console
git -C path/to/project rev-parse HEAD      # same ID as the first line of "deep log"
git -C path/to/project status --short      # nothing: the original was only read
```

A clone from a directory copies committed history only. Stashes, hooks,
configuration and uncommitted changes stay where they are.

## 2. Work in it, with the Git server as the hub

```console
deep remote remove origin
deep remote add origin git@github.com:you/project.git
deep fetch
deep checkout -b deep-trial
...
deep commit -a -m "Try Deep"
deep push -u origin deep-trial
```

Look at the branch on GitHub, or fetch it with Git. Both tools can use the same
server, from separate directories. Keep the Git clone during this time.

## 3. Switch one project

Move on when the trial has covered what you do in that project: a merge with a
conflict, a pull of someone else's work, a release tag. Push everything from the
Git clone first, including tags, and check that it has no stashes or uncommitted
changes. Then use the Deep clone and keep the Git clone as it is for a while.

Do not switch a project that needs one of these:

- submodules or Git LFS
- tools that read `.git`: many IDE integrations, pre-commit, `setuptools-scm`,
  release scripts. Deep's directory is `.deep`, so they see no repository
- line ending conversion through `core.autocrlf` or `.gitattributes`
- signed commits that others verify
- more than a few thousand files

## Going back

The server has the complete history, so `git clone` is all it takes. Without a
server, push from Deep to an empty Git repository that is reachable over SSH or
HTTPS.

## What is different

| In Git | In Deep |
|---|---|
| `.git` | `.deep`; `.gitignore` is respected, `.deepignore` can override it |
| `git switch`, `git restore` | `deep checkout`, `deep reset FILE` |
| `git reflog` | `deep rollback`, `ORIG_HEAD` |
| `git rebase` stops at a conflict | `deep rebase` changes nothing and reports it; merge instead |
| `git cherry-pick`, `git revert` | `deep cherry-pick`, `deep revert`, also with `-m`, `-x` and `--abort` |
| `git bisect`, `git add -p`, `git worktree` | not available |
| `git push origin :branch` | not available; delete the branch on the server |
| `git gc` deletes after two weeks | `deep gc` moves to `.deep/quarantine`, deletes after two weeks |
| `pack-*.pack` in Git's format | Deep's own format; Git's is used for transfers |
