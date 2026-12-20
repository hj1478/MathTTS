'use strict';
const { test } = require('node:test');
const assert = require('node:assert');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const { splitChains, speakMarks } = require('./speak.js');

const wordsOf = (speech) => speech.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();

function readAloud(paragraphs, ...flags) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'speak-rules-'));
  try {
    const page = path.join(dir, 'page.norm.md');
    fs.writeFileSync(page, paragraphs.join('\n\n'));
    const combos = flags.includes('--combos') ? [] : ['--combos', 'clearspeak/default'];
    const run = spawnSync(process.execPath, [path.join(__dirname, 'speak.js'), ...combos, '--both', ...flags,
      '--write', dir, page], { encoding: 'utf8' });
    const stitched = (kind) => {
      const file = path.join(dir, `page.stitched.${kind}`);
      return fs.existsSync(file) ? fs.readFileSync(file, 'utf8') : '';
    };
    const linesOf = (kind) => stitched(kind).split('\n').map(wordsOf).filter(Boolean);
    return { status: run.status, stderr: run.stderr, text: linesOf('txt'), audio: linesOf('ssml'), ssml: stitched('ssml') };
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

const said = (...spans) => {
  const reading = readAloud(spans.map((latex) => `$${latex}$`));
  assert.strictEqual(reading.status, 0, reading.stderr);
  assert.strictEqual(reading.text.length, spans.length, reading.text.join('\n'));
  return reading.text;
};

test('a 2 after 분의 is slowed in the audio, where the number is spelled 이', () => {
  const { ssml } = readAloud(['$-\\frac{2}{3}$']);
  assert.ok(ssml.includes('분의 <prosody rate="-25%">이</prosody>'), ssml);
});

test('giving spoken names to circled labels and blanks leaves every tag the audio holds as it is', () => {
  const { ssml, status } = readAloud(['10. 값 $-\\frac{2}{3}$ 과 $x^2+\\frac{2x-1}{3}$ 과 $|x|$ 을 구하시오.']);
  assert.strictEqual(status, 0);
  for (const tag of ['<sub alias=', '<break time=', '<prosody rate=', '<say-as interpret-as=', '<voice name=']) {
    assert.ok(ssml.includes(tag), tag);
  }
  assert.strictEqual(speakMarks(ssml), ssml);
  const named = speakMarks('㉠ 과 ①');
  assert.ok(named.includes('<sub alias="기역">㉠</sub>'), named);
  assert.ok(named.includes('<sub alias="일번">①</sub>'), named);
});

test('a dotted decimal with plain digits after its last dotted digit is not read as a repeating decimal', () => {
  const [broken, repeating] = said('0.\\dot{2}4', '0.\\dot{2}\\dot{4}');
  assert.doesNotMatch(broken, /반복/);
  assert.strictEqual(repeating, '영 점 이사 이사 반복');
});

test('a mark over one capital letter or over five is not read as a segment or an arc, a mark over two to four is', () => {
  const [overOne, hatOverOne, overTwo, overFour, overFive] = said('\\overline{A}', '\\widehat{A}', '\\overline{AB}',
    '\\overline{ABCD}', '\\overline{ABCDE}');
  assert.doesNotMatch(overOne, /선분|반직선|직선/);
  assert.doesNotMatch(hatOverOne, /호/);
  assert.strictEqual(overTwo, '선분 A B');
  assert.strictEqual(overFour, '선분 A B C D');
  assert.doesNotMatch(overFive, /선분/);
});

test('a chain inside a longer span takes fractions, roots, Greek letters and powers as terms', () => {
  const cut = (left, middle, right) => [{ latex: '\\text{단, }' }, { latex: `${left} < ${middle}` }, { text: ',' },
    { latex: `${middle} < ${right}` }];
  assert.deepStrictEqual(splitChains('\\text{단, }0<x<\\pi'), cut('0', 'x', '\\pi'));
  assert.deepStrictEqual(splitChains('\\text{단, }\\frac{1}{2}<x<\\frac{3}{2}'), cut('\\frac{1}{2}', 'x', '\\frac{3}{2}'));
  assert.deepStrictEqual(splitChains('\\text{단, }1<x<\\sqrt{5}'), cut('1', 'x', '\\sqrt{5}'));
  assert.deepStrictEqual(splitChains('\\text{단, }x^2<y<z'), cut('x^2', 'y', 'z'));
});

test('a chain is not cut from the middle of a term or of a command argument', () => {
  assert.deepStrictEqual(splitChains('\\boxed{1<x<3}'), [{ latex: '\\boxed{1<x<3}' }]);
});

test('a chain in brackets is cut outside the brackets, never through them', () => {
  assert.deepStrictEqual(splitChains('(1<x<3)'),
    [{ latex: '(' }, { latex: '1 < x' }, { text: ',' }, { latex: 'x < 3' }, { latex: ')' }]);
  assert.deepStrictEqual(splitChains('f(a<b)<c<d'), [{ latex: 'f(a<b)<c<d' }]);
});

test('a chain whose operand holds two numbers with a space between them is not cut', () => {
  assert.deepStrictEqual(splitChains('c \\leq 3 4-2 \\leq d'), [{ latex: 'c \\leq 3 4-2 \\leq d' }]);
});

test('a chain found partway through an operand is not cut', () => {
  assert.deepStrictEqual(splitChains('a+b<c<d \\text{ 이고 } e=1'), [{ latex: 'a+b<c<d \\text{ 이고 } e=1' }]);
  assert.deepStrictEqual(splitChains('\\text{단, }a<b<c+d'), [{ latex: '\\text{단, }a<b<c+d' }]);
});

test('a chain inside a longer span is cut at every relation, however many it has', () => {
  assert.deepStrictEqual(splitChains('\\text{단, }p \\leq |k| \\leq q \\leq r'), [
    { latex: '\\text{단, }' }, { latex: 'p \\leq |k|' }, { text: ',' }, { latex: '|k| \\leq q' }, { text: ',' },
    { latex: 'q \\leq r' }]);
  assert.deepStrictEqual(splitChains('\\text{단, }a<b<c<d<e'), [
    { latex: '\\text{단, }' }, { latex: 'a < b' }, { text: ',' }, { latex: 'b < c' }, { text: ',' },
    { latex: 'c < d' }, { text: ',' }, { latex: 'd < e' }]);
});

test('a half-open interval keeps its square bracket in speech', () => {
  const [openClosed, closedOpen, open] = said('(3,4]', '[3,4)', '(3,4)');
  assert.strictEqual(openClosed, '괄호 열고 3 콤마 4 대괄호 닫고');
  assert.strictEqual(closedOpen, '대괄호 열고 3 콤마 4 괄호 닫고');
  assert.strictEqual(open, '괄호 열고 3 콤마 4 괄호 닫고');
});

test('a minus after an operand is 빼기, after nothing, a comma, a relation, a bracket or an inserted 곱하기 it is 마이너스', () => {
  const cases = [
    ['-\\overline{AB}', '마이너스 선분 A B'],
    ['-x+\\overline{AB}', '마이너스 x 더하기 선분 A B'],
    ['|x-1|-x', 'x 빼기 1 의 절댓값 빼기 x'],
    ['x<-\\overline{AB}', 'x 는 마이너스 선분 A B 보다 작다'],
    ['(|-x+1|)', '괄호 열고 마이너스 x 더하기 1 의 절댓값 괄호 닫고'],
    ['\\overline{AB}>-x+\\overline{CD}', '선분 A B 는 마이너스 x 더하기 선분 C D 보다 크다'],
    ['\\overline{AB}-\\overline{CD}', '선분 A B 빼기 선분 C D'],
    ['0.\\dot{3}-0.\\dot{1}', '영 점 삼 삼 반복 빼기 영 점 일 일 반복'],
    ['a-|x-1|', 'a 빼기 x 빼기 1 의 절댓값'],
    ['2x-\\overline{AB}', '2 x 빼기 선분 A B'],
    ['a<-2<-1', 'a 는 마이너스 2 보다 작다 , 마이너스 2 는 마이너스 1 보다 작다'],
    ['2|-x+1|', '2 곱하기 마이너스 x 더하기 1 의 절댓값'],
    ['(-\\overline{AB})', '괄호 열고 마이너스 선분 A B 괄호 닫고'],
  ];
  assert.deepStrictEqual(said(...cases.map(([latex]) => latex)), cases.map(([, speech]) => speech));
});

test('a relation at the very start of a span gets no particle before it', () => {
  for (const speech of said('=\\overline{AB}', '>\\overline{AB}')) {
    assert.doesNotMatch(speech, /^(?:은|는|이|가) /);
    assert.match(speech, /선분 A B/);
  }
});

test('the particle chosen for one reading of a figure does not leak into the next reading of it', () => {
  const page = readAloud(['$\\overline{AB} \\neq \\overline{CD}$ 이고 $\\overline{AB} \\neq \\overline{LM}$',
    '$\\overline{AL}=\\overline{CD}=\\overline{EF}$']);
  assert.deepStrictEqual(page.text, [
    '선분 A B 는 선분 C D 와 같지 않다 이고 선분 A B 는 선분 L M 과 같지 않다',
    '선분 A L 은 선분 C D 는 선분 E F']);
});

test('a radicand that is a power is said in brackets', () => {
  assert.deepStrictEqual(said('\\sqrt{x^2}', '\\sqrt{2}'), ['루트 괄호 열고 x 제곱 괄호 닫고', '루트 2']);
});

test('a capital or a letter in braces to the C is read as a complement', () => {
  assert.deepStrictEqual(said('A^C\\cap B^{c}'), ['A 의 여집합 교집합 B 의 여집합']);
});

test('a radicand made of two bracketed factors still gets its own brackets', () => {
  assert.deepStrictEqual(said('\\sqrt{(a+b)(a-b)}+1'),
    ['루트 괄호 열고 괄호 열고 a 더하기 b 괄호 닫고 곱하기 괄호 열고 a 빼기 b 괄호 닫고 괄호 닫고 더하기 1']);
});

test('a squared fraction under a root keeps the brackets around the fraction', () => {
  assert.deepStrictEqual(said('\\sqrt{(\\frac{2}{3})^2}'),
    ['루트 괄호 열고 괄호 열고 3 분의 2 괄호 닫고 제곱 괄호 닫고']);
});

test('a fraction of numbers right under a root is said in brackets', () => {
  assert.deepStrictEqual(said('\\sqrt{\\frac{3}{7}}'), ['루트 괄호 열고 7 분의 3 괄호 닫고']);
});

test('a figure relation in a span with a comma stays where it is said', () => {
  const { text } = readAloud(['$\\triangle ABC \\sim \\triangle DEF, x$'], '--casual');
  assert.deepStrictEqual(text, ['삼각형 A B C 닮음이다 삼각형 D E F, x']);
});

test('a figure relation in a span with an equation stays where it is said', () => {
  assert.deepStrictEqual(said('\\triangle ABC \\sim \\triangle DEF = 3'), ['삼각형 A B C 닮음이다 삼각형 D E F 같다 3']);
});

test('parallel between two figures is said last', () => {
  assert.deepStrictEqual(said('\\overline{AB}\\parallel\\overline{CD}'), ['선분 A B 와 선분 C D 는 평행']);
});

test('no 곱하기 is said between a closing bracket and its complement', () => {
  assert.deepStrictEqual(said('(A\\cap B)^C\\cup C'), ['괄호 열고 A 교집합 B 괄호 닫고 의 여집합 합집합 C']);
});

test('an empty pair of dollar signs is not a formula and does not fail a strict run', () => {
  const reading = readAloud(['$ $ 다음'], '--strict');
  assert.strictEqual(reading.status, 0, reading.stderr);
  assert.deepStrictEqual(reading.text, ['다음']);
});

test('the stitched speech is the reading of the first combo asked for', () => {
  const { text } = readAloud(['$|x|$'], '--combos', 'clearspeak/default,mathspeak/default');
  assert.deepStrictEqual(text, ['절댓값 x']);
});

test('the audio of a numerator of several terms has no pause inside it', () => {
  const { ssml } = readAloud(['$\\frac{2x-1}{3}$']);
  const numerator = ssml.match(/분의(?:\s|<break[^>]*\/>)*(이[\s\S]*?빼기\s*일)/);
  assert.ok(numerator, ssml);
  assert.doesNotMatch(numerator[1], /<break/);
});

test('a circled label inside a formula is given its spoken name', () => {
  const { ssml } = readAloud(['$x^2+1 \\cdots ㉠$']);
  assert.match(ssml, /<sub alias="기역">㉠<\/sub>/);
});

test('a command with no spoken word is dropped from a salvaged formula, not read by its name', () => {
  assert.deepStrictEqual(readAloud(['$\\text{합} \\foo{3}$']).text, ['합 3']);
});

test('a Korean word inside mathrm or operatorname is said as one word', () => {
  assert.deepStrictEqual(readAloud(['$$\\mathrm{거리}=3$$', '$$\\operatorname{거리}=3$$']).text, ['거리 는 3', '거리 는 3']);
});
