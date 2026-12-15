"""
deep.cli.help_text
~~~~~~~~~~~~~~~~~~
Longer help texts. They are apart from the commands so that building the
parser does not import every command.
"""

PR_DESCRIPTION = """Pull requests with reviews and discussions.

They are kept in this repository and work offline. 'deep pr sync' opens them on GitHub as well.
"""

PR_EPILOG = """\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep pr create\033[0m
     Open a new Pull Request interactively in the current repository.

  \033[1;34m⚓️ deep pr list\033[0m
     Display all local pull requests with status and details.

  \033[1;34m⚓️ deep pr show 5\033[0m
     Show PR #5 summary, discussion threads, and merge readiness.

  \033[1;34m⚓️ deep pr review 5\033[0m
     Review PR #5: approve it, request changes or comment.

  \033[1;34m⚓️ deep pr review 5 --state approved --comment "Looks good"\033[0m
     The same without questions.

  \033[1;34m⚓️ deep pr merge 5\033[0m
     Verify rules and perform a local merge of PR #5 into the base branch.
"""

ISSUE_DESCRIPTION = """Bugs and tasks, kept in this repository.

They work offline. 'deep issue sync' exchanges them with GitHub.
"""

ISSUE_EPILOG = """\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep issue create\033[0m
     Record a bug or task; asks for the details.

  \033[1;34m⚓️ deep issue list\033[0m
     List the issues.

  \033[1;34m⚓️ deep issue show 12\033[0m
     Show issue 12 with its description and events.

  \033[1;34m⚓️ deep issue sync\033[0m
     Exchange issues with the GitHub remote (needs GH_TOKEN).

  \033[1;34m⚓️ deep issue close 12\033[0m
     Close issue 12.
"""

PIPELINE_DESCRIPTION = """Run the jobs in .deepci.yml on this computer.

The commands run with your permissions, like any build script.
"""

PIPELINE_EPILOG = """\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep pipeline list\033[0m
     List the runs with status and duration.

  \033[1;34m⚓️ deep pipeline trigger\033[0m
     Run the pipeline for the current commit.

  \033[1;34m⚓️ deep pipeline status 5\033[0m
     Show run 5 with the output of its jobs.

  \033[1;34m⚓️ deep pipeline sync\033[0m
     Fetch the results of GitHub Actions runs (needs GH_TOKEN).
"""

P2P_DESCRIPTION = """Find Deep repositories on the local network and exchange branches with them (experimental).
Peers must share a signing key.
"""

P2P_EPILOG = """\033[1mEXAMPLES:\033[0m

  \033[1;34m⚓️ deep p2p start\033[0m
     Announce this repository on the network and serve it.

  \033[1;34m⚓️ deep p2p list\033[0m
     List the peers on this network.

  \033[1;34m⚓️ deep p2p sync\033[0m
     Fast-forward branches from all peers.

  \033[1;34m⚓️ deep p2p sync --peer 10.0.0.5:9001\033[0m
     Use a known address instead of looking for peers.

Peers are only believed if their announcements are signed with a key that is in
this repository's keyring (.deep/keys/keyring.json). 'deep p2p start' listens on
all network interfaces; 'deep repo permit' sets what others may do.
"""
