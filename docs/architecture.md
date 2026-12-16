# Architecture

How Deep is put together, and the file formats it uses. Every module starts with
a short description of its own job; this page is the map.

## Layers

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/system-architecture-dark.svg">
  <img src="media/system-architecture-light.svg" width="100%" alt="Two front ends use one core, the core uses storage and network.">
</picture>

```
src/deep/
├── cli/        argument parser; loads only the module of the command that runs
├── commands/   one file per command, each with run(args): parse, call core, print
├── core/       version control logic: refs, merge, diff, status, worktree, gc, ...
├── storage/    what is on disk: objects, packs, index, write-ahead log
├── objects/    Git's packfile and delta formats, used on the wire
├── network/    Git's protocol over SSH and HTTPS, Deep's daemon, local remotes, p2p
├── web/        Deep Studio: HTTP server, service layer, one-page app
├── ai/         rule-based suggestions
├── platform/   repositories a daemon serves
├── plugins/    loader for .deep/plugins
└── utils/      atomic writes, logging, terminal output
```

Calls go downwards. `web/` and `commands/` are two front ends of the same core.

## The repository directory

```
.deep/
├── HEAD                     "ref: refs/heads/main", or a commit ID
├── ORIG_HEAD, MERGE_HEAD, CHERRY_PICK_HEAD, REVERT_HEAD, PICK_ONTO, MERGE_MSG
├── config                   INI
├── index                    staging area
├── txlog                    write-ahead log
├── audit.log                hash-chained list of operations
├── refs/heads, refs/remotes, refs/tags, refs/stash
├── objects/aa/bb/<36 hex>   one compressed object each ("loose")
├── objects/pack/            pack-<id>.pack and pack-<id>.idx
├── objects/info/history-graph
├── quarantine/              what gc and doctor removed, kept for 14 days
├── hooks/, plugins/, keys/
└── prs/, issues/, pipelines/
```

## Objects

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/object-storage-dark.svg">
  <img src="media/object-storage-light.svg" width="100%" alt="Two commits, their trees and blobs with real IDs. An unchanged file is shared.">
</picture>

`storage/objects.py` defines blobs, trees, commits and tags. They are serialised
exactly as in Git:

```
ID = SHA-1("<type> <size>\0<content>")
```

so the same content has the same ID in both systems, and so does a commit with the
same author, time and message. Parsing is lossless: headers
Deep does not interpret, such as a GPG signature, are kept, and an unmodified
object serialises to the bytes it came from.

`storage/odb.py` is the only module that knows where objects live. It looks in
the loose directories first and then in the packs, and compares the hash with the
name before returning anything. A damaged object is an error, never wrong data.

### Packs

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/packfiles-and-deltas-dark.svg">
  <img src="media/packfiles-and-deltas-light.svg" width="100%" alt="From loose objects to a pack, the two delta instructions, and the lookup of one object.">
</picture>

`storage/pack.py` stores many objects in one file. Objects of the same kind are
sorted by path and size, and each one is compared with the previous ten. If a
delta is smaller, only the delta is stored. Chains are at most ten deep.

| `pack-<id>.pack` | `pack-<id>.idx` |
|---|---|
| `PACK`, version, count | `DIDX`, version |
| per object: kind (1 byte), size (8 bytes), base ID for deltas (20 bytes), zlib data | 256 cumulative counts by first byte |
| SHA-1 of everything above | sorted IDs, then offsets |

A lookup uses the table of 256 counts and a binary search within one bucket.

A pack is written under a temporary name, read back, verified object by object
and renamed. The index comes last, which makes the pack visible in one step.
Loose copies are deleted only after that.

This format is Deep's own. Git's packfile, with its different framing and delta
encoding, is implemented in `objects/packfile.py` and used for transfers.

### Deltas

`storage/delta.py` indexes the source at every 16th byte, scans the target at
every byte for a known 16-byte block, and extends hits in both directions. The
result is a list of two instructions: copy a range of the source, insert bytes.
The scan is linear in the size of both buffers for ordinary files.

## The index

`storage/index.py` records for each path the blob ID, modification time, size and
flags. `status` reads a file again only if its time or size changed, or if it was
modified about when the index was written, because time stamps cannot prove
anything then.

The file has a SHA-256 checksum. A damaged index is moved aside and rebuilt from
HEAD; it is never treated as empty, since committing an empty index would delete
every file.

## Transactions and crashes

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/write-ahead-log-dark.svg">
  <img src="media/write-ahead-log-light.svg" width="100%" alt="The five steps of a change, and what the next command does if the process dies after each one.">
</picture>

Three rules make an interrupted command harmless:

1. **Files are replaced, not edited.** `AtomicWriter` writes a temporary file,
   syncs it and renames it. Readers see the old or the new contents.
2. **Objects come first.** A commit and everything it needs is on disk before any
   reference points to it. What is left over after a crash is unused data, which
   `gc` removes later.
3. **Intent is logged.** Moving a branch, the index and the working directory
   cannot be one atomic step, so the goal is written to `.deep/txlog` first.

```
TransactionManager                        .deep/txlog
  lock: repository, branch, index
  begin()     ─ back up the index ──────▶ BEGIN  operation, target, previous commit
              ─ update files, index, branch
  commit()    ─────────────────────────▶ COMMIT
  release locks in reverse order
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/crash-recovery-dark.svg">
  <img src="media/crash-recovery-light.svg" width="100%" alt="How the next command decides between going forward, going back and leaving things alone.">
</picture>

If the process dies in between, the next `deep` command finds a `BEGIN` without an
end and settles it under the repository lock (`TransactionLog.recover`):

| Situation | Action |
|---|---|
| The target commit is complete, and the branch is at the target or where it was before | finish: remaining files, index, branch |
| The target is missing or damaged | undo: the branch stays, the index comes back from its backup |
| The branch points somewhere else by now | close the record, change nothing |

Finishing is idempotent, so a crash during recovery is handled the same way. Files
the user edited in the meantime are not overwritten.

### Locks

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/atomic-writes-and-locks-dark.svg">
  <img src="media/atomic-writes-and-locks-light.svg" width="100%" alt="Replacing a file atomically, the order of the locks, and taking over the lock of a dead process.">
</picture>

A lock is a file created with `O_CREAT | O_EXCL`, which works across processes on
every platform. It contains the PID of its owner. If that process no longer
exists, the next one takes over after cleaning up; the lock of a live process is
never broken. Locks are always taken in the order repository, branch, index,
packs, which rules out deadlocks.

## The working directory

Everything that rewrites files goes through `core/worktree.checkout_tree`:
checkout, reset, merge, rebase, cherry-pick, revert, stash, pull and recovery. It computes the changes
first, refuses if one would overwrite a local edit or an untracked file, and then
writes each file atomically.

Paths in a tree come from other people. `path_problem` rejects names that would
escape the project or damage it: `..`, absolute paths, `.deep` and `.git` in any
spelling a file system treats as equal, and on Windows reserved device names,
alternate data streams and trailing dots. Files are not written through symbolic
links.

## Merging

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/merge-workflow-dark.svg">
  <img src="media/merge-workflow-light.svg" width="100%" alt="Three versions of every file are compared, then merged line by line. What is left becomes a conflict.">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/commit-graph-dark.svg">
  <img src="media/commit-graph-light.svg" width="100%" alt="A real history with branches, merges and the merge base of two branches.">
</picture>

`core/dag.py` finds the common ancestors. Both sides are walked back with a queue
ordered by date, marking each commit with the sides that reach it. With the
history graph file, generation numbers cut the walk short.

`core/merge.py` compares each path in three versions: ancestor, ours, theirs. A
change on one side wins. If both changed a text file, `core/linediff.merge3`
merges by line. Anything undecided becomes a conflict: markers in the file, and a
flag in the index that blocks `commit`.

If branches were merged into each other before, there can be several best
ancestors. They are first merged into one virtual ancestor, as in Git's
recursive strategy.

A cherry-pick is the same three-way merge with the parent of the commit as the
ancestor, and a revert has the commit as the ancestor and its parent as "theirs".

Lines are matched with patience diff: lines that occur once in both files are
matched by their longest increasing subsequence, and the gaps are solved
recursively.

## Network

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/deep-and-github-dark.svg">
  <img src="media/deep-and-github-light.svg" width="100%" alt="The messages between Deep and GitHub during a fetch and a push.">
</picture>

`network/client.get_remote_client` chooses by address:

| Remote | Client | Protocol |
|---|---|---|
| `https://`, `ssh://`, `git@host:` | `SmartTransportClient` | Git's smart protocol, version 0 |
| `deep://host:port` | `RemoteClient` | Deep's daemon, pkt-lines over TCP |
| directory with `.deep` | `LocalClient` | none: copies objects |
| Git repository on disk | `GitDirClient` | none: reads loose objects and packs |

Fetching lists the remote's references, sends the IDs it wants and the IDs it
has, and receives a pack of the difference. Every object is hashed, and the new
commits are checked for missing objects, before a reference moves.

Pushing sends `old new ref` with a pack. The server compares `old` with its
current value, so two people cannot overwrite each other. Deep reports success
only when the server confirmed the reference.

HTTPS uses `urllib`. SSH starts the system's `ssh`.

## Independence from Git

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/git-independence-dark.svg">
  <img src="media/git-independence-light.svg" width="100%" alt="A client without Git, a server with real Git, recorders, and the counts of the 0.10.0 release run.">
</picture>

Deep shares formats with Git, not code. It starts these programs only: its own
Python (`server`, `benchmark`, `sandbox`, Python hooks), `ssh`, your editor, and
the hooks and pipelines you write. Three things keep it that way:

- `core/runtime_guard.py` listens to every process the `deep` command starts and
  turns an attempt to run `git` or another version control program into an
  error. Nothing in the program switches it off.
- `tests/audit` runs on each system with a trap named `git` on the PATH.
- The **Git Independence** job (`tools/git_independence`) installs the built wheel
  on a machine without Git and uses all of Deep there, against a Git server on
  another machine, over HTTPS and SSH, with failures and killed processes. `strace`
  and Python's audit hooks record every program and module. A release is not
  published if this job fails.

A real Git is used in tests as the reference to compare with, and in
`tools/compare_with_git.py` to compare speed. Neither is part of the package.

## Cleaning up

`core/gc.py` marks everything reachable from references, HEAD, stashes, the
index, a merge in progress, `ORIG_HEAD` and recent transactions, packs it, and
moves the rest to quarantine once it is old enough. If a reachable object is
missing or damaged, it removes nothing.

## Deep Studio

`web/dashboard.py` is a threaded HTTP server bound to 127.0.0.1. `web/services.py`
does the work and knows nothing about HTTP. See [Deep Studio](STUDIO.md).

## Tests

| Directory | What it covers |
|---|---|
| `tests/interop` | round trips with a real Git, in both directions |
| `tests/storage`, `tests/core` | formats, recovery, merge and diff, partly with generated input |
| `tests/network` | protocol, daemon, local HTTP and SSH servers |
| `tests/cli`, `tests/e2e_cli` | commands on real repositories |
| `tests/security`, `tests/web` | hostile paths and requests |
| `tests/scenarios` | processes killed at chosen points, concurrent writers |
