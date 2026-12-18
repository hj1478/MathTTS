/**
 * JS side of the shared span-grammar check (issue #4).
 *
 * speak.js keeps a JS copy of normalize.py's SPAN rule (Python and JS cannot
 * share a regex). Both suites read fixtures/span_cases.json and must
 * find the same spans; tests/test_span_grammar.py is the Python side.
 *
 * Run with:  node --test   (from inside pipeline/speech/)
 */

'use strict';

const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');

const { SPAN, checkWellFormed, splitRadicals, splitRepeating, splitSegments,
        splitFences, splitChains, splitAbs, splitSpecials, endsWithJong, bracketRadicands, complementLatex,
        fixMisreads } = require('./speak.js');

const cases = JSON.parse(
  fs.readFileSync(path.join(__dirname, '..', '..', 'fixtures', 'span_cases.json'), 'utf8')
);

for (const c of cases) {
  test(`span grammar: ${c.name}`, () => {
    const found = [...c.text.matchAll(SPAN)].map((m) => m[0]);
    assert.deepStrictEqual(found, c.spans);
  });
}

test('checkWellFormed accepts a real Azure envelope', () => {
  const ok =
    '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="ko-KR">' +
    '<voice name="ko-KR-SunHiNeural">값은 <say-as interpret-as="characters">x</say-as>' +
    ' <break time="250ms"/> 3 &lt; 4 입니다</voice></speak>';
  assert.strictEqual(checkWellFormed(ok), null);
});

test('checkWellFormed rejects bad nesting, unclosed tags, stray characters', () => {
  assert.match(checkWellFormed('<speak><voice></speak></voice>'), /closes/);
  assert.match(checkWellFormed('<speak><voice>x</voice>'), /unclosed/);
  assert.match(checkWellFormed('<speak>a &amp b</speak>'), /bare '&'/);
  assert.match(checkWellFormed('<speak>a < b</speak>'), /unparseable tag/);
});

test('splitRadicals leaves simple radicands whole', () => {
  assert.deepStrictEqual(splitRadicals('\\sqrt{2}'), [{ latex: '\\sqrt{2}' }]);
  assert.deepStrictEqual(splitRadicals('x+1'), [{ latex: 'x+1' }]);
});

test('splitRadicals marks a complex radicand', () => {
  assert.deepStrictEqual(splitRadicals('\\sqrt{3+2\\sqrt{2}}'),
    [{ root: '3+2\\sqrt{2}' }]);
});

test('splitRadicals keeps surrounding latex as segments', () => {
  assert.deepStrictEqual(splitRadicals('x=\\sqrt{a+b}+1'),
    [{ latex: 'x=' }, { root: 'a+b' }, { latex: '+1' }]);
});

test('splitRadicals drops a paren pair wrapping the whole radicand', () => {
  assert.deepStrictEqual(splitRadicals('\\sqrt{(a+b)}'), [{ root: 'a+b' }]);
  // parens NOT wrapping the whole radicand stay
  assert.deepStrictEqual(splitRadicals('\\sqrt{(a+b)(c+d)}'),
    [{ root: '(a+b)(c+d)' }]);
});

test('splitRepeating speaks reading C for repeating decimals (#17, decided)', () => {
  assert.deepStrictEqual(splitRepeating('0.\\dot{2}\\dot{4}'),
    [{ text: '영 점 이사 이사 반복' }]);
  // partial repetend: the 1 does not repeat
  assert.deepStrictEqual(splitRepeating('0.1\\dot{2}\\dot{3}'),
    [{ text: '영 점 일 이삼 이삼 반복' }]);
  // ambiguity foil: whole fractional part repeats
  assert.deepStrictEqual(splitRepeating('0.\\dot{1}2\\dot{3}'),
    [{ text: '영 점 일이삼 일이삼 반복' }]);
  assert.deepStrictEqual(splitRepeating('1.\\overline{23}'),
    [{ text: '일 점 이삼 이삼 반복' }]);
});

test('splitRepeating keeps surrounding latex and plain decimals', () => {
  assert.deepStrictEqual(splitRepeating('0.\\dot{3}=\\frac{1}{3}'),
    [{ text: '영 점 삼 삼 반복' }, { latex: '=\\frac{1}{3}' }]);
  assert.deepStrictEqual(splitRepeating('0.24+x'), [{ latex: '0.24+x' }]);
});

test('fixMisreads puts the exponent first on units and reads a ratio as 대', () => {
  assert.strictEqual(fixMisreads('36 파이 센티미터 제곱'), '36 파이 제곱센티미터');
  assert.strictEqual(fixMisreads('8 센티미터 세제곱'), '8 세제곱센티미터');
  // 2026-12-16: a unit after a closing bracket is not a factor; a power of a
  // power says 의; a pair in angle brackets
  assert.strictEqual(fixMisreads('괄호 열고 6 더하기 a 괄호 닫고 곱하기 센티미터 제곱'),
                     '괄호 열고 6 더하기 a 괄호 닫고 제곱센티미터');
  assert.strictEqual(fixMisreads('괄호 닫고 곱하기 x'), '괄호 닫고 곱하기 x');
  assert.strictEqual(fixMisreads('a 세제곱 세제곱'), 'a 세제곱 의 세제곱');
  // 2026-12-18: brackets around a radicand with more than one piece
  assert.strictEqual(bracketRadicands('\\sqrt{x-a}+5'), '\\sqrt{(x-a)}+5');
  // 2026-12-19: the complement of a set is not a power
  assert.strictEqual(complementLatex('A^C\\cap B^{c}'), 'A\\text{ 의 여집합}\\cap B\\text{ 의 여집합}');
  assert.strictEqual(complementLatex('(A\\cup B)^C'), '(A\\cup B)\\text{ 의 여집합}');
  assert.strictEqual(complementLatex('x^c+2^c+(x+1)^c+A^2+AB^C'), 'x^c+2^c+(x+1)^c+A^2+AB^C');
  assert.strictEqual(bracketRadicands('\\sqrt{2}+\\sqrt{ab}'), '\\sqrt{2}+\\sqrt{ab}');
  assert.strictEqual(bracketRadicands('\\sqrt{(x-1)}'), '\\sqrt{(x-1)}');
  assert.strictEqual(bracketRadicands('\\sqrt[3]{x+1}'), '\\sqrt[3]{(x+1)}');
  assert.strictEqual(bracketRadicands('\\sqrt{3+2\\sqrt{2}}'), '\\sqrt{(3+2\\sqrt{2})}');
  assert.strictEqual(fixMisreads('x 제곱 제곱근'), 'x 제곱 제곱근');
  assert.strictEqual(fixMisreads('구부러진 대괄호 열고 1 콤마 2 구부러진 대괄호 닫고'),
                     '꺾쇠괄호 열고 1 콤마 2 꺾쇠괄호 닫고');
  assert.strictEqual(fixMisreads('5 킬로미터 제곱'), '5 제곱킬로미터');
  assert.strictEqual(fixMisreads('3 콜론 4'), '3 대 4');
  assert.strictEqual(fixMisreads('3 콜론 4 콜론 5'), '3 대 4 대 5');   // chains
  assert.strictEqual(fixMisreads('흰색 정사각형 안에'), '네모 안에');  // still works
});

test('splitSegments reads \\overline over letters as 선분, decimals unaffected', () => {
  assert.deepStrictEqual(splitSegments('\\overline{AB}'), [{ text: '선분 A B' }]);
  assert.deepStrictEqual(splitSegments('\\overline{ABC}'), [{ text: '선분 A B C' }]);
  assert.deepStrictEqual(splitSegments('\\overline{AB}=\\overline{CD}'),
    [{ text: '선분 A B' }, { latex: '=' }, { text: '선분 C D' }]);
  // digits are 순환소수, handled by splitRepeating before this runs
  assert.deepStrictEqual(splitSegments('1.\\overline{23}'), [{ latex: '1.\\overline{23}' }]);
});

test('fixMisreads clears the remaining #20 geometry misreads', () => {
  assert.strictEqual(fixMisreads('흰색 상향 삼각형 A B C'), '삼각형 A B C');
  assert.strictEqual(fixMisreads('삼각형 A B C 역 물결표 삼각형 D E F'),
    '삼각형 A B C 닮음이다 삼각형 D E F');
  assert.strictEqual(fixMisreads('싸인 A 더하기 코싸인 B'), '사인 A 더하기 코사인 B');
});

test('a relation between two figures is said last, and vertices F G H are not functions', () => {
  const { figures } = require('./speak');
  const L = (c) => `<say-as interpret-as="characters">${c}</say-as>`;
  assert.strictEqual(figures(' 삼각형 A B C 닮음이다 삼각형 D E F '), ' 삼각형 A B C 와 삼각형 D E F 는 닮음 ');
  assert.strictEqual(figures('삼각형 A B L 합동이다 삼각형 D E M'), '삼각형 A B L 과 삼각형 D E M 은 합동');
  assert.strictEqual(figures('선분 A B 수직이다 선분 C D'), '선분 A B 와 선분 C D 는 수직');
  assert.strictEqual(figures(`삼각형 ${L('A')} ${L('B')} ${L('C')} <break time="250ms"/> 닮음이다 삼각형 ${L('D')} ${L('E')} ${L('F')}`),
    `삼각형 ${L('A')} ${L('B')} ${L('C')} 와 삼각형 ${L('D')} ${L('E')} ${L('F')} 는 닮음`);
  // already in sentence order, a chain, or more than one statement: unchanged
  assert.strictEqual(figures('l 은 m 과 수직이다'), 'l 은 m 과 수직이다');
  assert.strictEqual(figures('삼각형 A B C 닮음이다 삼각형 D E F 닮음이다 삼각형 G H I'), '삼각형 A B C 닮음이다 삼각형 D E F 닮음이다 삼각형 G H I');
  // vertices
  assert.strictEqual(figures('삼각형 F 의 G H'), '삼각형 F G H');
  assert.strictEqual(figures('각 F 의 G H 는 90 도'), '각 F G H 는 90 도');
  assert.strictEqual(figures('네모 E F 의 G H'), '사각형 E F G H');
  assert.strictEqual(figures('A 의 B 제곱'), 'A 의 B 제곱');
  assert.strictEqual(figures('네모 안에 알맞은 수'), '네모 안에 알맞은 수');
});

test('only ∽ (\\sim, read via \\backsim) becomes 닮음이다, never the \\tilde accent', async () => {
  // a plain 물결표 is \tilde, even between operands: \tilde{x}+1 is "x 물결표 더하기 1"
  assert.strictEqual(fixMisreads('x 물결표 더하기 1'), 'x 물결표 더하기 1');
  assert.strictEqual(fixMisreads('x 물결표'), 'x 물결표');
  const run = (md) => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'sim-'));
    const f = path.join(dir, 'in.md');
    fs.writeFileSync(f, md);
    return execFileSync('node', [path.join(__dirname, 'speak.js'), '--combos', 'clearspeak/default', f],
                        { encoding: 'utf8' });
  };
  const out = run('$\\triangle ABC \\sim \\triangle DEF$ 이고 $\\tilde{x}+1$');
  assert.match(out, /삼각형 A B C 와 삼각형 D E F 는 닮음 이고/);
  assert.match(out, /x 물결표 더하기 1/);
});

test('splitFences speaks a numeric tuple/interval and orders ⊥ with particles', () => {
  assert.deepStrictEqual(splitFences('(3,4)'), [{ text: '괄호 열고 3 콤마 4 괄호 닫고' }]);
  // 가우스 기호: SRE drops brackets around one number or letter (2026-12-17)
  assert.deepStrictEqual(splitFences('[-1.2]'), [{ text: '대괄호 열고 마이너스 1.2 대괄호 닫고' }]);
  assert.deepStrictEqual(splitFences('[x]+1'), [{ text: '대괄호 열고 x 대괄호 닫고' }, { latex: '+1' }]);
  assert.deepStrictEqual(splitFences('\\sqrt[3]{x}'), [{ latex: '\\sqrt[3]{x}' }]);
  assert.deepStrictEqual(splitFences('(-2, 5)'),
    [{ text: '괄호 열고 마이너스 2 콤마 5 괄호 닫고' }]);
  assert.deepStrictEqual(splitFences('[3,4]'), [{ text: '대괄호 열고 3 콤마 4 대괄호 닫고' }]);
  // 받침 of the KOREAN reading picks the particle: l is 엘, a is 에이
  assert.deepStrictEqual(splitFences('l \\perp m'), [{ text: 'l 은 m 과 수직이다' }]);
  assert.deepStrictEqual(splitFences('a \\perp b'), [{ text: 'a 는 b 와 수직이다' }]);
  // symbolic tuples already keep their fence in SRE — left alone
  assert.deepStrictEqual(splitFences('(a,b)'), [{ latex: '(a,b)' }]);
  assert.deepStrictEqual(splitFences('(3]'), [{ latex: '(3]' }]);   // mismatched
});

test('splitChains restores particles by splitting into binary relations', () => {
  assert.deepStrictEqual(splitChains('p \\leq k<q'),
    [{ latex: 'p \\leq k' }, { text: ',' }, { latex: 'k < q' }]);
  assert.deepStrictEqual(splitChains('x \\leq 3'), [{ latex: 'x \\leq 3' }]);  // binary is fine
});

test('splitAbs moves 절댓값 after a COMPLEX operand only', () => {
  assert.deepStrictEqual(splitAbs('|x-2|+3'),
    [{ latex: 'x-2' }, { text: '의 절댓값' }, { latex: '+3' }]);
  assert.deepStrictEqual(splitAbs('|-4|'), [{ latex: '|-4|' }]);      // already unambiguous
  assert.deepStrictEqual(splitAbs('|a|+|b|'), [{ latex: '|a|+|b|' }]);
});

test('BATCHIM follows the sound, not the spelling', () => {
  // SRE itself says "x 는 3 보다", "s 는", "f 는" — 엑스/에스/에프 end without 받침
  assert.deepStrictEqual(splitFences('x \\perp y'), [{ text: 'x 는 y 와 수직이다' }]);
  assert.deepStrictEqual(splitFences('l \\perp m'), [{ text: 'l 은 m 과 수직이다' }]);
});

test('splitChains consumes the WHOLE chain, however many links', () => {
  // a 3-relation chain used to leave a dangling " \leq r" that spoke as a
  // clause with no subject: "..., k 는 q 보다 작거나 같다 는 r 보다 작거나 같다"
  assert.deepStrictEqual(splitChains('p \\leq k \\leq q \\leq r'),
    [{ latex: 'p \\leq k' }, { text: ',' }, { latex: 'k \\leq q' },
     { text: ',' }, { latex: 'q \\leq r' }]);
  // and must not start matching INSIDE a term: "x^2" was sliced to "x^" + "2"
  assert.deepStrictEqual(splitChains('x^2<y<z'),
    [{ latex: 'x^2 < y' }, { text: ',' }, { latex: 'y < z' }]);
});

test('splitChains takes fractions, roots, π and absolute values as terms', () => {
  assert.deepStrictEqual(splitChains('0<x<\\pi'),
    [{ latex: '0 < x' }, { text: ',' }, { latex: 'x < \\pi' }]);
  assert.deepStrictEqual(splitChains('\\frac{1}{2}<x<\\frac{3}{2}'),
    [{ latex: '\\frac{1}{2} < x' }, { text: ',' }, { latex: 'x < \\frac{3}{2}' }]);
  assert.deepStrictEqual(splitChains('-\\frac12\\le x\\le 1'),
    [{ latex: '-\\frac12 \\le x' }, { text: ',' }, { latex: 'x \\le 1' }]);
  assert.deepStrictEqual(splitChains('3<|x-1|<5'),
    [{ latex: '3 < |x-1|' }, { text: ',' }, { latex: '|x-1| < 5' }]);
  // \left is not \le
  assert.deepStrictEqual(splitChains('\\left|x\\right|<1'), [{ latex: '\\left|x\\right|<1' }]);
});

test('splitAbs: a coefficient is spoken as 곱하기, a relation keeps the prefix reading', () => {
  // 2|x-1| must not sound like |2x-1| ("2 x 빼기 1 의 절댓값")
  assert.deepStrictEqual(splitAbs('2|x-1|'),
    [{ latex: '2' }, { text: '곱하기' }, { latex: 'x-1' }, { text: '의 절댓값' }]);
  assert.deepStrictEqual(splitAbs('a-|x-1|'),
    [{ latex: 'a-' }, { latex: 'x-1' }, { text: '의 절댓값' }]);
  // moving 절댓값 would strand "3 <" as "3 은 보다 작다"
  assert.deepStrictEqual(splitAbs('3 < |x-1|'), [{ latex: '3 < |x-1|' }]);
  assert.deepStrictEqual(splitAbs('|x-1| < 5'),
    [{ latex: 'x-1' }, { text: '의 절댓값' }, { latex: ' < 5' }]);
});

test('splitSpecials turns a dangling sign minus into its own word', () => {
  assert.deepStrictEqual(splitSpecials('y=-|x-1|+3', false),
    [{ latex: 'y=' }, { text: '마이너스', sign: true }, { latex: 'x-1' },
     { text: '의 절댓값' }, { latex: '+3' }]);
  assert.deepStrictEqual(splitSpecials('-0.\\dot{3}', false),
    [{ text: '마이너스', sign: true }, { text: '영 점 삼 삼 반복' }]);
  // between two roots the minus is binary and stays latex; with the second
  // voice off (speak.js VOICE_CHANGE) the roots are not split out at all
  assert.deepStrictEqual(splitSpecials('\\sqrt{a+b}-\\sqrt{a-b}', true),
    require('./speak').VOICE_CHANGE ? [{ root: 'a+b' }, { latex: '-' }, { root: 'a-b' }]
      : [{ latex: '\\sqrt{a+b}-\\sqrt{a-b}' }]);
});

test('splitRepeating reads the integer part as a number', () => {
  assert.deepStrictEqual(splitRepeating('12.\\dot{5}'), [{ text: '십이 점 오 오 반복' }]);
  assert.deepStrictEqual(splitRepeating('105.\\dot{2}'), [{ text: '백오 점 이 이 반복' }]);
  assert.deepStrictEqual(splitRepeating('10.\\dot{1}'), [{ text: '십 점 일 일 반복' }]);
  assert.deepStrictEqual(splitRepeating('3.\\dot{1}'), [{ text: '삼 점 일 일 반복' }]);
});

test('endsWithJong follows the last SPOKEN word', () => {
  assert.strictEqual(endsWithJong('루트 x 더하기 1'), true);     // 일
  assert.strictEqual(endsWithJong('루트 x 더하기 2'), false);    // 이
  assert.strictEqual(endsWithJong('10'), true);                  // 십
  assert.strictEqual(endsWithJong('선분 P R'), true);            // 알
  assert.strictEqual(endsWithJong('선분 A D'), false);           // 디
  assert.strictEqual(endsWithJong(' 루트 \x01<say-as interpret-as="characters">x</say-as> 더하기 1\x02 '),
    true);                                                       // markup + voice markers
  assert.strictEqual(endsWithJong('의 절댓값'), true);
});

// End to end through temml + SRE: what the listener actually hears.
const { execFileSync } = require('child_process');
const os = require('os');

function stitch(lines, mode) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'speak-test-'));
  try {
    fs.writeFileSync(path.join(dir, 't.norm.md'), lines.join('\n\n'));
    const args = [path.join(__dirname, 'speak.js'), '--combos', 'clearspeak/default',
                  '--write', dir, path.join(dir, 't.norm.md')];
    if (mode) args.splice(1, 0, mode);
    execFileSync(process.execPath, args, { encoding: 'utf8' });
    const read = (ext) => fs.readFileSync(path.join(dir, `t.stitched.${ext}`), 'utf8');
    const strip = (s) => s.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
    if (mode === '--both') return { txt: read('txt'), ssml: read('ssml') };
    return mode === '--ssml' ? strip(read('ssml')).split(/ (?=[A-Z]\) )/)
                             : read('txt').trim().split(/\n+/).map((l) => l.trim());
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

test('speech: a leading minus is a sign, not 빼기', () => {
  const [a, b, c, d] = stitch(['$-2<x<3$', '$y=-|x-1|+3$', '$-0.\\dot{3}$', '$\\sqrt{a+b}+1$']);
  assert.strictEqual(a, '마이너스 2 는 x 보다 작다 , x 는 3 보다 작다');
  assert.strictEqual(b, 'y 는 마이너스 x 빼기 1 의 절댓값 더하기 3');
  assert.strictEqual(c, '마이너스 영 점 삼 삼 반복');
  assert.strictEqual(d, '루트 괄호 열고 a 더하기 b 괄호 닫고 더하기 1');           // binary after an operand
});

test('speech: chains keep their particles; |..| coefficients are spoken', () => {
  const [a, b, c, d] = stitch(['$0<x<\\pi$', '$\\frac{1}{2}<x<\\frac{3}{2}$',
                               '$3<|x-1|<5$', '$2|x-1|$']);
  assert.strictEqual(a, '0 은 x 보다 작다 , x 는 파이 보다 작다');
  assert.strictEqual(b, '2 분의 1 은 x 보다 작다 , x 는 2 분의 3 보다 작다');
  assert.strictEqual(c, '3 은 절댓값 x 빼기 1 보다 작다 , x 빼기 1 의 절댓값 은 5 보다 작다');
  assert.strictEqual(d, '2 곱하기 x 빼기 1 의 절댓값');
});

test('speech (SSML): sign and 은/는 across a radical split', () => {
  const [a, b] = stitch(['A) $-\\sqrt{x+1}$', 'B) $\\sqrt{x+1}=3$'], '--ssml');
  assert.strictEqual(a, 'A) 마이너스 루트 괄호 열고 x 더하기 일 괄호 닫고');   // SSML spells the numbers
  assert.strictEqual(b, 'B) 루트 괄호 열고 x 더하기 일 괄호 닫고 는 삼');
});

test('--both writes the same files as separate plain and --ssml runs', () => {
  const lines = ['문제 $-2<x<3$ 일 때', '$\\sqrt{a+b}-\\sqrt{a-b}=2|x-1|$'];
  const both = stitch(lines, '--both');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'speak-test-'));
  try {
    fs.writeFileSync(path.join(dir, 't.norm.md'), lines.join('\n\n'));
    for (const extra of [[], ['--ssml']]) {
      execFileSync(process.execPath, [path.join(__dirname, 'speak.js'), ...extra, '--combos',
        'clearspeak/default', '--write', dir, path.join(dir, 't.norm.md')]);
    }
    assert.strictEqual(both.txt, fs.readFileSync(path.join(dir, 't.stitched.txt'), 'utf8'));
    assert.strictEqual(both.ssml, fs.readFileSync(path.join(dir, 't.stitched.ssml'), 'utf8'));
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

// --- pace, 2026-11-10: nothing is read faster than the voice's own rate ------
{
  const { capRate, speakMarks, fixMisreads, checkWellFormed, sinoKorean, spellNumbers,
          joinTextWords, splitChains, speakProblemLabels } = require('./speak');

  test('a prosody that speeds up is unwrapped, its content kept', () => {
    assert.equal(capRate('a <prosody rate="+25%"> 3 <say-as interpret-as="characters">x</say-as> </prosody> b'),
      'a  3 <say-as interpret-as="characters">x</say-as>  b');
    assert.equal(capRate('<prosody rate="fast">a</prosody>'), 'a');
  });

  test('slower or other prosody stays, also when nested with a faster one', () => {
    assert.equal(capRate('<prosody rate="-10%">a</prosody>'), '<prosody rate="-10%">a</prosody>');
    // a pitch change is unwrapped too: capital letters are not read in a higher tone
    assert.equal(capRate('<prosody pitch="+30%">a<prosody rate="+25%">b</prosody>c</prosody>'), 'abc');
    assert.equal(capRate('<prosody rate="+25%">a<prosody rate="-10%">b</prosody>c</prosody>'),
      'a<prosody rate="-10%">b</prosody>c');
  });

  test('a power is said slower and nothing pauses right after it, so its ㅂ is not lost', () => {
    const { slowPowers } = require('./speak');
    const P = (w) => `<prosody rate="-15%">${w}</prosody>`;
    assert.equal(slowPowers(' x 제곱 플러스 3 x '), ` x ${P('제곱')} 플러스 3 x `);
    assert.equal(slowPowers(' 2 x 세제곱 마이너스 x 네제곱 '), ` 2 x ${P('세제곱')} 마이너스 x ${P('네제곱')} `);
    assert.equal(slowPowers(' x 제곱 은 4 '), ` x ${P('제곱')} 은 4 `);
    // a short pause after it is taken out; the long one between rows stays
    assert.equal(slowPowers(' x 제곱 <break time="250ms"/> y '), ` x ${P('제곱')} y `);
    assert.equal(slowPowers(' x 제곱 <break time="750ms"/> 둘째, '), ` x ${P('제곱')} <break time="750ms"/> 둘째, `);
    // other words that contain 제곱
    assert.equal(slowPowers(' 5 제곱센티미터 는 x '), ' 5 제곱센티미터 는 x ');
    assert.equal(slowPowers(' 제곱근 2 '), ' 제곱근 2 ');
  });

  test('a 2 after 의 is said slower, so "의 이" is not heard as the letter a', () => {
    const { slowTwo, spellNumbers } = require('./speak');
    const slow = (n) => `<prosody rate="-25%">${n}</prosody>`;
    assert.equal(slowTwo(' 마이너스 3 분의 2 '), ` 마이너스 3 분의 ${slow(2)} `);
    assert.equal(slowTwo(' x 의 2 제곱 '), ` x 의 ${slow(2)} 제곱 `);
    assert.equal(slowTwo(' 3 분의 2.5 '), ` 3 분의 ${slow('2.5')} `);
    assert.equal(slowTwo(' y 는 2 '), ` y 는 ${slow(2)} `);
    assert.equal(spellNumbers(slowTwo(' 3 분의 2 ')), ` 삼 분의 ${slow('이')} `);
    // other numbers, and a letter, do not collide
    assert.equal(slowTwo(' 3 분의 20 '), ' 3 분의 20 ');
    assert.equal(slowTwo(' 3 분의 4 '), ' 3 분의 4 ');
    assert.equal(slowTwo(' 3 분의 a '), ' 3 분의 a ');
  });

  test('a fraction with a several-term denominator or numerator is split so it can be paced', () => {
    const { splitFractions, pauseDenominator } = require('./speak');
    const BUNUI = { text: '분의', sign: true, frac: true };
    assert.deepEqual(splitFractions('\\frac{a}{2^2\\times3\\times5}'),
      [{ den: '2^2\\times3\\times5', long: true }, BUNUI, { latex: 'a' }]);
    assert.deepEqual(splitFractions('1+\\frac{x}{x^2+1}=3'),
      [{ latex: '1+' }, { den: 'x^2+1', long: true }, BUNUI, { latex: 'x' }, { latex: '=3' }]);
    // (2x-1)/3: the numerator is the long part
    assert.deepEqual(splitFractions('\\frac{2x-1}{3}+1'),
      [{ den: '3', long: false }, BUNUI, { latex: '2x-1', inNum: true, numEnd: true }, { latex: '+1' }]);
    // a root in a long numerator gets its own segment when the second voice is on
    assert.deepEqual(splitFractions('\\frac{-b+\\sqrt{b^2-4ac}}{2a}'), require('./speak').VOICE_CHANGE
      ? [{ den: '2a', long: false }, BUNUI, { latex: '-b+', inNum: true }, { root: 'b^2-4ac', inNum: true, numEnd: true }]
      : [{ den: '2a', long: false }, BUNUI, { latex: '-b+\\sqrt{b^2-4ac}', inNum: true, numEnd: true }]);
    // one-term parts, a signed one, and a fraction inside brackets or braces stay whole
    for (const whole of ['\\frac{2}{3}x-\\frac{1}{2}', '\\frac{1}{-3}', '\\frac{-2}{3}', '\\left(\\frac{1}{x+1}\\right)^2',
      '2^{\\frac{1}{x+1}}']) {
      assert.deepEqual(splitFractions(whole), [{ latex: whole }]);
    }
    const B = '<break time="250ms"/>';
    assert.equal(pauseDenominator('2 제곱 곱하기 3 곱하기 마이너스 5'), `2 제곱 ${B} 곱하기 3 ${B} 곱하기 마이너스 5`);
    assert.equal(pauseDenominator(`x ${B} 플러스 1`), `x ${B} 플러스 1`);
    assert.equal(pauseDenominator('마이너스 x 플러스 1'), `마이너스 x ${B} 플러스 1`);
  });

  test('brackets around a one-digit fraction under a power are said', () => {
    const { keepFractionBrackets } = require('./speak');
    assert.equal(keepFractionBrackets('\\left(\\frac{2}{3}\\right)^2', '3 분의 2 제곱'), '괄호 열고 3 분의 2 괄호 닫고 제곱');
    assert.equal(keepFractionBrackets('(\\frac{2}{3})^n', '3 분의 2 의 n 제곱'), '괄호 열고 3 분의 2 괄호 닫고 의 n 제곱');
    assert.equal(keepFractionBrackets('\\left(\\frac{1}{2}\\right)^3\\times\\left(\\frac{3}{4}\\right)^2', '2 분의 1 세제곱 곱하기 4 분의 3 제곱'),
      '괄호 열고 2 분의 1 괄호 닫고 세제곱 곱하기 괄호 열고 4 분의 3 괄호 닫고 제곱');
    // no bracketed fraction in the LaTeX, or brackets already said: unchanged
    assert.equal(keepFractionBrackets('\\frac{2^2}{3}', '3 분의 2 제곱'), '3 분의 2 제곱');
    assert.equal(keepFractionBrackets('\\left(\\frac{2}{3}\\right)^2', '괄호 열고 3 분의 2 괄호 닫고 제곱'), '괄호 열고 3 분의 2 괄호 닫고 제곱');
  });

  test('nothing pauses before a closing bracket, so the last word inside is not swallowed', () => {
    const { closeBracketsTight } = require('./speak');
    const B = '<break time="250ms"/>';
    assert.equal(closeBracketsTight(`괄호 열고 ${B} 마이너스 3 분의 2 ${B} 괄호 닫고 ${B} 제곱`),
      `괄호 열고 ${B} 마이너스 3 분의 2 괄호 닫고 ${B} 제곱`);
    assert.equal(closeBracketsTight(`x 제곱 <break time="300ms"/> 중괄호 닫고`), 'x 제곱 중괄호 닫고');
    assert.equal(closeBracketsTight(`y ${B} 중괄호 닫고`), 'y 중괄호 닫고');
    assert.equal(closeBracketsTight(`x ${B} 플러스 1`), `x ${B} 플러스 1`);
  });

  test('a one-digit 순환마디 said twice is slowed, so the two syllables do not blur', () => {
    const { slowRepeat } = require('./speak');
    const slow = (w) => `<prosody rate="-40%">${w}</prosody>`;
    assert.equal(slowRepeat(' 영 점 사 사 반복 '), ` 영 점 ${slow('사 사')} 반복 `);
    assert.equal(slowRepeat(' 영 점 일 육 육 반복 '), ` 영 점 일 ${slow('육 육')} 반복 `);
    // a longer 순환마디, and the same digit twice with no 반복 after it, are left alone
    assert.equal(slowRepeat(' 영 점 이칠 이칠 반복 '), ' 영 점 이칠 이칠 반복 ');
    assert.equal(slowRepeat(' 사 사 분의 일 '), ' 사 사 분의 일 ');
  });

  test('a slight pause before the letter that carries a power: x, then "y 제곱"', () => {
    const { pauseBeforePoweredLetter } = require('./speak');
    const L = (c) => `<say-as interpret-as="characters">${c}</say-as>`;
    const B = '<break time="120ms"/>';
    assert.equal(pauseBeforePoweredLetter(` 마이너스 3 ${L('x')} ${L('y')} 제곱 `), ` 마이너스 3 ${L('x')} ${B} ${L('y')} 제곱 `);
    assert.equal(pauseBeforePoweredLetter(` ${L('a')} ${L('b')} ${L('c')} 세제곱 `), ` ${L('a')} ${L('b')} ${B} ${L('c')} 세제곱 `);
    assert.equal(pauseBeforePoweredLetter(` ${L('x')} ${L('y')} 의 n 제곱 `), ` ${L('x')} ${B} ${L('y')} 의 n 제곱 `);
    // no power on the second letter, or a number in front: unchanged
    assert.equal(pauseBeforePoweredLetter(` 3 ${L('x')} ${L('y')} `), ` 3 ${L('x')} ${L('y')} `);
    assert.equal(pauseBeforePoweredLetter(` 3 ${L('y')} 제곱 `), ` 3 ${L('y')} 제곱 `);
  });

  test('a one-letter denominator is said slower, so it is not lost before 분의', () => {
    const { slowLetterDenominator } = require('./speak');
    const L = (c) => `<say-as interpret-as="characters">${c}</say-as>`;
    const slow = (x) => `<prosody rate="-25%">${x}</prosody>`;
    // and the pause in front of it goes: after one, b was heard as "d"
    assert.equal(slowLetterDenominator(`괄호 열고 <break time="250ms"/> ${L('b')} 분의 3 ${L('a')} 제곱`),
      `괄호 열고 ${slow(L('b'))} 분의 3 ${L('a')} 제곱`);
    assert.equal(slowLetterDenominator(` ${L('x')} 분의 1 `), ` ${slow(L('x'))} 분의 1 `);
    // a letter after a number or another letter is not alone
    assert.equal(slowLetterDenominator(` 9 ${L('a')} 분의 ${L('b')} 제곱 `), ` 9 ${L('a')} 분의 ${L('b')} 제곱 `);
    assert.equal(slowLetterDenominator(` ${L('a')} ${L('b')} 분의 1 `), ` ${L('a')} ${L('b')} 분의 1 `);
  });

  test('a letter that ends a phrase before a comma gets a slight pause in front of it', () => {
    const { pauseBeforeLastLetter } = require('./speak');
    const L = (c) => `<say-as interpret-as="characters">${c}</say-as>`;
    const B = '<break time="120ms"/>';
    assert.equal(pauseBeforeLastLetter(`반지름의 길이가 ${L('r')} , 중심각의 크기가 ${L('x')} 도 인`),
      `반지름의 길이가 ${B} ${L('r')} , 중심각의 크기가 ${L('x')} 도 인`);
    assert.equal(pauseBeforeLastLetter(`${L('x')} 는 ${L('a')} , ${L('y')} 는 ${L('b')} 일 때`),
      `${L('x')} 는 ${B} ${L('a')} , ${L('y')} 는 ${L('b')} 일 때`);
    // the sentence goes on from the letter: unchanged
    assert.equal(pauseBeforeLastLetter(`상수 ${L('a')} 의 값`), `상수 ${L('a')} 의 값`);
  });

  test('no pause between an angle and 도', () => {
    const { degreeWithNumber } = require('./speak');
    const B = '<break time="250ms"/>';
    assert.equal(degreeWithNumber(`사인 제곱 ${B} 60 ${B} 도 ${B} 플러스`), `사인 제곱 ${B} 60 도 ${B} 플러스`);
    assert.equal(degreeWithNumber('탄젠트 45 도'), '탄젠트 45 도');
    assert.equal(degreeWithNumber(`x 는 3 ${B} 도형`), `x 는 3 ${B} 도형`);
  });

  test('the = particle joins the word before it; y after an open syllable gets a slight pause', () => {
    const { copulaWithItsWord, pauseBeforeY } = require('./speak');
    const L = (c) => `<say-as interpret-as="characters">${c}</say-as>`;
    const B = '<break time="250ms"/>';
    assert.equal(copulaWithItsWord(`3 분의 ${L('y')} ${B} 는 2 ${B}`), `3 분의 ${L('y')} 는 2 ${B}`);
    assert.equal(copulaWithItsWord(`2 분의 1 은 ${B} 4 분의 ${L('x')}`), `2 분의 1 은 ${B} 4 분의 ${L('x')}`);
    // (the sentence before the formula, the formula's speech)
    assert.equal(pauseBeforeY('이차함수', ` ${L('y')} 는 `), ` <break time="120ms"/> ${L('y')} 는 `);
    assert.equal(pauseBeforeY('그 값', ` ${L('y')} 는 `), ` ${L('y')} 는 `);
    assert.equal(pauseBeforeY('이차함수', ` ${L('x')} 는 `), ` ${L('x')} 는 `);
    assert.equal(pauseBeforeY('이차함수', ` 2 ${L('y')} `), ` 2 ${L('y')} `);
  });

  test('a lone 2 after 루트 is kept apart from it when a pause follows', () => {
    const { keepRootTwo } = require('./speak');
    const B = '<break time="250ms"/>';
    assert.equal(keepRootTwo(`루트 2 ${B} 괄호 닫고`), `루트 <break time="120ms"/> 2 ${B} 괄호 닫고`);
    assert.equal(keepRootTwo('루트 2 x'), '루트 2 x');
    assert.equal(keepRootTwo(`루트 27 ${B}`), `루트 27 ${B}`);
  });

  test('every voice run is read 15% under the voice\'s own pace', () => {
    const { slowDown } = require('./speak');
    const out = slowDown('<speak><voice name="a">x</voice><voice name="b">y</voice></speak>');
    assert.equal(out, '<speak><voice name="a"><prosody rate="-15%">x</prosody></voice>' +
      '<voice name="b"><prosody rate="-15%">y</prosody></voice></speak>');
    assert.equal(checkWellFormed(out), null);
  });

  test('a numbered choice is spoken ("일번", never "한 번"), with a pause before it and after its number', () => {
    assert.equal(speakMarks('옳은 것은? ① 가 ②나'),
      '옳은 것은? <break time="500ms"/><sub alias="일번">①</sub><break time="250ms"/> 가 '
      + '<break time="500ms"/><sub alias="이번">②</sub><break time="250ms"/>나');
    assert.equal(speakMarks('1. 가 (2) 나'), '1. 가 (2) 나');   // the voice reads these itself
    // referred to inside a sentence: spoken, but no pauses
    assert.equal(speakMarks('①을 ②에 대입'), '<sub alias="일번">①</sub>을 <sub alias="이번">②</sub>에 대입');
    assert.equal(speakMarks('①이등변삼각형'),
      '<break time="500ms"/><sub alias="일번">①</sub><break time="250ms"/>이등변삼각형');
  });

  test('other labels and blanks the voice skips get their spoken words', () => {
    assert.equal(speakMarks('㉠, ㉡'), '<sub alias="기역">㉠</sub>, <sub alias="니은">㉡</sub>');
    assert.equal(speakMarks('㈎ ㉮ ⑵ ⓑ'),
      '<sub alias="가">㈎</sub> <sub alias="가">㉮</sub> <sub alias="이번">⑵</sub> <sub alias="b">ⓑ</sub>');
    assert.equal(speakMarks('○ 안에, (  ) 안에, ____ 에'),
      '<sub alias="동그라미">○</sub> 안에, <sub alias="빈칸">(  )</sub> 안에, <sub alias="빈칸">____</sub> 에');
    assert.equal(speakMarks('f() 와 a_b'), 'f() 와 a_b');
  });

  test('the result is still well-formed SSML', () => {
    assert.equal(checkWellFormed(`<speak><voice name="v">${speakMarks('① 1 ㉠ ( )')}</voice></speak>`), null);
  });

  test('a colon rendered on its own is still a ratio', () => {
    assert.equal(fixMisreads('콜론'), '대');
    assert.equal(fixMisreads('3 콜론 4 콜론 5'), '3 대 4 대 5');
    assert.equal(fixMisreads('세미콜론'), '세미콜론');
    // rows under one brace (연립부등식)
    assert.equal(
      fixMisreads('총 케이스 수 2 케이스 1: 3 x 는 6 보다 크다 케이스 2: x 는 4 보다 작다'),
      '첫째, 3 x 는 6 보다 크다 둘째, x 는 4 보다 작다');
    assert.equal(
      fixMisreads('총 케이스 수 2 <break time="250ms"/> 케이스 1: a <break time="750ms"/> 케이스 2: b'),
      '첫째, a <break time="750ms"/> 둘째, b');
  });

  test('numbers in a formula are spelled 일 이 삼, never left for the voice to pick', () => {
    for (const [n, want] of [['0', '영'], ['2', '이'], ['10', '십'], ['24', '이십사'], ['105', '백오'],
      ['10000', '만'], ['1,200', '천이백'], ['3.14', '삼 점 일 사'], ['007', '영 영 칠']]) {
      assert.equal(sinoKorean(n), want);
    }
    assert.equal(
      spellNumbers('4 마이너스 2 <say-as interpret-as="characters">i</say-as> <break time="250ms"/> 는 24'),
      '사 마이너스 이 <say-as interpret-as="characters">i</say-as> <break time="250ms"/> 는 이십사');
    assert.equal(spellNumbers('사과 3개'), '사과 3개');   // a count stays the voice's
  });

  test('a chain is cut at its relations, whatever the operands are', () => {
    // was "쎄타 는 2 보다 작다 파이" and "x 는 b 보다 작다 플러스 1"
    assert.deepStrictEqual(splitChains('0\\leq\\theta<2\\pi'),
      [{ latex: '0 \\leq \\theta' }, { text: ',' }, { latex: '\\theta < 2\\pi' }]);
    assert.deepStrictEqual(splitChains('a<x<b+1'),
      [{ latex: 'a < x' }, { text: ',' }, { latex: 'x < b+1' }]);
    // each comma-separated piece is looked at on its own
    assert.deepStrictEqual(splitChains('y=1, a<x<b+1'),
      [{ latex: 'y=1' }, { text: ',' }, { latex: 'a < x' }, { text: ',' }, { latex: 'x < b+1' }]);
    assert.deepStrictEqual(splitChains('A(1, 2), B(3, 4)'), [{ latex: 'A(1, 2), B(3, 4)' }]);
  });

  test('은/는 after a spoken symbol follows its own 받침, not the previous formula', () => {
    assert.equal(fixMisreads('30 도 은 x'), '30 도 는 x');
    assert.equal(fixMisreads('30 도 <break time="250ms"/> 은 x'), '30 도 <break time="250ms"/> 는 x');
    assert.equal(fixMisreads('x 제곱 는 8'), 'x 제곱 은 8');
    assert.equal(fixMisreads('x 는 3'), 'x 는 3');   // after a letter: SRE's own choice stands
  });

  test('a Korean word inside \\text is spoken whole', () => {
    assert.equal(joinTextWords('\\frac{\\text{거리}}{\\text{시간}}', '시 간 분의 거 리'), '시간 분의 거리');
    assert.equal(joinTextWords('x', '시 간'), '시 간');
  });

  test('unit characters get their Korean names; a count keeps its digit', () => {
    assert.equal(speakMarks('9㎠ 250㎖'), '9<sub alias="제곱센티미터">㎠</sub> 250<sub alias="밀리리터">㎖</sub>');
    assert.equal(spellNumbers('x 는 3 개 , 2 배 , 4 점'), 'x 는 3 개 , 2 배 , 사 점');
  });

  test('a problem number is said "N번" with a pause, not as a number before the formula', () => {
    assert.equal(speakProblemLabels('10. 괄호 열고 13\n11. 다음 중'),
      '<sub alias="십번">10.</sub><break time="400ms"/> 괄호 열고 13\n'
      + '<sub alias="십일번">11.</sub><break time="400ms"/> 다음 중');
    assert.equal(speakProblemLabels('값은 3. 그리고'), '값은 3. 그리고');   // not at the start of a line
    assert.equal(speakProblemLabels('3.14 는'), '3.14 는');               // a decimal
  });
}

test('ssml: a fraction on the right of an inequality does not strand the verb', () => {
  // was "x 마이너스 일 은 보다 크다 오 분의 이 x 마이너스 삼" (kma_sheet_13_8 problem 17)
  const [a, b] = stitch(['A) $x-1>\\frac{2x-3}{5}$', 'B) $\\frac{2x-3}{5}<x-1$'], '--ssml');
  assert.doesNotMatch(a, /은 보다 크다/);
  assert.match(a, /^A\) x 빼기 일 은 .*삼.* 보다 크다$/);   // the verb closes the sentence
  assert.match(b, /삼.* 은 x 빼기 일 보다 작다$/);          // on the left it still reads
});

test('a ray, a line and an arc are named, not described as marks', () => {
  // were "A B 오른쪽 화살표", "A B 좌우 화살표", "A B 곡절 악센트" (58-page comparison)
  assert.deepStrictEqual(splitSegments('\\overrightarrow{AB}'), [{ text: '반직선 A B' }]);
  assert.deepStrictEqual(splitSegments('\\overleftrightarrow{AB}\\perp\\overleftrightarrow{CD}'),
    [{ text: '직선 A B' }, { latex: '\\perp' }, { text: '직선 C D' }]);
  assert.deepStrictEqual(splitSegments('\\widehat{AB}'), [{ text: '호 A B' }]);
  assert.deepStrictEqual(splitSegments('\\widehat{x}'), [{ latex: '\\widehat{x}' }]);   // not two points
});

/* ------------------------- 2026-12 review fixes ------------------------- */

const { spawnSync } = require('child_process');
const R = require('./speak.js');

/** One run of speak.js on `md` -> { raw, text, status, stderr }: the stitched
 * .txt, or with --ssml the .ssml (`raw`) and its words without the tags. */
function speakOnce(md, ...flags) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'speak-review-'));
  try {
    fs.writeFileSync(path.join(dir, 't.norm.md'), md);
    const run = spawnSync(process.execPath, [path.join(__dirname, 'speak.js'), '--combos',
      'clearspeak/default', ...flags, '--write', dir, path.join(dir, 't.norm.md')], { encoding: 'utf8' });
    const file = path.join(dir, `t.stitched.${flags.includes('--ssml') ? 'ssml' : 'txt'}`);
    const raw = fs.existsSync(file) ? fs.readFileSync(file, 'utf8').trim() : null;
    const text = raw && raw.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
    return { raw, text, status: run.status, stderr: run.stderr };
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}
const said = (latex, ...flags) => speakOnce(`$${latex}$`, ...flags).text;

test('a relation between two intercepted pieces gets its particles, and its verb last', () => {
  // was "선분 A B 같다 선분 A C 인 이등변삼각형" (in the held-out readings), "… 크다 …"
  assert.deepStrictEqual(splitSpecials('\\overline{AB}=\\overline{AC}', false),
    [{ text: '선분 A B' }, { text: '', josa: ['은', '는'], sign: true }, { text: '선분 A C' }]);
  assert.equal(speakOnce('$\\overline{AB}=\\overline{AC}$ 인 이등변삼각형').text, '선분 A B 는 선분 A C 인 이등변삼각형');
  assert.equal(said('\\overline{AL}=\\overline{CM}'), '선분 A L 은 선분 C M');           // 엘: 받침
  assert.equal(said('\\widehat{AB}=\\widehat{CD}'), '호 A B 는 호 C D');
  assert.equal(said('\\overline{AB}>\\overline{CD}'), '선분 A B 는 선분 C D 보다 크다');
  assert.equal(said('\\overline{AB}+\\overline{BC}>\\overline{AC}'), '선분 A B 더하기 선분 B C 는 선분 A C 보다 크다');
  assert.equal(said('\\overline{AB}\\neq\\overline{CD}'), '선분 A B 는 선분 C D 와 같지 않다');
  assert.equal(said('\\overline{AB}\\leq 2\\overline{CD}'), '선분 A B 는 2 선분 C D 보다 작거나 같다');
  assert.equal(said('x>\\overline{AB}'), 'x 는 선분 A B 보다 크다');                      // was "x 는 보다 크다 선분 A B"
  assert.equal(said('|a-b|=|b-a|'), 'a 빼기 b 의 절댓값 은 b 빼기 a 의 절댓값');
  assert.equal(said('0.\\dot{3}+0.\\dot{6}=0.\\dot{9}'), '영 점 삼 삼 반복 더하기 영 점 육 육 반복 은 영 점 구 구 반복');
  assert.equal(said('\\overline{AB}<-0.\\dot{3}'), '선분 A B 는 마이너스 영 점 삼 삼 반복 보다 작다');
  // each statement of a list closes before its comma
  assert.equal(said('\\overline{AB}>\\overline{CD}, \\overline{EF}<\\overline{GH}'),
    '선분 A B 는 선분 C D 보다 크다 콤마 선분 E F 는 선분 G H 보다 작다');
  // what SRE already read right is still SRE's
  assert.equal(said('\\overline{AB}=5'), '선분 A B 는 5');
  assert.equal(said('\\overline{AB}>3'), '선분 A B 는 3 보다 크다');
  assert.equal(said('|x-1|>|y+2|'), 'x 빼기 1 의 절댓값 은 절댓값 y 더하기 2 보다 크다');
  // a chain between pieces is left as it was: no half-fixed sentence
  assert.equal(said('\\overline{AB}>\\overline{CD}>\\overline{EF}'), '선분 A B 크다 선분 C D 크다 선분 E F');
  // casual shortens the same verbs; the audio says the same words
  assert.equal(said('\\overline{AB}\\neq\\overline{CD}', '--casual'), '선분 A B 는 선분 C D 가 아니다');
  assert.equal(said('\\overline{AB}=\\overline{AC}', '--ssml'), '선분 A B 는 선분 A C');
  assert.match(said('\\frac{a+b}{2}=\\frac{c+d}{3}', '--ssml'), /a 더하기 b 는 삼 분의 c 더하기 d$/);
});

test('a 는 inside a \\text word is not taken for a particle', () => {
  // was "남 은 사탕의 수 는 3": the word split, and its tense changed
  assert.equal(said('\\text{남는 사탕의 수}=3'), '남는 사탕의 수 는 3');
  assert.equal(said('\\text{걷는 속력}=x'), '걷는 속력 은 x');
  assert.equal(speakOnce('$\\text{있는 수}$ $\\text{없는 것}$', '--ssml').text, '있는 수 없는 것');
  // the particle after a \text word is still re-picked from its 받침
  assert.equal(said('\\text{거리}=\\text{속력}\\times\\text{시간}'), '거리 는 속력 곱하기 시간');
});

test('선분 and a repeating decimal are read the same inside a fraction, a root, a power', () => {
  // were "분모가 C D 윗줄 이고 …", "루트 A B 윗줄", "2 분의 0 마침표 3 위의 점"
  assert.equal(R.nestedSpecials('\\frac{\\overline{AB}}{\\overline{CD}}'), '\\frac{\\text{선분}AB}{\\text{선분}CD}');
  assert.equal(R.nestedSpecials('\\frac{0.\\dot{3}}{2}'), '\\frac{\\text{영 점 삼 삼 반복}}{2}');
  // outside every brace the span is cut as before, and \{ \} are not braces
  for (const same of ['\\overline{AB}=0.\\dot{3}', '\\{\\overline{AB}\\}', '\\overline{AB}^{2}', '\\frac{1}{2}\\overline{AB}']) {
    assert.equal(R.nestedSpecials(same), same);
  }
  assert.equal(said('\\frac{\\overline{AB}}{\\overline{CD}}=2'), '분모가 선분 C D 이고 분자가 선분 A B 인 분수 는 2');
  assert.equal(said('\\frac{\\overline{AB}}{\\overline{CD}}=2', '--casual'), '선분 C D 분의 선분 A B 는 2');
  assert.equal(said('\\sqrt{\\overline{AB}}'), '루트 선분 A B');
  assert.equal(said('\\frac{0.\\dot{3}}{2}'), '2 분의 영 점 삼 삼 반복');
  assert.equal(said('2^{12.1\\dot{2}\\dot{3}}'), '2 의 십이 점 일 이삼 이삼 반복 제곱');
  assert.equal(said('\\frac{\\overline{AB}}{\\overline{CD}}=\\overline{EF}', '--ssml', '--casual'),
    '선분 C D 분의 선분 A B 는 선분 E F');
  assert.equal(said('\\frac{0.\\dot{3}}{2}', '--ssml'), '이 분의 영 점 삼 삼 반복');
});

test('the brackets go on the fraction under the power, not on the first one said', () => {
  // was "괄호 열고 3 분의 2 괄호 닫고 더하기 3 분의 2 제곱"
  assert.equal(R.keepFractionBrackets('\\frac{2}{3}+\\left(\\frac{2}{3}\\right)^2', '3 분의 2 더하기 3 분의 2 제곱'),
    '3 분의 2 더하기 괄호 열고 3 분의 2 괄호 닫고 제곱');
  assert.equal(R.keepFractionBrackets('\\frac{2}{3}x-(\\frac{2}{3})^{2}', '3 분의 2 x 빼기 3 분의 2 제곱'),
    '3 분의 2 x 빼기 괄호 열고 3 분의 2 괄호 닫고 제곱');
  assert.equal(R.keepFractionBrackets('(\\frac{1}{2})^3\\times(\\frac{1}{2})^n', '2 분의 1 세제곱 곱하기 2 분의 1 의 n 제곱'),
    '괄호 열고 2 분의 1 괄호 닫고 세제곱 곱하기 괄호 열고 2 분의 1 괄호 닫고 의 n 제곱');
  assert.equal(said('\\frac{2}{3}+\\left(\\frac{2}{3}\\right)^2'), '3 분의 2 더하기 괄호 열고 3 분의 2 괄호 닫고 제곱');
});

test('\\leqslant and \\geqslant are read as \\leq and \\geq', () => {
  assert.equal(R.plainRelations('1 \\leqslant x \\geqslant3'), '1 \\leq  x \\geq 3');
  // was "1 작거나 같다 x 작거나 같다 3"
  assert.equal(said('1 \\leqslant x \\leqslant 3'), '1 은 x 보다 작거나 같다 , x 는 3 보다 작거나 같다');
  assert.equal(said('x \\geqslant 2', '--casual'), 'x 는 2 이상');
});

test('a span SRE says nothing for fails the same way in the plain and the SSML pass', () => {
  assert.equal(R.saysNothing('<?xml version="1.0"?><speak version="1.1"><prosody rate="100%"> </prosody></speak>'), true);
  assert.equal(R.saysNothing('  '), true);
  assert.equal(R.saysNothing('<speak><prosody rate="100%"> 같다 </prosody></speak>'), false);
  for (const md of ['빈 $\\quad$ 수식', '${}$']) {
    const plain = speakOnce(md, '--strict');
    const ssml = speakOnce(md, '--strict', '--ssml');   // was "빈 수식", ok: 1, exit 0
    assert.equal(plain.status, 2);
    assert.equal(ssml.status, 2);
    assert.equal(ssml.text, plain.text);
    assert.match(ssml.raw, /<voice name=/);              // "${}$" alone was a <speak> with no <voice>
  }
  // nothing to read at all: still an envelope Azure accepts, and not a failure
  const empty = speakOnce('', '--strict', '--ssml');
  assert.equal(empty.status, 0);
  assert.match(empty.raw, /<voice name="[^"]*"><prosody[^>]*><\/prosody><\/voice>/);
});

test('일억 and 일조 keep their 일; 만 at the start does not', () => {
  for (const [n, want] of [['10000', '만'], ['20000', '이만'], ['110000', '십일만'], ['100000000', '일억'],
    ['120000000', '일억이천만'], ['100010000', '일억일만'], ['1000000000000', '일조'], ['10000000', '천만']]) {
    assert.equal(R.sinoKorean(n), want);
  }
  assert.equal(speakOnce('① 100000000 ② 2', '--ssml').text, '① 일억 ② 이');   // was "억"
});

test('a crash ends stderr with one line that says why', () => {
  const run = spawnSync(process.execPath, [path.join(__dirname, 'speak.js'), '--strict',
    path.join(os.tmpdir(), 'no-such-file.norm.md')], { encoding: 'utf8' });
  assert.equal(run.status, 1);
  // backend/job.py reports the last line of stderr; it used to be "}"
  assert.match(run.stderr.trim().split('\n').pop(), /^speak\.js failed: ENOENT: no such file or directory/);
});

test('a function written with brackets keeps its 의; vertex names lose it, in the audio too', () => {
  assert.equal(speakOnce('$P(A)=\\frac{1}{2}$ $F\\left(X\\right)$ $f(x)$').text, 'P 의 A 는 2 분의 1 F 의 X f 의 x');   // was "P A", "F X"
  assert.equal(said('P(A)', '--casual'), 'P A');                                           // casual drops every such 의
  assert.equal(speakOnce('$\\triangle FGH$ $\\angle FGH$ $FG=GH$ $\\square FGHI$').text,
    '삼각형 F G H 각 F G H F G 는 G H 사각형 F G H I');
  // SRE pauses after that 의 in SSML: the audio said "삼각형 F 의 G H", "네모 F 의 G 의 H I"
  assert.equal(speakOnce('$\\triangle FGH$ $\\square FGHI$ $P(A)$', '--ssml').text, '삼각형 F G H 사각형 F G H I P 의 A');
  assert.equal(R.figures('삼각형 F 의 G H'), '삼각형 F G H');                                // no LaTeX given: as before
  assert.equal(R.figures('F 의 G', 'F(G)'), 'F 의 G');
  assert.equal(R.figures('F 의 G', 'FG'), 'F G');
});

test('splitSpecials gives the same answer when asked again', () => {
  const first = splitSpecials('\\overline{AB}=2|x-1|', true);
  assert.deepStrictEqual(splitSpecials('\\overline{AB}=2|x-1|', true), first);
  assert.notDeepStrictEqual(splitSpecials('\\frac{a+b}{2}', false), splitSpecials('\\frac{a+b}{2}', true));
});
