"""
deep.cli.main
~~~~~~~~~~~~~

The primary entry point for the Deep VCS Command Line Interface.

This module orchestrates the entire CLI experience, including:
- High-level command registration and dispatching.
- Beautifully formatted help screens and documentation discovery.
- Global version management and initialization.

All commands are implemented in separate modules under `src/deep/commands/` 
and registered here for a cohesive distribution.
"""

from __future__ import annotations
from deep.core.errors import DeepCLIException

import argparse
import errno
import os
import stat
import sys
from deep._version import __version__
from deep.cli import help_text
from deep.core.errors import DeepError
from deep.core.runtime_guard import activate as activate_guard
from deep.utils.ux import DEEP_LOGO


VERSION = __version__


class DeepHelpFormatter(argparse.RawTextHelpFormatter):
    def _format_action(self, action: argparse.Action) -> str:
        if isinstance(action, argparse._SubParsersAction):
            return "" # Hide the flat list completely, we use the epilog
        return super()._format_action(action)

def _reader_left(error: OSError) -> bool:
    """Whether writing to standard output failed because the pipe was closed."""
    if isinstance(error, BrokenPipeError):
        return True
    if os.name != "nt" or error.errno != errno.EINVAL or error.filename is not None:
        return False  # Windows reports a closed pipe as EINVAL
    try:
        return stat.S_ISFIFO(os.fstat(1).st_mode)
    except OSError:
        return False


def build_parser() -> argparse.ArgumentParser:
    """Build and return the top-level argument parser."""
    parser = argparse.ArgumentParser(
        prog="deep",
        description=DEEP_LOGO,
        formatter_class=DeepHelpFormatter,
        epilog="""
\033[1;36m⚓️ CORE WORKFLOW\033[0m
  \033[1minit\033[0m       Initialize a new empty Deep repository
  \033[1mclone\033[0m      Clone an existing repository
  \033[1mconfig\033[0m     Get and set repository or global options

\033[1;36m⚓️ CHANGES \033[0m
  \033[1madd\033[0m        Add file contents to the staging index
  \033[1mcommit\033[0m     Record changes to the repository history
  \033[1mrm\033[0m         Remove files from the working tree and index
  \033[1mmv\033[0m         Move or rename a file, directory, or symlink
  \033[1mreset\033[0m      Reset current HEAD to the specified state
  \033[1mstash\033[0m      Stash the changes in a dirty working directory

\033[1;36m⚓️ HISTORY & OVERVIEW\033[0m
  \033[1mstatus\033[0m     Show the working tree and index status
  \033[1mlog\033[0m        Display commit history logs
  \033[1mdiff\033[0m       Show changes between commits or the working tree
  \033[1mshow\033[0m       Show various types of objects
  \033[1mblame\033[0m      Show the commit that last changed each line
  \033[1mgraph\033[0m      Visualize history with an ASCII graph
  \033[1msearch\033[0m     Search through repository history
  \033[1mls-tree\033[0m    List the contents of a tree object

\033[1;36m⚓️ BRANCHING & MERGING\033[0m
  \033[1mbranch\033[0m     Manage repository branches
  \033[1mcheckout\033[0m   Switch branches or restore files
  \033[1mmerge\033[0m      Join two or more development histories
  \033[1mrebase\033[0m     Reapply commits on top of another base tip
  \033[1mcherry-pick\033[0m Apply the change of a commit to the current branch
  \033[1mrevert\033[0m     Take back the change of a commit with a new commit
  \033[1mtag\033[0m        Create or delete a tag object

\033[1;36m⚓️ COLLABORATION\033[0m
  \033[1mremote\033[0m     Manage set of tracked repositories
  \033[1mpush\033[0m       Update remote refs along with associated objects
  \033[1mpull\033[0m       Fetch from and integrate with another repository
  \033[1mfetch\033[0m      Download objects and refs from another repository
  \033[1mp2p\033[0m        Find and sync with peers on this network (experimental)
  \033[1msync\033[0m       Pull the current branch from its upstream
  \033[1mls-remote\033[0m  List references in a remote repository
  \033[1mdaemon\033[0m     Serve this repository to other Deep clients
  \033[1mmirror\033[0m     Make a bare copy with all branches and tags

\033[1;36m⚓️ PROJECT TOOLS\033[0m
  \033[1mpr\033[0m         Manage local pull requests
  \033[1missue\033[0m      Manage repository issues
  \033[1mpipeline\033[0m   Run CI/CD pipelines
  \033[1mstudio\033[0m     Launch the Deep Studio Web UI
  \033[1mserver\033[0m     Run the daemon and Studio in the background
  \033[1mrepo\033[0m       Manage the repositories a daemon serves
  \033[1mauth\033[0m       Store the access token for a Deep daemon
  \033[1muser\033[0m       Manage the users of a Deep daemon
  \033[1mai\033[0m         Rule-based suggestions (no model, works offline)

\033[1;36m⚓️ MAINTENANCE\033[0m
  \033[1mdoctor\033[0m     Analyze and repair repository health
  \033[1mfsck\033[0m       Verify connectivity and validity of objects
  \033[1mgc\033[0m         Cleanup unreachable objects
  \033[1mverify\033[0m     Check stored objects against their hashes
  \033[1mrepack\033[0m     Pack unpacked objects in a repository
  \033[1maudit\033[0m      Show the log of repository operations
  \033[1multra\033[0m      Garbage collection and indexing in one step
  \033[1mbatch\033[0m      Run the Deep commands in a file
  \033[1msandbox\033[0m    Run a command with a clean environment and time limit
  \033[1mrollback\033[0m   Undo the last commit
  \033[1mmaintenance\033[0m Run scheduled maintenance tasks
  \033[1mbenchmark\033[0m   Time everyday commands
  \033[1mmigrate\033[0m     Upgrade a repository made by an old Deep version

\033[1;36m💡 TIPS\033[0m
  \033[1;34mdeep <command> --help\033[0m  # Detailed help for any command
  \033[1;34mdeep version\033[0m         # Show the version, also: deep --version
""",
    )
    parser.add_argument("--version", action="version", version=f"Deep version {VERSION}",
                        help="Show the version and exit")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    # Group: Core Commands
    # ── init ─────────────────────────────────────────────────────────
    p_init = sub.add_parser(
        "init",
        help="Initialize a new empty Deep repository",
        description="Create an empty Deep repository or reinitialize an existing one.\n\nThis sets up the internal .deep structures.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep init\033[0m
     Initialize in the current directory.

  \033[1;34m⚓️ deep init my-project\033[0m
     Create 'my-project' directory and initialize there.

  \033[1;34m⚓️ deep init /path/to/repo\033[0m
     Initialize at a specific absolute path.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_init.add_argument("path", nargs="?", default=None, help="The target directory for the repository (default: current directory)")
    p_init.add_argument("--bare", action="store_true", help="Create a bare repository (without a working tree)")

    # ── add ──────────────────────────────────────────────────────────
    p_add = sub.add_parser(
        "add",
        help="Add file contents to the staging index",
        description="Add file contents to the staging area (index) to be included in the next commit.\n\nThis prepares changes for recording.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep add file.txt\033[0m
     Add a specific file to the index.

  \033[1;34m⚓️ deep add .\033[0m
     Add all changed and new files in the current directory.

  \033[1;34m⚓️ deep add src/*.py\033[0m
     Add specific files using glob patterns.

  \033[1;34m⚓️ deep add -u\033[0m
     Add only updated files (not new ones).
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_add.add_argument("-u", "--update", action="store_true", help="Update tracked files only (do not stage new files)")
    p_add.add_argument("-A", "--all", action="store_true", help="Stage every change in the repository, including deletions")
    p_add.add_argument("-f", "--force", action="store_true", help="Add files even if they are ignored")
    p_add.add_argument("files", nargs="*", default=[], help="One or more files or directory paths to stage for commit")

    # ── commit ───────────────────────────────────────────────────────
    p_commit = sub.add_parser(
        "commit",
        help="Record changes to the repository history",
        description="Create a new commit containing the current contents of the index with a descriptive message and metadata.\n\nUsing -a will automatically stage tracked file changes before committing.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep commit -m "Fix bug"\033[0m
     Create a commit with a manual message.

  \033[1;34m⚓️ deep commit -a -m "Commit all"\033[0m
     Auto-stage tracked changes and commit.

  \033[1;34m⚓️ deep commit --ai -a\033[0m
     Suggest a message for all tracked changes.

  \033[1;34m⚓️ deep commit -S -m "Signed"\033[0m
     Create a cryptographically signed commit.

  \033[1;34m⚓️ deep commit --allow-empty -m "Trigger CI"\033[0m
     Create a commit even if no changes are staged.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_commit.add_argument("-m", "--message", help="The commit message describing the changes")
    p_commit.add_argument("-F", "--file", help="Read the commit message from a file ('-' for standard input)")
    p_commit.add_argument("-a", "--all", action="store_true", help="Automatically stage modified and deleted tracked files before committing (auto-stage). Does NOT include untracked files.")
    p_commit.add_argument("--ai", action="store_true", help="Suggest a message from the staged changes and ask before using it")
    p_commit.add_argument("-S", "--sign", action="store_true", help="Digitally sign the commit using your identity key")
    p_commit.add_argument("--amend", action="store_true", help="Amend the last commit")
    p_commit.add_argument("--allow-empty", action="store_true", help="Create a commit even if no changes are staged")

    # ── status ───────────────────────────────────────────────────────
    p_status = sub.add_parser(
        "status",
        help="Show the working tree and index status",
        description="Displays the current state of the working directory and the staging area (index).",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep status\033[0m
     Display a human-friendly status overview.

  \033[1;34m⚓️ deep status --porcelain\033[0m
     Generate stable, machine-readable output for scripts.

  \033[1;34m⚓️ deep status --verbose\033[0m
     Show more detailed information about tracked files.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_status.add_argument("--porcelain", action="store_true", help="Produce machine-readable output format")
    p_status.add_argument("-v", "--verbose", action="store_true", help="Show more detailed information about tracked files")

    # ── log ──────────────────────────────────────────────────────────
    p_log = sub.add_parser(
        "log",
        help="Display commit history logs",
        description="Browse through the commit history of the current branch or a specified commit range.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep log\033[0m
     Show full detailed logs for the current branch.

  \033[1;34m⚓️ deep log --oneline\033[0m
     Show a concise summary (short SHA and first line of message).

  \033[1;34m⚓️ deep log -n 10\033[0m
     Limit output to the most recent 10 commits.

  \033[1;34m⚓️ deep log --graph\033[0m
     Visualize history with an ASCII-based commit graph.

  \033[1;34m⚓️ deep log master..feature\033[0m
     Show commits reachable from 'feature' but not 'master'.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_log.add_argument("--oneline", action="store_true", help="Display each commit entry on a single concise line")
    p_log.add_argument("-n", "--max-count", type=int, help="Limit the number of commits to display")
    p_log.add_argument("--graph", action="store_true", help="Render a text-based representation of the commit graph")
    p_log.add_argument("revisions", nargs="*", help="Revisions to log (e.g. master..feature)")

    # ── diff ─────────────────────────────────────────────────────────
    p_diff = sub.add_parser(
        "diff",
        help="Show changes between commits or the working tree",
        description="Show changes between the working tree and the index, or between two arbitrary commit objects.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep diff\033[0m
     Compare the working tree with the staging index.

  \033[1;34m⚓️ deep diff HEAD\033[0m
     Compare the working tree with the latest commit.

  \033[1;34m⚓️ deep diff abc1234 def5678\033[0m
     Compare two specific commits by their SHAs.

  \033[1;34m⚓️ deep diff --cached\033[0m
     Show changes currently in the staging area.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_diff.add_argument("--cached", "--staged", action="store_true", help="Show changes currently in the staging area")
    p_diff.add_argument("--stat", action="store_true", help="Show a summary of changes instead of the full diff")
    p_diff.add_argument("revisions", nargs="*", help="Revisions to compare (e.g. HEAD, or commit1 commit2)")

    # ── branch ───────────────────────────────────────────────────────
    p_branch = sub.add_parser(
        "branch",
        help="Manage repository branches",
        description="List, create, or delete branches in the current Deep repository.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep branch\033[0m
     List all local branches.

  \033[1;34m⚓️ deep branch feature\033[0m
     Create a new local branch named 'feature'.

  \033[1;34m⚓️ deep branch -d feature\033[0m
     Delete the local 'feature' branch.

  \033[1;34m⚓️ deep branch -a\033[0m
     List both local and tracked remote branches.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_branch.add_argument("name", nargs="?", default=None, help="The name of the branch to create")
    p_branch.add_argument("-d", "--delete", action="store_true", help="Delete the specified branch name")
    p_branch.add_argument("-D", dest="force_delete", action="store_true", help="Delete a branch even if it is not merged")
    p_branch.add_argument("-f", "--force", action="store_true", help="Move the branch if it already exists")
    p_branch.add_argument("-a", "--all", action="store_true", help="List both local and tracked remote branches")
    p_branch.add_argument("-v", "--verbose", action="count", default=0, help="Show more detail (SHA and tracking info)")
    p_branch.add_argument("-vv", action="store_true", help="Show extremely detailed tracking info")
    p_branch.add_argument("start_point", nargs="?", default="HEAD", help="The commit or branch name to start the new branch from (default: HEAD)")

    p_checkout = sub.add_parser(
        "checkout",
        help="Switch branches or restore files",
        description="Switch to a different branch or restore files from a specific commit to the working tree.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep checkout main\033[0m
     Switch to the 'main' branch.

  \033[1;34m⚓️ deep checkout -b feature\033[0m
     Create a new 'feature' branch and switch to it immediately.

  \033[1;34m⚓️ deep checkout abc1234\033[0m
     Detach HEAD and switch to a specific commit.

  \033[1;34m⚓️ deep checkout -- file.txt\033[0m
     Restore a specific file from the index.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_checkout.add_argument("-f", "--force", action="store_true", help="Force branch switching even if there are uncommitted local changes")
    p_checkout.add_argument("-b", "--branch", action="store_true", help="Create a new branch")
    p_checkout.add_argument("target", nargs="?", help="The branch name or commit SHA to switch to")
    p_checkout.add_argument("paths", nargs="*", help="Optional paths to restore from the target")

    # ── merge ───────────────────────────────────────────────────────
    p_merge = sub.add_parser(
        "merge",
        help="Merge branches or histories",
        description="Integrate changes from another branch into the current checked-out branch.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep merge feature\033[0m
     Merge the 'feature' branch into the current branch.

  \033[1;34m⚓️ deep merge --no-ff dev\033[0m
     Merge 'dev' and always create a merge commit (no fast-forward).

  \033[1;34m⚓️ deep merge --abort\033[0m
     Cancel a merge in progress that has conflicts.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_merge.add_argument("branch", nargs="?", default=None, help="The name of the branch to merge into the current one")
    p_merge.add_argument("--abort", action="store_true", help="Abort the current merge operation")
    p_merge.add_argument("-m", "--message", help="The message of the merge commit")
    p_merge.add_argument("--allow-unrelated-histories", action="store_true", dest="allow_unrelated", help="Merge histories without a common commit")
    p_merge.add_argument("--no-ff", action="store_true", help="Force a merge commit even if a fast-forward is possible")

    # ── cherry-pick, revert ──────────────────────────────────────────
    p_pick = sub.add_parser(
        "cherry-pick",
        help="Apply the change of a commit to the current branch",
        description="Make a new commit with the change that each given commit made.\n\n"
                    "The author, author date and message are kept. If a change collides with the\n"
                    "current branch, the conflict is left in the files as in a merge.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep cherry-pick 3f2a91c\033[0m
     Bring one commit to the current branch.

  \033[1;34m⚓️ deep cherry-pick -x hotfix~1 hotfix\033[0m
     Bring two commits, and name the originals in the messages.

  \033[1;34m⚓️ deep cherry-pick --abort\033[0m
     Cancel a cherry-pick that stopped at a conflict.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_pick.add_argument("commits", nargs="*", help="The commits to apply, in this order")
    p_pick.add_argument("-x", action="store_true", dest="record_origin", help="Add the ID of the original commit to the message")
    p_revert = sub.add_parser(
        "revert",
        help="Take back the change of a commit with a new commit",
        description="Make a new commit that undoes what each given commit changed.\n\n"
                    "History is not rewritten, so this is the way to undo a commit that others\n"
                    "already have. 'deep rollback' undoes your last, unshared operation.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep revert HEAD\033[0m
     Undo the last commit with a new one.

  \033[1;34m⚓️ deep revert -m 1 3f2a91c\033[0m
     Undo a merge, seen from the branch it was merged into.

  \033[1;34m⚓️ deep revert --abort\033[0m
     Cancel a revert that stopped at a conflict.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_revert.add_argument("commits", nargs="*", help="The commits to undo, in this order")
    for p in (p_pick, p_revert):
        p.add_argument("-m", "--mainline", type=int, metavar="PARENT", help="For a merge: the number of the parent to compare with, from 1")
        p.add_argument("--abort", action="store_true", help="Cancel the operation that stopped at a conflict")

    # ── rm ──────────────────────────────────────────────────────────
    p_rm = sub.add_parser(
        "rm", 
        help="Remove files from the working tree and the index",
        description="Remove files from the working directory and the staging area.\n\nThis stops tracking the specified files.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep rm file.txt\033[0m
     Permanently delete file and remove it from the index.

  \033[1;34m⚓️ deep rm -r folder/\033[0m
     Recursively remove a directory and its contents.

  \033[1;34m⚓️ deep rm --cached file.txt\033[0m
     Keep the file in the working tree but remove it from the index.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_rm.add_argument("files", nargs="+", help="One or more files or directory paths to remove")
    p_rm.add_argument("-r", "--recursive", action="store_true", help="Recursively remove a directory and its contents")
    p_rm.add_argument("-f", "--force", action="store_true", help="Delete files even if they have uncommitted changes")
    p_rm.add_argument("--cached", action="store_true", help="Remove from the index only, keeping the file in the working tree")

    # ── mv ──────────────────────────────────────────────────────────
    p_mv = sub.add_parser(
        "mv", 
        help="Move or rename a file or directory",
        description="Move or rename a file, directory, or symlink and update the Deep index accordingly.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep mv old.txt new.txt\033[0m
     Rename a file and stage the change.

  \033[1;34m⚓️ deep mv file.txt docs/\033[0m
     Move a file to a new directory.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_mv.add_argument("source", help="The source file or directory path")
    p_mv.add_argument("destination", help="The destination file or directory path")

    # ── reset ───────────────────────────────────────────────────────
    p_reset = sub.add_parser(
        "reset", 
        help="Move the branch to a commit, or unstage files",
        description="Move the current branch to a commit, optionally with the index and the files.\n"
                    "With file names, take only these out of the next commit.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep reset HEAD~1\033[0m
     Undo the last commit. Its changes stay in your files, not staged.

  \033[1;34m⚓️ deep reset notes.txt\033[0m
     Take notes.txt out of the next commit. The file itself is not changed.

  \033[1;34m⚓️ deep reset --hard HEAD\033[0m
     Discard all local changes (staged and unstaged) and reset to current HEAD.

  \033[1;34m⚓️ deep reset --soft HEAD~2\033[0m
     Move HEAD back two commits, keeping all changes in the index.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_reset.add_argument("commit", nargs="?", default="HEAD", help="The commit identifier to reset to (default: HEAD)")
    p_reset.add_argument("paths", nargs="*", help="Files to unstage")
    g_reset = p_reset.add_mutually_exclusive_group()
    g_reset.add_argument("--hard", action="store_true", help="Reset index and working tree (all local changes will be lost)")
    g_reset.add_argument("--soft", action="store_true", help="Keep index and working tree (all changes are preserved as staged)")

    # ── rebase ──────────────────────────────────────────────────────
    p_rebase = sub.add_parser(
        "rebase", 
        help="Reapply commits on top of another base",
        description="Forward-port local commits to the tip of another branch, maintaining a clean linear history.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep rebase main\033[0m
     Rebase the current branch onto 'main'.

If a commit does not apply, nothing is changed. Use 'deep merge' to resolve the conflict.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_rebase.add_argument("branch", nargs="?", help="The branch or commit identifier to rebase onto")
    p_rebase.add_argument("--continue", action="store_true", dest="continue_rebase", help=argparse.SUPPRESS)
    p_rebase.add_argument("--abort", action="store_true", help=argparse.SUPPRESS)
    p_rebase.add_argument("-i", "--interactive", action="store_true", help=argparse.SUPPRESS)

    # ── inspect-tree ──────────────────────────────────────────────
    p_inspect_tree = sub.add_parser(
        "inspect-tree",
        help=argparse.SUPPRESS,
        description="Forensic tool to verify raw tree entry modes and object types in the database.",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_inspect_tree.add_argument("sha", help="The SHA-1 hash of the tree object to inspect")

    # ── tag ─────────────────────────────────────────────────────────
    p_tag = sub.add_parser(
        "tag", 
        help="Create or manage release tags",
        description="Create, list, or delete tag objects for marking specific points in history as significant (e.g., releases).",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep tag v1.0.0\033[0m
     Create a lightweight tag at current HEAD.

  \033[1;34m⚓️ deep tag -a v1.1.0 -m "Rel"\033[0m
     Create an annotated tag with a message.

  \033[1;34m⚓️ deep tag -d v1.0.0\033[0m
     Delete the specified tag.

  \033[1;34m⚓️ deep tag\033[0m
     List all existing tags in the repository.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_tag.add_argument("name", nargs="?", help="The name of the tag")
    p_tag.add_argument("target", nargs="?", default="HEAD", help="The commit to tag (default: HEAD)")
    p_tag.add_argument("-a", "--annotate", action="store_true", help="Create an annotated tag object with metadata")
    p_tag.add_argument("-m", "--message", help="The message accompanying the annotated tag")
    p_tag.add_argument("-d", "--delete", action="store_true", help="Delete the specified tag")

    # ── stash ───────────────────────────────────────────────────────
    p_stash = sub.add_parser(
        "stash", 
        help="Stash temporary changes",
        description="Save local changes in a temporary stack (stash) to clean your working tree for other tasks.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep stash push -m "Work"\033[0m
     Save currently staged/unstaged changes to the stash.

  \033[1;34m⚓️ deep stash pop\033[0m
     Apply the latest stash and remove it from the stack.

  \033[1;34m⚓️ deep stash list\033[0m
     View all stashed changes in the current repository.

  \033[1;34m⚓️ deep stash apply\033[0m
     Apply the latest stash without removing it.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_stash.add_argument("action", choices=["push", "save", "pop", "list", "drop", "clear", "apply"], nargs="?", default="save", help="The stash operation to perform (default: save)")
    p_stash.add_argument("message", nargs="?", metavar="message|index",
                         help="push, save: a message; pop, apply, drop: which stash (default: 0, the latest)")
    p_stash.add_argument("-m", "--message", dest="message_option", metavar="MESSAGE", help="Message for the stash")

    # ── migrate ─────────────────────────────────────────────────────
    sub.add_parser(
        "migrate",
        help="Upgrade a repository made by an old Deep version",
        description="Bring a repository made by an old Deep version to the current storage format.\n\n"
                    "To import a Git repository, use 'deep clone' instead.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep migrate\033[0m
     Upgrade the current repository.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )

    # ── config ──────────────────────────────────────────────────────
    p_config = sub.add_parser(
        "config", 
        help="Manage repository configuration",
        description="Get and set configuration options for the local repository or the global user environment.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep config user.name "Alice"\033[0m
     Set the local user name for this repository.

  \033[1;34m⚓️ deep config --global user.email ...\033[0m
     Set the global user email for all repositories.

  \033[1;34m⚓️ deep config core.editor vim\033[0m
     Set the preferred text editor.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_config.add_argument("--global", action="store_true", dest="global_", help="Target the global configuration instead of local")
    p_config.add_argument("key", help="The configuration key (e.g., user.name)")
    p_config.add_argument("value", nargs="?", help="The value to assign to the key")

    # ── Group: Remote & Distributed

    # ── clone ───────────────────────────────────────────────────────
    p_clone = sub.add_parser(
        "clone",
        help="Clone a repository into a new directory",
        description="Copy a repository with its history. The source can be a Git server (https or ssh),\n"
                    "a Deep daemon (deep://), or a Deep or Git repository on this computer.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep clone https://github.com/user/project\033[0m
     Clone from a remote URL.

  \033[1;34m⚓️ deep clone /path/to/local/repo\033[0m
     Clone from a local directory path.

  \033[1;34m⚓️ deep clone repo --depth 1\033[0m
     Create a shallow clone with truncated history.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_clone.add_argument("url", help="The repository URL or local path to clone from")
    p_clone.add_argument("dir", nargs="?", help="The name of the new directory to clone into")
    p_clone.add_argument("--depth", type=int, help="Limit the history to the specified number of commits")
    p_clone.add_argument("--filter", help="Leave out objects and fetch them when needed: blob:none")
    p_clone.add_argument("--shallow-since", help="Create a shallow clone containing history after a specific date")
    p_clone.add_argument("--mirror", action="store_true", help="Clone as a bare repository with 1:1 ref mapping")

    # ── push ────────────────────────────────────────────────────────
    p_push = sub.add_parser(
        "push",
        help="Upload local changes to a remote",
        description="Update remote references and associated objects in the target repository from your local history.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep push origin main\033[0m
     Push the local 'main' branch to the 'origin' remote.

  \033[1;34m⚓️ deep push --tags origin\033[0m
     Push all local tags to the remote.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_push.add_argument("url", nargs="?", help="The remote name (e.g., 'origin') or a direct URL")
    p_push.add_argument("branch", nargs="?", help="The name of the branch to push")
    p_push.add_argument("-u", "--set-upstream", action="store_true", help="Set upstream tracking for the branch")
    p_push.add_argument("--tags", action="store_true", help="Push all local tags to the remote")
    p_push.add_argument("--force", action="store_true", help="Force the push even if it's non-fast-forward")

    # ── pull ────────────────────────────────────────────────────────
    p_pull = sub.add_parser(
        "pull",
        help="Fetch and merge changes from a remote",
        description="Fetch changes from another repository or local branch and integrate them into the current branch.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep pull origin main\033[0m
     Pull changes from the 'main' branch of the 'origin' remote.

  \033[1;34m⚓️ deep pull --rebase origin\033[0m
     Fetch and rebase local changes onto the remote branch.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_pull.add_argument("url", nargs="?", help="The remote name or URL to pull from")
    p_pull.add_argument("branch", nargs="?", help="The name of the branch to integrate")
    p_pull.add_argument("--rebase", action="store_true", help="Fetch and rebase local changes onto the remote branch")

    # ── fetch ────────────────────────────────────────────────────────
    p_fetch = sub.add_parser(
        "fetch",
        help="Download objects and references from another repository",
        description="Download objects, branches, and tags from a remote repository without integrating them into your current local branches.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep fetch origin\033[0m
     Fetch all branches and objects from the 'origin' remote.

  \033[1;34m⚓️ deep fetch --all\033[0m
     Fetch updates from all registered remotes.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_fetch.add_argument("url", nargs="?", help="The remote name or URL to fetch from")
    p_fetch.add_argument("sha", nargs="?", help="Only fetch this branch or commit")
    p_fetch.add_argument("--prune", action="store_true", help="Forget branches that were deleted on the remote")
    p_fetch.add_argument("--all", action="store_true", help="Fetch updates from all registered remotes")

    # ── ls-remote ────────────────────────────────────────────────────
    p_ls_remote = sub.add_parser(
        "ls-remote",
        help="List references in a remote repository",
        description="Connect to a remote repository and output its available references (branches, tags) and their target SHAs.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep ls-remote origin\033[0m
     List all references from the 'origin' remote.

  \033[1;34m⚓️ deep ls-remote https://github.com/user/project\033[0m
     List references from a direct repository URL.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_ls_remote.add_argument("url", help="The remote name or URL")

    # ── remote ───────────────────────────────────────────────────────
    p_remote = sub.add_parser(
        "remote",
        help="Manage tracked remote repositories",
        description="Manage the list of remote repositories ('remotes') that you track for synchronization.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep remote add origin <url>\033[0m
     Track a new remote repository named 'origin'.

  \033[1;34m⚓️ deep remote remove origin\033[0m
     Stop tracking the 'origin' remote.

  \033[1;34m⚓️ deep remote list\033[0m
     Display all currently registered remotes.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_remote.add_argument("remote_command", choices=["add", "remove", "list"], nargs="?", default="list", help="The remote management action to perform")
    p_remote.add_argument("name", nargs="?", help="The short name for the remote")
    p_remote.add_argument("url", nargs="?", help="The URL of the remote repository")

    # ── mirror ───────────────────────────────────────────────────────
    p_mirror = sub.add_parser(
        "mirror",
        help="Create a full 1:1 mirror of a repository",
        description="Make a bare copy of a repository with all its branches and tags.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep mirror https://github.com/user/project project.deep\033[0m
     Create a mirror at the specified path.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_mirror.add_argument("url", help="The URL of the source repository to mirror")
    p_mirror.add_argument("path", help="The local directory path to store the mirrored repository")

    # ── daemon ───────────────────────────────────────────────────────
    p_daemon = sub.add_parser(
        "daemon",
        help="Start the Deep network daemon",
        description="Serve the current repository to other Deep clients until you press Ctrl+C. Everyone who can connect\n"
                    "may read; writing needs a user with the write role (see 'deep user' and 'deep repo permit').",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep daemon --port 9090\033[0m
     Start the daemon listening on port 9090.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_daemon.add_argument("--host", default="127.0.0.1", help="Address to listen on (default: 127.0.0.1, this computer only)")
    p_daemon.add_argument("--port", type=int, default=9090, help="The network port to listen on (default: 9090)")

    # ── p2p ─────────────────────────────────────────────────────────
    p_p2p = sub.add_parser(
        "p2p",
        help="Find and sync with peers on this network (experimental)",
        description=help_text.P2P_DESCRIPTION,
        epilog=help_text.P2P_EPILOG,
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_p2p.add_argument("p2p_command", choices=["discover", "list", "start", "sync", "status"], help="The P2P operation to execute")
    p_p2p.add_argument("target", nargs="?", help="The identifier of the target peer for operations like 'sync'")
    p_p2p.add_argument("--peer", help="Manually specify a peer address in 'host:port' format")
    p_p2p.add_argument("--port", type=int, help="The port to use for the P2P listener")

    # ── sync ────────────────────────────────────────────────────────
    p_sync = sub.add_parser(
        "sync",
        help="Pull the current branch from its upstream",
        description="Pull the current branch from its upstream.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep sync\033[0m
     Fetch the upstream branch and merge it.

  \033[1;34m⚓️ deep sync --rebase\033[0m
     Put your commits on top of it instead.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_sync.add_argument("--peer", type=str, help="Manually specify a peer address or path for synchronization")
    p_sync.add_argument("--rebase", action="store_true", help="Rebase instead of merging")

    # ── show ────────────────────────────────────────────────────────
    p_show = sub.add_parser(
        "show",
        help="Show various types of objects",
        description="Show one or more objects (commits, tags, trees) with their content and metadata.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep show HEAD\033[0m
     Show the last commit and its diff.

  \033[1;34m⚓️ deep show abc1234\033[0m
     Show a specific commit or object.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_show.add_argument("object", nargs="?", default="HEAD", help="The object identifier to show (default: HEAD)")

    # ── blame ───────────────────────────────────────────────────────
    p_blame = sub.add_parser(
        "blame",
        help="Show the commit that last changed each line",
        description="Show each line of a file with the commit and author that last changed it.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep blame src/app.py\033[0m
     The lines of the last committed version.

  \033[1;34m⚓️ deep blame src/app.py v1.0\033[0m
     The same at another commit, branch or tag.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_blame.add_argument("file", help="The file to look at")
    p_blame.add_argument("commit", nargs="?", default="HEAD", help="The version to start from (default: HEAD)")

    # ── ls-tree ─────────────────────────────────────────────────────
    p_ls_tree = sub.add_parser(
        "ls-tree",
        help="List the contents of a tree object",
        description="List the files and directories in a commit or tree.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep ls-tree HEAD\033[0m
     List files in the current commit.

  \033[1;34m⚓️ deep ls-tree abc1234\033[0m
     List contents of a specific tree or commit.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_ls_tree.add_argument("treeish", help="The tree or commit identifier to list")
    p_ls_tree.add_argument("-r", "--recursive", action="store_true", help="Recurse into sub-trees")

    # ── server ───────────────────────────────────────────────────────
    p_server = sub.add_parser(
        "server",
        help="Run the daemon and Studio in the background",
        description="Start, stop or check a background process that serves this repository: the Deep daemon for\n"
                    "clone, fetch and push, and Deep Studio. Both listen on 127.0.0.1 only.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep server start\033[0m
     Launch the Deep background server.

  \033[1;34m⚓️ deep server stop\033[0m
     Gracefully terminate the server process.

  \033[1;34m⚓️ deep server status\033[0m
     Check if the server is currently running.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_server.add_argument("server_command", choices=["start", "stop", "status", "restart", "_serve"],
                          metavar="{start,stop,status,restart}", help="What to do with the server")
    p_server.add_argument("--port", type=int, default=9000, help="Port of Deep Studio (default: 9000)")
    p_server.add_argument("--daemon-port", type=int, default=9090, help="Port of the Deep daemon (default: 9090)")

    # ── repo ─────────────────────────────────────────────────────────
    p_repo = sub.add_parser(
        "repo",
        help="Manage the repositories a Deep daemon serves",
        description="Manage the repositories below 'repos/' of a directory that 'deep daemon' or 'deep server' serves,\n"
                    "and who may read or write them.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep repo create my-app\033[0m
     Create repos/my-app.

  \033[1;34m⚓️ deep repo list\033[0m
     List the repositories below repos/.

  \033[1;34m⚓️ deep repo permit my-app --user bob --role write\033[0m
     Grant 'write' access to user 'bob'.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_repo.add_argument("repo_command", choices=["create", "delete", "list", "permit"], help="The operation to perform")
    p_repo.add_argument("name", nargs="?", help="The name of the repository")
    p_repo.add_argument("--user", help="User to give a role (see 'deep user')")
    p_repo.add_argument("--role", help="The role: admin, write or read")
    p_repo.add_argument("--yes", action="store_true", help="Delete without asking")

    # ── user ─────────────────────────────────────────────────────────
    p_user = sub.add_parser(
        "user",
        help="Manage the users of a Deep daemon",
        description="Manage the users who may connect to this repository's daemon. Creating one prints an access token.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep user create bob\033[0m
     Create the user 'bob' and print the access token.

  \033[1;34m⚓️ deep user info alice\033[0m
     Display detailed information for user 'alice'.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_user.add_argument("user_command", choices=["add", "create", "remove", "list", "info", "show"], help="The user account operation to perform")
    p_user.add_argument("username", nargs="?", help="The username of the account")
    p_user.add_argument("public_key", nargs="?", help="A public key to keep with the account (not used to log in)")
    p_user.add_argument("email", nargs="?", help="The email address associated with the account")
    p_user.add_argument("--username", dest="username_flag", help="The username (alternative to positional)")
    p_user.add_argument("--public-key", dest="public_key_flag", help="The public key (alternative to positional)")
    p_user.add_argument("--email", dest="email_flag", help="The email (alternative to positional)")

    # ── auth ─────────────────────────────────────────────────────────
    p_auth = sub.add_parser(
        "auth",
        help="Store the access token for a Deep daemon",
        description="Store the access token that 'deep user create' printed. It is sent to one\n"
                    "daemon only: --host, or else the daemon that 'origin' names, or else this computer.\n"
                    "For Git servers, Deep uses SSH keys or the GH_TOKEN and DEEP_TOKEN variables.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep auth login\033[0m
     Ask for the token and store it.

  \033[1;34m⚓️ deep auth login --host code.example.com\033[0m
     Store the token for that server.

  \033[1;34m⚓️ deep auth status\033[0m
     Show whether a token is stored.

  \033[1;34m⚓️ deep auth logout\033[0m
     Forget the token.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_auth.add_argument("auth_command", choices=["login", "logout", "status", "token"], help="The authentication action to perform")
    p_auth.add_argument("token", nargs="?", help="The authentication token (optional for login)")
    p_auth.add_argument("--host", help="The server the token is for (login)")

    # ── pr ───────────────────────────────────────────────────────────
    p_pr = sub.add_parser(
        "pr",
        help="Manage pull requests",
        description=help_text.PR_DESCRIPTION,
        epilog=help_text.PR_EPILOG,
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_pr.add_argument("pr_command", choices=["create", "list", "show", "merge", "close", "reopen", "sync", "comment", "reply", "resolve", "review"], help="The Pull Request action to perform")
    p_pr.add_argument("id", nargs="?", help="The numerical ID of the Pull Request")
    p_pr.add_argument("thread", nargs="?", help="The numerical ID of the Thread (for reply/resolve)")
    p_pr.add_argument("--verbose", action="store_true", help="Enable verbose output for API requests")
    p_pr.add_argument("-t", "-m", "--title", "--message", dest="title", help="PR title (for create)")
    p_pr.add_argument("-d", "--description", help="PR description (for create)")
    p_pr.add_argument("--head", help="Source branch (for create)")
    p_pr.add_argument("--base", help="Target branch (for create)")
    p_pr.add_argument("--state", choices=["approved", "changes_requested", "commented"],
                      help="Verdict (for review; asks if not given)")
    p_pr.add_argument("--comment", help="Text (for comment, reply and review)")

    # ── issue ────────────────────────────────~~~~~~~~~~~~~~~~~~~~~~~~
    p_issue = sub.add_parser(
        "issue",
        help="Manage issues",
        description=help_text.ISSUE_DESCRIPTION,
        epilog=help_text.ISSUE_EPILOG,
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_issue.add_argument("issue_command", choices=["create", "list", "show", "close", "reopen", "sync"], help="The issue tracking action to perform")
    p_issue.add_argument("id", nargs="?", help="The numerical ID of the issue")
    p_issue.add_argument("--verbose", action="store_true", help="Enable verbose output for API requests")
    p_issue.add_argument("-t", "-m", "--title", "--message", dest="title", help="Issue title (for create)")
    p_issue.add_argument("-d", "--description", help="Issue description (for create)")
    p_issue.add_argument("--type", help="Issue type (e.g. bug, feature)")
    p_issue.add_argument("--priority", help="Issue priority (e.g. high, low)")

    # ── pipeline ────────────────────────────────────────────────────
    p_pipeline = sub.add_parser(
        "pipeline",
        help="Run the CI pipeline in .deepci.yml",
        description=help_text.PIPELINE_DESCRIPTION,
        epilog=help_text.PIPELINE_EPILOG,
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_pipeline.add_argument("pipe_command", choices=["run", "trigger", "list", "status", "sync"], help="The CI/CD pipeline action to perform")
    p_pipeline.add_argument("id", nargs="?", help="The specific Pipeline Run ID") 
    p_pipeline.add_argument("--commit", help="Target a specific commit SHA for the pipeline run")
    p_pipeline.add_argument("--verbose", action="store_true", help="Enable verbose output for API requests")

    # ── studio ──────────────────────────────────────────────────────────
    p_studio = sub.add_parser(
        "studio",
        help="Open the visual Deep Studio dashboard",
        description="Open a local web page to browse, edit, stage, commit and merge. It listens on 127.0.0.1 only. The page\n"
                    "loads its editor, graph and icon libraries from public CDNs, so it needs internet access.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep studio\033[0m
     Open the Deep Studio dashboard on the default port (9000).

  \033[1;34m⚓️ deep studio --port 8080\033[0m
     Start the dashboard on port 8080.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_studio.add_argument("--port", type=int, default=9000, help="The network port to listen on (default: 9000)")

    # ── commit-graph ──────────────────────────────────────────────────
    p_cg = sub.add_parser(
        "commit-graph",
        help=argparse.SUPPRESS,
        description="Manage the binary commit graph index for accelerated history traversal.",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_cg.add_argument("cg_command", choices=["write", "verify", "clear"], help="The commit-graph operation to perform")

    p_doctor = sub.add_parser(
        "doctor",
        help="Run repository health checks",
        description="Audit the health of the local Deep repository and optionally fix common corruption or configuration issues.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep doctor\033[0m
     Run all diagnostic checks.

  \033[1;34m⚓️ deep doctor --fix\033[0m
     Attempt to automatically resolve any detected issues.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_doctor.add_argument("--fix", action="store_true", help="Attempt to automatically repair detected repository problems")

    # ── benchmark ────────────────────────────────────────────────────
    p_benchmark = sub.add_parser(
        "benchmark",
        help="Time everyday commands",
        description="Time everyday commands on a generated, temporary repository.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep benchmark\033[0m
     Time Deep with 1000 files and 20 further commits.

  \033[1;34m⚓️ deep benchmark --report\033[0m
     Also write the results to benchmark_report.json.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_benchmark.add_argument("--files", type=int, default=1000, help="Number of files (default: 1000)")
    p_benchmark.add_argument("--commits", type=int, default=20, help="Number of further commits (default: 20)")
    p_benchmark.add_argument("--report", action="store_true", help="Write the results to benchmark_report.json")

    # ── graph ────────────────────────────────────────────────────────
    p_graph = sub.add_parser(
        "graph",
        help="Visualize the commit graph",
        description="Renders a text-based ASCII visualization of the commit history graph, showing branch relationships and merge points.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep graph\033[0m
     Visualize history for the current branch.

  \033[1;34m⚓️ deep graph --all\033[0m
     Include all branches and tags in the visualization.

  \033[1;34m⚓️ deep graph -n 20\033[0m
     Limit the graph to the most recent 20 commits.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_graph.add_argument("--all", action="store_true", help="Include all references (branches and tags) in the graph")
    p_graph.add_argument("-n", "--max-count", type=int, default=100, help="Maximum number of commits to display in the graph (default: 100)")

    # ── audit ────────────────────────────────────────────────────────
    p_audit = sub.add_parser(
        "audit",
        help="Show the log of repository operations",
        description="Show which operations changed this repository. The log is a plain file in .deep: it helps to find\n"
                    "out what happened, but anyone who can write to the repository can change it.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep audit show\033[0m
     Show the last 50 operations.

  \033[1;34m⚓️ deep audit report\033[0m
     Show all operations as text.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_audit.add_argument("audit_command", choices=["show", "report"], nargs="?", default="show", help="The audit action to perform (default: show)")

    # ── verify ───────────────────────────────────────────────────────
    p_verify = sub.add_parser(
        "verify",
        help="Verify repository object integrity",
        description="Read objects back and compare them with their SHA-1 hashes.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep verify\033[0m
     Run a full integrity check on all reachable objects.

  \033[1;34m⚓️ deep verify --all\033[0m
     Verify every object in the database, including unreachable ones.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_verify.add_argument("--all", action="store_true", help="Verify all objects in the database, not only those in use")
    p_verify.add_argument("--verbose", action="store_true", help="Display detailed progress during the verification process")

    # ── fsck ─────────────────────────────────────────────────────────
    sub.add_parser(
        "fsck",
        help="Verify object connectivity and validity",
        description="Check the internal consistency and connectivity of the commit graph, tree structures, and data blobs.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep fsck\033[0m
     Check the repository for consistency.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )

    # ── repack ───────────────────────────────────────────────────────
    sub.add_parser(
        "repack",
        help="Pack objects into one compressed packfile",
        description="Pack all objects in use into one delta-compressed, verified packfile and remove the loose copies.",
        epilog="""\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep repack\033[0m
     Pack all objects in use.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )

    # ── sandbox ──────────────────────────────────────────────────────
    p_sandbox = sub.add_parser(
        "sandbox",
        help="Run a command with a clean environment and a time limit",
        description="Run a command without your environment variables (tokens, credentials) and stop it after a time limit.\n\n"
                    "This prevents accidents. It is not a security boundary: the command can still read and change\n"
                    "your files and use the network, so do not run code you do not trust.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep sandbox run "ls -R"\033[0m
     Run 'ls -R' with a clean environment.

  \033[1;34m⚓️ deep sandbox init\033[0m
     Create the sandbox directory.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_sandbox.add_argument("sandbox_command", choices=["run", "init"], help="The sandbox action to perform")
    p_sandbox.add_argument("cmd", nargs="?", help="The command to run, or the path of a Python script")
    p_sandbox.add_argument("--timeout", type=float, help="Stop the command after this many seconds")

    # ── rollback ─────────────────────────────────────────────────────
    p_rollback = sub.add_parser(
        "rollback",
        help="Undo the last commit or merge",
        description="Move the current branch back to where it was before the last commit, merge or other operation that\n"
                    "moved it, as recorded in the write-ahead log. Stops if uncommitted changes are in the way.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep rollback\033[0m
     Go back to before the last operation on this branch.

  \033[1;34m⚓️ deep rollback --verify\033[0m
     Check the log's signatures first.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_rollback.add_argument("commit", nargs="?", default=None, help="Go back to this commit instead")
    p_rollback.add_argument("--verify", action="store_true", help="Check the signatures in the write-ahead log first")

    # ── ai ──────────────────────────────────────────────────────────
    p_ai = sub.add_parser(
        "ai",
        help="Rule-based suggestions for messages, reviews and merges",
        description="Suggestions from fixed rules about paths, diffs and Python syntax trees.\n"
                    "No language model is involved and nothing leaves this machine.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep ai suggest\033[0m
     Suggest a commit message for the staged changes.

  \033[1;34m⚓️ deep ai review\033[0m
     Look for secrets, conflict markers, debugging code and syntax errors in the staged changes.

  \033[1;34m⚓️ deep ai predict-merge --source feature --branch main\033[0m
     Run the merge in memory and list the conflicts it would have.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_ai.add_argument("ai_command", choices=["suggest", "review", "branch-name", "predict-merge"], nargs="?",
                      default="suggest", help="What to suggest (default: suggest)")
    p_ai.add_argument("target", nargs="?", help="Description for branch-name, or target branch for predict-merge")
    p_ai.add_argument("--description", help="What the branch is for (branch-name)")
    p_ai.add_argument("--source", help="Branch to merge (predict-merge; default: HEAD)")
    p_ai.add_argument("--branch", help="Branch to merge into (predict-merge; default: main)")

    # ── ultra ────────────────────────────────────────────────────────
    sub.add_parser(
        "ultra",
        help="Garbage collection and indexing in one step",
        description="Collect garbage, pack all objects in use and rebuild the commit graph.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep ultra\033[0m
     Optimize the repository.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )

    # ── batch ────────────────────────────────────────────────────────
    p_batch = sub.add_parser(
        "batch",
        help="Run the Deep commands in a file",
        description="Run the Deep commands in a file, one per line, without the leading 'deep'. Lines that start with # are\n"
                    "skipped. The first command that fails ends the batch; earlier commands stay in effect.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep batch script.deep\033[0m
     Run the commands in 'script.deep'.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_batch.add_argument("script", help="The file with the commands")

    # ── search ───────────────────────────────────────────────────────
    p_search = sub.add_parser(
        "search",
        help="Search through repository history",
        description="Locate text patterns or regular expressions across the entire commit history and all tree objects.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep search "TODO"\033[0m
     Search for the literal string "TODO" in all historical versions.

  \033[1;34m⚓️ deep search "^fixed:"\033[0m
     Search using a regular expression.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_search.add_argument("query", help="The text string or regular expression to search for")

    # ── gc ───────────────────────────────────────────────────────────
    p_gc = sub.add_parser(
        "gc",
        help="Run repository garbage collection",
        description="Clean up unreachable objects and optimize the internal object database to reclaim storage space.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep gc\033[0m
     Execute garbage collection and database optimization.

  \033[1;34m⚓️ deep gc --dry-run\033[0m
     List objects that would be removed without deleting them.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_gc.add_argument("--dry-run", action="store_true", help="Display what would be cleaned up without making changes")
    p_gc.add_argument("-v", "--verbose", action="store_true", help="Display detailed information during the optimization process")
    p_gc.add_argument("--prune", type=int, default=3600, help="Only prune unreachable objects older than this (seconds). Default 1h.")
    
    # ── maintenance ──────────────────────────────────────────────────
    p_maint = sub.add_parser(
        "maintenance",
        help="Run repository maintenance tasks",
        description="Optimize the repository by repacking objects, updating indices, and pruning unreachable data.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep maintenance\033[0m
     Run scheduled maintenance tasks.

  \033[1;34m⚓️ deep maintenance --force\033[0m
     Force run all maintenance tasks immediately.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_maint.add_argument("--force", action="store_true", help="Force run maintenance even if recently completed")

    sub.add_parser("version", help="Show Deep version information")

    # ── debug-tree (Diagnostics) ────────────────────────────────────
    p_debug = sub.add_parser(
        "debug-tree",
        help=argparse.SUPPRESS,
        description="Forensic tool to inspect Deep tree objects.\n\nUses repr() to reveal hidden characters for debugging purposes.",
        epilog="""
\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep debug-tree <sha>\033[0m
     Reveal hidden characters in the specified tree or commit object.
""",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p_debug.add_argument("sha", nargs="?", help="The SHA-1 hash of the tree or commit object to inspect")

    # ── help ──────────────────────────────────────────────────────────
    p_help = sub.add_parser("help", help="Show this help message and exit")
    p_help.add_argument("subcommand", nargs="?", help="The command to show help for")

    # ── Plugins ─────────────────────────────────────────────────────
    try:
        from deep.core.repository import find_repo, DEEP_DIR # type: ignore[import]
        repo_root = find_repo()
        dg_dir = repo_root / DEEP_DIR
        from deep.plugins.plugin import PluginManager  # type: ignore[import]
        pm = PluginManager(dg_dir)
        if pm:
            pm.discover()
            for cmd_name, _ in pm.commands.items():
                p_plugin = sub.add_parser(cmd_name, help=f"Plugin command: {cmd_name}")
                p_plugin.add_argument("args", nargs=argparse.REMAINDER)
                
            setattr(parser, "plugin_manager", pm)
        else:
            setattr(parser, "plugin_manager", None)
    except Exception:
        setattr(parser, "plugin_manager", None)

    return parser


def _use_utf8_output() -> None:
    """Redirected output on Windows uses a legacy code page that lacks many characters."""
    for stream in (sys.stdout, sys.stderr):
        if (getattr(stream, "encoding", None) or "utf-8").lower().replace("-", "") != "utf8":
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
            except (AttributeError, ValueError):
                pass


def main(argv: list[str] | None = None) -> None:
    """Parse arguments and dispatch to the appropriate command."""
    _use_utf8_output()
    activate_guard()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        try:
            from rich.console import Console # type: ignore[import]
            from rich.panel import Panel # type: ignore[import]
            from deep.core.repository import find_repo # type: ignore[import]
            console = Console()
            console.print(Panel("[bold cyan]Deep[/bold cyan] — Distributed version control", expand=False))
            parser.print_help()
        except ImportError:
            parser.print_help()
        return 0

    # Dynamic import to keep startup fast.
    if args.command == "init":
        from deep.commands.init_cmd import run # type: ignore[import]
    elif args.command == "ls-remote":
        from deep.commands.ls_remote_cmd import run # type: ignore[import]
    elif args.command == "clone":
        from deep.commands.clone_cmd import run # type: ignore[import]
    elif args.command == "fetch":
        from deep.commands.fetch_cmd import run # type: ignore[import]
    elif args.command == "push":
        from deep.commands.push_cmd import run # type: ignore[import]
    elif args.command == "pull":
        from deep.commands.pull_cmd import run # type: ignore[import]
    elif args.command == "remote":
        from deep.commands.remote_cmd import run # type: ignore[import]
    elif args.command == "migrate":
        from deep.commands.migrate_cmd import run # type: ignore[import]
    elif args.command == "add":
        from deep.commands.add_cmd import run # type: ignore[import]
    elif args.command == "commit":
        from deep.commands.commit_cmd import run # type: ignore[import]
    elif args.command == "log":
        from deep.commands.log_cmd import run # type: ignore[import]
    elif args.command == "branch":
        from deep.commands.branch_cmd import run # type: ignore[import]
    elif args.command == "status":
        from deep.commands.status_cmd import run # type: ignore[import]
    elif args.command == "graph":
        from deep.commands.graph_cmd import run # type: ignore[import]
    elif args.command == "diff":
        from deep.commands.diff_cmd import run # type: ignore[import]
    elif args.command == "checkout":
        from deep.commands.checkout_cmd import run # type: ignore[import]
    elif args.command == "merge":
        from deep.commands.merge_cmd import run # type: ignore[import]
    elif args.command == "cherry-pick":
        from deep.commands.cherry_pick_cmd import run_cherry_pick as run # type: ignore[import]
    elif args.command == "revert":
        from deep.commands.cherry_pick_cmd import run_revert as run # type: ignore[import]
    elif args.command == "inspect-tree":
        from deep.commands.inspect_tree_cmd import run # type: ignore[import]
    elif args.command == "commit-graph":
        from deep.commands.commit_graph_cmd import run # type: ignore[import]
    elif args.command == "fsck":
        from deep.commands.fsck_cmd import run # type: ignore[import]
    elif args.command == "rm":
        from deep.commands.rm_cmd import run # type: ignore[import]
    elif args.command == "mv":
        from deep.commands.mv_cmd import run # type: ignore[import]
    elif args.command == "reset":
        from deep.commands.reset_cmd import run # type: ignore[import]
    elif args.command == "config":
        from deep.commands.config_cmd import run # type: ignore[import]
    elif args.command == "tag":
        from deep.commands.tag_cmd import run # type: ignore[import]
    elif args.command == "stash":
        from deep.commands.stash_cmd import run # type: ignore[import]
    elif args.command == "rebase":
        from deep.commands.rebase_cmd import run # type: ignore[import]
    elif args.command == "repack":
        from deep.commands.repack_cmd import run # type: ignore[import]
    elif args.command == "doctor":
        from deep.commands.doctor_cmd import run # type: ignore[import]
    elif args.command == "gc":
        from deep.commands.gc_cmd import run # type: ignore[import]
    elif args.command == "benchmark":
        from deep.commands.benchmark_cmd import run # type: ignore[import]
    elif args.command == "daemon":
        from deep.commands.daemon_cmd import run # type: ignore[import]
    elif args.command == "studio":
        from deep.commands.studio_cmd import run # type: ignore[import]
    elif args.command == "issue":
        from deep.commands.issue_cmd import run
    elif args.command == "pr":
        from deep.commands.pr_cmd import run
    elif args.command == "pipeline":
        from deep.commands.pipeline_cmd import run
    elif args.command == "p2p":
        from deep.commands.p2p_cmd import run
    elif args.command == "user":
        from deep.commands.user_cmd import run
    elif args.command == "auth":
        from deep.commands.auth_cmd import run
    elif args.command == "repo":
        from deep.commands.repo_cmd import run
    elif args.command == "sync":
        from deep.commands.sync_cmd import run
    elif args.command == "show":
        from deep.commands.show_cmd import run
    elif args.command == "blame":
        from deep.commands.blame_cmd import run
    elif args.command == "ls-tree":
        from deep.commands.ls_tree_cmd import run
    elif args.command == "search":
        from deep.commands.search_cmd import run
    elif args.command == "server":
        from deep.commands.server_cmd import run
    elif args.command == "mirror":
        from deep.commands.mirror_cmd import run
    elif args.command == "audit":
        from deep.commands.audit_cmd import run # type: ignore[import]
    elif args.command == "ultra":
        from deep.commands.ultra_cmd import run # type: ignore[import]
    elif args.command == "batch":
        from deep.commands.batch_cmd import run # type: ignore[import]
    elif args.command == "verify":
        from deep.commands.verify_cmd import run # type: ignore[import]
    elif args.command == "sandbox":
        from deep.commands.sandbox_cmd import run # type: ignore[import]
    elif args.command == "ai":
        from deep.commands.ai_cmd import run # type: ignore[import]
    elif args.command == "rollback":
        from deep.commands.rollback_cmd import run # type: ignore[import]
    elif args.command == "debug-tree":
        from deep.commands.debug_cmd import run_debug_tree as run # type: ignore[import]
    elif args.command == "version":
        print(f"Deep version {VERSION}")
        return
    elif args.command == "maintenance":
        from deep.commands.maintenance_cmd import run # type: ignore[import]
    elif args.command == "help":
        if args.subcommand:
            # We must find the subparser for this command
            # Since build_parser is a bit monolithic, we can just call build_parser() 
            # and search in its actions.
            found = False
            for action in parser._actions:
                if isinstance(action, argparse._SubParsersAction):
                    if args.subcommand in action.choices:
                        action.choices[args.subcommand].print_help()
                        found = True
                        break
            if not found:
                print(f"Deep: error: unknown command '{args.subcommand}'. Run 'deep help' for the list.", file=sys.stderr)
                raise DeepCLIException(1)
        else:
            try:
                from rich.console import Console # type: ignore[import]
                from rich.panel import Panel # type: ignore[import]
                Console().print(Panel("[bold cyan]Deep Help[/bold cyan]", expand=False))
                parser.print_help()
            except ImportError:
                parser.print_help()
        return
    else:
        # Plugin command check
        pm = getattr(parser, "plugin_manager", None)
        if pm and args.command in pm.commands:
            # Found a plugin command, skip built-in dispatch
            pass
        else:
            parser.print_help()
            raise DeepCLIException(1)

    from deep.core.repository import find_repo, DEEP_DIR # type: ignore[import]
    try:
        if args.command not in ("init", "clone", "version", "auth"):
            repo_root = find_repo()
            dg_dir = repo_root / DEEP_DIR
            
            from deep.storage.txlog import TransactionLog
            try:
                recovered = TransactionLog(dg_dir).recover(timeout=0.2)
                if recovered:
                    print(f"Deep: recovered {recovered} interrupted operation(s).", file=sys.stderr)
            except TimeoutError:
                pass  # not interrupted: another process is running it right now
    except FileNotFoundError:
        pass 

    # Run plugin command if registered
    pm = getattr(parser, "plugin_manager", None)
    if pm and args.command in pm.commands:
        handler = pm.commands[args.command]
        plugin_args = getattr(args, "args", [])
        handler(plugin_args)
        return


    try:
        run(args)
        sys.stdout.flush()
    except (DeepError, ValueError) as e:
        if os.environ.get("DEEP_DEBUG"):
            raise
        print(f"Deep: error: {e}", file=sys.stderr)
        raise DeepCLIException(1)
    except DeepCLIException:
        raise
    except Exception as e:
        if isinstance(e, OSError) and _reader_left(e):
            # "deep log | head": nobody reads the rest. Not an error.
            os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
            return
        # Don't silence unexpected exceptions in dev mode if requested,
        # but for CLI users, show a clean internal error.
        if os.environ.get("DEEP_DEBUG"):
            raise
        print(f"Deep: internal error: {e}", file=sys.stderr)
        raise DeepCLIException(1)
        
    # --- Background Auto-Maintenance Hook ---
    # Triggered after some commands if enough time has passed.
    # Commands that frequently modify the repo are good candidates.
    if args.command in ("commit", "push", "pull", "merge", "cherry-pick", "revert", "add"):
        try:
            from deep.core.repository import find_repo # type: ignore[import]
            from deep.core.maintenance import run_maintenance # type: ignore[import]
            repo_root = find_repo()
            run_maintenance(repo_root, quiet=True)
        except Exception:
            pass # Never let maintenance failure crash a successful command


if __name__ == "__main__":
    main()
