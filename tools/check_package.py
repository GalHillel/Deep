"""Checks what is in the built packages: the program, its license and nothing else.

    python tools/check_package.py dist/*
"""
import re
import sys
import tarfile
import zipfile

PROGRAM = r"deep/(\w+/)*\w+\.py|deep/web/static/(app\.js|index\.html)"
WHEEL = re.compile(rf"({PROGRAM}|deep_vcs-[\w.]+\.dist-info/(licenses/LICENSE|METADATA|WHEEL|entry_points\.txt|top_level\.txt|RECORD))$")
SDIST = re.compile(rf"deep_vcs-[\w.]+/(src/({PROGRAM}|deep_vcs\.egg-info/[\w-]+(\.txt)?)|LICENSE|README\.md|CHANGELOG\.md|SECURITY\.md"
                   r"|MANIFEST\.in|PKG-INFO|pyproject\.toml|setup\.cfg)$")

problems, checked = [], 0
for path in sys.argv[1:]:
    if path.endswith(".whl"):
        names, allowed = zipfile.ZipFile(path).namelist(), WHEEL
    elif path.endswith(".tar.gz"):
        names, allowed = [m.name for m in tarfile.open(path).getmembers() if not m.isdir()], SDIST
    else:
        continue
    checked += 1
    problems += [f"{path}: {name}" for name in names if not allowed.match(name)]
    if not any(name.endswith("LICENSE") for name in names):
        problems.append(f"{path}: no license")
if problems or checked != 2:
    sys.exit("Unexpected contents, or not one wheel and one sdist:\n" + "\n".join(problems))
print("The wheel and the sdist hold only the program, its documentation and its license.")
