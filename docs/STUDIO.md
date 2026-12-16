# Deep Studio

A web interface for the repository in the current directory.

```console
deep studio                # http://127.0.0.1:9000
deep studio --port 8080
```

You can browse and edit files, stage and commit, look at the commit graph and
diffs, create, switch and merge branches, stash, and work with local pull
requests and issues. It follows the same rules as the command line: switching a
branch, for instance, stops if it would overwrite unsaved changes.

| | |
|---|---|
| ![The working tree: staged and unstaged files, and the diff of each](media/studio-changes.webp) | ![The commit graph with the details of one commit](media/studio-commit.webp) |
| **Changes.** Stage or unstage single files and commit. | **Commit graph.** Zoom with the wheel, click a commit for its author, message and files. |
| ![File explorer, editor and outline](media/studio-editor.webp) | ![A pull request with a discussion](media/studio-pull-request.webp) |
| **Code.** Edit files; changed ones are marked. | **Pull requests and issues.** Stored in `.deep`, on your machine only. |

Good to know:

- It needs **internet access**, because the editor, the graph component and the
  styles come from a CDN. Your data is not sent there.
- It accepts connections **from this computer only** and rejects requests that come
  from other web sites. There is no login: every program that runs as you can use
  it. See [SECURITY](../SECURITY.md).
- It edits text files of up to 2 MB and keeps their line endings.
- Completion, definitions and formatting for Python need
  the [`studio` extra](INSTALL.md#optional-python-support-in-deep-studio).

## How it is built

`web/dashboard.py` routes requests, `web/services.py` implements them on top of
`core/`, and `web/static/` contains the page. The API returns JSON. It serves the
page, is not meant for other programs, and may change in any release.
