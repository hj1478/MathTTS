'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const { casualSpeech } = require('./casual');
const { endsWithJong } = require('./speak');

const wordsOf = (speech) => speech.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();

function casualReading(lines) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'casual-rules-'));
  try {
    const page = path.join(dir, 'page.norm.md');
    fs.writeFileSync(page, lines.join('\n\n'));
    const run = spawnSync(process.execPath, [path.join(__dirname, 'speak.js'), '--strict', '--casual',
      '--combos', 'clearspeak/default', '--both', '--write', dir, page], { encoding: 'utf8' });
    assert.strictEqual(run.status, 0, run.stderr);
    const stitchedLines = (kind) => fs.readFileSync(path.join(dir, `page.stitched.${kind}`), 'utf8')
      .split('\n').map(wordsOf).filter(Boolean);
    return { text: stitchedLines('txt'), audio: stitchedLines('ssml') };
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

const ENDINGS_WITH_BATCHIM = [...'013678', '10', ...'lmnrLMNR', '2 r', '루트 7', 'x 제곱', 'x 세제곱', 'x 프라임'];
const ENDINGS_WITHOUT_BATCHIM = [...'2459', '12', '0.5', ...'abcdefghijkopqstuvwxyz', ...'ABCDEFGHIJKOPQSTUVWXYZ',
  '2 x', '루트 2', '파이', '30 도', '알파'];
const sreLongFraction = (numerator) => `분모가 x 제곱 이고 분자가 ${numerator} 인 분수 는 3`;
const shortened = (speech) => casualSpeech(speech).trim();

test('after a shortened fraction 은 follows a numerator ending in 0 1 3 6 7 8, l m n r or a syllable with a 받침, and 는 any other', () => {
  for (const numerator of ENDINGS_WITH_BATCHIM) {
    assert.strictEqual(shortened(sreLongFraction(numerator)), `x 제곱 분의 ${numerator} 은 3`);
  }
  for (const numerator of ENDINGS_WITHOUT_BATCHIM) {
    assert.strictEqual(shortened(sreLongFraction(numerator)), `x 제곱 분의 ${numerator} 는 3`);
  }
});

test('casual.js picks 은 after a fraction for exactly the endings where speak.js endsWithJong finds a 받침', () => {
  for (const numerator of [...ENDINGS_WITH_BATCHIM, ...ENDINGS_WITHOUT_BATCHIM]) {
    const particle = shortened(sreLongFraction(numerator)).split(' ').at(-2);
    assert.strictEqual(particle === '은', endsWithJong(numerator), `after ${numerator}`);
  }
});

const FRACTIONS = [
  ['\\frac{7}{x+1}=3', 'x 플러스 1 분의 7 은 3', 'x 플러스 일 분의 칠 은 삼'],
  ['\\frac{2}{x+1}=3', 'x 플러스 1 분의 2 는 3', 'x 플러스 일 분의 이 는 삼'],
  ['\\frac{r}{x+1}=3', 'x 플러스 1 분의 r 은 3', 'x 플러스 일 분의 r 은 삼'],
  ['\\frac{x}{x+1}=3', 'x 플러스 1 분의 x 는 3', 'x 플러스 일 분의 x 는 삼'],
  ['\\frac{x^2}{x+1}=3', 'x 플러스 1 분의 x 제곱 은 3', 'x 플러스 일 분의 x 제곱 은 삼'],
  ['\\frac{\\pi}{x+1}=3', 'x 플러스 1 분의 파이 는 3', 'x 플러스 일 분의 파이 는 삼'],
  ['\\frac{\\sqrt{n}}{3}=1', '3 분의 루트 n 은 1', '삼 분의 루트 n 은 일'],
  ['\\frac{\\sqrt{x}}{3}=1', '3 분의 루트 x 는 1', '삼 분의 루트 x 는 일'],
];

test('the casual text and the casual audio say the same 은 or 는 after a fraction', () => {
  const { text, audio } = casualReading(FRACTIONS.map(([latex]) => `$${latex}$`));
  assert.deepStrictEqual(text, FRACTIONS.map(([, read]) => read));
  assert.deepStrictEqual(audio, FRACTIONS.map(([, , heard]) => heard));
});

test('with --casual a 곱하기 before a bracket stays in a span that has a written × or ·, and between a number and an absolute value', () => {
  const { text, audio } = casualReading([
    '$2\\times(3+4)$',
    '$\\overline{AB}=2\\times(3+4)$',
    '$2|(x-1)(x+2)|$',
    '$2\\cdot 3(x+1)$',
    '$\\overline{AB}=2\\cdot 3(x+1)$',
  ]);
  assert.deepStrictEqual(text.slice(0, 3), [
    '2 곱하기 괄호 열고 3 플러스 4 괄호 닫고',
    '선분 A B 는 2 곱하기 괄호 열고 3 플러스 4 괄호 닫고',
    '2 곱하기 괄호 열고 x 마이너스 1 괄호 닫고 곱하기 괄호 열고 x 플러스 2 괄호 닫고 의 절댓값',
  ]);
  assert.deepStrictEqual(audio.slice(0, 3), [
    '이 곱하기 괄호 열고 삼 플러스 사 괄호 닫고',
    '선분 A B 는 이 곱하기 괄호 열고 삼 플러스 사 괄호 닫고',
    '이 곱하기 괄호 열고 x 마이너스 일 괄호 닫고 곱하기 괄호 열고 x 플러스 이 괄호 닫고 의 절댓값',
  ]);
  assert.match(text[3], / 3 곱하기 괄호 열고 x 플러스 1 괄호 닫고$/);
  assert.match(audio[3], / 삼 곱하기 괄호 열고 x 플러스 일 괄호 닫고$/);
  assert.match(text[4], /^선분 A B 는 .* 3 곱하기 괄호 열고 x 플러스 1 괄호 닫고$/);
  assert.match(audio[4], /^선분 A B 는 .* 삼 곱하기 괄호 열고 x 플러스 일 괄호 닫고$/);
});

test('with --casual a span with no written × still drops the 곱하기 of its implied product, even next to a span that keeps one', () => {
  const { text, audio } = casualReading([
    '$2\\times(3+4)$ 그리고 $3(x-k)$',
    '$\\overline{AB}=2\\times(3+4)$ 그리고 $\\overline{AB}=3(x-k)$',
  ]);
  assert.deepStrictEqual(text, [
    '2 곱하기 괄호 열고 3 플러스 4 괄호 닫고 그리고 3 괄호 열고 x 마이너스 k 괄호 닫고',
    '선분 A B 는 2 곱하기 괄호 열고 3 플러스 4 괄호 닫고 그리고 선분 A B 는 3 괄호 열고 x 마이너스 k 괄호 닫고',
  ]);
  assert.deepStrictEqual(audio, [
    '이 곱하기 괄호 열고 삼 플러스 사 괄호 닫고 그리고 삼 괄호 열고 x 마이너스 k 괄호 닫고',
    '선분 A B 는 이 곱하기 괄호 열고 삼 플러스 사 괄호 닫고 그리고 선분 A B 는 삼 괄호 열고 x 마이너스 k 괄호 닫고',
  ]);
});

test('with --casual the prose keeps its own words: only the math between the dollar signs is reworded', () => {
  const before = '분모가 5이고 분자가 2인 분수는 0과 같지 않다. 3 더하기 4 빼기 2는 5보다 크거나 같다.';
  const after = '은 2보다 작거나 같다. 밑이 2인 로그, 점 A의 x좌표, 쉼표는 콤마 라고 읽는다.';
  const { text, audio } = casualReading([`${before} $x-1$ ${after}`]);
  assert.deepStrictEqual(text, [`${before} x 마이너스 1 ${after}`]);
  assert.deepStrictEqual(audio, [`${before} x 마이너스 일 ${after}`]);
});

test('with --casual the 의 after f stays when the next letter takes an argument of its own: f(g(x)) is "f 의 g x"', () => {
  const { text, audio } = casualReading(['$f(g(x))$', "$f'(g(x))=x$"]);
  assert.deepStrictEqual(text, ['f 의 g x', 'f 프라임 의 g x 는 x']);
  assert.deepStrictEqual(audio, ['f 의 g x', 'f 프라임 의 g x 는 x']);
});

test('with --casual a fraction that holds another long fraction keeps its own long form: only the inner one is shortened', () => {
  const { text, audio } = casualReading(['$\\frac{\\frac{a+1}{b}}{c+1}$', '$x<\\frac{\\frac{a+1}{b}}{c+1}$']);
  assert.deepStrictEqual(text, [
    '분모가 c 플러스 1 이고 분자가 b 분의 a 플러스 1 인 분수',
    'x 는 분모가 c 플러스 1 이고 분자가 b 분의 a 플러스 1 인 분수 보다 작다',
  ]);
  assert.strictEqual(audio[1], 'x 는 분모가 c 플러스 일 이고 분자가 b 분의 a 플러스 일 인 분수 보다 작다');
});
