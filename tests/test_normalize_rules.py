import re
import shutil
import subprocess
from pathlib import Path

import pytest

from pipeline.normalize import normalize_math

SPEAK_JS = Path(__file__).resolve().parent.parent / "pipeline" / "speech" / "speak.js"

CASES_WITH_KOREAN_IN_TEXT = r"\begin{cases} 1 & (x\text{는 짝수}) \\ 0 & (x\text{는 홀수}) \end{cases}"

NORMALIZED = [
    pytest.param(r"figure x\leq 3", "figure x 작거나 같다 3",
                 id="a_bare_leq_in_an_english_run_is_said_as_smaller_or_equal"),
    pytest.param(r"figure x\geq 3", "figure x 크거나 같다 3",
                 id="a_bare_geq_in_an_english_run_is_said_as_greater_or_equal"),
    pytest.param(r"figure a\cdot b", "figure a\N{MIDDLE DOT}b",
                 id="a_bare_cdot_in_an_english_run_is_the_middle_dot_not_the_dot_operator"),
    pytest.param(r"figure \Delta x", "figure \N{GREEK CAPITAL LETTER DELTA}x",
                 id="a_bare_Delta_in_an_english_run_is_the_greek_letter_not_the_increment_sign"),
    pytest.param(r"$\frac{거리}{시간}$", r"$\frac{\text{거리}}{\text{시간}}$",
                 id="korean_words_in_both_parts_of_a_fraction_each_go_in_text"),
    pytest.param(r"\frac{x²}{√3}", r"$\frac{x^2}{\sqrt{3}}$",
                 id="unicode_math_inside_a_bare_fraction_in_prose_is_converted"),
    pytest.param(r"\sqrt{x²}", r"$\sqrt{x^2}$",
                 id="unicode_math_inside_a_bare_root_in_prose_is_converted"),
    pytest.param(r"\overline{A_{1}B_{1}}", r"$\overline{A_1B_1}$",
                 id="scripts_inside_a_bare_overline_in_prose_lose_their_braces"),
    pytest.param("가(1] x+2)", "가(1] $x+2$)",
                 id="a_closing_bracket_orphaned_by_an_ejected_list_marker_leaves_the_formula"),
    pytest.param("(2)(x+1)", "$(2)(x+1)$",
                 id="a_bracketed_number_straight_before_a_bracket_of_math_is_a_factor_not_a_list_marker"),
    pytest.param("$(1) (x+1)$", "(1) $(x+1)$",
                 id="a_bracketed_number_a_space_before_a_bracket_of_math_is_a_list_marker"),
    pytest.param(r"$x(\mathrm{m}^2)$", r"$x \mathrm{m}^2$",
                 id="a_one_letter_unit_with_an_exponent_loses_its_brackets_after_a_letter"),
    pytest.param(r"$(a+b)(\mathrm{m}^2)$", r"$(a+b) \mathrm{m}^2$",
                 id="a_one_letter_unit_with_an_exponent_loses_its_brackets_after_a_closing_bracket"),
    pytest.param(r"$[a+b](\mathrm{m}^2)$", r"$[a+b] \mathrm{m}^2$",
                 id="a_one_letter_unit_with_an_exponent_loses_its_brackets_after_a_square_closing_bracket"),
    pytest.param(r"$\frac{1}{2}(\mathrm{m}^2)$", r"$\frac{1}{2} \mathrm{m}^2$",
                 id="a_one_letter_unit_with_an_exponent_loses_its_brackets_after_a_fraction"),
    pytest.param("$k=<1, 2>$", r"$k=\langle 1, 2\rangle$",
                 id="angle_brackets_after_an_equals_sign_that_close_at_the_end_of_the_formula_are_a_pair"),
    pytest.param("$f(<1, 2>)$", r"$f(\langle 1, 2\rangle )$",
                 id="angle_brackets_inside_round_brackets_are_a_pair"),
    pytest.param("$<3, <a,3>>=4$", r"$\langle 3,\langle a,3\rangle\rangle =4$",
                 id="angle_brackets_after_a_comma_that_close_before_another_closing_angle_bracket_are_a_pair"),
    pytest.param(r"$\textcircled{5}x+1$", "\N{CIRCLED DIGIT FIVE} $x+1$",
                 id="a_circled_five_at_the_start_of_a_formula_is_the_fifth_choice_mark"),
    pytest.param("3$^{2}$ + 1 의 값", "$3^2 + 1$ 의 값",
                 id="a_formula_that_is_only_an_exponent_joins_a_digit_before_it"),
    pytest.param("x$^{2}$ + 1 의 값", "$x^2 + 1$ 의 값",
                 id="a_formula_that_is_only_an_exponent_joins_a_latin_letter_before_it"),
    pytest.param("[x]$^{2}$ + 1 의 값", "$[x]^2 + 1$ 의 값",
                 id="a_formula_that_is_only_an_exponent_joins_a_square_closing_bracket_before_it"),
    pytest.param("a$_{1}$ + 2 의 값", "$a_1 + 2$ 의 값",
                 id="a_formula_that_is_only_a_subscript_joins_a_latin_letter_before_it"),
    pytest.param(r"$f(x)=\begin{cases} 1 & (x는 짝수) \\ 0 & (x는 홀수) \end{cases}$",
                 f"$f(x)={CASES_WITH_KOREAN_IN_TEXT}$",
                 id="korean_words_in_a_cases_body_go_in_text_and_the_formula_stays_one_span"),
    pytest.param(r"$f(x)=\begin{cases} 1 & (x\text{는 짝수}) \\ 0 & (x는 홀수) \end{cases}$",
                 f"$f(x)={CASES_WITH_KOREAN_IN_TEXT}$",
                 id="korean_words_already_in_text_in_a_cases_body_are_not_wrapped_twice"),
    pytest.param("□ABCD가 평행사변형", "사각형 ABCD가 평행사변형",
                 id="a_box_before_vertex_letters_is_a_quadrilateral_when_a_korean_particle_follows_them"),
    pytest.param("초$3-4$ 단원평가", "초3-4 단원평가",
                 id="a_digit_range_formula_straight_after_a_korean_word_is_a_grade_label"),
    pytest.param("초등 $3-4$학년", "초등 3-4학년",
                 id="a_digit_range_formula_a_space_after_a_korean_word_is_a_grade_label"),
    pytest.param("값은 0.3\N{COMBINING DOT ABOVE} 이다", r"값은 $0.\dot{3}$ 이다",
                 id="a_digit_with_a_dot_above_makes_a_number_a_formula"),
    pytest.param("|a|의 값", "$|a|$의 값",
                 id="a_pair_of_bars_around_a_letter_makes_a_formula"),
    pytest.param(r"$\sqrt{분산}$", r"$\sqrt{\text{분산}}$",
                 id="a_korean_word_under_a_root_goes_in_text"),
    pytest.param(r"$\frac{공배수}{n}$", r"$\frac{\text{공배수}}{n}$",
                 id="a_korean_word_above_a_fraction_bar_goes_in_text"),
    pytest.param(r"$\frac{a}{시간}$", r"$\frac{a}{\text{시간}}$",
                 id="a_korean_word_below_a_fraction_bar_goes_in_text"),
    pytest.param(r"① 3\qquad② 4", "① 3 ② 4",
                 id="an_unknown_command_in_prose_is_dropped_with_its_name"),
    pytest.param(r"농도가 10\%인 소금물", "농도가 10 %인 소금물",
                 id="no_backslash_is_left_in_prose"),
    pytest.param(r"$38\mathrm{cm}$ $^2$", r"$38\mathrm{cm}^2$",
                 id="an_exponent_cut_off_into_its_own_formula_joins_the_unit_formula_before_it"),
    pytest.param("38 cm $^{2}$", r"$38\mathrm{cm}^2$",
                 id="an_exponent_cut_off_into_its_own_formula_joins_the_number_and_unit_typed_before_it"),
    pytest.param(r"$5\mathrm{cm}$ $^3$", r"$5\mathrm{cm}^3$",
                 id="a_cube_cut_off_into_its_own_formula_joins_the_unit_formula_before_it"),
    pytest.param("5 cm $^{3}$", r"$5\mathrm{cm}^3$",
                 id="a_cube_cut_off_into_its_own_formula_joins_the_number_and_unit_typed_before_it"),
    pytest.param("\N{BALLOT BOX} 안에 알맞은 수", r"$\Box$ 안에 알맞은 수",
                 id="a_ballot_box_is_the_blank_box"),
    pytest.param("\N{WHITE SQUARE WITH ROUNDED CORNERS} 안에 알맞은 수", r"$\Box$ 안에 알맞은 수",
                 id="a_rounded_square_is_the_blank_box"),
    pytest.param(r"$\boxed{3}$", r"$\Box 3$",
                 id="a_boxed_value_is_a_blank_box_followed_by_the_value"),
    pytest.param(r"2$\frac{1}{3}$", r"$2\frac{1}{3}$",
                 id="a_whole_number_typed_straight_before_a_fraction_formula_moves_into_it"),
    pytest.param("figure √2 depends", "figure 루트 2 depends",
                 id="a_root_sign_in_an_english_run_is_written_as_a_korean_word"),
    pytest.param("side √2", "side 루트 2",
                 id="four_small_letters_in_a_row_are_an_english_word_and_the_root_sign_after_them_a_korean_word"),
    pytest.param("abc √2", r"$abc \sqrt{2}$",
                 id="three_small_letters_in_a_row_are_variables_and_the_root_sign_after_them_math"),
]

LEFT_AS_TYPED = [
    pytest.param("$(2)(x+1)$",
                 id="a_bracketed_number_straight_before_a_bracket_of_math_stays_in_its_formula"),
    pytest.param("(3)(2)에서 가장 작은 기약분수가 되려면",
                 id="two_bracketed_numbers_in_a_row_are_list_markers_not_a_product"),
    pytest.param("좌표평면 \N{MIDDLE DOT} 정비례와 반비례",
                 id="a_middle_dot_between_korean_words_is_punctuation_not_math"),
    pytest.param("좌표평면 \N{DOT OPERATOR} 정비례와 반비례",
                 id="a_dot_operator_between_korean_words_is_punctuation_not_math"),
    pytest.param("그런데 \N{MIDDLE DOT}\N{MIDDLE DOT}\N{MIDDLE DOT} 답은 무엇일까",
                 id="three_middle_dots_between_korean_words_are_an_ellipsis_not_math"),
    pytest.param("가 \N{MIDDLE DOT} \N{MIDDLE DOT} \N{MIDDLE DOT} 나",
                 id="spaced_middle_dots_between_korean_words_are_punctuation_not_math"),
    pytest.param(r"$x(\mathrm{m})$",
                 id="a_one_letter_unit_without_an_exponent_keeps_its_brackets_after_a_letter"),
    pytest.param(r"$(a+b)(\mathrm{L})$",
                 id="a_one_letter_unit_without_an_exponent_keeps_its_brackets_after_a_closing_bracket"),
    pytest.param("$a<b, c>=d$",
                 id="angle_brackets_that_open_after_an_operand_are_relations_not_a_pair"),
    pytest.param("a$<0, b>0$일 때",
                 id="angle_brackets_that_close_before_an_operand_are_relations_not_a_pair"),
    pytest.param(r"$\textcircled{6}x$",
                 id="a_circled_six_at_the_start_of_a_formula_is_not_a_choice_mark"),
    pytest.param("제곱 $^2$ 는",
                 id="a_formula_that_is_only_an_exponent_does_not_join_a_korean_word_before_it"),
    pytest.param("$x =$  $3$",
                 id="no_comma_between_two_formulas_when_the_first_ends_in_an_operator"),
    pytest.param("2. $7-3$을 계산하시오.",
                 id="a_digit_range_formula_after_a_problem_number_is_still_a_subtraction"),
    pytest.param("값은 $1-2x$ 이다",
                 id="a_formula_that_goes_on_after_a_digit_range_is_not_a_grade_label"),
    pytest.param("$acm$",
                 id="unit_letters_at_the_end_of_an_identifier_are_not_a_unit"),
    pytest.param("$Akm$",
                 id="unit_letters_straight_after_a_capital_letter_are_not_a_unit"),
    pytest.param("$kmn$",
                 id="unit_letters_at_the_start_of_an_identifier_are_not_a_unit"),
    pytest.param(r"$\operatorname{lcm}(4, 6)$",
                 id="unit_letters_at_the_end_of_an_operator_name_are_not_a_unit"),
]

TABLE_ROWS = [
    pytest.param("<table>1 2 3</table>", ["1 2 3"],
                 id="a_table_without_any_row_or_cell_tag_keeps_its_text"),
    pytest.param("<table><td>7</td><td>8</td></table>", ["7, 8"],
                 id="a_table_without_any_row_tag_keeps_its_cells"),
    pytest.param("<table><tr><td></td><td>월</td><td>화</td></tr>"
                 "<tr><td>횟수</td><td>3</td><td>5</td></tr></table>", ["월, 화", "횟수, 3, 5"],
                 id="the_empty_corner_cell_of_a_header_row_is_not_said_as_a_blank"),
    pytest.param("<table><tr><td>일</td><td>월</td><td>화</td></tr><tr><td></td><td>1</td><td>2</td></tr>"
                 "<tr><td>3</td><td>4</td><td>5</td></tr></table>", ["일, 월, 화", "빈칸, 1, 2", "3, 4, 5"],
                 id="an_empty_first_cell_below_the_header_row_is_said_as_a_blank"),
    pytest.param("<table><tr><td></td><td>3</td><td></td><td>9</td></tr>"
                 "<tr><td>2</td><td>4</td><td>6</td><td>8</td></tr></table>", ["빈칸, 3, 빈칸, 9", "2, 4, 6, 8"],
                 id="an_empty_first_cell_of_a_first_row_that_has_another_empty_cell_is_said_as_a_blank"),
]


@pytest.mark.parametrize("ocr_text, normalized", NORMALIZED)
def test_normalized(ocr_text, normalized):
    assert normalize_math(ocr_text) == normalized


@pytest.mark.parametrize("ocr_text", LEFT_AS_TYPED)
def test_left_as_typed(ocr_text):
    assert normalize_math(ocr_text) == ocr_text


@pytest.mark.parametrize("table, rows", TABLE_ROWS)
def test_table_rows(table, rows):
    assert [row for row in normalize_math(table).split("\n\n") if row.strip()] == rows


def readings_by_speak_js(folder, style, ocr_texts):
    for name, ocr_text in ocr_texts.items():
        (folder / f"{name}.norm.md").write_text(normalize_math(ocr_text), encoding="utf-8")
    done = subprocess.run(
        ["node", str(SPEAK_JS), "--strict", *style, "--combos", "clearspeak/default", "--write", str(folder),
         *(str(folder / f"{name}.norm.md") for name in ocr_texts)],
        capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert done.returncode == 0, done.stderr or done.stdout
    return {name: (folder / f"{name}.stitched.txt").read_text(encoding="utf-8").strip() for name in ocr_texts}


def words_without_vertex_letters(reading):
    return re.sub(r"[A-Z]", "", reading).split()


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("style", [["--casual"], []], ids=["casual_reading", "formal_reading"])
def test_similar_quadrilaterals_are_worded_as_speak_js_words_similar_triangles(tmp_path, style):
    reading = readings_by_speak_js(tmp_path, style, {"triangles": "△ABC∽△DEF", "quadrilaterals": "□ABCD∽□EFGH"})
    quadrilaterals = words_without_vertex_letters(reading["quadrilaterals"])
    assert "사각형" in quadrilaterals
    assert quadrilaterals == words_without_vertex_letters(reading["triangles"].replace("삼각형", "사각형"))
