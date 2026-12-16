"""Judges the records of ``scenario.py``: which programs, modules and libraries were used."""
import ast
import re
import sys
from collections import Counter
from pathlib import Path

FORBIDDEN_PROGRAM = re.compile(r"^(git|gix|hg|svn|jj|bzr|fossil)([-.].*)?$")
FORBIDDEN_MODULE = re.compile(r"^(git|gitdb|dulwich|pygit2|_pygit2|jgit|mercurial|hgext|breezy)(\.|$)")
#: The programs that the scenario itself or the user's own hooks and pipelines start.
EXPECTED = {"deep", "python3.13", "python3", "python", "ssh", "sh", "dash", "touch", "find", "dpkg", "awk", "mawk", "grep",
            "ldconfig", "env", "true", "uname", "dpkg-query", "post-commit"}

programs, refused = Counter(), []
for line in Path(sys.argv[1]).read_text(errors="replace").splitlines():
    match = re.search(r'execve(?:at)?\((?:\w+, )?"([^"]+)", \[(.*?)\]', line)
    if match and not line.rstrip().endswith("(No such file or directory)"):
        programs[match.group(1).rsplit("/", 1)[-1]] += 1
modules, libraries, launches = Counter(), Counter(), Counter()
for line in Path(sys.argv[2]).read_text(encoding="utf-8").splitlines():
    kind, _, value = line.partition("\t")
    if kind == "module":
        modules[ast.literal_eval(value).partition(".")[0]] += 1
    elif kind == "library":
        libraries[value] += 1
    elif kind == "process":
        launches[value.split(",")[0].strip("([")] += 1
        if re.search(r"""['" ]git status""", value):
            refused.append(value)

print("Programs started, seen by strace:", dict(programs.most_common()))
print("Programs started, seen by Python:", dict(launches.most_common()))
print("Libraries loaded through ctypes:", dict(libraries) or "none")
print(f"Python modules imported: {len(modules)} top-level names")
third_party = sorted(m for m in modules if m and m not in sys.stdlib_module_names and not m.startswith("_"))
print("Not in the standard library:", ", ".join(third_party))
bad = [p for p in programs if FORBIDDEN_PROGRAM.match(p)] + [m for m in modules if FORBIDDEN_MODULE.match(m)]
bad += [lib for lib in libraries if "git" in lib.lower()]
unknown = set(programs) - EXPECTED
if bad or unknown or not programs or not modules:
    sys.exit(f"FAILED. Version control programs or libraries: {bad}. Unexpected programs: {sorted(unknown)}")
print(f"Attempts to run git that the guard refused (made on purpose): {len(refused)}")
print("PASSED: nothing that was started or loaded is another version control system.")
