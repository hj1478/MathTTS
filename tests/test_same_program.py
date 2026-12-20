import shutil
import subprocess
import sys

import pytest

from scripts import same_program

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

BEFORE = '''#!/usr/bin/env python3
"""What the module is for."""
import sys  # the only import

LIMIT = 3  # tried 5: too slow


class Box:
    """A box."""


def area(w, h):
    """Width times height."""
    # nothing clever
    return w * h
'''

AFTER = '''#!/usr/bin/env python3
import sys

LIMIT = 3


class Box:
    pass


def area(w, h):
    return w * h
'''


def problem(before, after, path="x.py"):
    return same_program.compare(path, before, after)[0]


def test_taking_out_comments_and_docstrings_leaves_the_same_program():
    assert problem(BEFORE, AFTER) is None


def test_the_characters_of_comments_and_docstrings_are_counted_without_the_first_line():
    _, before, after = same_program.compare("x.py", BEFORE, AFTER)
    said = ['"""What the module is for."""', "# the only import", "# tried 5: too slow", '"""A box."""',
            '"""Width times height."""', "# nothing clever"]
    assert (before, after) == (sum(map(len, said)), 0)


@pytest.mark.parametrize("old, new", [
    ("LIMIT = 3", "LIMIT = 4"),
    ("return w * h", "return h * w"),
    ("import sys", "import os"),
    ("def area(w, h):", "def area(w, h=1):"),
    ("    pass\n", "    pass\n    size = 1\n"),
])
def test_any_change_to_the_code_is_a_different_program(old, new):
    assert old in AFTER
    assert problem(BEFORE, AFTER.replace(old, new)) == "the syntax tree changed"


def test_a_string_that_is_not_a_docstring_may_not_go():
    before = 'def f():\n    x = 1\n    "kept by the tree"\n    return x\n'
    assert problem(before, before.replace('    "kept by the tree"\n', "")) == "the syntax tree changed"


def test_a_help_text_must_stay_byte_for_byte():
    before = '"""usage: tool FILE"""\nimport argparse\nargparse.ArgumentParser(description=__doc__)\n'
    assert problem(before, before) is None
    assert problem(before, before.replace("FILE", "PATH")) == "reads __doc__, and its module docstring changed"
    assert problem(before, before.split("\n", 1)[1]) == "reads __doc__, and its module docstring changed"


def test_a_module_docstring_nothing_reads_may_change():
    assert problem('"""About."""\nx = 1\n', '"""Something else."""\nx = 1\n') is None


def test_the_first_line_that_makes_a_file_runnable_must_stay():
    assert problem(BEFORE, AFTER.split("\n", 1)[1]) == "the #! line changed"


def test_a_file_that_is_gone_is_not_the_same_program():
    assert problem(BEFORE, None) == "gone"


def test_a_file_that_no_longer_parses_is_reported_by_the_parser():
    with pytest.raises(SyntaxError):
        same_program.compare("x.py", BEFORE, "def area(:\n")


@needs_node
def test_javascript_comments_may_go_and_code_may_not():
    before = "#!/usr/bin/env node\n/** header */\nconst RATE = /a+/g; // why\nfunction f(x) { return x + 1; }\n"
    after = "#!/usr/bin/env node\nconst RATE = /a+/g;\nfunction f(x) { return x + 1; }\n"
    assert same_program.compare("x.js", before, after) == (None, len("/** header */") + len("// why"), 0)
    assert problem(before, after.replace("/a+/g", "/a+/"), "x.js") == "the syntax tree changed"
    assert problem(before, after.replace("x + 1", "x + 2"), "x.js") == "the syntax tree changed"
    assert problem(before, after.split("\n", 1)[1], "x.js") == "the #! line changed"


def _git(repo, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=repo, check=True,
                   capture_output=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text(BEFORE, encoding="utf-8")
    (tmp_path / "pkg" / "b.py").write_text("x = 1  # one\n", encoding="utf-8")
    (tmp_path / "NOTES.md").write_text("notes\n", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "first")
    monkeypatch.setattr(same_program, "ROOT", tmp_path)
    return tmp_path


def _run(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["same_program.py", *argv])
    with pytest.raises(SystemExit) as stop:
        same_program.main()
    return stop.value.code, capsys.readouterr().out


def test_a_working_tree_with_only_comments_gone_passes_and_lists_what_else_changed(repo, monkeypatch, capsys):
    (repo / "pkg" / "a.py").write_text(AFTER, encoding="utf-8")
    (repo / "pkg" / "c.py").write_text("y = 2\n", encoding="utf-8")
    (repo / "NOTES.md").write_text("notes, and more\n", encoding="utf-8")
    code, out = _run(monkeypatch, capsys, "HEAD")
    lines = out.splitlines()
    assert code == 0
    assert lines[0].split()[:2] == ["same", "pkg/a.py"]
    assert "new       pkg/c.py" in lines and "not code  NOTES.md" in lines
    assert lines[-1].startswith("1 file(s) of code changed, 0 not the same program;")
    assert lines[-1].endswith("1 new file(s)")


def test_a_code_change_or_a_deleted_file_fails_between_two_commits(repo, monkeypatch, capsys):
    (repo / "pkg" / "a.py").write_text(AFTER.replace("w * h", "w + h"), encoding="utf-8")
    (repo / "pkg" / "b.py").unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "second")
    code, out = _run(monkeypatch, capsys, "HEAD~1", "HEAD")
    assert code == 1
    assert "DIFFERENT pkg/a.py" in out and "the syntax tree changed" in out
    assert "DIFFERENT pkg/b.py" in out and "gone" in out
    assert "2 not the same program" in out
