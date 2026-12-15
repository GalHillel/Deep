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
pipx install https://github.com/GalHillel/Deep/releases/download/v0.9.0/deep_vcs-0.9.0-py3-none-any.whl
deep version
```

| | |
|---|---|
| Update | `pipx install --force` with the address of the newer wheel |
| Remove | `pipx uninstall deep-vcs` |
| The development version | `pipx install git+https://github.com/GalHillel/Deep.git` |

The address is that of the wheel in the
[latest release](https://github.com/GalHillel/Deep/releases/latest), where
`SHA256SUMS` lists its checksum. `uv tool install` with the same address does the
same if you use [uv](https://docs.astral.sh/uv/). Once the package is listed on
[PyPI](https://pypi.org/project/deep-vcs/), `pipx install deep-vcs` is enough.

## With pip

```console
python -m pip install https://github.com/GalHillel/Deep/releases/download/v0.9.0/deep_vcs-0.9.0-py3-none-any.whl
```

If `deep` is not found afterwards, the directory for Python scripts is not on
your PATH. `python -m deep` works in any case.

## Optional: Python support in Deep Studio

Completion, go-to-definition and formatting of Python files in the web editor
need two more packages:

```console
pipx install "deep-vcs[studio] @ https://github.com/GalHillel/Deep/releases/download/v0.9.0/deep_vcs-0.9.0-py3-none-any.whl"
```

## From source

See [CONTRIBUTING](../CONTRIBUTING.md#setup).
