# Instructions for coding agents

Copy this into the instruction file (such as `AGENTS.md`) of a project that uses
Deep.

```markdown
## Version control

This project uses Deep, not Git. The repository is in `.deep`. There is no `.git`
directory; do not create one and do not run `git`.

- Look: `deep status`, `deep diff`, `deep diff --staged`, `deep log --oneline -n 20`,
  `deep show COMMIT`, `deep blame FILE`. Output is not paged.
- Commit: `deep add FILE...`, then `deep commit -m "message"`. Always pass `-m`;
  without it Deep opens an editor. Stage the files you changed by name.
- Branch: `deep checkout -b NAME`, `deep checkout NAME`, `deep merge NAME`.
- Share, only when asked: `deep push -u origin NAME`, `deep pull`.
- For scripts use `deep status --porcelain`. Exit code 0 is success; errors go
  to stderr.

Conflicts: `deep merge` writes `<<<<<<< OURS` markers and exits with 1. Edit the
files, `deep add` them and `deep commit -m`, or give up with `deep merge --abort`.

Undo: `deep rollback` undoes the last commit, merge, rebase or reset. For a commit
that was already pushed use `deep revert COMMIT`.

Ask before: `deep push --force`, `deep reset --hard`, `deep checkout -- FILE`,
`deep branch -D`, `deep stash drop`.

Never edit or delete anything in `.deep`. If a command reports a damaged
repository, stop and show the output of `deep fsck`.

Also available: `deep cherry-pick COMMIT`, `deep stash`, `deep stash pop`.
Not available: interactive rebase, `add -p`, `bisect`, worktrees, submodules, LFS.
```
