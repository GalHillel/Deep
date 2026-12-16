# Troubleshooting

With the environment variable `DEEP_DEBUG=1`, Deep shows tracebacks and log
messages. `DEEP_TRACE_PACKET=1` shows the conversation with a server.

| Message or symptom | What to do |
|---|---|
| `deep: command not found` | Run `pipx ensurepath` and open a new terminal, or use `python -m deep`. |
| `Not a Deep repository` | You are outside a project, or it is a Git repository. See [Migrating from Git](migrating-from-git.md). |
| `recovered 1 interrupted operation(s)` | A command was killed earlier and has now been completed or undone. Check with `deep status`. |
| Another process holds a lock | Wait for the other `deep` command or Studio. A lock left by a crashed process is removed by itself. |
| `would be overwritten` | Commit or `deep stash` your changes, then repeat. Nothing was changed. |
| Every line of a file is modified after editing it on Windows | The editor changed line endings. Deep does not convert them. Set the editor to LF. |
| Push is rejected | Someone else pushed. `deep pull`, then push again. |
| Authentication failed, HTTPS | Set `GH_TOKEN` to a token that may write to the repository. |
| Permission denied, SSH | Test with `ssh -T git@github.com`. Deep uses the same keys. |
| `SSL: CERTIFICATE_VERIFY_FAILED` on macOS | Run `Install Certificates.command` from the Python folder in Applications. |
| `p2p discover` finds nobody | Both sides need the same signing key and a network that allows UDP multicast. Many Wi-Fi networks do not. |
| `GUARD: refused to run ...` | A pipeline tries to start another version control program. Deep does not do that; use the `deep` command. |
| A repository made before 0.9 shows large files as modified | Those versions gave files over 128 KB an ID of their own. `deep commit -a` stores them again in the standard way. The old commits stay readable here, but cannot be cloned or pushed. |
| Studio opens without styles or editor | It loads them from a CDN and needs internet access. |

## A damaged repository

1. Copy the project directory, `.deep` included. Work on the copy.
2. `deep fsck` lists what is wrong.
3. `deep doctor --fix` moves damaged objects to `.deep/quarantine` and rebuilds the
   index. It does not invent missing data.
4. If a remote has the history, `deep fetch` brings back missing objects.
   Otherwise clone again and copy your working files over.

If Deep caused the damage, please [open an issue](https://github.com/GalHillel/Deep/issues)
with the output of `deep fsck`.
