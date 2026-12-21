#!/usr/bin/env python3
import re
import sys
from pathlib import Path

SUP = {"⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5", "⁶": "6",
       "⁷": "7", "⁸": "8", "⁹": "9", "ⁿ": "n", "⁺": "+", "⁻": "-",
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
       # SRE reads \cong as "거의 같다", its words for \approx; \equiv is read "합동이다".
       "∠": r"\angle ", "△": r"\triangle ", "≡": r"\equiv ", "≅": r"\equiv ",
       "∽": r"\sim ",
       "⊥": r"\perp ", "∥": r"\parallel ", "≦": r"\leq ", "≧": r"\geq ",
       "→": r"\to ", "°": "°",
       "□": r"\Box "}
_SYM_TT = str.maketrans(SYM)

_SUP_CLS = "".join(map(re.escape, SUP))
_SUB_CLS = "".join(map(re.escape, SUB))
_UNI_CLS = "".join(map(re.escape, list(SYM) + list(SUP) + list(SUB)))

_RUN_CLS = r"0-9A-Za-z+\-*/=^_<>()\[\]{}.,|:" + "̇\x01" + _UNI_CLS
RUN = re.compile(rf"[{_RUN_CLS}](?:[{_RUN_CLS} ]*[{_RUN_CLS}])?")

SPAN = re.compile(
    r"(\$\$.+?\$\$"
    r"|\\begin\{[^}]+\}.*?\\end\{[^}]+\}"
    r"|\$[^$\n가-힣]+?\$"
    r"|\\\(.+?\\\)|\\\[.+?\\\])",
    re.DOTALL,
)

HTML_BLOCK = re.compile(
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
_RDOT_DIGIT = re.compile("([0-9])̇")
# SRE reads ^\circ as function composition ("합성 함수"); a raw ° is read "도".
_CIRC = re.compile(r"\^\s*\{?\s*\\circ\s*\}?")
_CONG = re.compile(r"\\cong(?![A-Za-z])")
_UNITS = r"(cm|mm|km|kg|mL|ml)(?![A-Za-z])"
_UNIT_DIGIT = re.compile(r"(?<=[0-9])\s*" + _UNITS)
_UNIT_TOKEN = re.compile(r"(?<![A-Za-z\\{])" + _UNITS)
# SRE reads "\Box \quad (a<0)" as a product, "… 곱하기 괄호 열고 a …"; after a comma it does not.
_QUAD_COND = re.compile(r"\\q?quad\s*(?=\()")
_PARALLEL = re.compile(r"\s*//\s*")
_WS = re.compile(r"\s+")

# temml cannot parse an array without its column spec ({l}, {c|c}).
_ENV_BEGIN = r"(?:\\begin\{(?:array|tabular)\*?\}\s*\{[^{}]*\}|\\begin\{[A-Za-z]+\*?\})"
_ENV_FIRST_ROW = re.compile(r"(" + _ENV_BEGIN + r")\s*\\\\")
_ENV_LAST_ROW = re.compile(r"\\\\\s*&*\s*(?=\\end\{)")
_ENV_LEAD_CELL = re.compile(r"(" + _ENV_BEGIN + r"\s*|\\\\\s*)&\s*")
# SRE says "빈 칸" for every empty cell of an environment, an empty first row included.
_ENV_MULTI_AMP = re.compile(r"&\s*&+")
_ENV_TRIVIAL = re.compile(
    r"\\begin\{([A-Za-z]+)\*?\}((?:(?!\\begin\{|\\end\{|\\\\|&).)*)\\end\{\1\*?\}",
    re.DOTALL,
)
_ARRAY_TRIVIAL = re.compile(
    r"\\begin\{(array|tabular)\*?\}\s*\{[^{}]*\}((?:(?!\\begin\{|\\end\{|\\\\|&).)*)\\end\{\1\*?\}",
    re.DOTALL,
)
_DOLLAR_ENV = re.compile(r"(?<!\$)\$(?!\$)\s*(\\begin\{[^}]+\}.*?\\end\{[^}]+\})\s*(?<!\$)\$(?!\$)",
                         re.DOTALL)

_PROBLEM_NO = re.compile(r"\s*(\d+)\.\s+(?=\S)")
_BARE_PROBLEM_NO = re.compile(r"(\d{1,3})[ \t]+(?=[(\[{|A-Za-z\\\x01])(?![xX]\s*\d)")

_LIST_MARKER = re.compile(r"([(\[]\d{1,2}[)\]]|\d{1,2}\))(?:\s+|(?=[(\[])|$)")
_INNER_MARKER = re.compile(r"(^|(?<![,(+\-−×÷=*/<>±])\s)([(\[]\d{1,2}[)\]]|\d{1,2}\))(?=\s|$)",
                           re.MULTILINE)
_BOXED = re.compile(r"\\boxed\s*\{([^{}]*)\}")
# Python counts Hangul and digits as \w, so \b does not fire in "ABCD가" or "\times13".
_QUAD = re.compile(r"□\s*(?=[A-Z]{3,4}(?![A-Za-z]))")
_LEAD_CLOSE = re.compile(r"^[)\]}]+\s*")

_OCR_TYPOS = [("절맞았이", "절댓값이"), ("절맞았어", "절댓값이"),
              ("핀 근이", "한 근이"), ("헌근이", "한 근이"), ("점선의 점점", "접선의 접점"),
              ("절맛값", "절댓값"), ("절맞은", "절댓값은"), ("절망은", "절댓값은"),
              ("제물 사분면", "제몇 사분면"),
              ("절맞감", "절댓값"), ("절맛없", "절댓값"), ("절딪값", "절댓값"),
              ("최앗값", "최댓값"), ("최대공액수", "최대공약수"),
              ("옮지 않은", "옳지 않은"), ("올지 않은", "옳지 않은"),
              ("못과 나머지", "몫과 나머지"), ("끌로 고치", "꼴로 고치"),
              ("어떤 끝이어야", "어떤 꼴이어야"), ("닭음", "닮음"),
              ("나늦셈", "나눗셈"), ("겪은선", "꺾은선"),
              ("절망없이", "절댓값이"), ("절맞이", "절댓값이"),
              ("바둑둑", "바둑돌"), ("바둑을 사용하여", "바둑돌을 사용하여"),
              ("모듈을 만들", "모둠을 만들"), ("각 모듈에", "각 모둠에"), ("개의 모듈을", "개의 모둠을"),
              ("향상 자연수", "항상 자연수"), ("명세인 것을", "명제인 것을"),
              ("에서 꼬는 것은", "에서 고른 것은"),
               ("옳은 것은 표, 틀린 것은 표", "옳은 것은 동그라미표, 틀린 것은 가위표"),
               ("옳은 것에는 표, 옳지 않은 것에는 표", "옳은 것에는 동그라미표, 옳지 않은 것에는 가위표")]
# PaddleOCR 3.7.0 writes \overrightarrow{AB} for the bar over a segment too; a ray has no length.
_RAY = re.compile(r"\\overrightarrow\s*\{\s*([A-Z](?:\s*[A-Z]){1,3})\s*\}")
_RAY_AS_LENGTH = re.compile(
    r"\\overrightarrow\s*\{[^{}]*\}\s*[=:]|[=:]\s*\\overrightarrow(?![A-Za-z])")

_MD_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+", re.MULTILINE)
_MD_BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
_CLOCK_AT = re.compile(r"(?<![\d:.])(\d{1,2}):([0-5]\d)(?=\s*(?:에|부터|까지|쯤|경)(?![가-힣]))")
_RATIO_BEFORE = re.compile(r"(?:(?:^|[\s의])비[가는를]?|축척[이은]?|비율[이은]?|=)\s*$")
# SRE reads \vec{a} as "a 오른쪽 화살표", the words it also uses for \to.
_VEC = re.compile(r"\\vec(?![A-Za-z])\s*(?:\{([^{}]*)\}|([A-Za-z]))")

_TEXT_CMD = re.compile(r"\\text\s*\{([^{}]*)\}")
_TEXT_CMD_UNMASKED = re.compile("\\\\text\\s*\\{([^{}\x00]*)\\}")
_BARE_CMD = {v.strip()[1:]: k for k, v in SYM.items() if v.startswith("\\")}
_BARE_CMD.update({"cdot": "·", "Delta": "Δ", "leq": "≤", "geq": "≥",
                  "cong": "≅", "le": "≤", "ge": "≥", "ne": "≠", "leqslant": "≤", "geqslant": "≥",
                  "lt": "<", "gt": ">", "varphi": "φ", "varepsilon": "ε",
                  "circ": "°", "square": "□", "sqrt": "√",
                  "sin": "사인 ", "cos": "코사인 ", "tan": "탄젠트 "})
_KEEP_CMD = ("overline|underline|vec|overrightarrow|overleftrightarrow|hat|bar|dot|tilde|"
             "widehat|log|ln|lim|binom|cdots|ldots|dots|therefore|because|cap|cup|"
             "subset|subseteq|supset|emptyset|varnothing|Rightarrow|rightarrow|"
             "Leftrightarrow|leftrightarrow|mid|prime|mathrm")
_BARE_KEEP = re.compile(r"\\(?:" + _KEEP_CMD + r")(?![A-Za-z])(?:\s*\{(?:[^{}]|\{[^{}]*\})*\})*")
_ENV_RESIDUE = re.compile(r"\\(?:begin|end)\s*\{[A-Za-z*]*\}?(?:\s*\{[lcr|\s]*\})?")
_BARE_SQRT = re.compile(r"(\d*)\\sqrt\s*(?:\[[^\]]*\]\s*)?\{(?:[^{}]|\{[^{}]*\})*\}")
_BARE_CMD_RE = re.compile(r"\\(" + "|".join(_BARE_CMD) + r")(?![A-Za-z]) ?")
_INV_SUP = {v: k for k, v in SUP.items()}
_INV_SUB = {v: k for k, v in SUB.items()}
_BARE_SUP_RE = re.compile(r"\^\{([0-9A-Za-z+\-]{1,4})\}")
_BARE_SUB_RE = re.compile(r"_\{([0-9A-Za-z+\-]{1,4})\}")
_RESIDUE_CMD = re.compile(r"\\[A-Za-z]+\*?")
_TEXT_MASK = re.compile("\x00(\\d+)\x00")
_FRAC_ARG = r"\{((?:[^{}]|\{[^{}]*\})*)\}"
_BARE_FRAC = re.compile(r"(\d*)\\[dt]?frac\s*" + _FRAC_ARG + r"\s*" + _FRAC_ARG)
_FRAC_MASK = re.compile("\x01(\\d+)\x01")
_MIXED_SPAN = re.compile(r"(\d+)\$\s*(?=\\frac)")
_NUM_FRAC = r"\\[dt]?frac\s*\{\s*\d+\s*\}\s*\{\s*\d+\s*\}\s*\$"
_MIXED_GAP = re.compile(r"(?<=[^\s\d,/$\\^_{}][ \t])(\d+) \$\s*(?=" + _NUM_FRAC + ")")
_MIXED_TWO_SPANS = re.compile(r"(?<=[^\d.,/^_{}])(\d+)\$ \$\s*(?=" + _NUM_FRAC + ")")
# SRE reads a unit in brackets after a number as a product: "90 곱하기 괄호 열고 센티미터 괄호 닫고".
_PAREN_UNIT = re.compile(
    r"(?<=\d)\s*\(\s*(\\(?:mathrm|text)\s*\{\s*(?:cm|mm|km|m|kg|g|mL|L|[가-힣]{1,3})\s*\}"
    r"(?:\s*\^\s*(?:\{[23]\}|[23]))?)\s*\)")
_POW23 = r"\s*\^\s*(?:\{[23]\}|[23])"
_PAREN_UNIT_AFTER_OPERAND = re.compile(
    r"(?<=[A-Za-z)\]}])\s*\(\s*("
    r"\\mathrm\s*\{\s*(?:cm|mm|km|kg|mg|mL|dL)\s*\}(?:" + _POW23 + r")?"
    r"|\\mathrm\s*\{\s*(?:m|L)\s*\}" + _POW23 +
    r"|(?<![A-Za-z\\])m" + _POW23 + r")\s*\)")
_ANGLE_PAIR = re.compile(r"(?:(?<=^)|(?<=[=(,<])|(?<=\\langle ))\s*<\s*([^<>=$]*?,[^<>=$]*?)\s*>(?=\s*(?:$|[=,)>]))")
_LETTER_LABEL = re.compile(r"\s*([A-Za-z])\s*:\s*(?=[^:]*=[^:]*$)")
_LABEL_IN_DISPLAY = re.compile(r"\s*\((\d{1,2})\)\s*(?=-?\s*\\(?:sqrt|[dt]?frac)(?![A-Za-z]))")
# PaddleOCR-VL writes the 닮음 sign as ∼ (U+223C) as well as ∽ (U+223D); SYM maps only ∽.
_SIMILAR_TILDE = re.compile(r"(?<=[A-Z'])\s*∼\s*(?=(?:삼각형|사각형|△|□)?\s*[A-Z]{2,}(?!'))")
_QUAD_SIMILAR = re.compile(r"사각형 ([A-Z]{4})\s*∽\s*사각형 ([A-Z]{4})(?![A-Za-z])")
# SRE reads \doteq as "한계에 접근하다" (approaches a limit); \approx is read "거의 같다".
_DOTEQ = re.compile(r"\\(?:doteq|fallingdotseq|risingdotseq)(?![A-Za-z])\s*")
_ARC_PROSE = re.compile(r"(?<![A-Za-z])([A-Z]{2})\s*[⌒⌢]")
_ARC_OVERSET = re.compile(r"\\overset\s*\{\s*\\frown\s*\}\s*\{([^{}]*)\}")
_PAREN_UNIT_BARE = re.compile(r"(?<=\d) ?\((cm|mm|km|m|kg|g|mL|ml|L)([²³]?)\)")
_HANGUL_ARG2 = re.compile(r"(\\frac\s*\{[^{}]*\}\s*)\{(\s*[가-힣][^{}]*)\}")
_HANGUL_ARG1 = re.compile(r"(\\(?:sqrt|frac))\s*\{(\s*[가-힣][^{}]*)\}")
_REMAINDER = re.compile(r"((?:÷|\\div)[^=\n$]*=\s*)(\d+)\s*(?:⋯|\\cdots)\s*(\d+)(?![\d.])")
_ENV_BLOCK = re.compile(r"\\begin\{[^}]+\}.*?\\end\{[^}]+\}", re.DOTALL)
_HANGUL_RUN = re.compile(r"[가-힣](?:[가-힣 \t]*[가-힣])?")
_TRIG = re.compile(r"\b(sin|cos|tan)(?![A-Za-z])\s*")
_TRIG_KO = {"sin": "사인 ", "cos": "코사인 ", "tan": "탄젠트 "}
_TRIG_POW = re.compile(r"(?<![A-Za-z])\\?(sin|cos|tan)\s*\^\s*\{?\s*([23])\s*\}?\s*")
_SCRIPT_GROUP = re.compile(r"([\^_])\{([^{}]*)\}")
_OPERATOR_NEXT = re.compile(r"\s*(?:[+=×÷^/<>*]|\\(?:times|div|cdot)(?![A-Za-z]))")
_CONNECTOR_ONLY = re.compile(r"^[·⋅… ]+$")

_SIG_UNI = re.compile(rf"[{_UNI_CLS}]")
_SIG_ADJ = re.compile(r"[A-Za-z][0-9]|[0-9][A-Za-z]")
_SIG_OP = re.compile(r"[0-9A-Za-z]\s*[-+*/=^<>]\s*[-+]?\s*[0-9A-Za-z]")
_SIG_NEG = re.compile(r"^-\s*[0-9]")
_SIG_ABS = re.compile(r"\|[^|]+\|")
_SIG_RATIO = re.compile(r"[0-9A-Za-z]:[0-9A-Za-z]")
_CLOCK = re.compile(r"0\d:\d{2}|\d{1,2}:0\d|1[3-9]:\d{2}|2[0-4]:\d{2}")
_SIG_PARALLEL = re.compile(r"[A-Za-z]\s*//\s*[A-Za-z]")
_SIG_RDOT = re.compile("[0-9]̇")
_SIG_SCRIPT = re.compile(r"[0-9A-Za-z)\]][\^_]\{[^{}]+\}")
_ENGLISH_WORD = re.compile(r"[a-z]{4,}")
_SILENT_KO = str.maketrans({"√": "루트 ", "±": "플러스 마이너스 ", "×": "곱하기 ",
                            "÷": "나누기 ", "≤": " 작거나 같다 ", "≥": " 크거나 같다 ",
                            "π": "파이 ", "∠": "각 ", "°": "도 ",
                            "²": " 제곱 ", "³": " 세제곱 "})
_GRADE_RANGE = re.compile(r"\d{1,2}-\d{1,2}")


def _clean_envs(s):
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
    if literal_braces:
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
    s = _SQRT_ARG.sub(r"\\sqrt{\1}", s)
    # temml cannot parse a \sqrt with no argument; \sqrt{} parses and SRE reads it "루트".
    s = _SQRT_EMPTY.sub(r"\\sqrt{}", s)
    s = _SUP_UNBRACE.sub(r"^\1", s)
    s = _SUB_UNBRACE.sub(r"_\1", s)
    s = _QUAD_COND.sub(", ", s)
    s = _UNIT_DIGIT.sub(r"\\mathrm{\1}", s)
    s = _UNIT_TOKEN.sub(r"\\mathrm{\1}", s)
    return _WS.sub(" ", s).strip()


def _is_math(core):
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
        or "\x01" in core
        or (("(" in core or "[" in core) and re.search(r"[0-9A-Za-z]", core))
    )


_SQRT_EMPTY = re.compile(r"\\sqrt\s*(?=$|[,;)\]}])")


def _table_text(m):
    rows = _TROW.findall(m.group()) or [m.group()]
    stem_leaf = any(_TAG.sub(" ", c).strip() == "줄기" for c in _TCELL.findall(rows[0]))
    grid = [[_TAG.sub(" ", c).strip().rstrip(",").strip() for c in _TCELL.findall(row)] for row in rows]
    width = max((j + 1 for cells in grid for j, c in enumerate(cells) if c), default=0)
    lines = []
    for i, row in enumerate(rows):
        cells = grid[i][:width]
        if (i and i == len(rows) - 1) or stem_leaf:
            while cells and not cells[-1]:
                cells.pop()
        if i == 0 and len(cells) > 1 and not cells[0] and all(cells[1:]):
            cells.pop(0)
        if (i == 0 and len(rows) > 1 and len(cells) > 1 and not any(cells[1:])
                and (cells[0].startswith("(") or "단위" in cells[0])):
            cells = cells[:1]
        cells = [c or "빈칸" for c in cells] if any(cells) else []
        if not cells:
            bare = _WS.sub(" ", _TAG.sub(" ", row)).strip()
            cells = [bare] if bare else []
        if cells:
            lines.append(", ".join(cells))
    return ("\n\n" + "\n\n".join(lines) + "\n\n") if lines else " "


def _delatex_prose(s, kept=None):
    if "\\" not in s and "^{" not in s and "_{" not in s:
        return s
    s = _CIRC.sub("°", s)
    s = _TEXT_CMD.sub(r"\1", s)
    s = re.sub(r"\\text\s*\{", " ", s)   # PaddleOCR-VL can leave a \text{ unclosed; SRE reads the "{" as 중괄호
    own = kept is None
    kept = [] if own else kept

    def _keep_frac(m):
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
                return m.group()
        return repl

    s = _BARE_SUP_RE.sub(scripts(_INV_SUP), s)
    s = _BARE_SUB_RE.sub(scripts(_INV_SUB), s)
    s = _RESIDUE_CMD.sub(" ", s)
    s = s.replace("\\", " ")
    return _FRAC_MASK.sub(lambda m: f"${kept[int(m.group(1))]}$", s) if own else s


def _eject_list_markers(s):
    lead, rest = "", s
    while (m := _LIST_MARKER.match(rest)):
        gap = m.end() > len(m.group(1))
        nxt = rest[m.end():]
        if not gap and nxt[:1] == "(" and not _LIST_MARKER.match(nxt) and _is_math(nxt):
            break
        lead += m.group(1) + " "
        rest = nxt
    return lead, rest


def _eject_problem_number(s):
    m = _PROBLEM_NO.match(s)
    if m:
        return f"{m.group(1)}. ", s[m.end():]
    return "", s


_CLOSERS = {")": "(", "]": "[", "}": "{"}


def _ends_hangul(s):
    s = s.rstrip()
    return bool(s) and "가" <= s[-1] <= "힣"


def _split_trailing_close(s):
    cut = len(s)
    while cut and s[cut - 1] in _CLOSERS:
        body, ch = s[:cut], s[cut - 1]
        if body.count(ch) <= body.count(_CLOSERS[ch]):
            break
        cut -= 1
    return s[:cut], s[cut:]


def _split_unmatched_paren(s):
    depth, cut = 0, None
    for i, ch in enumerate(s):
        if ch in "([":
            if depth == 0:
                cut = i
            depth += 1
        elif ch in ")]":
            depth = max(depth - 1, 0)
            if depth == 0:
                cut = None
    if depth > 0 and cut is not None:
        return s[:cut], s[cut:]
    return s, ""


_KEPT_COMMA = re.compile("(?<=\x01),(?= )|,(?= +\x01)")


def _split_kept_lists(s):
    def repl(m):
        line = s[s.rfind("\n", 0, m.start()) + 1:m.start()]
        inside = sum(line.count(c) for c in "([") > sum(line.count(c) for c in ")]")
        return "," if inside else ",\x02"
    return _KEPT_COMMA.sub(repl, s)


def _wrap_bare(text, kept=()):
    def unmask(s, wrap):
        return _FRAC_MASK.sub(lambda k: wrap % kept[int(k.group(1))], s)

    def repl(m):
        run = m.group()
        core = run.strip(" .,:")
        if not core:
            return run
        i = run.find(core)
        j = i + len(core)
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
        if lead and _is_math(rest):
            core = rest
        else:
            lead = ""
        bare = None if lead or run[:i].strip() else _BARE_PROBLEM_NO.match(core)
        if bare and _is_math(core[bare.end():]):
            before = m.string[:m.start()].rstrip(" \t")
            if not before or before.endswith("\n"):
                lead, core = bare.group(), core[bare.end():]
        mlead, mrest = _eject_list_markers(core)
        if mlead:
            if not mrest.strip() or not _is_math(mrest):
                return run
            lead += mlead
            core = mrest
        mclose = _LEAD_CLOSE.match(core)
        if mclose:
            if not _is_math(core[mclose.end():]):
                return run
            lead += mclose.group()
            core = core[mclose.end():]
        core, more = _split_trailing_close(core)
        tail = more + tail
        if (ml := _LETTER_LABEL.match(core)) and _is_math(core[ml.end():]):
            lead += f"{ml.group(1)}: "
            core = core[ml.end():]
        if not core.strip():
            return run
        math = unmask(_latexify(core, literal_braces=True), "%s")
        return f"{run[:i]}{lead}${math}${tail}{run[j:]}"
    return unmask(RUN.sub(repl, text), "$%s$")


def _emit_inline(inner):
    lead, rest = _eject_problem_number(inner)
    if lead and _is_math(rest):
        inner = rest
    else:
        lead = ""
    mlead, mrest = _eject_list_markers(inner)
    if mlead and not _OPERATOR_NEXT.match(mrest):
        lead += mlead
        inner = mrest
    math, after = _split_unmatched_paren(inner)
    core = f"${_latexify(math)}$" if math.strip() else math
    return f"{lead}{core}{after}"


# PaddleOCR 3.7.0 reads 지난다 (passes through a point) as 지닌다 (possesses).
_PASSES = re.compile(r"((?<![가-힣])(?:원점|점\s*[A-Z]?\s*\$?\(?[^.\n①-⑮가-힣]{0,24}?\)?\$?)[을를]\s*)지닌다")
_CHOICE_IN_MATH = re.compile(r"\s*\\textcircled\s*\{\s*([1-5])\s*\}\s*")
_SPLIT_POWER = re.compile(r"(\\mathrm\s*\{[^{}]+\})\s*\$\s*\$\s*(\^\s*(?:\{[23]\}|[23]))\s*\$")
# SRE reads a thin space between a number and its unit as 곱하기: "48 \, \mathrm{cm}^2".
_NUM_UNIT_GAP = re.compile(r"(\d)\s*(?:\\[,;: ]|~)+\s*(?=\\mathrm\s*\{|(?:cm|mm|km|m|kg|g|mL|L)(?![A-Za-z]))")
_LONE_SCRIPT = re.compile(r"(?<=[0-9A-Za-z)\]])[ \t]*\$\s*([\^_])\s*(\{[^{}$]*\}|[0-9A-Za-z])\s*\$")
_PROSE_UNIT_POWER = re.compile(r"(?<![\w$])(\d+(?:\.\d+)?)\s*(cm|mm|km|m)\s*\$\s*\^\s*\{?\s*([23])\s*\}?\s*\$")
# PaddleOCR 3.7.0 writes one blank as \boxed{\boxed{…\boxed}}; temml cannot parse a \boxed with no argument.
_BOX_NEST = re.compile(r"\\boxed\s*\{(?:\s|\\Box|□|\\boxed(?![a-zA-Z{])|\\boxed\s*\{\s*\})*\}")
# PaddleOCR 3.7.0 reads an icon or a decoration as a formula with hanja or U+FFFD in it.
_NOISE = re.compile("[\u4e00-\u9fff\ufffd]")


def _unnest_boxes(text):
    for _ in range(12):
        text, n = _BOX_NEST.subn(r"\\Box ", text)
        if not n:
            break
    return text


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


# PaddleOCR-VL reads ㉠ ㉡ and ㉮ ㉯ as ⑦ ⑧, ㉡ also as ☺ or Ⓝ, and ㄱ. in a 보기 list as "7.".
_CIRCLED_HIGH = re.compile(r"[⑦-⑳]|\\textcircled\s*\{\s*([7-9]|1\d)\s*\}")
_CIRCLED_NUM = {ch: i for i, ch in enumerate("⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳")}
_GRADING = re.compile(r"단계|채점|배점|◀")
_LIST_LABEL = re.compile(r"^(\s*)(7|[가-하]|[ㄱ-ㅎ])\.(?=\s)")
_JAMO_SEQ = "ㄱㄴㄷㄹㅁㅂㅅ"
_SYLLABLE_OF = dict(zip("나다라마바사", "ㄴㄷㄹㅁㅂㅅ"))


def _korean_labels(text):
    if "⑥" not in text:
        def circled(m):
            n = _CIRCLED_NUM.get(m.group(0), None)
            if n is None:
                n = int(m.group(1)) - 7
            near = text[max(0, m.start() - 400):m.start() + 60]
            base = 0x326E if _GRADING.search(near) else 0x3260
            return chr(base + n) if n < 14 else m.group(0)
        text = _CIRCLED_HIGH.sub(circled, text)
    text = text.replace("☺", "㉡").replace("Ⓝ", "㉡")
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
    for _ in range(4):
        inner, n = _ANGLE_PAIR.subn(lambda m: "\\langle " + m.group(1) + "\\rangle ", inner)
        if not n:
            break
    return inner


def _eject_choice(inner):
    lead = ""
    while (m := _CHOICE_IN_MATH.match(inner)):
        lead += "①②③④⑤"[int(m.group(1)) - 1] + " "
        inner = inner[m.end():]
    return lead, inner


def _clock_at(m):
    if _RATIO_BEFORE.search(m.string[max(m.start() - 12, 0):m.start()]):
        return m.group()
    return f"{m.group(1)}시" + ("" if m.group(2) == "00" else f" {int(m.group(2))}분")


_LOOP_UNIT_LINES = 8
_LOOP_REPEATS = 5
_LOOP_LINES = 10


def _read_a_loop_once(text):
    lines = text.split("\n")
    at = [n for n, line in enumerate(lines) if line.strip()]
    said = [lines[n].strip() for n in at]
    gone = set()
    i = 0
    while i < len(said):
        step = 1
        for unit in range(1, _LOOP_UNIT_LINES + 1):
            times = 1
            while said[i + times * unit:i + (times + 1) * unit] == said[i:i + unit]:
                times += 1
            if times >= _LOOP_REPEATS and times * unit >= _LOOP_LINES:
                end = i + times * unit
                while end < len(said) and said[end] == said[i + (end - i) % unit]:
                    end += 1
                if end < len(said) and said[i + (end - i) % unit].startswith(said[end]):
                    end += 1
                gone.update(range(at[i + unit - 1] + 1, at[end - 1] + 1))
                step = end - i
                break
        i += step
    if not gone:
        return text
    return "\n".join(line for n, line in enumerate(lines) if n not in gone)


def normalize_math(text):
    text = _read_a_loop_once(text)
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
    text = text.replace("☐", "□").replace("▢", "□")
    text = TABLE.sub(_table_text, text)
    text = HTML_BLOCK.sub(" ", text)
    text = _DOLLAR_ENV.sub(r"\1", text)
    text = _BOXED.sub(r"□\1", text)
    text = _QUAD.sub("사각형 ", text)
    text = _QUAD_SIMILAR.sub(r"사각형 $\1$ 와 사각형 $\2$ 는 닮음", text)
    text = _REMAINDER.sub(r"\1\\text{몫 }\2\\text{ 나머지 }\3", text)
    text = text.replace("⋯", "…")
    text = _MIXED_SPAN.sub(r"$\1", text)
    text = _MIXED_TWO_SPANS.sub(r"\1", text)
    text = _MIXED_GAP.sub(r"$\1", text)
    text = _PAREN_UNIT.sub(r"\1", text)
    text = _PAREN_UNIT_BARE.sub(r"\1\2", text)
    text = _DOTEQ.sub(r"\\approx ", text)
    text = _ARC_OVERSET.sub(r"\\widehat{\1}", text)
    text = _ARC_PROSE.sub(r"$\\widehat{\1}$", text)
    text = _HANGUL_ARG2.sub(r"\1{\\text{\2}}", text)
    text = _HANGUL_ARG1.sub(r"\1{\\text{\2}}", text)

    masked = []

    def _mask(m):
        masked.append(m.group(1))
        return "\\text{\x00" + str(len(masked) - 1) + "\x00}"

    text = _TEXT_CMD.sub(_mask, text)
    text = _ENV_BLOCK.sub(
        lambda m: _HANGUL_RUN.sub(lambda h: "\\text{" + h.group(0) + "}", m.group(0)),
        text)
    text = _TEXT_CMD_UNMASKED.sub(_mask, text)

    def noise(part):
        return _NOISE.search(_TEXT_MASK.sub(lambda m: masked[int(m.group(1))], part))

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
            out.append(" ")
        elif part.startswith("$$"):
            lead, inner = _eject_choice(_angle_pairs(part[2:-2]))
            if (m := _LABEL_IN_DISPLAY.match(inner)):
                lead, inner = f"{lead}({m.group(1)}) ", inner[m.end():]
            elif (m := _LETTER_LABEL.match(inner)):
                lead, inner = f"{lead}{m.group(1)}: ", inner[m.end():]
            out.append(lead + (f"$${_latexify(inner)}$$" if inner.strip() or not lead else ""))
        elif part.startswith(r"\begin"):
            out.append(f"$${_latexify(part)}$$")
        elif part.startswith("$"):
            lead, inner = _eject_choice(_angle_pairs(part[1:-1]))
            if (m := _LETTER_LABEL.match(inner)):
                lead, inner = f"{lead}{m.group(1)}: ", inner[m.end():]
            if (_GRADE_RANGE.fullmatch(inner.strip())
                    and _ends_hangul(out[-1] if out else "")):
                out.append(inner.strip())
            else:
                out.append(lead + _emit_inline(inner))
        elif part.startswith(r"\("):
            out.append(_emit_inline(part[2:-2]))
        else:
            out.append(f"$${_latexify(part[2:-2])}$$")
    out = _TEXT_MASK.sub(lambda m: masked[int(m.group(1))], "".join(out))
    return _column_gaps(_PAREN_UNIT_AFTER_OPERAND.sub(
        lambda m: " " + (re.sub(r"^m", r"\\mathrm{m}", m.group(1)) if m.group(1).startswith("m") else m.group(1)), out))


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
