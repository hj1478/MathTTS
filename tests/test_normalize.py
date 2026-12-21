"""Regression tests for normalize.py, from its documented contract (issue #6).

The SHOULD-NOT cases matter as much as the SHOULD cases: they are what stops
the heuristic from wrapping ordinary Korean text as if it were math.
"""

import pytest


from pipeline.normalize import normalize_math

TRANSFORMS = [
    # unicode -> LaTeX
    ("넓이가 x²이다", "넓이가 $x^2$이다"),
    ("x ≤ 3", r"$x \leq 3$"),
    ("3 × 4", r"$3 \times 4$"),
    ("√n", r"$\sqrt{n}$"),
    ("원주율 π", "원주율 $\\pi$"),
    ("$x²$", "$x^2$"),
    # bare runs with a clear math signal get wrapped
    ("3x", "$3x$"),
    ("x-y", "$x-y$"),
    ("2+3", "$2+3$"),
    ("(x+1)", "$(x+1)$"),
    # single-char super/subscripts lose braces; multi-char keep them
    ("$x^{2}$", "$x^2$"),
    ("$x^{10}$", "$x^{10}$"),
    ("$a_{1}$", "$a_1$"),
    ("$a_{10}$", "$a_{10}$"),
    # delimiter canonicalization
    (r"\(x+1\)", "$x+1$"),
    (r"\[x+1\]", "$$x+1$$"),
    (r"\begin{aligned}x&=1\\y&=2\end{aligned}",
     r"$$\begin{aligned}x&=1\\y&=2\end{aligned}$$"),
    ("$$x^2+1$$", "$$x^2+1$$"),
    # \sqrt argument grouping: digits group greedily, letters stay single
    (r"$\sqrt 10$", r"$\sqrt{10}$"),
    (r"$\sqrt a$", r"$\sqrt{a}$"),
    (r"$\sqrt(25)$", r"$\sqrt{25}$"),
    # a signed operand is still an operator signal
    ("x=-1일 때", "$x=-1$일 때"),
    ("x<-1 또는 x>2", "$x<-1$ 또는 $x>2$"),
    # bare LaTeX in prose keeps its meaning instead of being scrubbed
    (r"x \le 3일 때", r"$x \leq 3$일 때"),
    (r"x \ne 0", r"$x \neq 0$"),
    (r"\alpha+\beta의 값", r"$\alpha +\beta$의 값"),
    (r"\angle ABC=30^{\circ}", r"$\angle ABC=30°$"),
    (r"\triangle ABC의 넓이", r"$\triangle ABC$의 넓이"),
    (r"\sqrt{2}의 값", r"$\sqrt{2}$의 값"),            # not $\sqrt \{2\}$ (중괄호)
    (r"2\sqrt{3}이다", r"$2\sqrt{3}$이다"),
    (r"\overline{AB}의 길이", r"$\overline{AB}$의 길이"),
    (r"\dfrac{1}{2}배", r"$\frac{1}{2}$배"),
]

# Deliberate non-transforms: erring toward NOT wrapping when unsure.
UNCHANGED = [
    "x의 값",                    # wrapping would risk A형 -> $A$형
    "A형과 B형",
    "3.14",                      # bare number
    "7. 다음 물음에 답하시오.",   # list numbering
    "가격은 $5달러$이다",         # $..$ containing Hangul is not math
    "초1-2 단원평가",              # grade label, still not subtraction
]


@pytest.mark.parametrize("src,expected", TRANSFORMS)
def test_transforms(src, expected):
    assert normalize_math(src) == expected


@pytest.mark.parametrize("src", UNCHANGED)
def test_left_alone(src):
    assert normalize_math(src) == src


def test_stray_dollar_does_not_swallow_prose():
    # "$5 이고 값은 $" contains Hangul, so the stray '$' cannot pair up and
    # swallow the prose; the real span at the end is already canonical.
    src = "가격은 $5 이고 값은 $3(x+1)$"
    assert normalize_math(src) == src


def test_unmatched_paren_repair():
    # _emit_inline: real q1 OCR put the closing '$' too late, swallowing
    # '(p, q' + prose. The span is split at the unmatched '(' so trailing
    # prose is ejected from the math span. The only place normalize.py
    # deliberately cuts up content it was handed.
    src = r"$p\leq k<q(p, q$는 소수)"
    assert normalize_math(src) == r"$p\leq k<q$(p, q는 소수)"


def test_balanced_parens_not_ejected():
    src = "$f(x)=2(x+1)$"
    assert normalize_math(src) == src


@pytest.mark.parametrize("src,_", TRANSFORMS)
def test_idempotent(src, _):
    once = normalize_math(src)
    assert normalize_math(once) == once


def test_text_masks_never_leak():
    # regression: the second \text-masking pass must skip already-masked
    # bodies, or the single unmask pass restores a bare \x00N\x00 sentinel
    # instead of the Hangul body (found on the hangul-text-in-math case)
    src = (r"즉, $ \frac{(9\text{와 }12\text{의 공배수})}"
           r"{(26\text{과 }13\text{의 공약수})} $의 꼴이어야 한다.")
    out = normalize_math(src)
    assert "\x00" not in out
    assert "공배수" in out and "공약수" in out


def test_dollar_env_leaves_block_math_alone():
    # regression: the "$ \begin..\end $" -> bare-env rule must not fire on the
    # inner dollars of an already-canonical $$..$$ block (broke idempotency)
    src = r"$$\begin{aligned}x&=1\\y&=2\end{aligned}$$"
    assert normalize_math(src) == src


# --- orphan brackets: their partner was split off by Hangul, so they are prose

@pytest.mark.parametrize("src", [
    "## 막대/꺾은선그래프(초3-4)",   # grade label, not "3 빼기 4 괄호 닫고"
    "## 소수의 곱셈 (초5-6)",
    "## 그래프 (초 3-4)",            # the guard must see past the space
    "(초1-2)",
    "중1-1 단원평가",
])
def test_grade_label_survives_a_wrapping_paren(src):
    # the heading mark itself goes (test_markdown_marks_are_dropped)
    assert normalize_math(src) == src.removeprefix("## ")


# --- markdown marks: on no page, but the voice reads each "#" and "*" aloud

@pytest.mark.parametrize("src, want", [
    ("## 조건\n\n1. 다음을 구하시오.", "조건\n\n1. 다음을 구하시오."),
    ("# KMA 수학\n### 제1절. 이차방정식", "KMA 수학\n제1절. 이차방정식"),
    ("**문제 5** 일차방정식", "문제 5 일차방정식"),
    ("C# 은 그대로, 3 #4 도", "C# 은 그대로, 3 #4 도"),   # only a heading mark at a line start
])
def test_markdown_marks_are_dropped(src, want):
    assert normalize_math(src) == want


# --- arrays keep their column spec: without it temml cannot parse the span,
# --- it is salvaged, and the whole problem loses its audio

@pytest.mark.parametrize("src, want", [
    (r"$\left\{\begin{array}{l} x+y=5 \\ 2x-y=1 \end{array}\right.$",
     r"$\left\{\begin{array}{l} x+y=5 \\ 2x-y=1 \end{array}\right.$"),
    (r"$\begin{array}{c|c} x & y \\ \hline 1 & 2 \end{array}$",
     r"$$\begin{array}{c|c} x & y \\ \hline 1 & 2 \end{array}$$"),
    # an empty first row and empty leading cells still go, spec or not
    (r"$$\begin{array}{ll} \\ & x=1 \\ & y=2 \end{array}$$",
     r"$$\begin{array}{ll} x=1 \\ y=2 \end{array}$$"),
    # one unaligned row: unwrapped, and the spec is not left to be spoken
    (r"$\begin{array}{l} x=1 \end{array}$", "$$x=1$$"),
    (r"$\begin{array}{r} -4, 2 \end{array}$", "$$-4, 2$$"),
])
def test_array_column_spec(src, want):
    assert normalize_math(src) == want


@pytest.mark.parametrize("src, want", [
    (r"$\overline{AB} // \overline{CD}$", r"$\overline{AB} \parallel \overline{CD}$"),
    ("AB//CD 일 때", r"$AB \parallel CD$ 일 때"),
    ("1/2", "$1/2$"),                                 # one slash is still a division
])
def test_double_slash_is_parallel(src, want):
    assert normalize_math(src) == want


@pytest.mark.parametrize("src, want", [
    ("10 (13+5i)+(7i-11)-2i를 계산하면?", "10 $(13+5i)+(7i-11)-2i$를 계산하면?"),
    ("앞 문장\n11 x+y=3일 때", "앞 문장\n11 $x+y=3$일 때"),
    ("값은 10 (x+1)이다", "값은 $10 (x+1)$이다"),          # not at the start of a line
    ("3 x 2=6", "$3 x 2=6$"),                              # x as a times sign
    ("2021 (x+1)=3", "$2021 (x+1)=3$"),                    # too long for a problem number
])
def test_bare_problem_number_stays_out_of_the_math(src, want):
    assert normalize_math(src) == want


def test_orphan_closer_is_ejected_from_the_span():
    # the "(" sits outside the run (Hangul split it off), so a ")" left inside
    # the span would be spoken as a "괄호 닫고" that never opened
    assert normalize_math("(가로 3+4)") == "(가로 $3+4$)"
    # a genuinely balanced pair still belongs to the math
    assert normalize_math("점 P(a+1)") == "점 $P(a+1)$"


# --- units inside a math span (SRE spells a bare unit out letter by letter)

@pytest.mark.parametrize("src,expected", [
    ("$r = 3 cm$", r"$r = 3\mathrm{cm}$"),      # space-separated, was "3 c m"
    ("$145cm$", r"$145\mathrm{cm}$"),
    (r"$\Box cm$", r"$\Box \mathrm{cm}$"),
    ("□ cm", r"$\Box \mathrm{cm}$"),            # □ -> "\Box " leaves 2 spaces
])
def test_units_become_mathrm(src, expected):
    assert normalize_math(src) == expected


# --- a leading "N." is only a problem number when the rest is still math

def test_decimal_span_is_not_split_as_a_problem_number():
    assert normalize_math("$3. 14$") == "$3. 14$"
    assert normalize_math("접수 2026. 07. 21(화)") == "접수 2026. 07. 21(화)"


def test_problem_number_ejection_still_works():
    assert normalize_math("$5. (3x+4)$") == "5. $(3x+4)$"


# --- table cells are problem data: never drop a row the OCR malformed

def test_table_row_without_cell_tags_keeps_its_text():
    src = "<table><tr><td>2, 4, 6</td></tr><tr>8, 10, 12</tr></table>"
    out = normalize_math(src)
    assert "2, 4, 6" in out and "8, 10, 12" in out


def test_truncated_table_does_not_leak_markup():
    out = normalize_math("<table><td>12</td>")
    assert "<" not in out and "12" in out


# --- a clock time is not a 비례식 (the ratio signal made it "14 콜론 00")

@pytest.mark.parametrize("src", [
    "1) 2026.06.24(수) 14:00 문제 공개",
    "회의는 09:30 시작",
    "2:05 시작",
])
def test_clock_time_is_not_wrapped_as_a_ratio(src):
    assert normalize_math(src) == src


@pytest.mark.parametrize("src, want", [
    ("3:30에 만나서 5:00부터 12:05까지", "3시 30분에 만나서 5시부터 12시 5분까지"),
    ("2:00 에 만나자", "2시 에 만나자"),
    ("비는 3:4이다", "비는 $3:4$이다"),              # a ratio stays a ratio
    ("$3:30=1:10$", "$3:30=1:10$"),
])
def test_clock_time_before_a_time_particle_is_written_out(src, want):
    assert normalize_math(src) == want


def test_vector_is_named_before_its_letter():
    # SRE reads \vec{a} "a 오른쪽 화살표", the same words as for x \to …
    assert normalize_math(r"$\vec{a}+\vec b$") == r"$\text{벡터}a+\text{벡터}b$"
    # 반직선 AB in middle school: left alone when nothing says it is a length
    assert normalize_math(r"$\overrightarrow{AB}$ 위의 점") == r"$\overrightarrow{AB}$ 위의 점"


def test_ray_used_as_a_length_is_a_segment():
    # the OCR writes \overrightarrow for the bar over a 선분; a ray has no
    # length, so one "= 2" or ratio makes every one in the text a segment
    assert normalize_math(r"$\overrightarrow{AB} \parallel \overrightarrow{DC}$ 이고 $\overrightarrow{AB}=2$") \
        == r"$\overline{AB} \parallel \overline{DC}$ 이고 $\overline{AB}=2$"
    assert "overrightarrow" not in normalize_math(r"$\overrightarrow{AB} : \overrightarrow{DE}$")


def test_ocr_misspellings_found_on_the_58_pages():
    out = normalize_math("최앗값과 절맞감이 옮지 않은 것, 못과 나머지, 꼴로 고치시오 대신 끌로 고치시오")
    assert "최댓값과 절댓값이 옳지 않은 것, 몫과 나머지" in out and "끌로" not in out


def test_root_sign_with_nothing_under_it_still_parses():
    assert normalize_math("표기 대상: ±√, 중첩 근호") == r"표기 대상: $\pm \sqrt{}$, 중첩 근호"


def test_table_padding_after_the_last_number_is_not_a_blank():
    out = normalize_math("<table><tr><td>1,</td><td>2,</td><td>9,</td></tr>"
                         "<tr><td>47,</td><td>59</td><td></td></tr></table>")
    assert "1, 2, 9" in out and "47, 59" in out and "빈칸" not in out
    # a blank between values, or in a row that is not the last, is still said
    out = normalize_math("<table><tr><td>3</td><td></td><td>-2</td></tr></table>")
    assert "빈칸" in out


@pytest.mark.parametrize("src,expected", [
    ("두 수의 비는 3:4 이다", "두 수의 비는 $3:4$ 이다"),
    ("변의 비가 5:12 인 삼각형", "변의 비가 $5:12$ 인 삼각형"),
])
def test_real_ratios_still_wrap(src, expected):
    assert normalize_math(src) == expected


# --- coordinate pairs: "(3, 4)" was split by the answer-key marker rule

@pytest.mark.parametrize("src,expected", [
    ("점 (3, 4)", "점 $(3, 4)$"),          # " 4)" is the pair's 2nd element…
    ("점 (-3, 4)", "점 $(-3, 4)$"),
    ("순서쌍 (2, -3)", "순서쌍 $(2, -3)$"),
    ("구간 [3, 4]", "구간 $[3, 4]$"),       # '[' is a math signal now
])
def test_coordinate_pairs_are_math(src, expected):
    assert normalize_math(src) == expected


@pytest.mark.parametrize("src,expected", [
    ("-5 (2) -5", "$-5$ (2) $-5$"),        # …but a real marker still ejects
    ("1) 다음을 구하시오", "1) 다음을 구하시오"),
    ("[3] 답", "[3] 답"),
    ("[1단계] 다음을", "[1단계] 다음을"),     # orphan '[' — its ']' Hangul split off
])
def test_list_markers_and_orphan_brackets_still_prose(src, expected):
    assert normalize_math(src) == expected


def test_table_cells_are_kept_apart_and_blanks_are_said():
    """"9" and "0.30" in neighbouring cells were one math run, read "90.30"."""
    src = ("<table><tr><td>80 이상</td><td>9</td><td>0.30</td></tr>"
           "<tr><td>3</td><td></td><td>-2</td></tr><tr><td></td><td></td></tr>"
           "<tr><td>a,</td><td>b</td></tr></table>")
    rows = [r for r in normalize_math(src).split("\n\n") if r.strip()]
    assert len(rows) == 3                       # the all-empty row is dropped
    assert "9 0.30" not in rows[0] and rows[0].count(",") == 2
    assert "빈칸" in rows[1]
    assert ",," not in rows[2].replace(" ", "")  # a cell's own comma is not doubled


# --- the rules from the held-out pages, and what they must leave alone

@pytest.mark.parametrize("src,expected", [
    # an icon the OCR read as a formula is dropped...
    ("$$ \\sqrt{(-4)^{2}}= 囗  이旦로 $$ 다음", "  다음"),
    (r"$\text{難}$ $x+1$", "  $x+1$"),
    # ...but a hanja in the PROSE between two formulas takes nothing with it
    ("$x$는 漢字 $y$", "$x$는 漢字 $y$"),
    ("$$y=x^2$$\n\n다음 중 옳은 것은? 圖\n\n$$y=2x$$", "$$y=x^2$$\n\n다음 중 옳은 것은? 圖\n\n$$y=2x$$"),
])
def test_noise_span_is_dropped_but_not_the_prose_between_formulas(src, expected):
    assert normalize_math(src) == expected


@pytest.mark.parametrize("src,expected", [
    (r"$$ \textcircled{1}\frac{3}{5} $$", r"① $$\frac{3}{5}$$"),
    (r"$\textcircled{2} x+1$ $\textcircled{3} x+2$", "② $x+1$ ③ $x+2$"),
    (r"$\textcircled{1}$", "① "),                       # no empty $$ left behind
    # choices stop at ⑤: every \textcircled{7} measured on 2026-12-18 was ㉠
    (r"$\textcircled{7}$", "$㉠$"),
])
def test_choice_mark_leaves_the_formula(src, expected):
    assert normalize_math(src) == expected


def test_choice_mark_after_a_formula_does_not_join_it():
    """The "$" before a bare mark closes the formula before it."""
    out = normalize_math(r"① $x+1$ \textcircled{2} $x+2$")
    assert "$x+1$" in out and "$x+2$" in out and "②$" not in out


@pytest.mark.parametrize("src,expected", [
    ("① 원점을 지닌다", "① 원점을 지난다"),
    ("② 점 (0,1)을 지닌다", "② 점 $(0,1)$을 지난다"),
    ("두 점 A, B를 지닌다", "두 점 A, B를 지난다"),
    ("장점을 지닌다", "장점을 지닌다"),                  # 지닌다: to have
    ("두 그래프는 공통점을 지닌다.", "두 그래프는 공통점을 지닌다."),
    ("점수가 가장 높은 학생을 지닌다", "점수가 가장 높은 학생을 지닌다"),
])
def test_passes_through_only_after_a_point(src, expected):
    assert normalize_math(src) == expected


def test_stem_and_leaf_needs_a_cell_that_says_only_stem():
    plot = ("<table><tr><td>줄기</td><td>잎</td><td></td></tr><tr><td>1</td><td>2</td><td></td></tr>"
            "<tr><td>2</td><td>5</td><td>6</td></tr></table>")
    assert "빈칸" not in normalize_math(plot)
    other = ("<table><tr><td>줄기의 길이</td><td>10</td><td></td></tr>"
             "<tr><td>도수</td><td></td><td></td></tr><tr><td>합</td><td>1</td><td>2</td></tr></table>")
    assert normalize_math(other).count("빈칸") == 3      # blanks to fill in are still said


# --- bare LaTeX in prose

@pytest.mark.parametrize("src,expected", [
    # a script with no unicode form keeps its braces as grouping, not as 중괄호
    ("a_{n+1} = a_{n} + 2", "$a_{n+1} = a_n + 2$"),
    ("S_{n}=n^{2}", "$S_n=n^2$"),
    ("x^{2n+10}", "$x^{2n+10}$"),
    ("a_{n}의 값", "$a_n$의 값"),
    ("2^{N}", "$2^N$"),
    ("÷{(-2)⁴×(-2)}", r"$\div \{(-2)^4\times (-2)\}$"),   # a printed brace still is one
    # a kept command is part of the expression around it
    (r"\log_{2} 8", r"$\log_2 8$"),
    (r"\lim_{x \to 0} f(x)", r"$\lim_{x \to 0} f(x)$"),
    (r"\overline{AB} \perp \overline{CD}", r"$\overline{AB} \perp \overline{CD}$"),
    (r"\overline{AB} = 3", r"$\overline{AB} = 3$"),
    (r"③ +\frac{5}{4}", r"③ $+\frac{5}{4}$"),
    (r"선분 \overline{AB} 의 길이", r"선분 $\overline{AB}$ 의 길이"),
    # ...but the items of a list stay apart (one span is read "1 콤마 2 콤마"),
    # and so does a number a space away from a fraction
    (r"1, 2, \frac{1}{2}, 3", r"1, 2, $\frac{1}{2}$, 3"),
    (r"(\frac{1}{2}, 3)", r"$(\frac{1}{2}, 3)$"),
    (r"10 \frac{1}{2}", r"10 $\frac{1}{2}$"),
    (r"figure \frac{1}{2}", r"figure $\frac{1}{2}$"),
])
def test_bare_latex_in_prose(src, expected):
    assert normalize_math(src) == expected


def test_prose_is_told_from_a_span_by_position():
    """An environment that never closes is prose: it must not take the rest of
    the page into one formula."""
    out = normalize_math("\\begin{cases} x+y=1 \\\\ 다음 물음에 답하시오.\n\n2. 다음 중 옳은 것은?")
    assert "$$" not in out and "cases" not in out
    assert "$x+y=1$" in out and "\n\n2. 다음 중 옳은 것은?" in out
    assert normalize_math("$$") == "$$"                   # not "$$$$"
    assert "cases" not in normalize_math("1. 다음을 풀어라. \\begin{cases} x+y=1 \\\\ x-y=3 \\end{cases")


@pytest.mark.parametrize("src,expected", [
    ("13÷4=3⋯1", r"$13\div 4=$몫 3 나머지 1"),
    # inside a span the words go in \text, or the span would stop being math
    (r"$13 \div 4 = 3 ⋯ 1$", r"$13 \div 4 = \text{몫 }3\text{ 나머지 }1$"),
    (r"$29 \div 6 = 4 \cdots 5$", r"$29 \div 6 = \text{몫 }4\text{ 나머지 }5$"),
    # no division before it: a sequence, or an equation's label
    ("1 2 3 ⋯ 10", "1 2 3 … 10"),
    ("$1+2+3 ⋯ 10$", "$1+2+3 … 10$"),
    (r"$3x+y=21\cdots 1$", r"$3x+y=21\cdots 1$"),
])
def test_remainder_only_after_a_division(src, expected):
    assert normalize_math(src) == expected


@pytest.mark.parametrize("src,expected", [
    (r"$(3) \times (4) = 12$", r"$(3) \times (4) = 12$"),   # an operand, not a marker
    (r"$(2) + 3 = 5$", "$(2) + 3 = 5$"),
    ("$(1) x+1$", "(1) $x+1$"),                              # a marker still leaves
    ("$(1) -5$", "(1) $-5$"),
])
def test_list_marker_in_a_span_is_not_an_operand(src, expected):
    assert normalize_math(src) == expected


@pytest.mark.parametrize("src,expected", [
    ("sin^2 x + cos^2 x = 1", "사인 제곱 x + 코사인 제곱 $x = 1$"),
    (r"\sin^{2} x", "사인 제곱 x"),
    ("tan^3 x", "탄젠트 세제곱 x"),
    ("sin 30°", "사인 $30°$"),
])
def test_trig_word_takes_its_power_along(src, expected):
    assert normalize_math(src) == expected


@pytest.mark.parametrize("src,expected", [
    ("축척이 1:50에 해당", "축척이 $1:50$에 해당"),
    ("속력의 비가 3:30에 가까울 때", "속력의 비가 $3:30$에 가까울 때"),
    ("a:b=2:30에 맞게", "$a:b=2:30$에 맞게"),
    ("준비 3:30에 출발", "준비 3시 30분에 출발"),          # 준비 is not 비
])
def test_ratio_before_a_time_particle_stays_a_ratio(src, expected):
    assert normalize_math(src) == expected


def test_ocr_misspellings_from_the_paddleocr_3_8_runs():
    n = normalize_math
    assert n("절망없이 가장 작은 수는 0이다") == "절댓값이 가장 작은 수는 0이다"
    assert n("가장 가까운 정수의 절맞이 같을 때") == "가장 가까운 정수의 절댓값이 같을 때"
    assert n("a단계의 바둑둑의 개수") == "a단계의 바둑돌의 개수"
    assert n("바둑을 사용하여 모양을 만들") == "바둑돌을 사용하여 모양을 만들"
    assert n("최대 몇 개의 모듈을 만들 수 있는지") == "최대 몇 개의 모둠을 만들 수 있는지"
    assert n("어느 것을 곱해도 향상 자연수가 되는") == "어느 것을 곱해도 항상 자연수가 되는"
    assert n("명세인 것을 <보기>에서 꼬는 것은?") == "명제인 것을 <보기>에서 고른 것은?"
    # the real words stay where the phrase is not the misread one
    assert n("성적이 향상되었다") == "성적이 향상되었다" and n("바둑을 두었다") == "바둑을 두었다"


# --- 2026-12-16: fixes from the judge's remaining flags on the 3.8.0 runs ---

def test_mixed_number_with_a_space_before_its_fraction():
    n = normalize_math
    assert n("우유 2 $\\frac{3}{4}$$L$ 를") == "우유 $2\\frac{3}{4}$$L$ 를"
    assert n("4. 5 $\\frac{1}{2}$ $- 3$ $\\frac{7}{8}$ 을") == "4. $5\\frac{1}{2}$ $- 3\\frac{7}{8}$ 을"
    # a number that starts the line may be a problem number; a decimal is not a whole part
    assert n("2 $\\frac{1}{2}$ 의 역수") == "2 $\\frac{1}{2}$ 의 역수"
    assert n("값은 3.5 $\\frac{1}{2}$") == "값은 3.5 $\\frac{1}{2}$"


def test_unit_in_brackets_after_a_number_is_not_a_product():
    n = normalize_math
    assert n("$2\\times 5 = 90(\\mathrm{cm})$이다") == "$2\\times 5 = 90\\mathrm{cm}$이다"
    assert n("$(8+5)\\times2-4=22(\\text{그루})$의") == "$(8+5)\\times2-4=22\\text{그루}$의"
    assert "90\\mathrm{cm}" in n("$\\times 5$ = 90(cm)이다.")
    assert n("$f(\\text{거리})$") == "$f(\\text{거리})$"


def test_angle_bracket_pairs_are_not_inequalities():
    n = normalize_math
    assert n("$<1, 2> = 1$") == "$\\langle 1, 2\\rangle = 1$"
    assert n("$$<<a,3>,3>=4$$") == "$$\\langle \\langle a,3\\rangle ,3\\rangle =4$$"
    assert n("$a<b, c>d$") == "$a<b, c>d$"


def test_labels_the_ocr_put_inside_a_formula():
    n = normalize_math
    assert n("$ E:2+\\frac{3}{5}=\\frac{13}{5} $") == "E: $2+\\frac{3}{5}=\\frac{13}{5}$"
    assert n("$A:B=2:3$") == "$A:B=2:3$"
    assert n("$$ (2)\\sqrt{\\frac{3}{7}},\\sqrt{\\frac{5}{7}} $$") == "(2) $$\\sqrt{\\frac{3}{7}},\\sqrt{\\frac{5}{7}}$$"
    assert n("$$(2)(x+1)=4$$") == "$$(2)(x+1)=4$$"


def test_similarity_sign_written_as_a_tilde_operator():
    n = normalize_math
    assert n("△ABC ∼ △DEF 이고") == "$\\triangle ABC\\sim \\triangle DEF$ 이고"
    assert n("□ABCD∼□EFGH 일 때") == "사각형 $ABCD$ 와 사각형 $EFGH$ 는 닮음 일 때"
    assert n("1∼5까지") == "1∼5까지"


def test_table_caption_row_and_dropped_marks():
    n = normalize_math
    table = ("<table><tr><td>(단위: 시간)</td><td></td><td></td></tr>"
             "<tr><td>4</td><td>5</td><td>7</td></tr></table>")
    assert n(table).split() == ["(단위:", "시간)", "4,", "5,", "7"]
    blanks = "<table><tr><td>x</td><td></td><td></td></tr><tr><td>4</td><td>5</td><td>7</td></tr></table>"
    assert "빈칸" in n(blanks)
    assert "동그라미표" in n("옳은 것은 표, 틀린 것은 표를 하시오.")


def test_two_formulas_in_columns_get_a_comma():
    n = normalize_math
    assert n("①  $2 \\times 3$  $2^3 \\times 3^2$") == "①  $2 \\times 3$, $2^3 \\times 3^2$"
    assert n("$4a -$  $\\frac{2}{a}$ = 12") == "$4a -$  $\\frac{2}{a}$ = 12"
    assert n("④  $(6 \\times a)$  $\\mathrm{cm}^2$") == "④  $(6 \\times a)$  $\\mathrm{cm}^2$"


# --- 2026-12-17: fixes from the self-made test set ---

def test_unit_in_brackets_with_a_space_before_it():
    n = normalize_math
    assert n("$2\\times 3 = 6 (\\mathrm{km})$") == "$2\\times 3 = 6\\mathrm{km}$"
    assert n("$f(x) = 2 (x+1)$") == "$f(x) = 2 (x+1)$"


def test_approximately_equal_and_arcs():
    n = normalize_math
    assert n("$\\sqrt{2} \\doteq 1.414$") == "$\\sqrt{2} \\approx 1.414$"
    assert n("$\\sqrt{3} \\fallingdotseq 1.732$") == "$\\sqrt{3} \\approx 1.732$"
    assert n("한 원에서 AB⌒ = 6 cm") == "한 원에서 $\\widehat{AB}$ = 6 cm"
    assert n("$\\overset{\\frown}{AB}$") == "$\\widehat{AB}$"


# --- 2026-12-18: Korean labels the OCR reads as circled numbers or digits ---

def test_circled_numbers_from_seven_up_are_korean_labels():
    from pipeline.normalize import _korean_labels as k
    assert k("x=0.444⋯ ……⑦\n\n⑦의 양변에 10을 곱하면 ……⑧\n\n이때, ☺에서 ⑦을 빼면") == \
        "x=0.444⋯ ……㉠\n\n㉠의 양변에 10을 곱하면 ……㉡\n\n이때, ㉡에서 ㉠을 빼면"
    assert k("&2x+5y=9\\cdots\\textcircled{7}\\\\ &x-2y=0\\cdots\\textcircled{8}") == "&2x+5y=9\\cdots㉠\\\\ &x-2y=0\\cdots㉡"
    assert k("<td>단계</td><td>채점 기준</td></tr><tr><td>⑦</td>") == "<td>단계</td><td>채점 기준</td></tr><tr><td>㉮</td>"
    assert k("① 1 ② 2 ③ 3 ④ 4 ⑤ 5 ⑥ 6 ⑦ 7") == "① 1 ② 2 ③ 3 ④ 4 ⑤ 5 ⑥ 6 ⑦ 7"


def test_a_list_label_read_as_seven():
    from pipeline.normalize import _korean_labels as k
    assert k("보기\n\n7. 2+3=5\n\n나. 10은 큰 수이다.\n\n다. 맛있다.\n\nㄹ. 합은 360°") == \
        "보기\n\nㄱ. 2+3=5\n\nㄴ. 10은 큰 수이다.\n\nㄷ. 맛있다.\n\nㄹ. 합은 360°"
    assert k("6. 옳은 것은?\n\n7. x의 값은?\n\n8. 두 수") == "6. 옳은 것은?\n\n7. x의 값은?\n\n8. 두 수"


def test_padding_columns_at_the_right_edge_are_not_blanks():
    padded = ("<table><tr><td>(단위: 분)</td><td></td><td></td><td></td></tr>"
              "<tr><td>7</td><td>8</td><td></td><td></td></tr>"
              "<tr><td>9</td><td>4</td><td></td><td></td></tr></table>")
    assert "빈칸" not in normalize_math(padded)
    # an empty cell in a column that is filled elsewhere is a blank to fill in
    blank = ("<table><tr><td>x</td><td>1</td><td>2</td></tr>"
             "<tr><td>y</td><td>3</td><td></td></tr><tr><td>z</td><td>5</td><td>6</td></tr></table>")
    assert "y, 3, 빈칸" in normalize_math(blank)


def test_a_bracket_ending_in_a_digit_after_an_operator_is_not_a_list_marker():
    assert normalize_math("(x + 1)(x - 4) 를") == "$(x + 1)(x - 4)$ 를"
    assert normalize_math("-5 (2) -5") == "$-5$ (2) $-5$"           # a real marker still ejects


def test_a_formula_that_is_only_an_exponent_joins_the_math_before_it():
    assert normalize_math("이차함수 y = -2(x - 1)$^{2}$ + 3 의 그래프") == "이차함수 $y = -2(x - 1)^2 + 3$ 의 그래프"
    assert normalize_math("변수$^{2}$ 를") == "변수$^2$ 를"            # not after a Korean word


def test_one_letter_and_the_only_colon_before_an_equation_is_a_label():
    assert normalize_math("‘p: x−3=0’") == "‘p: $x-3=0$’"
    assert normalize_math("$q: x^2=4$") == "q: $x^2=4$"
    assert normalize_math("$a : b = 2 : 3$") == "$a : b = 2 : 3$"        # two colons: a ratio


def test_a_unit_in_brackets_after_an_operand_is_not_an_argument():
    assert normalize_math(r"$4\pi (\mathrm{cm}^2)$") == r"$4\pi \mathrm{cm}^2$"
    assert normalize_math("$3x (m^3)$") == r"$3x \mathrm{m}^3$"
    assert normalize_math("$f(m)+g(t)+h(s)+2(m+1)$") == "$f(m)+g(t)+h(s)+2(m+1)$"   # functions stay


LOOP = "{x=−2}\n\n{y=−1}\n\n"


def test_lines_the_ocr_repeated_in_a_loop_are_read_once():
    looped = "8. 연립방정식 {x−2y=0}\n\n{x=2}\n\n{y=b}\n\n" + LOOP * 60
    once = normalize_math("8. 연립방정식 {x−2y=0}\n\n{x=2}\n\n{y=b}\n\n" + LOOP)
    assert normalize_math(looped) == once
    assert once.count("x=-2") == 1 and "y=b" in once


def test_a_loop_the_token_cap_cut_mid_line_leaves_nothing_behind():
    cut = "문제\n\n" + LOOP * 30 + "{x=−2}\n\n{y=\n\n9. 다음 문제"
    assert normalize_math(cut) == normalize_math("문제\n\n" + LOOP + "9. 다음 문제")


def test_what_follows_a_loop_is_kept():
    assert normalize_math("가\n" * 12 + "나\n다") == "가\n나\n다"


@pytest.mark.parametrize("text", [
    "가\n" * 9 + "나",
    "가\n나\n" * 4 + "끝",
    "가\n나\n다\n" * 4 + "끝",
])
def test_a_few_repeats_are_not_a_loop(text):
    assert normalize_math(text) == text


def test_ten_same_lines_or_five_rounds_of_up_to_eight_lines_are_a_loop():
    assert normalize_math("가\n" * 10 + "끝") == "가\n끝"
    assert normalize_math("가\n나\n" * 5 + "끝") == "가\n나\n끝"
    eight = "가\n나\n다\n라\n마\n바\n사\n아\n"
    assert normalize_math(eight * 5 + "끝") == eight + "끝"


def test_no_saved_page_but_the_one_that_looped_is_cut():
    import json
    from pathlib import Path
    from pipeline.normalize import _read_a_loop_once
    cut = set()
    pages = sorted((Path(__file__).resolve().parent.parent / "heldout" / "results").glob("*/pipeline/*.json"))
    assert len(pages) >= 84
    for page in pages:
        stages = json.loads(page.read_text(encoding="utf-8"))["stages"]
        texts = [stages["ocr"]["text"]] + [p["normalized"]["text"] for p in stages.get("problems") or []]
        if any(_read_a_loop_once(text) != text for text in texts):
            cut.add(page.stem)
    assert cut == {"kice_2025_1_high_math_p01"}

