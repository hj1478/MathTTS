#!/usr/bin/env python3
"""Normalize OCR math markdown to canonical inline LaTeX.

PaddleOCR-VL emits math inconsistently: sometimes $...$ LaTeX, sometimes plain
text ("2x(3x+1)") or unicode ("x²", "≤"). This unifies all of it into consistent
inline $...$ LaTeX so a downstream verbalizer gets one format.

This is a HEURISTIC, not a LaTeX parser — there is no reliable way to tell a lone
variable from a stray letter, so it errs toward NOT wrapping when unsure.

DOES:
  - drop the markdown marks the OCR adds ("## " before a heading, "**bold**"):
    they are not on the page, and a TTS voice reads every "#" and "*" aloud
  - strip structural HTML (<div>/<img>...): OCR figure scaffolding, never
    speakable, and attribute soup would otherwise be wrapped as "math";
    <table> CELL TEXT is kept (one line per row) — dropping it loses problem
    data like a number list the question asks about
  - convert bare LaTeX left in PROSE (OCR omitting $..$: "26=2\\times13",
    "3^{2}") into the unicode the pipeline already handles; unwrap \\text{..},
    drop any remaining \\commands and stray backslashes (real prose never
    contains a backslash — it is always OCR residue)
  - eject list markers "(1)" / "[3]" (digit-only, space- or marker-followed)
    from bare runs and inline spans so "(3) (2)를" is not read "3 곱하기 2 를";
    a no-space "(2)(x+1)" still counts as a product
  - allow inline $..$ spans whose only Hangul is inside \\text{..} arguments
    (valid OCR math like $\\frac{(9\\text{와 }12\\text{의 공배수})}{..}$) by
    masking \\text bodies before span-matching and restoring them at the end
  - convert unicode math -> LaTeX: x²->x^2, ≤->\\leq, ×->\\times, √n->\\sqrt{n},
    sub/superscripts, greek (π->\\pi ...), geometry (∠->\\angle, △, ≡, ∽, ⊥, ∥, →;
    ° kept as-is — SRE-ko reads the raw char as "도" but misreads ^\\circ), repeating-
    decimal dots (2̇->\\dot{2}), metric units inside math (5cm / "3 cm" / "36\\pi cm"
    -> \\mathrm{cm}; SRE spells a bare unit out as "c m"), both inside existing
    $...$ and in bare text
  - wrap a bare math RUN in $...$ only when it has a clear signal: a super/subscript,
    a unicode math symbol, letter-digit adjacency (3x), an operator between operands
    (x-y, 2+3), a leading negative (-2.4), parentheses containing alphanumerics,
    an absolute-value pair (|x-2|), a ratio (3:4), or a repeating-decimal dot
  - canonicalize ^{2}->^2 (single char), keep ^{10} braced; same for _{...}
  - read "//" between operands as the parallel sign (AB//CD -> AB \\parallel CD)
  - normalize \\(..\\) -> $..$ and \\[..\\] -> $$..$$; wrap bare \\begin{..}..\\end{..}
    environments in $$..$$ (and protect their insides from the bare-run wrapper)
  - clean OCR artifacts inside \\begin environments: empty first/last rows and empty
    leading cells (spoken as "빈 칸"), and unwrap an env left with one unaligned row
    (an array's column spec goes only with that unwrapping: a multi-row array
    without its spec does not parse, and the problem would get no audio)
  - repair math spans that swallowed prose: a leading problem number ("$5. (3x+4)$")
    and everything from an unmatched '(' onward ("$p\\leq k<q(p, q$") are ejected
    — the number only when what follows is still math, so "$3. 14$" stays whole
  - keep a problem number printed with no mark out of the math: at the start of
    a line, "10 (13+5i)+(7i-11)" is problem 10 and then the expression
  - write out a clock time that a time particle follows ("3:30에" -> "3시 30분에"),
    so it is not read as the ratio 3 대 30
  - \vec{a} -> \text{벡터}a: SRE's "a 오른쪽 화살표" is also its reading of x \to …
    (\overrightarrow is left alone: 반직선 AB, and the OCR's guess for a 선분)
  - eject orphan brackets whose partner Hangul split off ("그래프(초3-4)"): they
    are prose, must not count as the "parentheses" math signal, and would
    otherwise be spoken as a "괄호 닫고" that never opened
  - treat a $..$ containing Hangul as NOT math: a stray unpaired '$' in prose
    would otherwise pair with a later math '$' and swallow the prose between

DOESN'T (documented misses, chosen to avoid false positives):
  - wrap a lone variable with no signal: "x의" stays "x의" (would risk "A형"->"$A$형")
  - wrap bare numbers: "3.14", "7." (leading list numbers) stay as text, nor a
    bare clock time ("14:00" would be read as the ratio "14 콜론 00")
  - parse/validate LaTeX or resolve ambiguous digit ranges ("3-4" -> $3-4$ if it looks
    like subtraction; that's accepted as a known edge)
  - touch ℃/% or single-letter units (m, g, L): left as prose for the TTS voice,
    which reads them natively; a lone letter after a digit is usually a variable

CLI:
  python pipeline/normalize.py work/output/question_1.md  # print normalized text
  python pipeline/normalize.py --dir work/output           # normalize every *.md -> *.norm.md
  cat file.md | python pipeline/normalize.py -             # stdin -> stdout
"""
import re
import sys
from pathlib import Path

# ------------------------------------------------------------------ tables

SUP = {"⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5", "⁶": "6",
       "⁷": "7", "⁸": "8", "⁹": "9", "ⁿ": "n", "⁺": "+", "⁻": "-",
       # superscript letters (no superscript q exists in Unicode)
       "ᵃ": "a", "ᵇ": "b", "ᶜ": "c", "ᵈ": "d", "ᵉ": "e", "ᶠ": "f", "ᵍ": "g",
       "ʰ": "h", "ⁱ": "i", "ʲ": "j", "ᵏ": "k", "ˡ": "l", "ᵐ": "m", "ᵒ": "o",
       "ᵖ": "p", "ʳ": "r", "ˢ": "s", "ᵗ": "t", "ᵘ": "u", "ᵛ": "v", "ʷ": "w",
       "ˣ": "x", "ʸ": "y", "ᶻ": "z"}
SUB = {"₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4", "₅": "5", "₆": "6",
       "₇": "7", "₈": "8", "₉": "9", "₊": "+", "₋": "-"}
SYM = {"×": r"\times ", "÷": r"\div ", "·": r"\cdot ", "⋅": r"\cdot ", "±": r"\pm ",
       "≤": r"\leq ", "≥": r"\geq ", "≠": r"\neq ", "≈": r"\approx ", "∞": r"\infty ",
       "−": "-", "∈": r"\in ", "∉": r"\notin ", "∑": r"\sum ", "∏": r"\prod ",
       "∫": r"\int ", "√": r"\sqrt ", "π": r"\pi ", "θ": r"\theta ", "α": r"\alpha ",
       "β": r"\beta ", "γ": r"\gamma ", "λ": r"\lambda ", "μ": r"\mu ", "σ": r"\sigma ",
       "φ": r"\phi ", "ω": r"\omega ", "ρ": r"\rho ", "Δ": r"\Delta ", "∆": r"\Delta ",
       "δ": r"\delta ", "ε": r"\epsilon ", "ζ": r"\zeta ", "η": r"\eta ", "ι": r"\iota ",
       "κ": r"\kappa ", "ν": r"\nu ", "ξ": r"\xi ", "τ": r"\tau ", "υ": r"\upsilon ",
       "χ": r"\chi ", "ψ": r"\psi ", "Γ": r"\Gamma ", "Θ": r"\Theta ", "Λ": r"\Lambda ",
       "Ξ": r"\Xi ", "Π": r"\Pi ", "Σ": r"\Sigma ", "Φ": r"\Phi ", "Ψ": r"\Psi ",
       "Ω": r"\Omega ",
       # geometry/relations common in KO middle-school print. Spoken forms verified
       # against SRE-ko: ∠→"각", °→"도", ≡→"합동이다", ⊥→"수직이다", ∥→"평행하다";
       # ∽ and → read literally ("물결표", "오른쪽 화살표") but silence loses meaning.
       # ° stays as-is (identity): temml reads the raw char as "도", while ^\circ is
       # misread by SRE-ko as function composition — do NOT "canonicalize" it.
       # ≅ means 합동 exactly as ≡ does, but SRE reads \cong as "거의 같다" —
       # colliding with ≈. Normalize it to \equiv so both spellings reach the
       # one command that speaks 합동이다 (#20, "One finding that is directly usable")
       "∠": r"\angle ", "△": r"\triangle ", "≡": r"\equiv ", "≅": r"\equiv ",
       "∽": r"\sim ",
       "⊥": r"\perp ", "∥": r"\parallel ", "≦": r"\leq ", "≧": r"\geq ",
       "→": r"\to ", "°": "°",
       # fill-in-the-blank box (□안에 알맞은 수): SRE-ko reads \Box as
       # "흰색 정사각형"; speak.js rewrites that to "네모" post-SRE
       "□": r"\Box "}
_SYM_TT = str.maketrans(SYM)  # every key is one char -> single-pass translate

_SUP_CLS = "".join(map(re.escape, SUP))
_SUB_CLS = "".join(map(re.escape, SUB))
_UNI_CLS = "".join(map(re.escape, list(SYM) + list(SUP) + list(SUB)))

# ------------------------------------------------------------------ regexes

# characters that may form a bare math run (excludes whitespace; handled separately)
# '|' (절댓값), ':' (비례식) and U+0307 combining dot (순환소수 2̇) are included so
# |x-2|, 3:4 and 0.2̇3̇ stay whole instead of splitting at the symbol.
# \x01 marks a bare command _delatex_prose kept ("\x013\x01"): it joins the run
# around it, so "\overline{AB} = 3" is one span and not a span, "=" and "3".
_RUN_CLS = r"0-9A-Za-z+\-*/=^_<>()\[\]{}.,|:" + "̇\x01" + _UNI_CLS
RUN = re.compile(rf"[{_RUN_CLS}](?:[{_RUN_CLS} ]*[{_RUN_CLS}])?")

# existing math spans to leave wrapped (contents still normalized).
# Inline $..$ may not contain Hangul, '$' or newlines: a stray unpaired '$' in
# prose would otherwise pair with a later math '$' and swallow the text between
# them (e.g. "가격은 $5 ... $3(x+1)$"). Real OCR math spans never contain Hangul.
# Bare \begin{..}..\end{..} environments are matched whole so their insides are
# protected from _wrap_bare (which would corrupt them piecemeal).
SPAN = re.compile(
    r"(\$\$.+?\$\$"
    r"|\\begin\{[^}]+\}.*?\\end\{[^}]+\}"
    r"|\$[^$\n가-힣]+?\$"
    r"|\\\(.+?\\\)|\\\[.+?\\\])",
    re.DOTALL,
)

# Structural HTML the OCR embeds around figures/tables. It is never speakable and
# the bare-run wrapper would otherwise turn attributes into "math" that a
# verbalizer spells out letter by letter ("t e x t 빼기 a l i g n ..."). Only
# known structural tags are matched so prose like "<m, n>=k" is untouched.
# Tables are handled FIRST by _table_text (cell content is real problem data),
# so no closed <table>..</table> is left by the time this runs.
HTML_BLOCK = re.compile(
    # unclosed/stray table markup (OCR truncates a table mid-way): drop the TAGS
    # only, so the cell text survives instead of "<table><td>" reaching speech
    r"</?(?:table|thead|tbody|tfoot|tr|t[dh])\b[^>]*>"
    r"|<div\b[^>]*>|</div\s*>"
    r"|<img\b[^>]*/?>"
    r"|<br\s*/?>",
    re.DOTALL | re.IGNORECASE,
)
TABLE = re.compile(r"<table\b.*?</table>", re.DOTALL | re.IGNORECASE)
_TROW = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.DOTALL | re.IGNORECASE)
_TCELL = re.compile(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", re.DOTALL | re.IGNORECASE)
_TAG = re.compile(r"<[^>]+>")

_SUP_RUN = re.compile(rf"[{_SUP_CLS}]+")
_SUB_RUN = re.compile(rf"[{_SUB_CLS}]+")
_SQRT_PAREN = re.compile(r"\\sqrt\s*\(([^)]*)\)")
_SQRT_ARG = re.compile(r"\\sqrt\s*([0-9]+|[A-Za-z])")
_SUP_UNBRACE = re.compile(r"\^\{([0-9A-Za-z])\}")
_SUB_UNBRACE = re.compile(r"_\{([0-9A-Za-z])\}")
_RDOT_DIGIT = re.compile("([0-9])̇")   # 2̇ (combining dot above) -> \dot{2}
# ^{\circ} / ^\circ -> raw ° INSIDE math: temml+SRE read the raw char as "도",
# while the superscript form is misread as function composition ("합성 함수")
_CIRC = re.compile(r"\^\s*\{?\s*\\circ\s*\}?")
# \cong -> \equiv, for the same reason as the ≅ entry in SYM above
_CONG = re.compile(r"\\cong(?![A-Za-z])")
# A metric unit inside math is a standalone TOKEN and must become \mathrm{..}
# wherever it sits: SRE spells a bare one out letter by letter ("3 c m"), which
# no listener parses. The separating space is optional — "$r = 3 cm$" needs the
# wrap as much as "3cm" does — and matching runs before _WS collapses runs of
# spaces, so the \Box form must tolerate the double space "□ cm" translates into.
# Multi-letter units only: a lone m/g/L after a digit is more likely a variable.
_UNITS = r"(cm|mm|km|kg|mL|ml)(?![A-Za-z])"
_UNIT_DIGIT = re.compile(r"(?<=[0-9])\s*" + _UNITS)   # swallow the gap: "3 cm"
# same unit after a brace or a LaTeX command ("x^{2} cm", "36\pi cm", "\Box cm"):
# keep the gap, it terminates the command name. The lookbehind keeps this off
# identifiers, command names and the \mathrm{cm} the rule above just produced.
_UNIT_TOKEN = re.compile(r"(?<![A-Za-z\\{])" + _UNITS)
# "\quad(a<0)" — a \quad-spaced parenthesized CONDITION after an expression;
# juxtaposition would be read as multiplication ("네모 곱하기 괄호 열고 a...")
_QUAD_COND = re.compile(r"\\q?quad\s*(?=\()")
# "AB // CD": 평행 typed as two slashes. Left alone it is read as a division
# ("A B 나누기 슬래시 C D"); nothing else in school math is written "//".
_PARALLEL = re.compile(r"\s*//\s*")
_WS = re.compile(r"\s+")

# \\begin{..}, with the column spec an array/tabular carries ({l}, {c|c}): the
# spec is layout, but temml cannot parse an array without one, so it stays
# unless the env itself is unwrapped (_ARRAY_TRIVIAL)
_ENV_BEGIN = r"(?:\\begin\{(?:array|tabular)\*?\}\s*\{[^{}]*\}|\\begin\{[A-Za-z]+\*?\})"
_ENV_FIRST_ROW = re.compile(r"(" + _ENV_BEGIN + r")\s*\\\\")
_ENV_LAST_ROW = re.compile(r"\\\\\s*&*\s*(?=\\end\{)")
_ENV_LEAD_CELL = re.compile(r"(" + _ENV_BEGIN + r"\s*|\\\\\s*)&\s*")
# "&&" double-alignment (OCR piecewise: "2x+1 && (x>1)") -> one empty cell
# spoken as "빈 칸"; collapse to a single separator
_ENV_MULTI_AMP = re.compile(r"&\s*&+")
_ENV_TRIVIAL = re.compile(
    r"\\begin\{([A-Za-z]+)\*?\}((?:(?!\\begin\{|\\end\{|\\\\|&).)*)\\end\{\1\*?\}",
    re.DOTALL,
)
# an array/tabular left with one unaligned row: unwrapped like _ENV_TRIVIAL,
# and its column spec ({r}, {c|c}) goes with it — kept, the spec would be
# spoken ("r 빼기 4 콤마 ..."). A multi-row array keeps env and spec: without
# the spec temml fails, the span is salvaged and the problem gets no audio.
_ARRAY_TRIVIAL = re.compile(
    r"\\begin\{(array|tabular)\*?\}\s*\{[^{}]*\}((?:(?!\\begin\{|\\end\{|\\\\|&).)*)\\end\{\1\*?\}",
    re.DOTALL,
)
# a single-$ pair around a whole multi-line env ("$ \begin{array}...\end{array} $"):
# the inline SPAN can't match across newlines, so the env alternative would grab
# just the middle and leave two stray '$'s that later pair into EMPTY math spans
# lookarounds keep this off $$..$$ blocks: without them a second normalize pass
# would strip an already-canonical "$$\begin..\end$$" down to "$\begin..\end$"
_DOLLAR_ENV = re.compile(r"(?<!\$)\$(?!\$)\s*(\\begin\{[^}]+\}.*?\\end\{[^}]+\})\s*(?<!\$)\$(?!\$)",
                         re.DOTALL)

_PROBLEM_NO = re.compile(r"\s*(\d+)\.\s+(?=\S)")
# A problem number printed with no mark ("10 (13+5i)+(7i-11)를 계산하면?"), at the
# start of a line: a space, then math that opens with a bracket or a letter. Not
# "3 x 2" (x as a times sign), and not a digit or operator after the space.
_BARE_PROBLEM_NO = re.compile(r"(\d{1,3})[ \t]+(?=[(\[{|A-Za-z\\\x01])(?![xX]\s*\d)")

# list markers: "(1)" / "[3]" (digit-only) followed by space, another marker, or
# end of run. "(2)(x+1)" — no space, followed by real math — is a product instead.
_LIST_MARKER = re.compile(r"([(\[]\d{1,2}[)\]]|\d{1,2}\))(?:\s+|(?=[(\[])|$)")
# space-delimited marker anywhere in prose (answer keys: "-5 (2) -5"): isolated
# with \x02 so it can never join a math run as implicit multiplication
# (?<![,(]) on the preceding space: in a coordinate pair "(3, 4)" the "4)" is
# the second element, not a marker — treating it as one split the pair and left
# it unwrapped entirely, so no 순서쌍 in the corpus ever reached the speech stage
# Nor after an operator: in "(x - 4)" the "4)" ends a bracket, it is no marker.
_INNER_MARKER = re.compile(r"(^|(?<![,(+\-−×÷=*/<>±])\s)([(\[]\d{1,2}[)\]]|\d{1,2}\))(?=\s|$)",
                           re.MULTILINE)
# fill-in-the-blank rendered as \boxed{..} -> box char + content ("네모 파이 m")
_BOXED = re.compile(r"\\boxed\s*\{([^{}]*)\}")
# □ + vertex letters is QUADRILATERAL notation (□ABCD = 사각형 ABCD), not a
# fill-in-the-blank box — disambiguate before the □→\Box (네모) mapping runs
# (?![A-Za-z]) not \b: Hangul counts as \w, so \b never fires before "가" etc.
_QUAD = re.compile(r"□\s*(?=[A-Z]{3,4}(?![A-Za-z]))")
# a run can never START with a matched ')': its opener sits outside the run
# (ejected or Hangul-split, e.g. "(수) 14:00"), so a leading closer is prose
_LEAD_CLOSE = re.compile(r"^[)\]}]+\s*")

# PaddleOCR-VL reliably corrupts 절댓값(+particle) — observed on every KMA and
# 단원평가 sheet so far. The corrupted forms are not valid Korean in a math
# worksheet, so whole-word replacement is safe. Longest first.
_OCR_TYPOS = [("절맞았이", "절댓값이"), ("절맞았어", "절댓값이"),
              # 2026-12-13, from the held-out exam pages: not Korean (핀 근, 헌근,
              # 점선의 점점) in a problem about roots or tangents
              ("핀 근이", "한 근이"), ("헌근이", "한 근이"), ("점선의 점점", "접선의 접점"),
              ("절맛값", "절댓값"), ("절맞은", "절댓값은"), ("절망은", "절댓값은"),
              ("제물 사분면", "제몇 사분면"),
              # 2026-12-12, from the 58-page comparison: each of these was heard
              # as a different word or as no word. None is Korean a worksheet
              # would print (옮지/올지 않은, 닭음), or the phrase pins the meaning
              # (못과 나머지, 끌로 고치시오, 어떤 끝이어야).
              ("절맞감", "절댓값"), ("절맛없", "절댓값"), ("절딪값", "절댓값"),
              ("최앗값", "최댓값"), ("최대공액수", "최대공약수"),
              ("옮지 않은", "옳지 않은"), ("올지 않은", "옳지 않은"),
              ("못과 나머지", "몫과 나머지"), ("끌로 고치", "꼴로 고치"),
              ("어떤 끝이어야", "어떤 꼴이어야"), ("닭음", "닮음"),
              ("나늦셈", "나눗셈"), ("겪은선", "꺾은선"),
              # 2026-12-14, from the PaddleOCR 3.8.0 runs. 절망없이 and 절맞이 are
              # two more shapes of 절댓값이; 바둑둑 is no word. The rest are real
              # words, so each is tied to the phrase it was misread in: 모둠 (a
              # group of students) read as 모듈, 항상 as 향상, 고른 as 꼬는.
              ("절망없이", "절댓값이"), ("절맞이", "절댓값이"),
              ("바둑둑", "바둑돌"), ("바둑을 사용하여", "바둑돌을 사용하여"),
              ("모듈을 만들", "모둠을 만들"), ("각 모듈에", "각 모둠에"), ("개의 모듈을", "개의 모둠을"),
              ("향상 자연수", "항상 자연수"), ("명세인 것을", "명제인 것을"),
              ("에서 꼬는 것은", "에서 고른 것은"),
               # 2026-12-16: the ○ and × of "○표, ×표" are dropped by the OCR, leaving
               # "옳은 것은 표, 틀린 것은 표". Written as words: a bare ○ is not spoken,
               # and × would be read as a times sign.
               ("옳은 것은 표, 틀린 것은 표", "옳은 것은 동그라미표, 틀린 것은 가위표"),
               ("옳은 것에는 표, 옳지 않은 것에는 표", "옳은 것에는 동그라미표, 옳지 않은 것에는 가위표")]
# \overrightarrow{AB} is 반직선 AB, but the OCR writes it for a 선분 too (the bar
# over AB). A ray has no length: when one is set equal to something or stands
# in a ratio, anywhere in the text, every one in that text is a segment.
_RAY = re.compile(r"\\overrightarrow\s*\{\s*([A-Z](?:\s*[A-Z]){1,3})\s*\}")
_RAY_AS_LENGTH = re.compile(
    r"\\overrightarrow\s*\{[^{}]*\}\s*[=:]|[=:]\s*\\overrightarrow(?![A-Za-z])")

# Markdown the OCR adds around headings ("## 조건") and bold text. The marks are
# not on the page; the voice reads each one aloud ("샵 샵 조건").
_MD_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+", re.MULTILINE)
_MD_BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
# "3:30에 출발" is a time, not the ratio 3 대 30: an hour, two digits of minutes,
# then a particle of time. Written out so neither reading path sees a colon.
_CLOCK_AT = re.compile(r"(?<![\d:.])(\d{1,2}):([0-5]\d)(?=\s*(?:에|부터|까지|쯤|경)(?![가-힣]))")
# ...unless the words before it say it is a ratio: "축척이 1:50에 해당",
# "속력의 비가 3:30에 가까울 때", "a:b=2:30에 맞게"
_RATIO_BEFORE = re.compile(r"(?:(?:^|[\s의])비[가는를]?|축척[이은]?|비율[이은]?|=)\s*$")
# \vec{a}: SRE says "a 오른쪽 화살표", the same words as for x \to …. Korean
# reads the name first: 벡터 a. Not \overrightarrow{AB}: in middle school that
# is 반직선 AB, and the OCR also writes it for a plain 선분.
_VEC = re.compile(r"\\vec(?![A-Za-z])\s*(?:\{([^{}]*)\}|([A-Za-z]))")


# --- bare-LaTeX-in-prose repair (OCR sometimes omits the $..$ delimiters) ---
_TEXT_CMD = re.compile(r"\\text\s*\{([^{}]*)\}")
# masking variant: skips bodies that already hold a \x00 sentinel, so the
# second masking pass (for env-Hangul wraps) can't re-mask a masked token
_TEXT_CMD_UNMASKED = re.compile("\\\\text\\s*\\{([^{}\x00]*)\\}")
# Every command SYM produces maps back to its unicode char, so a bare relation
# or Greek letter joins the surrounding run ("x \le 3" -> "x ≤ 3" -> one span)
# instead of being scrubbed as residue ("x   3", relation gone).
_BARE_CMD = {v.strip()[1:]: k for k, v in SYM.items() if v.startswith("\\")}
_BARE_CMD.update({"cdot": "·", "Delta": "Δ", "leq": "≤", "geq": "≥",  # SYM has 2 spellings
                  "cong": "≅", "le": "≤", "ge": "≥", "ne": "≠", "leqslant": "≤", "geqslant": "≥",
                  "lt": "<", "gt": ">", "varphi": "φ", "varepsilon": "ε",
                  "circ": "°", "square": "□", "sqrt": "√",
                  # bare trig commands -> Korean words (in-span \tan is fine as-is)
                  "sin": "사인 ", "cos": "코사인 ", "tan": "탄젠트 "})
# Commands with no unicode form that temml/SRE still read well: kept as a $..$
# span with their brace arguments ("\overline{AB}" -> 선분 A B) rather than
# scrubbed. Anything not listed here or above is still dropped as OCR residue:
# a span temml cannot parse would stitch as a placeholder and cost the audio.
_KEEP_CMD = ("overline|underline|vec|overrightarrow|overleftrightarrow|hat|bar|dot|tilde|"
             "widehat|log|ln|lim|binom|cdots|ldots|dots|therefore|because|cap|cup|"
             "subset|subseteq|supset|emptyset|varnothing|Rightarrow|rightarrow|"
             "Leftrightarrow|leftrightarrow|mid|prime|mathrm")
_BARE_KEEP = re.compile(r"\\(?:" + _KEEP_CMD + r")(?![A-Za-z])(?:\s*\{(?:[^{}]|\{[^{}]*\})*\})*")
# \begin{cases / \end{cases} of an environment that never closed (the OCR
# stopped mid-way): the name is not something to read out
_ENV_RESIDUE = re.compile(r"\\(?:begin|end)\s*\{[A-Za-z*]*\}?(?:\s*\{[lcr|\s]*\})?")
# a bare \sqrt{..} keeps its braces as grouping inside a span; turned into "√"
# first, the braces became literal \{..\} and were spoken as 중괄호
_BARE_SQRT = re.compile(r"(\d*)\\sqrt\s*(?:\[[^\]]*\]\s*)?\{(?:[^{}]|\{[^{}]*\})*\}")
# (?![A-Za-z]) not \b: a digit may follow directly ("2\times13") and \b would
# fail between two word chars, dropping the command instead of converting it
_BARE_CMD_RE = re.compile(r"\\(" + "|".join(_BARE_CMD) + r")(?![A-Za-z]) ?")
_INV_SUP = {v: k for k, v in SUP.items()}
_INV_SUB = {v: k for k, v in SUB.items()}
_BARE_SUP_RE = re.compile(r"\^\{([0-9A-Za-z+\-]{1,4})\}")
_BARE_SUB_RE = re.compile(r"_\{([0-9A-Za-z+\-]{1,4})\}")
_RESIDUE_CMD = re.compile(r"\\[A-Za-z]+\*?")
_TEXT_MASK = re.compile("\x00(\\d+)\x00")
# a VALID \frac{a}{b} left bare in prose (choice lists: "③ +\frac{5}{4}") must
# become a $..$ span, not be scrubbed to "{5}{4}"; one nesting level per arg.
# A directly-adjacent leading integer is a MIXED NUMBER (2\frac{3}{4} = 대분수)
# and must stay inside the span so SRE reads "2 와 4 분의 3".
_FRAC_ARG = r"\{((?:[^{}]|\{[^{}]*\})*)\}"
_BARE_FRAC = re.compile(r"(\d*)\\[dt]?frac\s*" + _FRAC_ARG + r"\s*" + _FRAC_ARG)
_FRAC_MASK = re.compile("\x01(\\d+)\x01")
# mixed number with the integer OUTSIDE the span ("2$\frac{1}{3}$") -> move it in
_MIXED_SPAN = re.compile(r"(\d+)\$\s*(?=\\frac)")
# the same with a space, and only before a span that is one numeric fraction:
# "우유 2 $\frac{3}{4}$" was read "2 4 분의 3", heard as 3/24. Not at the start
# of a line, where the integer may be a problem number printed without a dot.
_NUM_FRAC = r"\\[dt]?frac\s*\{\s*\d+\s*\}\s*\{\s*\d+\s*\}\s*\$"
_MIXED_GAP = re.compile(r"(?<=[^\s\d,/$\\^_{}][ \t])(\d+) \$\s*(?=" + _NUM_FRAC + ")")
# ... and with the integer ending the span before: "$- 3$ $\frac{7}{8}$"
_MIXED_TWO_SPANS = re.compile(r"(?<=[^\d.,/^_{}])(\d+)\$ \$\s*(?=" + _NUM_FRAC + ")")
# "=90(\mathrm{cm})", "=22(\text{그루})": a unit in brackets after a number was
# read as a product, "90 곱하기 괄호 열고 센티미터 괄호 닫고". The brackets go.
_PAREN_UNIT = re.compile(
    r"(?<=\d)\s*\(\s*(\\(?:mathrm|text)\s*\{\s*(?:cm|mm|km|m|kg|g|mL|L|[가-힣]{1,3})\s*\}"
    r"(?:\s*\^\s*(?:\{[23]\}|[23]))?)\s*\)")
# The same after π, a letter or a closing bracket: "9/2 π (cm²)" was read "파이
# 의 괄호 열고 제곱센티미터 괄호 닫고", the unit as the argument of a function. Only
# for a unit of two or more letters, or a one-letter unit with an exponent: after
# a letter, "(m)" or "(t)" is as likely f(m) or g(t), which must stay.
_POW23 = r"\s*\^\s*(?:\{[23]\}|[23])"
_PAREN_UNIT_AFTER_OPERAND = re.compile(
    r"(?<=[A-Za-z)\]}])\s*\(\s*("
    r"\\mathrm\s*\{\s*(?:cm|mm|km|kg|mg|mL|dL)\s*\}(?:" + _POW23 + r")?"
    r"|\\mathrm\s*\{\s*(?:m|L)\s*\}" + _POW23 +
    r"|(?<![A-Za-z\\])m" + _POW23 + r")\s*\)")
# "<1, 2> = 1", "<<a, 3>, 3> = 4": a pair in angle brackets, defined on the page
# as a notation, was read as two inequalities. Only where the brackets cannot
# be relations: opening at the start of the span or after "=", "(", "," or
# another "<", closing before the end, "=", ",", ")" or another ">".
_ANGLE_PAIR = re.compile(r"(?:(?<=^)|(?<=[=(,<])|(?<=\\langle ))\s*<\s*([^<>=$]*?,[^<>=$]*?)\s*>(?=\s*(?:$|[=,)>]))")
# "$E:2+\frac{3}{5}=\frac{13}{5}$", "p: x-3=0": one letter and a colon before an
# equation is a label (a point's name, a condition's name), not a ratio ("E 대
# 2", "p 대 x"). Only when that colon is the formula's only one and an "=" comes
# after it: "a : b = 2 : 3" is a ratio.
_LETTER_LABEL = re.compile(r"\s*([A-Za-z])\s*:\s*(?=[^:]*=[^:]*$)")
# a part label at the start of a display formula, straight before a root or a
# fraction: nobody writes the product (2)\sqrt{3}
_LABEL_IN_DISPLAY = re.compile(r"\s*\((\d{1,2})\)\s*(?=-?\s*\\(?:sqrt|[dt]?frac)(?![A-Za-z]))")
# The OCR writes the 닮음 sign between two figures as ∼ (U+223C) as often as ∽
# (U+223D). Only ∽ is known to the symbol table; the other was left unspoken.
_SIMILAR_TILDE = re.compile(r"(?<=[A-Z'])\s*∼\s*(?=(?:삼각형|사각형|△|□)?\s*[A-Z]{2,}(?!'))")
# □ABCD∽□EFGH: the □ has become the word 사각형 by then, so the sign no longer
# sits inside one formula. Said the way the triangle form is read.
_QUAD_SIMILAR = re.compile(r"사각형 ([A-Z]{4})\s*∽\s*사각형 ([A-Z]{4})(?![A-Za-z])")
# ≒ (약, approximately) arrives as \doteq or \fallingdotseq, which SRE reads as
# "한계에 접근하다" (approaches a limit). \approx is read "거의 같다".
_DOTEQ = re.compile(r"\\(?:doteq|fallingdotseq|risingdotseq)(?![A-Za-z])\s*")
# an arc: "AB⌒" (the OCR puts the mark after the letters) or \overset{\frown}{AB}
_ARC_PROSE = re.compile(r"(?<![A-Za-z])([A-Z]{2})\s*[⌒⌢]")
_ARC_OVERSET = re.compile(r"\\overset\s*\{\s*\\frown\s*\}\s*\{([^{}]*)\}")
# the same unit in brackets when it is still bare OCR text: "= 90(cm)이다"
_PAREN_UNIT_BARE = re.compile(r"(?<=\d) ?\((cm|mm|km|m|kg|g|mL|ml|L)([²³]?)\)")
# Hangul as a math operand (\sqrt{분산}, \frac{공배수}{n}) -> wrap in \text{} so
# the span survives the no-Hangul rule (the \text masking handles the rest).
# Second \frac arg first: after arg 1 gains \text{}, its braces would break \1.
_HANGUL_ARG2 = re.compile(r"(\\frac\s*\{[^{}]*\}\s*)\{(\s*[가-힣][^{}]*)\}")
_HANGUL_ARG1 = re.compile(r"(\\(?:sqrt|frac))\s*\{(\s*[가-힣][^{}]*)\}")
# division-with-remainder "13÷4=3⋯1" -> spoken Korean. Only after a division
# and its "=": "1 2 3 ⋯ 10" is a sequence and "x+y=5 ⋯ 1" an equation label.
# The words go in \text{..}: inside a $..$ span bare Hangul would make the
# span prose, and outside one _delatex_prose unwraps them again.
_REMAINDER = re.compile(r"((?:÷|\\div)[^=\n$]*=\s*)(\d+)\s*(?:⋯|\\cdots)\s*(\d+)(?![\d.])")
# bare Hangul inside a \begin..\end body (piecewise conditions "(x는 짝수)")
# gets \text{}-wrapped so the span survives the no-Hangul rule via masking
_ENV_BLOCK = re.compile(r"\\begin\{[^}]+\}.*?\\end\{[^}]+\}", re.DOTALL)
_HANGUL_RUN = re.compile(r"[가-힣](?:[가-힣 \t]*[가-힣])?")
# bare trig words in prose ("sin 30°"): OCR often emits them without \ or $
_TRIG = re.compile(r"\b(sin|cos|tan)(?![A-Za-z])\s*")
_TRIG_KO = {"sin": "사인 ", "cos": "코사인 ", "tan": "탄젠트 "}
# "sin^2 x" in prose: the power goes with the word (사인 제곱 x), or it is left
# behind as a "^2" with nothing under it
_TRIG_POW = re.compile(r"(?<![A-Za-z])\\?(sin|cos|tan)\s*\^\s*\{?\s*([23])\s*\}?\s*")
# a ^{..} / _{..} group in a bare run is grouping, not a printed brace
_SCRIPT_GROUP = re.compile(r"([\^_])\{([^{}]*)\}")
# a binary operator right after "(3)": the "(3)" is an operand, not a list marker
_OPERATOR_NEXT = re.compile(r"\s*(?:[+=×÷^/<>*]|\\(?:times|div|cdot)(?![A-Za-z]))")
# a run of ONLY connector dots (가운뎃점 · in headers, ··· ellipsis) is Korean
# punctuation, not math — wrapping it makes SRE say "닷"
_CONNECTOR_ONLY = re.compile(r"^[·⋅… ]+$")

# math signals for _is_math (paren clause is plain string logic, not a regex)
_SIG_UNI = re.compile(rf"[{_UNI_CLS}]")                            # x², ≤, π, √, ×
_SIG_ADJ = re.compile(r"[A-Za-z][0-9]|[0-9][A-Za-z]")              # 3x, x2
# an operand may carry a sign: "x=-1일 때", "x<-1 또는" are as much math as "x=1"
_SIG_OP = re.compile(r"[0-9A-Za-z]\s*[-+*/=^<>]\s*[-+]?\s*[0-9A-Za-z]")  # x-y, 2+3, a=-b
_SIG_NEG = re.compile(r"^-\s*[0-9]")                               # -2.4
_SIG_ABS = re.compile(r"\|[^|]+\|")                                # |a|, |x-2|
_SIG_RATIO = re.compile(r"[0-9A-Za-z]:[0-9A-Za-z]")                # 3:4 (비례식)
# ...but a run that is ONLY a clock time is not one: the ratio signal turns
# "14:00" into "14 콜론 00". Told apart conservatively — a zero-padded hour or
# minute ("09:30", "14:00") or an hour past 12 ("13:45"). An ambiguous "12:30"
# stays a ratio; worksheets write 비례식 as "3:4" / "5:12", never zero-padded.
_CLOCK = re.compile(r"0\d:\d{2}|\d{1,2}:0\d|1[3-9]:\d{2}|2[0-4]:\d{2}")
_SIG_PARALLEL = re.compile(r"[A-Za-z]\s*//\s*[A-Za-z]")              # AB//CD (평행)
_SIG_RDOT = re.compile("[0-9]̇")                              # 2̇ (순환소수)
# a_{n}, 2^{N}: a script the prose repair could not write in unicode
_SIG_SCRIPT = re.compile(r"[0-9A-Za-z)\]][\^_]\{[^{}]+\}")
# a 4+-letter lowercase word means English PROSE, not math (variables are 1–2
# letters; sin/cos/tan are converted earlier) — wrapping it makes SRE spell it
# out letter by letter ("f 의 i g 의 u r e 빼기 d e p e n d e n t")
_ENGLISH_WORD = re.compile(r"[a-z]{4,}")
# symbols inside an English-prose run stay unwrapped — voice them as words so
# they aren't silently dropped by the TTS voice
_SILENT_KO = str.maketrans({"√": "루트 ", "±": "플러스 마이너스 ", "×": "곱하기 ",
                            "÷": "나누기 ", "≤": " 작거나 같다 ", "≥": " 크거나 같다 ",
                            "π": "파이 ", "∠": "각 ", "°": "도 ",
                            "²": " 제곱 ", "³": " 세제곱 "})
# digit-range directly after a Hangul char ("초1-2", "중1-1 단원평가") is a
# grade/section LABEL — reading the hyphen as 빼기 turns it into subtraction
_GRADE_RANGE = re.compile(r"\d{1,2}-\d{1,2}")

# ------------------------------------------------------------------ helpers


def _clean_envs(s):
    """Drop OCR artifacts inside \\begin..\\end environments: empty first/last
    rows, empty leading cells (both verbalized as "빈 칸"), and unwrap an
    environment reduced to a single unaligned row — OCR wrapping noise around
    what is really just an expression or list."""
    s = _ENV_MULTI_AMP.sub("&", s)
    prev = None
    while prev != s:
        prev = s
        s = _ENV_FIRST_ROW.sub(r"\1", s)
        s = _ENV_LAST_ROW.sub("", s)
        s = _ENV_LEAD_CELL.sub(r"\1", s)
        s = _ARRAY_TRIVIAL.sub(r"\2", s)
        s = _ENV_TRIVIAL.sub(r"\2", s)
    return s


def _latexify(s, literal_braces=False):
    """Convert unicode math + canonicalize LaTeX in an expression (no wrapping).

    literal_braces: for bare plain-text runs, where '{'/'}' are printed braces
    (÷{(-2)⁴×(-2)}) and must become \\{..\\} — in a LaTeX span they are grouping
    and must be left alone. Safe because bare runs can never contain LaTeX
    commands ('\\' is not a run character)."""
    if literal_braces:
        # ...except the group of a script: "a_{n+1}" kept its braces because
        # there is no unicode subscript n, and they are still grouping
        s = _SCRIPT_GROUP.sub("\\1\x03\\2\x04", s)
        s = s.replace("{", r"\{").replace("}", r"\}")
        s = s.replace("\x03", "{").replace("\x04", "}")
    s = _clean_envs(s)
    s = _CIRC.sub("°", s)
    s = _CONG.sub(r"\\equiv", s)
    s = _PARALLEL.sub(r" \\parallel ", s)
    s = _RDOT_DIGIT.sub(r"\\dot{\1}", s)
    s = _SUP_RUN.sub(lambda m: "^{" + "".join(SUP[c] for c in m.group()) + "}", s)
    s = _SUB_RUN.sub(lambda m: "_{" + "".join(SUB[c] for c in m.group()) + "}", s)
    s = s.translate(_SYM_TT)
    s = _SQRT_PAREN.sub(r"\\sqrt{\1}", s)
    # digits group greedily: √10 means sqrt(10), so \sqrt 10 -> \sqrt{10};
    # letters stay single (√ab is ambiguous, don't guess)
    s = _SQRT_ARG.sub(r"\\sqrt{\1}", s)
    # a root sign with nothing under it ("표기 대상: ±√, 중첩 근호"): "\sqrt"
    # alone does not parse and the whole problem lost its audio; said as 루트
    s = _SQRT_EMPTY.sub(r"\\sqrt{}", s)
    s = _SUP_UNBRACE.sub(r"^\1", s)   # x^{2} -> x^2 (single char only)
    s = _SUB_UNBRACE.sub(r"_\1", s)
    s = _QUAD_COND.sub(", ", s)
    s = _UNIT_DIGIT.sub(r"\\mathrm{\1}", s)  # after unbracing: "b^2cm" sees the digit
    s = _UNIT_TOKEN.sub(r"\\mathrm{\1}", s)
    return _WS.sub(" ", s).strip()


def _is_math(core):
    """True if a run (already stripped of edge punctuation) has a clear math signal."""
    if _ENGLISH_WORD.search(core) or _CLOCK.fullmatch(core):
        return False
    return bool(
        _SIG_UNI.search(core)
        or _SIG_ADJ.search(core)
        or _SIG_OP.search(core)
        or _SIG_NEG.search(core)
        or _SIG_ABS.search(core)
        or _SIG_RATIO.search(core)
        or _SIG_RDOT.search(core)
        or _SIG_PARALLEL.search(core)
        or _SIG_SCRIPT.search(core)
        or "\x01" in core                       # a kept bare command (_delatex_prose)
        # '[' as well as '(': "[3,4]" was not math at all, so its brackets were
        # silent where "(3,4)" at least reached the speech stage (#20, ⚠ list)
        or (("(" in core or "[" in core) and re.search(r"[0-9A-Za-z]", core))
    )


_SQRT_EMPTY = re.compile(r"\\sqrt\s*(?=$|[,;)\]}])")


def _table_text(m):
    """<table> -> its cell text, one line per row. The markup is scaffolding but
    the cells are real problem data (e.g. the number list a question asks about).

    A row (or a whole table) the OCR emitted WITHOUT <td>/<th> keeps its text
    too: silently dropping it loses exactly the problem data this function
    exists to rescue."""
    rows = _TROW.findall(m.group()) or [m.group()]
    # a cell that says 줄기 and nothing else: "줄기의 길이(cm)" heads another table
    stem_leaf = any(_TAG.sub(" ", c).strip() == "줄기" for c in _TCELL.findall(rows[0]))
    grid = [[_TAG.sub(" ", c).strip().rstrip(",").strip() for c in _TCELL.findall(row)] for row in rows]
    # Columns at the right edge that are empty in EVERY row are the grid's
    # padding, not blanks: the OCR gives each row as many cells as the widest
    # row ("7, 8, 4, 9, 15, 5, 3" in a 10-wide grid was read with three 빈칸).
    # A column that is filled in any row keeps its empty cells as blanks.
    width = max((j + 1 for cells in grid for j, c in enumerate(cells) if c), default=0)
    lines = []
    for i, row in enumerate(rows):
        cells = grid[i][:width]
        # An empty cell between filled ones is information (a blank to fill in,
        # the days before the 1st on a calendar): it is said, as 빈칸. A row
        # with nothing in it at all is still dropped.
        # Empty cells at the end of the LAST row are the padding of a list that
        # did not fill its grid ("47, 59, [ ]"), not blanks to fill in.
        # A stem-and-leaf plot (줄기와 잎) has rows of different lengths: every
        # empty cell at the end of a row is padding. So is the empty corner cell
        # that starts a header row.
        if (i and i == len(rows) - 1) or stem_leaf:
            while cells and not cells[-1]:
                cells.pop()
        if i == 0 and len(cells) > 1 and not cells[0] and all(cells[1:]):
            cells.pop(0)
        # A first row with one filled cell and the rest empty is a caption over
        # the table ("(단위: 시간)"), not a row of blanks to fill in.
        if (i == 0 and len(rows) > 1 and len(cells) > 1 and not any(cells[1:])
                and (cells[0].startswith("(") or "단위" in cells[0])):
            cells = cells[:1]
        cells = [c or "빈칸" for c in cells] if any(cells) else []
        if not cells:                            # malformed row: no cell tags
            bare = _WS.sub(" ", _TAG.sub(" ", row)).strip()
            cells = [bare] if bare else []
        if cells:
            # A comma between cells: with only a space, "9" and "0.30" in
            # neighbouring cells became one math run and were read "90.30", and
            # "3 | -1/2 | -2" was heard as a subtraction (2026-12-10).
            lines.append(", ".join(cells))
    return ("\n\n" + "\n\n".join(lines) + "\n\n") if lines else " "


def _delatex_prose(s, kept=None):
    """Repair bare LaTeX left in PROSE (outside any $..$): convert known commands
    to the unicode the pipeline already handles, unbrace ^{..}/_{..} into unicode
    scripts, unwrap \\text{..}, then drop leftover \\commands and stray
    backslashes — real Korean prose never contains a backslash, so any survivor
    is OCR residue that would otherwise become spelled-out "math" runs.

    kept: a list to collect the commands that stay LaTeX (\\frac, \\sqrt,
    _KEEP_CMD). Each is left in the text as "\\x01<index>\\x01" for _wrap_bare,
    which puts it inside the run around it. Without the list each comes back as
    its own $..$ span."""
    if "\\" not in s and "^{" not in s and "_{" not in s:
        return s
    s = _CIRC.sub("°", s)          # ^{\circ} in bare prose, e.g. \tan 60^{\circ}
    s = _TEXT_CMD.sub(r"\1", s)
    s = re.sub(r"\\text\s*\{", " ", s)   # unclosed \text{ (OCR) — orphan brace
                                         # would join a math run as 중괄호
    # valid bare \frac/\sqrt/_KEEP_CMD: masked past the residue scrub
    own = kept is None
    kept = [] if own else kept

    def _keep_frac(m):
        # canonicalize NOW: this span is restored after the SPAN loop has run,
        # so it is the one span _latexify would otherwise never see (leaving
        # "^{A}" braced and any unicode math inside it unconverted)
        body = _latexify(f"{m.group(1)}\\frac{{{m.group(2)}}}{{{m.group(3)}}}")
        kept.append(body)
        return f"\x01{len(kept) - 1}\x01"

    def _keep(m):
        kept.append(_latexify(m.group()))
        return f"\x01{len(kept) - 1}\x01"

    s = _BARE_FRAC.sub(_keep_frac, s)
    s = _BARE_SQRT.sub(_keep, s)
    s = _BARE_KEEP.sub(_keep, s)
    s = _ENV_RESIDUE.sub(" ", s)
    s = _BARE_CMD_RE.sub(lambda m: _BARE_CMD[m.group(1)], s)

    def scripts(table):
        def repl(m):
            try:
                return "".join(table[c] for c in m.group(1))
            except KeyError:
                return m.group()      # no unicode form (e.g. 'q') — leave as-is
        return repl

    s = _BARE_SUP_RE.sub(scripts(_INV_SUP), s)
    s = _BARE_SUB_RE.sub(scripts(_INV_SUB), s)
    s = _RESIDUE_CMD.sub(" ", s)
    s = s.replace("\\", " ")
    return _FRAC_MASK.sub(lambda m: f"${kept[int(m.group(1))]}$", s) if own else s


def _eject_list_markers(s):
    """Split leading list markers off a run: "(1) 45" -> ("(1) ", "45"),
    "(3)(2)" -> ("(3) (2) ", ""). A no-space marker followed by non-marker math
    ("(2)(x+1)") is a product and is left intact. Returns ("", s) when absent."""
    lead, rest = "", s
    while (m := _LIST_MARKER.match(rest)):
        gap = m.end() > len(m.group(1))           # whitespace followed the marker
        nxt = rest[m.end():]
        if not gap and nxt[:1] == "(" and not _LIST_MARKER.match(nxt) and _is_math(nxt):
            break
        lead += m.group(1) + " "
        rest = nxt
    return lead, rest


def _eject_problem_number(s):
    """Split a leading problem number off a math span: "5. (3x+4)..." ->
    ("5. ", "(3x+4)..."). OCR sometimes swallows it into the math, where it
    would be verbalized as "5 마침표 곱하기". Returns ("", s) when absent."""
    m = _PROBLEM_NO.match(s)
    if m:
        return f"{m.group(1)}. ", s[m.end():]
    return "", s


_CLOSERS = {")": "(", "]": "[", "}": "{"}


def _ends_hangul(s):
    """True if the last NON-SPACE character of s is Hangul. The grade-label
    guard has to see past a space: "(초 3-4)" is as much a label as "(초3-4)"."""
    s = s.rstrip()
    return bool(s) and "가" <= s[-1] <= "힣"


def _split_trailing_close(s):
    """Split (body, orphan_closers) at trailing ')'/']'/'}' that have no opener
    of their own inside s — the opener sits outside the run (Hangul split it
    off), so keeping them speaks a "괄호 닫고" with nothing ever opened."""
    cut = len(s)
    while cut and s[cut - 1] in _CLOSERS:
        body, ch = s[:cut], s[cut - 1]
        if body.count(ch) <= body.count(_CLOSERS[ch]):
            break                     # this closer has its own opener inside s
        cut -= 1
    return s[:cut], s[cut:]


def _split_unmatched_paren(s):
    """Split (math, rest) at the first '(' or '[' that never closes — an
    unmatched opener inside a math run is always mis-captured prose ('q(p, q는
    상수)', or the '[1' of a '[1단계]' header whose ']' Hangul split away)."""
    depth, cut = 0, None
    for i, ch in enumerate(s):
        if ch in "([":
            if depth == 0:
                cut = i               # start of a group not yet closed
            depth += 1
        elif ch in ")]":
            depth = max(depth - 1, 0)
            if depth == 0:
                cut = None            # that group closed -> balanced so far
    if depth > 0 and cut is not None:
        return s[:cut], s[cut:]
    return s, ""


# ------------------------------------------------------------------ wrapping


# a comma next to a kept command, as in the list "1, 2, \frac{1}{2}, 3"
_KEPT_COMMA = re.compile("(?<=\x01),(?= )|,(?= +\x01)")


def _split_kept_lists(s):
    """Put \\x02 after the commas of a LIST that holds a kept command, so each
    item is its own run: one span over the whole list is read "1 콤마 2 콤마 …".
    A comma inside brackets stays: "(\\frac{1}{2}, 3)" is one point."""
    def repl(m):
        line = s[s.rfind("\n", 0, m.start()) + 1:m.start()]
        inside = sum(line.count(c) for c in "([") > sum(line.count(c) for c in ")]")
        return "," if inside else ",\x02"
    return _KEPT_COMMA.sub(repl, s)


def _wrap_bare(text, kept=()):
    """Wrap the bare math runs of a prose part. kept: the commands
    _delatex_prose left as "\\x01<index>\\x01"; one inside a wrapped run goes
    back in as it is, one left outside becomes its own $..$ span."""
    def unmask(s, wrap):
        return _FRAC_MASK.sub(lambda k: wrap % kept[int(k.group(1))], s)

    def repl(m):
        run = m.group()
        core = run.strip(" .,:")                      # keep .,:/space adjacent to Korean outside
                                                      # (a ratio ':' is interior, a label ':' is edge)
        if not core:
            return run
        i = run.find(core)
        j = i + len(core)
        # An orphan bracket belongs to PROSE: its partner sits outside the run
        # (Hangul split it off, as in "그래프(초3-4)"). Eject both kinds BEFORE
        # _is_math, or a dangling bracket passes as the "parentheses" signal and
        # drags a label into the span — "초 3 빼기 4 괄호 닫고", an unopened
        # bracket word on a grade range that is not subtraction at all.
        core, tail = _split_trailing_close(core)
        core, after = _split_unmatched_paren(core)
        tail = after + tail
        if not core or _CONNECTOR_ONLY.match(core) or not _is_math(core):
            if _ENGLISH_WORD.search(core) and _SIG_UNI.search(core):
                return run.translate(_SILENT_KO)
            return run
        if _GRADE_RANGE.fullmatch(core) and _ends_hangul(m.string[:m.start()]):
            return run
        lead, rest = _eject_problem_number(core)
        if lead and _is_math(rest):                   # still math without the number
            core = rest
        else:
            lead = ""
        bare = None if lead or run[:i].strip() else _BARE_PROBLEM_NO.match(core)
        if bare and _is_math(core[bare.end():]):
            before = m.string[:m.start()].rstrip(" \t")
            if not before or before.endswith("\n"):   # only at the start of a line
                lead, core = bare.group(), core[bare.end():]
        mlead, mrest = _eject_list_markers(core)
        if mlead:
            if not mrest.strip() or not _is_math(mrest):
                return run                            # marker(s) + non-math: prose
            lead += mlead
            core = mrest
        mclose = _LEAD_CLOSE.match(core)
        if mclose:
            if not _is_math(core[mclose.end():]):
                return run
            lead += mclose.group()
            core = core[mclose.end():]
        core, more = _split_trailing_close(core)   # a lead ejection can orphan
        tail = more + tail                         # a closer it used to match
        if (ml := _LETTER_LABEL.match(core)) and _is_math(core[ml.end():]):
            lead += f"{ml.group(1)}: "
            core = core[ml.end():]
        if not core.strip():
            return run
        math = unmask(_latexify(core, literal_braces=True), "%s")
        return f"{run[:i]}{lead}${math}${tail}{run[j:]}"
    return unmask(RUN.sub(repl, text), "$%s$")


def _emit_inline(inner):
    """Wrap an inline math span, repairing delimiters that swallowed prose: a
    leading problem number and everything from an unmatched '(' onward are
    ejected back to prose. Anything else is left intact — never drop content."""
    lead, rest = _eject_problem_number(inner)
    if lead and _is_math(rest):      # guard as in _wrap_bare: "$3. 14$" is a
        inner = rest                 # decimal, not a problem number plus math
    else:
        lead = ""
    mlead, mrest = _eject_list_markers(inner)
    if mlead and not _OPERATOR_NEXT.match(mrest):    # "(3) \\times (4)" is a product
        lead += mlead
        inner = mrest
    math, after = _split_unmatched_paren(inner)
    core = f"${_latexify(math)}$" if math.strip() else math
    return f"{lead}{core}{after}"


# "원점을 지닌다", "점 (0, 1)을 지닌다": a graph passes through (지난다) a point;
# the OCR reads 난 as 닌. Only after a point, where 지닌다 (to possess) is not said:
# the word 점 on its own (not 장점, 공통점) and then only the point's name or
# coordinates, no further words ("점수가 가장 높은 학생을 지닌다").
_PASSES = re.compile(r"((?<![가-힣])(?:원점|점\s*[A-Z]?\s*\$?\(?[^.\n①-⑮가-힣]{0,24}?\)?\$?)[을를]\s*)지닌다")
# a choice mark the OCR pulled into the formula after it: $$\textcircled{1}\frac{3}{5}$$
# was read "1 5 분의 3". Only 1-5 at the very start of a span: \textcircled{7}
# elsewhere is as often ㉠ as ⑦. Matched against the inside of a span that SPAN
# found: in the whole text a "$" before it may be the END of the span before.
_CHOICE_IN_MATH = re.compile(r"\s*\\textcircled\s*\{\s*([1-5])\s*\}\s*")
# "$38\mathrm{cm}$ $^2$": the exponent of a unit, cut off into its own span
_SPLIT_POWER = re.compile(r"(\\mathrm\s*\{[^{}]+\})\s*\$\s*\$\s*(\^\s*(?:\{[23]\}|[23]))\s*\$")
# "48 \, \mathrm{cm}^2": a thin space between a number and its unit made it a product
_NUM_UNIT_GAP = re.compile(r"(\d)\s*(?:\\[,;: ]|~)+\s*(?=\\mathrm\s*\{|(?:cm|mm|km|m|kg|g|mL|L)(?![A-Za-z]))")
# "(x − 1)$^{2}$ + 3": the OCR marked only the exponent as math, so the bracket
# before it stayed prose and was never spoken. A formula that is nothing but a
# superscript or subscript belongs to what comes right before it: it is joined
# back on, and the run is then wrapped as math like any other. Only after a
# digit, a Latin letter or a closing bracket, so a Korean word is never pulled in.
_LONE_SCRIPT = re.compile(r"(?<=[0-9A-Za-z)\]])[ \t]*\$\s*([\^_])\s*(\{[^{}$]*\}|[0-9A-Za-z])\s*\$")
# "38cm $ ^{2} $": the same cut, with the unit left outside as prose
_PROSE_UNIT_POWER = re.compile(r"(?<![\w$])(\d+(?:\.\d+)?)\s*(cm|mm|km|m)\s*\$\s*\^\s*\{?\s*([23])\s*\}?\s*\$")
# \boxed{\boxed{\boxed{\Box \boxed}}}: a blank the OCR drew as boxes in boxes
_BOX_NEST = re.compile(r"\\boxed\s*\{(?:\s|\\Box|□|\\boxed(?![a-zA-Z{])|\\boxed\s*\{\s*\})*\}")
# a formula with Chinese characters or the replacement character in it is an
# icon or a decoration the OCR tried to read (a difficulty mark, a mascot):
# Korean math worksheets print no hanja inside formulas. Looked for inside a
# span that SPAN found, never across the text: there the closing "$" of one
# formula and the opening "$" of the next pair up around a hanja in the prose
# between them, and the prose is deleted.
_NOISE = re.compile("[\u4e00-\u9fff\ufffd]")


def _unnest_boxes(text):
    for _ in range(12):
        text, n = _BOX_NEST.subn(r"\\Box ", text)
        if not n:
            break
    return text


# Two complete formulas on one line with a wide gap and nothing else between
# them are two columns ("① $2 \times 3$  $2^3 \times 3^2$", a 최대공약수 and a
# 최소공배수): read with no break they were heard as one product. A comma goes
# between. Not when the first ends in an operator or the second starts with
# one, a unit or a command: those are one formula the OCR cut in two.
_INLINE_SPAN = re.compile(r"(\$[^$\n]+\$)")
_SPAN_COMPLETE_END = re.compile(r"(?:[0-9A-Za-z)}]|\\Box)\s*\$$")
_SPAN_PLAIN_START = re.compile(r"\$\s*[0-9A-Za-z(]")


def _column_gaps(text):
    if "$  " not in text and "$\t" not in text:
        return text
    lines = text.split("\n")
    for k, line in enumerate(lines):
        if "$$" in line:
            continue
        parts = _INLINE_SPAN.split(line)
        for i in range(1, len(parts) - 2, 2):
            gap = parts[i + 1]
            if (len(gap) >= 2 and not gap.strip() and _SPAN_COMPLETE_END.search(parts[i])
                    and _SPAN_PLAIN_START.match(parts[i + 2])):
                parts[i + 1] = ", "
        lines[k] = "".join(parts)
    return "\n".join(lines)


# Korean labels the OCR reads as something else (measured 2026-12-18 on every
# page of the held-out, 58-page and self-made sets where they occur):
#   ㉠ -> ⑦ (9 of 10) or \textcircled{7} in a formula, never ㉠;
#   ㉡ -> ⑧ after a formula, ☺ in a sentence (4 of 4), once Ⓝ;
#   ㉮ ㉯ (grading steps) -> ⑦ ⑧;  ㄱ in a 보기 list -> "7.". (ㄱ and ㄴ in a choice
#   both came out ¬ once: not consistent, so not repaired.)
# Choices stop at ⑤, so a circled ⑦ or above is a misread label: ⑦ ⑧ ⑨ … map in
# order to ㉠ ㉡ ㉢ …, or to ㉮ ㉯ ㉰ … on a grading table (단계 / 채점) or after ◀.
_CIRCLED_HIGH = re.compile(r"[⑦-⑳]|\\textcircled\s*\{\s*([7-9]|1\d)\s*\}")
_CIRCLED_NUM = {ch: i for i, ch in enumerate("⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳")}
_GRADING = re.compile(r"단계|채점|배점|◀")
_LIST_LABEL = re.compile(r"^(\s*)(7|[가-하]|[ㄱ-ㅎ])\.(?=\s)")
_JAMO_SEQ = "ㄱㄴㄷㄹㅁㅂㅅ"
_SYLLABLE_OF = dict(zip("나다라마바사", "ㄴㄷㄹㅁㅂㅅ"))


def _korean_labels(text):
    if "⑥" not in text:                       # a page that really has a sixth choice: leave it
        def circled(m):
            n = _CIRCLED_NUM.get(m.group(0), None)
            if n is None:
                n = int(m.group(1)) - 7
            near = text[max(0, m.start() - 400):m.start() + 60]
            base = 0x326E if _GRADING.search(near) else 0x3260        # ㉮… or ㉠…
            return chr(base + n) if n < 14 else m.group(0)
        text = _CIRCLED_HIGH.sub(circled, text)
    text = text.replace("☺", "㉡").replace("Ⓝ", "㉡")
    # a 보기 list ㄱ. ㄴ. ㄷ. whose first label came out "7." and later ones as 나. 다.
    lines = text.split("\n")
    labels = [(i, m) for i, l in enumerate(lines) if (m := _LIST_LABEL.match(l))]
    for k, (i, m) in enumerate(labels):
        if m.group(2) != "7":
            continue
        nxt = labels[k + 1] if k + 1 < len(labels) else None
        if not nxt or nxt[0] - i > 6 or nxt[1].group(2) not in ("ㄴ", "나"):
            continue
        want = 0
        for j, mm in labels[k:]:
            lab = mm.group(2)
            if lab not in ("7", _JAMO_SEQ[want], {v: s for s, v in _SYLLABLE_OF.items()}.get(_JAMO_SEQ[want])):
                break
            lines[j] = mm.group(1) + _JAMO_SEQ[want] + "." + lines[j][mm.end():]
            want += 1
            if want == len(_JAMO_SEQ):
                break
    return "\n".join(lines)


def _angle_pairs(inner):
    if "<" not in inner or "," not in inner:
        return inner
    for _ in range(4):                    # nested: <<a, 3>, 3>
        inner, n = _ANGLE_PAIR.subn(lambda m: "\\langle " + m.group(1) + "\\rangle ", inner)
        if not n:
            break
    return inner


def _eject_choice(inner):
    """Split choice marks off the start of a span: "\\textcircled{1}\\frac{3}{5}"
    -> ("① ", "\\frac{3}{5}"). Returns ("", inner) when there is none."""
    lead = ""
    while (m := _CHOICE_IN_MATH.match(inner)):
        lead += "①②③④⑤"[int(m.group(1)) - 1] + " "
        inner = inner[m.end():]
    return lead, inner


def _clock_at(m):
    if _RATIO_BEFORE.search(m.string[max(m.start() - 12, 0):m.start()]):
        return m.group()
    return f"{m.group(1)}시" + ("" if m.group(2) == "00" else f" {int(m.group(2))}분")


def normalize_math(text):
    """Normalize all math in OCR markdown to canonical inline $...$ LaTeX."""
    for bad, good in _OCR_TYPOS:
        text = text.replace(bad, good)
    text = _PASSES.sub(r"\1지난다", text)
    text = _korean_labels(text)
    text = _SIMILAR_TILDE.sub("∽", text)
    text = _SPLIT_POWER.sub(r"\1\2$", text)
    text = _PROSE_UNIT_POWER.sub(r"$\1\2^\3$", text)
    text = _LONE_SCRIPT.sub(r"\1\2", text)
    text = _NUM_UNIT_GAP.sub(r"\1", text)
    if "\\boxed" in text:
        text = _unnest_boxes(text)
    text = _MD_HEADING.sub("", text)
    text = _MD_BOLD.sub(r"\1", text)
    text = _CLOCK_AT.sub(_clock_at, text)
    if _RAY_AS_LENGTH.search(text):
        text = _RAY.sub(lambda m: "\\overline{" + m.group(1) + "}", text)
    text = _VEC.sub(lambda m: "\\text{벡터}" + (m.group(1) or m.group(2)), text)
    text = text.replace("☐", "□").replace("▢", "□")   # box-char variants
    text = TABLE.sub(_table_text, text)
    text = HTML_BLOCK.sub(" ", text)
    text = _DOLLAR_ENV.sub(r"\1", text)   # "$ \begin..\end $" -> bare env
    text = _BOXED.sub(r"□\1", text)       # \boxed{..} -> fill-in-blank box
    text = _QUAD.sub("사각형 ", text)      # □ABCD -> 사각형 ABCD (not a blank)
    text = _QUAD_SIMILAR.sub(r"사각형 $\1$ 와 사각형 $\2$ 는 닮음", text)
    text = _REMAINDER.sub(r"\1\\text{몫 }\2\\text{ 나머지 }\3", text)   # 13÷4=3⋯1
    text = text.replace("⋯", "…")         # leftover sequence ellipses -> prose
    text = _MIXED_SPAN.sub(r"$\1", text)  # 2$\frac{1}{3}$ -> $2\frac{1}{3}$
    text = _MIXED_TWO_SPANS.sub(r"\1", text)
    text = _MIXED_GAP.sub(r"$\1", text)
    text = _PAREN_UNIT.sub(r"\1", text)
    text = _PAREN_UNIT_BARE.sub(r"\1\2", text)
    text = _DOTEQ.sub(r"\\approx ", text)
    text = _ARC_OVERSET.sub(r"\\widehat{\1}", text)
    text = _ARC_PROSE.sub(r"$\\widehat{\1}$", text)
    text = _HANGUL_ARG2.sub(r"\1{\\text{\2}}", text)
    text = _HANGUL_ARG1.sub(r"\1{\\text{\2}}", text)

    # Mask \text{..} bodies so a GENUINE math span whose only Hangul lives in
    # \text arguments isn't rejected by SPAN's no-Hangul rule and shredded.
    masked = []

    def _mask(m):
        masked.append(m.group(1))
        return "\\text{\x00" + str(len(masked) - 1) + "\x00}"

    text = _TEXT_CMD.sub(_mask, text)
    # existing \text bodies are masked now, so any Hangul still inside an env
    # body is bare (piecewise conditions) — wrap it in \text and mask again
    text = _ENV_BLOCK.sub(
        lambda m: _HANGUL_RUN.sub(lambda h: "\\text{" + h.group(0) + "}", m.group(0)),
        text)
    text = _TEXT_CMD_UNMASKED.sub(_mask, text)  # skip already-masked bodies:
    # re-masking them nests sentinels and the single unmask pass would leak them

    def noise(part):
        return _NOISE.search(_TEXT_MASK.sub(lambda m: masked[int(m.group(1))], part))

    # SPAN.split alternates prose and span. Told apart by position, not by how a
    # part starts: prose can begin with "$" or with a \begin that never closes,
    # and read as a span it took the rest of the page into the formula.
    out = []
    for n, part in enumerate(SPAN.split(text)):
        if not part:
            continue
        if n % 2 == 0:
            part = _TRIG_POW.sub(
                lambda m: _TRIG_KO[m.group(1)] + ("제곱 " if m.group(2) == "2" else "세제곱 "), part)
            part = _TRIG.sub(lambda m: _TRIG_KO[m.group(1)], part)
            kept = []
            part = _INNER_MARKER.sub("\\1\x02\\2\x02", _delatex_prose(part, kept))
            if kept:
                part = _split_kept_lists(part)
            out.append(_wrap_bare(part, kept).replace("\x02", ""))
        elif part.startswith("$") and noise(part):
            out.append(" ")                               # an icon read as a formula
        elif part.startswith("$$"):
            lead, inner = _eject_choice(_angle_pairs(part[2:-2]))
            # "$$(2)\sqrt{\frac{3}{7}},\sqrt{\frac{5}{7}}$$": a part label the OCR
            # put inside the formula was read "2 곱하기 루트 ..."
            if (m := _LABEL_IN_DISPLAY.match(inner)):
                lead, inner = f"{lead}({m.group(1)}) ", inner[m.end():]
            elif (m := _LETTER_LABEL.match(inner)):
                lead, inner = f"{lead}{m.group(1)}: ", inner[m.end():]
            out.append(lead + (f"$${_latexify(inner)}$$" if inner.strip() or not lead else ""))
        elif part.startswith(r"\begin"):
            out.append(f"$${_latexify(part)}$$")          # bare env -> $$..$$
        elif part.startswith("$"):
            lead, inner = _eject_choice(_angle_pairs(part[1:-1]))
            if (m := _LETTER_LABEL.match(inner)):
                lead, inner = f"{lead}{m.group(1)}: ", inner[m.end():]
            if (_GRADE_RANGE.fullmatch(inner.strip())
                    and _ends_hangul(out[-1] if out else "")):
                out.append(inner.strip())         # "조$1-2$" label, not math
            else:
                out.append(lead + _emit_inline(inner))
        elif part.startswith(r"\("):
            out.append(_emit_inline(part[2:-2]))          # \(..\) -> $..$
        else:
            out.append(f"$${_latexify(part[2:-2])}$$")    # \[..\] -> $$..$$
    out = _TEXT_MASK.sub(lambda m: masked[int(m.group(1))], "".join(out))
    return _column_gaps(_PAREN_UNIT_AFTER_OPERAND.sub(
        lambda m: " " + (re.sub(r"^m", r"\\mathrm{m}", m.group(1)) if m.group(1).startswith("m") else m.group(1)), out))


# ------------------------------------------------------------------ CLI


def main():
    args = sys.argv[1:]
    if not args:
        sys.exit("usage: normalize.py <file.md> | --dir FOLDER | -")
    if args[0] == "--dir":
        folder = Path(args[1]) if len(args) > 1 else Path(".")
        mds = sorted(p for p in folder.glob("*.md") if not p.name.endswith(".norm.md"))
        for p in mds:
            dst = p.with_suffix(".norm.md")
            dst.write_text(normalize_math(p.read_text(encoding="utf-8")), encoding="utf-8")
            print(f"{p.name} -> {dst.name}")
        if not mds:
            print(f"No .md files in {folder}")
    elif args[0] == "-":
        sys.stdout.write(normalize_math(sys.stdin.read()))
    else:
        sys.stdout.write(normalize_math(Path(args[0]).read_text(encoding="utf-8")))


if __name__ == "__main__":
    main()
