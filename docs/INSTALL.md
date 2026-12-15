# Installing Deep

Deep needs Python 3.9 or newer (`python --version`). It has two small
dependencies, `rich` and `PyYAML`, and no compiled code of its own. A `git`
program is not needed. `ssh` is needed for SSH remotes only; Windows 10 and
later, macOS and most Linux distributions include it.

## With pipx (recommended)

[pipx](https://pipx.pypa.io) gives Deep an environment of its own and puts the
`deep` command on your PATH.

```console
python -m pip install --user pipx
python -m pipx ensurepath        # then open a new terminal
pipx install deep-vcs
deep version
```

| | |
|---|---|
| Update | `pipx upgrade deep-vcs` |
| Remove | `pipx uninstall deep-vcs` |
| A specific version | `pipx install deep-vcs==0.9.0` |
| The development version | `pipx install git+https://github.com/GalHillel/Deep.git` |

`uv tool install deep-vcs` does the same if you use [uv](https://docs.astral.sh/uv/).

## With pip

```console
python -m pip install deep-vcs
```

If `deep` is not found afterwards, the directory for Python scripts is not on
your PATH. `python -m deep` works in any case.

## Optional: Python support in Deep Studio

Completion, go-to-definition and formatting of Python files in the web editor
need two more packages:

```console
pipx install "deep-vcs[studio]"
```

## From source

See [CONTRIBUTING](../CONTRIBUTING.md#setup).
