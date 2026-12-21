import pytest

from pipeline.normalize import normalize_math

SENTENCE = "다음 식을 계산한다. "

STEPS = [
    pytest.param(r"② $ \sqrt{a^{2}}=\boxed{\boxed{\boxed{\boxed{\boxed{\boxed{\boxed{\boxed}}}}}}},\sqrt{(-a)^{2}}=a $",
                 r"② $\sqrt{a^2}=\Box ,\sqrt{(-a)^2}=a$",
                 id="a_blank_drawn_as_eight_boxes_inside_boxes_is_one_blank_box"),
    pytest.param("$x=" + "\\boxed{" * 12 + "\\boxed" + "}" * 12 + "$", r"$x=\Box$",
                 id="a_blank_drawn_as_thirteen_boxes_inside_boxes_is_one_blank_box"),
    pytest.param(r"$x=\boxed{\boxed{}}$", r"$x=\Box$",
                 id="an_empty_box_inside_a_box_is_one_blank_box"),
    pytest.param(r" $$\begin{aligned}&\begin{cases}\\ &-2.4,\ 1,\ \frac{5}{3}\\ &\end{cases}\\ \end{aligned}$$ ",
                 r" $$-2.4,\ 1,\ \frac{5}{3}$$ ",
                 id="empty_rows_at_the_end_of_nested_environments_are_dropped_with_the_environments"),
    pytest.param(r"$\begin{cases} x & (x>0) \\ 0 & (x<0) \\ \end{cases}$",
                 r"$$\begin{cases} x & (x>0) \\ 0 & (x<0) \end{cases}$$",
                 id="a_row_break_before_the_end_of_an_environment_is_dropped"),
    pytest.param(r"함수 $f(x)=\left\{\begin{aligned}&2x+1 && (x>1)\\ &-x+4 && (x\leq 1)\end{aligned}\right.$ "
                 r"에서 f(3)을 구하시오.",
                 r"함수 $f(x)=\left\{\begin{aligned}2x+1 & (x>1)\\ -x+4 & (x\leq 1)\end{aligned}\right.$ "
                 r"에서 $f(3)$을 구하시오.",
                 id="two_column_signs_in_a_row_of_a_piecewise_function_are_one"),
    pytest.param(r"$\angle AOB=60^{\circ},\angle COD=120^{\circ}$", r"$\angle AOB=60°,\angle COD=120°$",
                 id="a_circle_exponent_in_a_formula_is_the_degree_sign"),
    pytest.param(r"$\angle A=60^\circ$", r"$\angle A=60°$",
                 id="a_circle_exponent_without_braces_in_a_formula_is_the_degree_sign"),
    pytest.param("△ABC≅△DEF일 때, 대응변의 길이를 구하시오.",
                 r"$\triangle ABC\equiv \triangle DEF$일 때, 대응변의 길이를 구하시오.",
                 id="the_congruence_sign_is_written_as_equiv"),
    pytest.param(r"$\triangle ABC \cong \triangle DEF$", r"$\triangle ABC \equiv \triangle DEF$",
                 id="the_cong_command_in_a_formula_is_written_as_equiv"),
    pytest.param(r"$\sqrt{a^{2}}=\Box\quad(a<0)$ 일 때 □안의 식을 구하시오.",
                 r"$\sqrt{a^2}=\Box, (a<0)$ 일 때 $\Box$안의 식을 구하시오.",
                 id="a_quad_before_a_bracketed_condition_is_a_comma"),
    pytest.param(r"3. \tan 60^{\circ} \times \tan 30^{\circ} \text{의 값을 구하시오.",
                 r"3.  탄젠트 $60° \times$ 탄젠트 $30°$  의 값을 구하시오.",
                 id="an_unclosed_text_command_in_prose_leaves_no_brace"),
    pytest.param(r"②  $ 48 \, cm^{2} $", r"②  $48\mathrm{cm}^2$",
                 id="a_thin_space_between_a_number_and_its_unit_is_dropped"),
    pytest.param(r"$48~\mathrm{cm}$", r"$48\mathrm{cm}$",
                 id="a_tie_between_a_number_and_its_unit_is_dropped"),
    pytest.param("x ^{2}의 값", "$x ^2$의 값",
                 id="a_braced_exponent_in_prose_after_a_space_stays_in_the_formula"),
    pytest.param("x _{1}의 값", "$x _1$의 값",
                 id="a_braced_subscript_in_prose_after_a_space_stays_in_the_formula"),
    pytest.param("넓이^{2}", "넓이$^2$",
                 id="a_braced_exponent_in_prose_after_a_korean_word_is_a_formula"),
]

LETTERS_END_BEFORE_A_DIGIT_OR_KOREAN = [
    pytest.param("□ABCD∽□EFGH이고 닮음비는", "사각형 $ABCD$ 와 사각형 $EFGH$ 는 닮음이고 닮음비는",
                 id="similar_quadrilaterals_are_worded_when_a_korean_particle_follows_the_second"),
    pytest.param("tan45°의 값은?", "탄젠트 $45°$의 값은?",
                 id="tan_straight_before_a_number_is_said_as_tangent"),
    pytest.param("sin30°+cos60°의 값", "사인 $30°+$코사인 $60°$의 값",
                 id="sin_and_cos_straight_before_a_number_are_said_as_sine_and_cosine"),
    pytest.param(r"$48 \, cm²$", r"$48\mathrm{cm}^2$",
                 id="a_thin_space_before_a_unit_with_a_square_sign_is_dropped"),
    pytest.param(r"길이는 5\,cm이다", r"길이는 $5\mathrm{cm}$이다",
                 id="a_thin_space_before_a_unit_followed_by_a_korean_word_is_dropped"),
    pytest.param(r"$(1) \times13$", r"$(1) \times13$",
                 id="a_bracketed_number_before_times_and_a_digit_is_a_factor_not_a_list_marker"),
    pytest.param(r"$(2) \div2$", r"$(2) \div2$",
                 id="a_bracketed_number_before_div_and_a_digit_is_a_factor_not_a_list_marker"),
    pytest.param(r"$$(1) \sqrt3+1$$", r"(1) $$\sqrt{3}+1$$",
                 id="a_bracketed_number_before_a_root_of_a_digit_in_a_display_is_a_label"),
    pytest.param(r"$$(2) \frac12$$", r"(2) $$\frac12$$",
                 id="a_bracketed_number_before_a_fraction_of_digits_in_a_display_is_a_label"),
    pytest.param(r"$\pi\doteq3.14$", r"$\pi\approx 3.14$",
                 id="doteq_straight_before_a_number_is_written_as_approx"),
    pytest.param(r"$\sqrt{2}\fallingdotseq1.414$", r"$\sqrt{2}\approx 1.414$",
                 id="fallingdotseq_straight_before_a_number_is_written_as_approx"),
    pytest.param("$\\triangle ABC\\cong\N{GREEK CAPITAL LETTER DELTA}DEF$", r"$\triangle ABC\equiv\Delta DEF$",
                 id="cong_straight_before_a_greek_delta_is_written_as_equiv"),
    pytest.param(r"$$5cm이다$$", r"$$5\mathrm{cm}이다$$",
                 id="a_unit_straight_before_a_korean_word_in_a_display_is_a_unit"),
    pytest.param(r"$5cm_{1}$", r"$5\mathrm{cm}_1$",
                 id="a_unit_straight_before_a_subscript_is_a_unit"),
]

CIRCLED_SEVEN_NEAR_GRADING = [
    pytest.param("채점 기준\n\n" + SENTENCE * 32 + "\n\n⑦ 식을 세운다.", "\N{CIRCLED HANGUL KIYEOK A}",
                 id="a_circled_seven_393_characters_after_a_grading_word_is_the_first_hangul_syllable_mark"),
    pytest.param("채점 기준\n\n" + SENTENCE * 34 + "\n\n⑦ 식을 세운다.", "\N{CIRCLED HANGUL KIYEOK}",
                 id="a_circled_seven_417_characters_after_a_grading_word_is_the_first_hangul_letter_mark"),
    pytest.param("⑦ 식을 세운다.\n\n" + SENTENCE * 4 + "◀ 2점", "\N{CIRCLED HANGUL KIYEOK A}",
                 id="a_circled_seven_59_characters_before_a_grading_arrow_is_the_first_hangul_syllable_mark"),
    pytest.param("⑦ 식을 세운다.\n\n" + SENTENCE * 5 + "◀ 2점", "\N{CIRCLED HANGUL KIYEOK}",
                 id="a_circled_seven_71_characters_before_a_grading_arrow_is_the_first_hangul_letter_mark"),
]


@pytest.mark.parametrize("ocr_text, normalized", STEPS)
def test_normalized(ocr_text, normalized):
    assert normalize_math(ocr_text) == normalized


@pytest.mark.parametrize("ocr_text, normalized", LETTERS_END_BEFORE_A_DIGIT_OR_KOREAN)
def test_a_name_ends_where_a_non_latin_character_follows(ocr_text, normalized):
    assert normalize_math(ocr_text) == normalized


@pytest.mark.parametrize("ocr_text, mark", CIRCLED_SEVEN_NEAR_GRADING)
def test_circled_seven_is_read_by_how_near_a_grading_word_is(ocr_text, mark):
    assert normalize_math(ocr_text) == ocr_text.replace("⑦", mark)
