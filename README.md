<p align="center">
  <img src="assets/logo.PNG" width="100%" alt="Deep VCS Logo">
</p>
<p align="center">
  <strong>A Python version control system with its own storage engine and Git remote interoperability.</strong><br>
  Local repositories · Write-ahead logging · Packfiles and delta compression · LAN peer discovery
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License"></a>
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/python-3.9+-3776AB.svg?logo=python&logoColor=white" alt="Python 3.9+"></a>
  <a href="CONTRIBUTING.md"><img src="https://img.shields.io/badge/PRs-welcome-ff69b4.svg" alt="PRs Welcome"></a>
</p>

---

## What Deep explores

Deep implements version control from the storage layer up: content-addressed objects, an index and commit graph, then commands for working with history and transports for sharing it. Local repositories can be created and used without a server. The CLI implements Git remote operations without calling `git` or `libgit2`; installing from the Git repository URL below still requires Git for the package download. Python package dependencies are listed in [`pyproject.toml`](pyproject.toml).

The goal is to make the engineering behind a VCS inspectable. Start with the local workflow below, then follow the architecture and internals to see how object storage, recovery and sync are implemented.

---

## Start here: one commit, one interrupted write

1. Follow the [quickstart](#quickstart) in a throwaway directory to create a repository and inspect a commit.
2. Then, from an installed source checkout, run `python -m pytest -q tests/storage/test_index_crash.py` to inspect the checked-in recovery scenarios. [Read the tests](tests/storage/test_index_crash.py) alongside the [architecture notes](docs/architecture.md).
3. Trace what belongs in the object store, the index and the write-ahead log. The recovery tests document particular interruption scenarios; they are not a guarantee against all data loss.

For an interoperability discussion, see the [Git transport tests](tests/network/test_git_protocol.py) and the [test that checks CLI independence from system Git](tests/e2e_cli/test_no_git_usage.py).

## Feature Grid

| Category | Capability | Implementation |
|---|---|---|
| **Storage** | Interrupted-write recovery | The write-ahead log records transaction steps so Deep can recover supported operations after a process interruption. |
| **Storage** | Content-Addressable Object Store | Blobs, Trees, Commits, Tags stored as `<type> <size>\0<content>`. SHA-1 addressed, zlib compressed, Level-2 fan-out. |
| **Storage** | Delta compression | Rabin-Karp rolling hash identifies shared blocks. Packfiles can store deltas against a base object. |
| **Storage** | Content-Defined Chunking | Large files split at content-dependent boundaries (FastCDC-style). Matching chunks can be reused when chunk boundaries align. |
| **Network** | Native P2P sync | `deep p2p discover` finds peers via UDP multicast. Discovery uses HMAC-signed beacons on the local network. |
| **Network** | Smart Protocol | Upload-pack and receive-pack over SSH and HTTPS, with support for `multi_ack_detailed`, `side-band-64k` and thin packs. |
| **Platform** | Embedded PR/Issue/CI | Pull requests, issues and pipeline definitions are stored as JSON in `.deep/platform/`. |
| **CLI** | Rule-based developer helpers | `deep ai suggest`, `deep ai review` and `deep ai predict-merge` use diffs, AST analysis and heuristics; they are not a substitute for review. |
| **Security** | Cryptographic signing | HMAC-SHA256 commit signing, Merkle audit chains, encrypted keyring, key rotation and revocation. |
| **Security** | Sandboxed execution | Pipeline and batch commands use subprocess restrictions. Treat repositories, scripts and plugins as trusted input; this is not a guarantee of containment. |
| **DX** | 55+ CLI commands | From `deep init` to `deep ultra`. Categorized help, ANSI colored output, `argparse`-based discoverability. |
| **DX** | Deep Studio | `deep studio` launches a local web dashboard: DAG visualization, file editor, PR management, real-time status. |
| **DX** | Plugin system | Drop a `.py` file into `.deep/plugins/` — it becomes a first-class CLI subcommand. |

---

## Quickstart

```bash
# Install the CLI with pipx
pipx install git+https://github.com/GalHillel/Deep.git
```

```bash
# Create a repository
mkdir my-project && cd my-project
deep init
```

```bash
# Stage, commit, inspect
echo "hello" > README.md
deep add .
deep commit -m "first commit"
deep log --oneline
```

For system-wide installation options and contributor setup, see [docs/INSTALL.md](docs/INSTALL.md).

## Tests and scope

After setting up a development virtual environment:

```bash
python -m pip install -e . pytest pytest-xdist
python -m pytest -n auto tests/ -q
```

The suite is split into CLI, storage, networking and core tests. The write-ahead log addresses interrupted operations; it is not a substitute for backups or a guarantee against filesystem failure. Peer discovery uses LAN multicast, so availability depends on the network. Git remote interoperability is not a claim of feature-for-feature Git compatibility.

---

## Architecture (30-second version)

```
CLI (main.py)  ──→  Commands (*_cmd.py)  ──→  Core Engine (core/)
                                                    │
                                        ┌───────────┼───────────┐
                                    Storage/     Network/     Platform/
                                    objects.py   daemon.py    pr.py
                                    txlog.py     p2p.py       pipeline.py
                                    pack.py      smart_protocol.py
                                    index.py     transport.py
```

**Hard rule:** Commands → Core → Storage. Never skip a layer. Every layer is independently testable.

For the storage formats and recovery design, see [Deep Internals](docs/INTERNALS.md).

---

## Project Layout

```
src/deep/
├── cli/main.py           # 55+ subcommands, single-file argparse dispatcher
├── commands/             # One file per command (*_cmd.py → run(args))
├── core/                 # Business logic: merge, diff, refs, status, graph, stash, gc
│   ├── security.py       # HMAC signing, Merkle chains, sandbox, key management
│   ├── hooks.py          # pre-commit, pre-push, post-merge hook system
│   └── config.py         # INI-based config: local (.deep/config) + global (~/.deepconfig)
├── storage/              # CAS objects, WAL, packfiles, delta compression, index
│   ├── objects.py        # Blob/Tree/Commit/Tag + read/write pipeline + LRU cache
│   ├── txlog.py          # Write-Ahead Log with HMAC-signed entries
│   ├── pack.py           # PACK/DIDX packfile format (delta-compressed)
│   ├── chunking.py       # Content-Defined Chunking (FastCDC-style)
│   └── transaction.py    # transaction manager with lock hierarchy
├── network/              # P2P, daemon, smart protocol, SSH/HTTPS transport
│   ├── p2p.py            # UDP multicast discovery, signed beacons, rate limiting
│   └── smart_protocol.py # upload-pack/receive-pack implementation
├── ai/                   # Rule-based AI: commit messages, code review, refactoring
│   ├── assistant.py      # AST-aware commit message generator, quality analyzer
│   ├── analyzer.py       # Diff semantics, secret scanning, complexity scoring
│   └── refactor.py       # Heuristic auto-refactoring engine
├── plugins/              # Runtime plugin discovery (.deep/plugins/*.py)
├── server/               # Platform HTTP API
└── web/                  # Deep Studio dashboard (HTML/JS SPA)
    ├── dashboard.py      # ThreadingHTTPServer with REST API
    └── services.py       # Service layer: status, graph, diff, PR, issue management
```

---

## Documentation

| Document | What it covers |
|---|---|
| [**Installation**](docs/INSTALL.md) | pipx, pip, editable installs, contributor setup |
| [**User Guide**](docs/USER_GUIDE.md) | Day-to-day workflows: branching, merging, syncing, stashing, undoing |
| [**CLI Reference**](docs/CLI_REFERENCE.md) | All 55+ commands grouped by category with flags and examples |
| [**Architecture**](#architecture-30-second-version) | How the CLI, core, storage and networking layers fit together |
| [**Internals**](docs/INTERNALS.md) | Byte-level object format, delta encoding, packfile structure, P2P gossip |
| [**Deep Studio**](docs/STUDIO.md) | Visual dashboard: DAG visualization, file editor, PR/Issue management |
| [**AI Features**](docs/AI_FEATURES.md) | Smart commit messages, code review, merge prediction, refactoring |
| [**Contributing**](CONTRIBUTING.md) | Setup, architecture rules, PR checklist, commit conventions |

---

## License

MIT. See [LICENSE](LICENSE).

<p align="center">
  <sub>Built by <a href="https://github.com/GalHillel">@GalHillel</a></sub>
</p>
