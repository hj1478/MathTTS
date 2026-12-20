#!/usr/bin/env python3
"""Show that two versions of the repo are the same program: only comments and docstrings differ.

    python scripts/same_program.py BASE [HEAD]      # git revisions; without HEAD, the working tree

Python: the two syntax trees are equal once docstrings are set aside. A file
that reads __doc__ (its --help text) must keep its module docstring byte for
byte. JavaScript: the two syntax trees from the parser inside Node (acorn) are
equal; comments are not part of them. In both, a "#!" first line must stay.

Prints one line per changed .py and .js file with the characters of comments
and docstrings before and after, then the files that are new and the other
files that changed. Exits 1 if a file that was there before is a different
program or is gone.
"""
import argparse
import ast
import io
import json
import subprocess
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CODE = (".py", ".js")

JS_TREE = r"""
const acorn = require('internal/deps/acorn/acorn/dist/acorn');
const bare = (n) => {
  if (Array.isArray(n)) return n.map(bare);
  if (n === null || typeof n !== 'object') return n;
  const out = {};
  for (const k of Object.keys(n)) if (k !== 'start' && k !== 'end') out[k] = bare(n[k]);
  return out;
};
let src = '';
process.stdin.setEncoding('utf8').on('data', (d) => { src += d; }).on('end', () => {
  const comments = [];
  let tree;
  for (const sourceType of ['script', 'module']) {
    try {
      comments.length = 0;
      tree = acorn.parse(src, { ecmaVersion: 'latest', sourceType, allowHashBang: true, onComment: comments });
      break;
    } catch (err) {
      if (sourceType === 'module') throw err;
    }
  }
  process.stdout.write(JSON.stringify({
    tree: JSON.stringify(bare(tree)),
    comment_chars: comments.filter((c) => !(c.start === 0 && src.startsWith('#!')))
      .reduce((n, c) => n + c.end - c.start, 0),
  }));
});
"""


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def source(rev, path):
    if rev is None:
        p = ROOT / path
        return p.read_text(encoding="utf-8") if p.exists() else None
    done = subprocess.run(["git", "show", f"{rev}:{path}"], cwd=ROOT, capture_output=True)
    return done.stdout.decode("utf-8") if done.returncode == 0 else None


def hashbang(src):
    first = src.split("\n", 1)[0]
    return first if first.startswith("#!") else None


def python_program(src):
    tree = ast.parse(src)
    module_doc, chars = None, 0
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = node.body
        if (body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            chars += len(ast.get_source_segment(src, body[0]) or "")
            if isinstance(node, ast.Module):
                module_doc = body[0].value.value
            del body[0]
        if not body:
            body.append(ast.Pass())
    reads_doc = any((isinstance(n, ast.Name) and n.id == "__doc__")
                    or (isinstance(n, ast.Attribute) and n.attr == "__doc__") for n in ast.walk(tree))
    chars += sum(len(t.string) for t in tokenize.generate_tokens(io.StringIO(src).readline)
                 if t.type == tokenize.COMMENT and not (t.start[0] == 1 and t.string.startswith("#!")))
    return ast.dump(tree), module_doc, reads_doc, chars


def js_program(src):
    done = subprocess.run(["node", "--expose-internals", "-e", JS_TREE], input=src, capture_output=True,
                          text=True, encoding="utf-8")
    if done.returncode != 0:
        raise SyntaxError(done.stderr.strip().splitlines()[-1] if done.stderr.strip() else "node failed")
    got = json.loads(done.stdout)
    return got["tree"], got["comment_chars"]


def compare(path, before, after):
    if after is None:
        return "gone", 0, 0
    if path.endswith(".py"):
        tree_a, doc_a, reads_a, chars_a = python_program(before)
        tree_b, doc_b, reads_b, chars_b = python_program(after)
        if tree_a == tree_b and (reads_a or reads_b) and doc_a != doc_b:
            return "reads __doc__, and its module docstring changed", chars_a, chars_b
    else:
        tree_a, chars_a = js_program(before)
        tree_b, chars_b = js_program(after)
    if tree_a != tree_b:
        return "the syntax tree changed", chars_a, chars_b
    if hashbang(before) != hashbang(after):
        return "the #! line changed", chars_a, chars_b
    return None, chars_a, chars_b


def changed_files(base, head):
    span = [base, head] if head else [base]
    paths = git("diff", "--name-only", *span).splitlines()
    if not head:
        paths += git("ls-files", "--others", "--exclude-standard").splitlines()
    return sorted(p for p in set(paths) if "node_modules/" not in p)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("base", help="the git revision to compare against")
    ap.add_argument("head", nargs="?", help="a second git revision (default: the working tree)")
    a = ap.parse_args()
    paths = changed_files(a.base, a.head)
    code = [p for p in paths if p.endswith(CODE)]
    new = [p for p in code if source(a.base, p) is None]
    bad = total_a = total_b = 0
    for path in code:
        if path in new:
            continue
        try:
            problem, chars_a, chars_b = compare(path, source(a.base, path), source(a.head, path))
        except SyntaxError as e:
            problem, chars_a, chars_b = f"does not parse: {e}", 0, 0
        total_a, total_b = total_a + chars_a, total_b + chars_b
        bad += problem is not None
        print(f"{'DIFFERENT' if problem else 'same':<9} {path:<40} comments {chars_a:>6} -> {chars_b:>6}"
              + (f"   {problem}" if problem else ""))
    for path in new:
        print(f"{'new':<9} {path}")
    for path in paths:
        if not path.endswith(CODE):
            print(f"{'not code':<9} {path}")
    print(f"{len(code) - len(new)} file(s) of code changed, {bad} not the same program; "
          f"comment and docstring characters {total_a:,} -> {total_b:,}; {len(new)} new file(s)")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
