#!/usr/bin/env python3
import argparse
import re
import sys
from pathlib import Path

from pipeline.llm import chat_json, openai_cfg

_DOT = "̇"
_DECIMAL = re.compile(r"[0-9]\.[0-9]")
_SIGNAL = re.compile(r"순환|[0-9]̇|[0-9]+\.[0-9]+ ?(?:\.\.\.|…|⋯|\\cdots)")
_NUMBER = re.compile(r"[0-9]+\.[0-9]+")
# the LLM quotes LaTeX loosely: spaces, "$" and "\" differ from the page, and \(..\) stands in for $..$
_LATEX_DELIM = re.compile(r"\\[()\[\]]")
_COSMETIC = re.compile(r"[\s$\\]+")


def _canon(s):
    return _COSMETIC.sub("", _LATEX_DELIM.sub("", s))


_PROBLEM_START = re.compile(r"^[ \t#*]*(?:\d{1,3}\.(?!\d)|\[\d{1,3}\]|문제\s*\d{1,3})", re.MULTILINE)


def _problems(text):
    cuts = [0] + [m.start() for m in _PROBLEM_START.finditer(text) if m.start()] + [len(text)]
    return [text[a:b] for a, b in zip(cuts, cuts[1:])]
MAX_CHARS = 15000

SYSTEM = """\
You repair OCR text from Korean math worksheets. The OCR model drops the small \
dots printed above repeating-decimal digits (순환소수 표기): 0.2̇4̇ on paper \
(= 0.2424..., 순환마디 24) arrives as the plain "0.24". You get TEXT ONLY — no \
page image — so act as a proofreader, not a guesser: report a number ONLY when \
the surrounding text uniquely determines both that it repeats AND its exact \
순환마디 (repeating block). Legitimate evidence:
  - its expanded form appears nearby: "0.242424..." for 0.24 (period "24")
  - an equation ties it to its fraction: 0.24 = 24/99 (period "24"),
    0.16 = 1/6 (period "6")
  - the text states the block: "0.245의 순환마디는 45"
  - the number still carries SOME dots and the text pins down the rest
NOT evidence: the word 순환소수 merely appearing somewhere (problems mix \
repeating and finite decimals); a decimal "looking" repeating; a period you \
could only get by solving the problem yourself. In particular, a number merely \
LABELED 순환소수 ("순환소수 0.24 를 분수로 나타내시오"), or a problem that \
ASKS for its 순환마디 ("0.63 의 순환마디를 구하시오"), proves the number \
repeats but NEVER determines WHICH digits repeat — for 0.24 both 0.2̇4̇ and \
0.24̇ fit, and the 마디 may even be the answer the student must find. Omit \
such numbers UNLESS other on-page evidence (an expanded form, a fraction \
equation, a stated 마디) independently pins the period. Worksheets often \
restate a number before asking about it — a page showing "$0.477777\\cdots$" \
alongside the compact 0.47 proves period "7" no matter what the problem \
then asks; the question wording never cancels printed evidence.

Report the compact printed number (e.g. 0.24) whose dots were lost — never the \
expanded "0.242424..." writing itself; with its ellipsis it already shows the \
repetition. The period must be the TRAILING digits of the printed number: for \
"0.245" a period of "45" works (0.2454545...), "24" is impossible. If the \
printed digits and the period disagree, or you are at all unsure, omit the \
number. An empty list is a perfectly good answer.

Reply with ONLY this JSON (no prose):
{"analysis": "<brief scratchpad: candidates and why kept/dropped>",
 "numbers": [{"number": "<verbatim as printed, e.g. 0.24>",
              "period": "<repeating block, e.g. 24>",
              "evidence": "<verbatim quote from TEXT that proves it>"}]}

The evidence must be ONE contiguous verbatim span of TEXT — never join \
sentences from different places into one quote. If the proof lives in a \
different sentence than the number itself, quote only the decisive span \
(e.g. just the expanded form or the fraction equation)."""


def needs_check(text):
    return bool(_DECIMAL.search(text)) and bool(_SIGNAL.search(text))


def _dotify(number, period):
    whole, frac = number.split(".")
    marks = {len(frac) - len(period), len(frac) - 1}
    return whole + "." + "".join(d + _DOT if i in marks else d
                                 for i, d in enumerate(frac))


def restore(cfg, text, tag):
    data, err = chat_json(cfg, SYSTEM,
                          "PAGE TEXT (OCR markdown):\n" + text[:MAX_CHARS], tag,
                          temperature=0)
    if err:
        return text, [], err
    notes, parts = [], _problems(text)
    canon_parts = [_canon(p) for p in parts]
    items = data.get("numbers")
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        number = str(item.get("number", ""))
        period = str(item.get("period", ""))
        evidence = str(item.get("evidence", ""))
        if not _NUMBER.fullmatch(number) or not period.isdigit():
            continue
        if not number.split(".")[1].endswith(period):
            notes.append(f"rejected {number}: period {period!r} doesn't match "
                         "the printed trailing digits")
            continue
        if not evidence or _canon(evidence) not in _canon(text):
            notes.append(f"rejected {number}: evidence {evidence!r} not found "
                         "on the page")
            continue
        where = [i for i, c in enumerate(canon_parts) if _canon(evidence) in c]
        if not where:
            notes.append(f"rejected {number}: evidence {evidence!r} runs across "
                         "two problems")
            continue
        dotted = _dotify(number, period)
        n = 0
        for i in where:
            parts[i], k = re.subn(rf"(?<![0-9.]){re.escape(number)}(?![0-9{_DOT}])",
                                  dotted, parts[i])
            n += k
        if n:
            notes.append(f"{number} -> {dotted} ({n}x; evidence: {evidence!r})")
    return "".join(parts), notes, ""


def main():
    ap = argparse.ArgumentParser(
        description="Restore 순환소수 dots OCR lost, via a text-only LLM pass.")
    ap.add_argument("files", nargs="+", metavar="FILE")
    ap.add_argument("--write", action="store_true", help="patch files in place")
    ap.add_argument("--model", help="override OPENAI_MODEL")
    a = ap.parse_args()
    cfg = openai_cfg(a.model)
    failed = False
    for f in map(Path, a.files):
        text = f.read_text(encoding="utf-8")
        if not needs_check(text):
            print(f"{f}: no repetition signal — skipped (no API call)")
            continue
        patched, notes, err = restore(cfg, text, f.name)
        for n in notes:
            print(f"{f}: {n}")
        if err:
            print(f"{f}: {err}")
            failed = True
        elif patched == text:
            print(f"{f}: nothing to restore")
        elif a.write:
            f.write_text(patched, encoding="utf-8")
            print(f"{f}: patched in place")
        else:
            print(f"{f}: would change (rerun with --write to apply)")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
