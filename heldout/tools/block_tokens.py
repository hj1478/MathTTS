#!/usr/bin/env python3
"""How many tokens the OCR model wrote for each block of the saved pages.

    python heldout/tools/block_tokens.py TOKENIZER_JSON [FOLDER ...]

TOKENIZER_JSON is tokenizer.json from PaddlePaddle/PaddleOCR-VL-1.8 on Hugging
Face; it needs `pip install tokenizers`. FOLDER holds job answers (default:
every heldout/results/*/pipeline).

A block is taken to be a paragraph of stages.ocr.text: the answers do not say
where the OCR's own blocks begin and end. The largest whole problems are
printed too (their normalized text), as a second bound: a block that is not
cut between two problems is no larger than the problem it sits in. A <table>
is first turned back into what the model writes for it, one tag per cell and
per row (<fcel>, <ecel>, <lcel>, <nl>): PaddleX adds the HTML after the model
has finished, so the HTML does not count against the cap. Prints the largest
of each and what ocr_vl.MAX_NEW_TOKENS leaves.
"""
import argparse
import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
TABLE = re.compile(r"<table.*?</table>", re.S)


def as_the_model_wrote_it(table):
    out = ""
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", table, re.S):
        for attrs, cell in re.findall(r"<t[dh]([^>]*)>(.*?)</t[dh]>", row, re.S):
            out += "<fcel>" + html.unescape(cell) if cell.strip() else "<ecel>"
            span = re.search(r'colspan="?(\d+)', attrs)
            out += "<lcel>" * (int(span.group(1)) - 1 if span else 0)
        out += "<nl>"
    return out


def blocks(text):
    for table in TABLE.findall(text):
        yield "table", len(table), as_the_model_wrote_it(table)
    for paragraph in TABLE.sub("", text).split("\n\n"):
        if paragraph.strip():
            yield "text", len(paragraph), paragraph


def largest_first(found, top):
    found.sort(reverse=True)
    print(f"{'tokens':>7} {'chars':>6}  kind     page")
    for tokens, chars, kind, page in found[:top]:
        print(f"{tokens:>7} {chars:>6}  {kind:<8} {page}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tokenizer")
    ap.add_argument("folders", nargs="*")
    ap.add_argument("--top", type=int, default=10)
    a = ap.parse_args()
    from tokenizers import Tokenizer

    from pipeline import ocr_vl
    tokenizer = Tokenizer.from_file(a.tokenizer)
    tokenizer = tokenizer.compile() if hasattr(tokenizer, "compile") else tokenizer
    folders = [Path(f) for f in a.folders] or sorted((ROOT / "heldout" / "results").glob("*/pipeline"))

    def count(written):
        return len(tokenizer.encode(written, add_special_tokens=False).ids)

    paragraphs, whole_problems = [], []
    for folder in folders:
        for answer in sorted(folder.glob("*.json")):
            stages = json.loads(answer.read_text(encoding="utf-8"))["stages"]
            page = f"{folder.parent.name}/{answer.stem}"
            for kind, chars, written in blocks(stages["ocr"]["text"]):
                paragraphs.append((count(written), chars, kind, page))
            for problem in stages.get("problems") or []:
                text = problem["normalized"]["text"]
                written = TABLE.sub(lambda m: as_the_model_wrote_it(m.group(0)), text)
                whole_problems.append((count(written), len(text), "problem", f"{page} #{problem['label']}"))
    print(f"{len(paragraphs)} paragraphs and {len(whole_problems)} problems in {len(folders)} folder(s)")
    largest_first(paragraphs, a.top)
    longest = max(paragraphs, key=lambda b: b[1])
    print(f"the paragraph with the most characters ({longest[1]}, a {longest[2]}): {longest[0]} tokens")
    largest_first(whole_problems, a.top)
    cap = ocr_vl.MAX_NEW_TOKENS
    under = [p for p in whole_problems if p[0] < cap]
    print(f"the cap is {cap} tokens: {cap / paragraphs[0][0]:.1f} times the largest paragraph, "
          f"{cap / under[0][0]:.1f} times the largest problem under it ({under[0][0]} tokens); "
          f"{len(whole_problems) - len(under)} problem(s) are over it")


if __name__ == "__main__":
    main()
