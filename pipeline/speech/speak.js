/**
 * Feed normalized OCR markdown (normalize.py output) into the SRE Korean chain.
 *
 * Per file:  extract $...$ / $$...$$ spans -> temml -> MathML -> SRE (locale ko)
 * Prints:
 *   1. per-span table: LaTeX -> Korean speech in each requested domain/style
 *   2. STITCHED view: the full problem text with every math span replaced by its
 *      Korean speech — eyeball this; it is what a TTS voice would eventually read.
 *
 * No TTS and no audio here: the stitched text and SSML go to stage 4.
 *
 * Usage:
 *   node speak.js ../../work/output/question_1.norm.md [more files...]
 *   node speak.js --dir ../../work/output      # every *.norm.md in the folder
 *   node speak.js --combos mathspeak/sbrief,clearspeak/default --dir ../../work/output
 *   node speak.js --ssml [--voice ko-KR-SunHiNeural] --dir ../../work/output
 *   node speak.js --both --write OUT f.norm.md    # plain .txt AND .ssml, one process
 *
 * Default combos: clearspeak/default (natural register, used for the stitched
 * view) and mathspeak/default (unambiguous register), per the probe.js probe.
 * Only the FIRST combo reaches the stitched output; the rest are for the table.
 *
 * --casual: read math as a person says it ("A 1", "x 마이너스 1 분의 x 플러스
 * 1", "3 이상") instead of SRE's spelled-out form; the rules are in casual.js.
 *
 * --both: the plain pass, then the --ssml pass, in one process (temml runs
 * once; the files written are the same as two separate runs). The SSML pass's
 * SUMMARY lines are prefixed "(ssml) ", and the exit status covers both.
 *
 * --ssml: SRE emits SSML per span (its own structural <break>s + <say-as> around
 * identifiers). SRE's envelope is <speak version="1.1" xml:lang="ko"> with no
 * <voice>, which Azure rejects — so the stitched view strips each span down to
 * its inner markup and re-wraps the whole document in the Azure envelope
 * (version="1.0", xml:lang="ko-KR", <voice name=...>). Prose is XML-escaped.
 * SRE writes interpret-as="character"; Azure documents only "characters"
 * (checked against learn.microsoft.com 2026-08), so ssmlInner() rewrites the
 * attribute during the re-wrap. An A/B ear check with tts_probe.py is still
 * the way to confirm the say-as tags audibly change anything.
 *
 * Radical grouping by voice (--ssml only): a \sqrt with a complex radicand is
 * stitched as "루트" + the radicand's speech inside a <voice> of the OPPOSITE
 * gender (--alt-voice overrides the default SunHi<->InJoon pairing). The voice
 * change marks where the root starts and ends, so no grouping parentheses are
 * spoken — a paren pair wrapping the whole radicand is dropped outright. The
 * plain-text path cannot switch voices and is unchanged (still ambiguous for
 * nested radicals — the known nested-radical-grouping gap).
 *
 * Repeating decimals (순환소수, both modes): \dot{}/​\overline{} decimals are
 * spoken as reading C from the #17 experiment ("영 점 일 이삼 이삼 반복" —
 * pattern twice, then 반복). Chosen 2026-09-21; see
 * docs/findings/17_repeating_decimals.md for the candidates it beat and for
 * the one case the choice leaves untested.
 */

'use strict';

const fs = require('fs');
const path = require('path');
const sre = require('speech-rule-engine');
const temml = require('temml');
const { casualLatex, casualSpeech } = require('./casual');

// Same span grammar as normalize.py SPAN, restricted to the $-forms (this
// stage consumes normalize.py output, which only ever emits $..$ / $$..$$).
// Inline may not contain Hangul/'$'/newline so a stray '$' in prose can't
// swallow text. JS cannot share Python's regex, so this copy is held in sync
// by the shared fixtures in fixtures/span_cases.json — span.test.js
// here and tests/test_span_grammar.py both check their regex against it.
const SPAN = /\$\$.+?\$\$|\$[^$\n가-힣]+?\$/gs;

const DEFAULT_COMBOS = [
  { domain: 'clearspeak', style: 'default' },
  { domain: 'mathspeak', style: 'default' },
];

const HR = '='.repeat(78);
const hr = '-'.repeat(78);

function parseArgs(argv) {
  const files = [];
  let combos = DEFAULT_COMBOS;
  let ssml = false;
  let both = false;
  let voice = 'ko-KR-SunHiNeural';
  let write = null;
  let strict = false;
  let altVoice = null;
  let casual = false;
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--ssml') {
      ssml = true;
    } else if (a === '--both') {
      both = true;
    } else if (a === '--strict') {
      strict = true;
    } else if (a === '--casual') {
      casual = true;
    } else if (a === '--voice') {
      voice = argv[++i] ?? voice;
    } else if (a === '--alt-voice') {
      altVoice = argv[++i] ?? altVoice;
    } else if (a === '--write') {
      write = argv[++i] ?? '.';
    } else if (a === '--dir') {
      const dir = argv[++i] ?? '.';
      const found = fs
        .readdirSync(dir)
        .filter((f) => f.endsWith('.norm.md'))
        .sort()
        .map((f) => path.join(dir, f));
      if (!found.length) console.error(`(no *.norm.md files in ${dir})`);
      files.push(...found);
    } else if (a === '--combos') {
      combos = (argv[++i] ?? '').split(',').map((c) => {
        const [domain, style = 'default'] = c.trim().split('/');
        return { domain, style };
      });
    } else {
      files.push(a);
    }
  }
  if (!files.length) {
    console.error(
      'usage: node speak.js <file.norm.md ...> | --dir FOLDER [--combos d/s,d/s] [--ssml | --both] [--voice NAME] [--alt-voice NAME] [--write DIR] [--strict] [--casual]'
    );
    process.exit(1);
  }
  // radicand voice defaults to the opposite gender of the main voice
  altVoice ??= voice.includes('InJoon') ? 'ko-KR-SunHiNeural' : 'ko-KR-InJoonNeural';
  return { files, combos, ssml, both, voice, altVoice, write, strict, casual };
}

/* ----------------------------- SSML helpers ----------------------------- */

const escapeXml = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

/** SRE SSML -> inner markup only (drop its <speak>/<prosody> envelope).
 * Also normalizes SRE's interpret-as="character" to Azure's "characters":
 * Azure's say-as table (learn.microsoft.com SSML pronunciation page, dated
 * 2026-02, checked 2026-08) lists only "characters"/"spell-out" — the
 * singular form is not a documented value, so Azure would silently ignore
 * the tag and the disambiguation the SSML path exists for would be lost. */
function ssmlInner(s) {
  const pros = s.match(/<prosody[^>]*>([\s\S]*)<\/prosody>/);
  const inner = pros ? pros[1] : (s.match(/<speak[^>]*>([\s\S]*)<\/speak>/) ?? [, s])[1];
  return capRate(inner).replace(/interpret-as="character"/g, 'interpret-as="characters"').trim();
}

/** Never faster than the voice's own pace. SRE wraps implied products ("3x",
 * "ab") in <prosody rate="+25%">; on Azure that rushes exactly the part a
 * listener needs most, and short answer choices that are all such terms fly
 * by (heard 2026-11-10). A <prosody> that speeds up or changes the pitch is
 * unwrapped, its content kept; one that only slows down stays. */
function capRate(s) {
  const kept = []; // per open <prosody>: is its tag kept?
  return s.replace(/<prosody\b([^>]*)>|<\/prosody>/g, (tag, attrs) => {
    if (attrs === undefined) return kept.pop() === false ? '' : tag;
    const faster = /\brate="(\+(?!0+(\.0+)?%)[\d.]+%|x?-?fast)"/.test(attrs);
    // SRE also raises the pitch 30% on capital letters ("삼각형 A B C"), which
    // made the vertices of a triangle sound like another voice (reported
    // 2026-11-25). Dropped, so the whole problem is read in one tone.
    const drop = faster || /\bpitch=/.test(attrs);
    kept.push(!drop);
    return drop ? '' : tag;
  });
}

// Label characters and blanks the Azure voice passes over in silence (measured
// 2026-11-10: "① 1" is exactly as long as "1", and "①" alone is no audio at
// all), so a listener never heard which answer choice was which. Each is given
// the words a person says for it with <sub alias>; the character stays in the
// text. A numbered choice also gets a pause before it and a short one after
// its number, so "① … ② … ③ …" is heard as separate choices, not one run.
const JAMO_KO = ['기역', '니은', '디귿', '리을', '미음', '비읍', '시옷', '이응', '지읒', '치읓', '키읔', '티읕', '피읖', '히읗'];
const GANA_KO = [...'가나다라마바사아자차카타파하'];
// Spelled out, not "2번": Azure reads a digit before 번 as a count ("두 번",
// twice), where a choice number is 이 번.
const SINO_KO = ['일', '이', '삼', '사', '오', '육', '칠', '팔', '구', '십', '십일', '십이', '십삼',
  '십사', '십오', '십육', '십칠', '십팔', '십구', '이십'];
const SILENT_MARK = new RegExp([
  '[\\u2460-\\u2473]',            // ① … ⑳
  '[\\u2474-\\u2487]',            // ⑴ … ⒇
  '[\\u3260-\\u327b]',            // ㉠ … ㉭, ㉮ … ㉻
  '[\\u3200-\\u321b]',            // ㈀ … ㈍, ㈎ … ㈛
  '[\\u24d0-\\u24e9]',            // ⓐ … ⓩ
  '[○◯□]',                        // a blank to fill in, drawn as a shape
  '[㎜㎝㎞㎟㎠㎡㎢㎣㎤㎥㎦㎎㎏㎖㎗ℓ㎘℃]',  // a unit printed as one character
  '\\(\\s+\\)|_{3,}',               // a blank written "(   )" or "____"
].join('|'), 'g');

// A number in a formula is always read 일, 이, 삼 …, but given the digit the
// Azure voice picks by what follows: "4 마이너스 2 i" came out "네 마이너스 이
// 아이" and "2 마이너스 i" "두 마이너스 아이", next to "육 플러스 사 아이" in the
// same problem (transcribed back from the audio, 2026-11-11). So the SSML
// carries the reading itself. The displayed text keeps its digits.
const digitsKo = (d) => [...d].map((c) => DIGIT_KO[c]).join(' ');

/** "24" -> "이십사", "3.14" -> "삼 점 일 사", "1,200" -> "천이백". */
function sinoKorean(num) {
  const [int, frac] = num.replace(/,/g, '').split('.');
  const whole = (int.length > 1 && int[0] === '0') || int.length > 16
    ? digitsKo(int)                           // "007", or too long to name
    : numberKo(int);
  return frac === undefined ? whole : `${whole} 점 ${digitsKo(frac)}`;
}

/** Math speech (SSML or plain) -> the same with every number spelled out.
 * Tags are skipped (break times, rates), and so is a number with Hangul
 * right after it ("3개" from a \text): that one is a count. */
// … or a counting word after a space ("3 개" from 3\text{개}): 세 개, not 삼 개.
const COUNTER = '(?!\\s*(?:개|명|마리|권|장|자루|송이|그루|켤레|살|배|가지|시간|시)(?![가-힣]))';
const NUMBER_OR_TAG = new RegExp(
  `<[^>]*>|\\d+(?:,\\d{3})+(?:\\.\\d+)?(?![가-힣\\d])${COUNTER}|\\d+(?:\\.\\d+)?(?![가-힣\\d.])${COUNTER}`, 'g');
const spellNumbers = (s) => s.replace(NUMBER_OR_TAG, (m) => (m[0] === '<' ? m : sinoKorean(m)));

// The value after a choice number, when it is a bare number in the prose
// ("① 0 ② 2"): math too, so it is spelled the same way.
const CHOICE_VALUE = /(<sub alias="[^"]*">[\u2460-\u2473]<\/sub><break time="250ms"\/>[ \t]*)(\d+(?:\.\d+)?)(?=[ \t]*(?:<|\n|$))/g;

// One-character units. Measured 2026-11-11: ㎖ is silent ("250㎖, 3ℓ" was
// heard "이백오십삼 리터"), ㎠ is "스퀘어 센티미터" and ㎤ "큐빅센티미터" while
// ㎡ and ㎥ are Korean. All are given the Korean name.
const UNIT_KO = {
  '㎜': '밀리미터', '㎝': '센티미터', '㎞': '킬로미터', '㎟': '제곱밀리미터', '㎠': '제곱센티미터',
  '㎡': '제곱미터', '㎢': '제곱킬로미터', '㎣': '세제곱밀리미터', '㎤': '세제곱센티미터',
  '㎥': '세제곱미터', '㎦': '세제곱킬로미터', '㎎': '밀리그램', '㎏': '킬로그램', '㎖': '밀리리터',
  '㎗': '데시리터', 'ℓ': '리터', '㎘': '킬로리터', '℃': '도씨',
};

// A problem number at the start of a line ("10. (13+5i)+…"). Read as a plain
// number it runs into the formula and sounds like a coefficient, "십 괄호 열고
// 십삼 …" (heard 2026-11-11). It is said "십 번" with a pause after it; spelled
// out, because the voice reads "10번" as 열 번.
const PROBLEM_LABEL = /^([ \t]*)(\d{1,3})\.(?=[ \t]+\S)/gm;
const speakProblemLabels = (ssmlBody) => ssmlBody.replace(PROBLEM_LABEL, (_m, lead, n) =>
  `${lead}<sub alias="${sinoKorean(n)}번">${n}.</sub><break time="400ms"/>`);

function spokenMark(m) {
  if (UNIT_KO[m]) return UNIT_KO[m];
  const c = m.codePointAt(0);
  const between = (lo, hi) => c >= lo && c <= hi;
  if (between(0x2460, 0x2473)) return `${SINO_KO[c - 0x2460]}번`;
  if (between(0x2474, 0x2487)) return `${SINO_KO[c - 0x2474]}번`;
  if (between(0x3260, 0x326d)) return JAMO_KO[c - 0x3260];
  if (between(0x326e, 0x327b)) return GANA_KO[c - 0x326e];
  if (between(0x3200, 0x320d)) return JAMO_KO[c - 0x3200];
  if (between(0x320e, 0x321b)) return GANA_KO[c - 0x320e];
  if (between(0x24d0, 0x24e9)) return String.fromCharCode(0x61 + c - 0x24d0);
  if (m === '○' || m === '◯') return '동그라미';
  if (m === '□') return '네모';
  return '빈칸';
}

/** Escaped text or assembled SSML body -> the same, with every silent mark
 * given its spoken words. Only text is touched: none of these characters can
 * occur inside a tag this file writes. */
// "①을 ②에 대입하면": a number referred to inside a sentence, not a choice
// being listed — no pauses around it.
const PARTICLE_NEXT = /^(?:에서|으로|을|를|이|가|은|는|에|의|와|과|로|도|만)(?![가-힣])/;
const speakMarks = (ssmlBody) => ssmlBody.replace(SILENT_MARK, (m, at) => {
  const sub = `<sub alias="${spokenMark(m)}">${m}</sub>`;
  const choice = m.length === 1 && m >= '\u2460' && m <= '\u2473'
    && !PARTICLE_NEXT.test(ssmlBody.slice(at + 1, at + 4));
  return choice ? `<break time="500ms"/>${sub}<break time="250ms"/>` : sub;
});

const AZURE_SSML = (voice, body) =>
  '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="ko-KR">' +
  `<voice name="${voice}">${body}</voice></speak>`;

// The fastest anything is read: 15% under the voice's own pace. It was the
// voice's own pace until 2026-11-18, then 10% under; on 2026-11-25 it went to
// 20% under, and back to 15% the same day once the words that were hard to
// catch had been slowed on their own. Each <voice> run is wrapped, since a
// <prosody> cannot span two voices.
const MAX_RATE = '-15%';
const slowDown = (ssml) => ssml
  .replace(/<voice name="[^"]*">/g, (v) => `${v}<prosody rate="${MAX_RATE}">`)
  .replace(/<\/voice>/g, '</prosody></voice>');

// A power runs straight into what comes next: "x 제곱 플러스 삼 x" was one
// unbroken run and the exponent was hard to catch (reported 2026-11-25). A
// pause after it was tried first and did give the space, but the ㅂ of 제곱 is
// not released into silence: it was heard as "제고", and the recognizer got 5
// of 10 (reported the same day). Said slower with NO pause after it, the word
// still takes longer to reach the next one (575 ms at 25% slower, 705 ms at
// 40%; 455 ms plain, 896 ms with the pause) and keeps its ㅂ. Over the 31
// powers in the 30 problems the recognizer heard 14 with the pause, 28 at 25%
// slower and 26 at 40%, where 세제곱 twice came back as "칠곱". So the power
// word is said slower, and a short pause right after it, SRE's or anyone's,
// is taken out. A long one (between the rows of a system) stays. 제곱근 and
// 제곱센티미터 are other words.
// 15% slower, not 25%: this sits inside what everything is slowed by (MAX_RATE,
// 20% then), so at 25% a power was said at 0.6 of the voice's pace, and a problem with
// six of them, (-2x²y)³ ÷ 4x³y² × (-3xy²)², dragged (reported 2026-11-25). At
// 15% the recognizer heard 27 of 31.
const POWER = /(?<![가-힣])((?:세|네)?제곱)(?![가-힣])(?:\s*<break time="(?:[1-9]\d?|[12]\d\d|300)ms"\/>)*/g;
const slowPowers = (span) => span.replace(POWER, '<prosody rate="-15%">$1</prosody>');

// 의 is said [에], so a 2 right after it — "삼 분의 이", "x 의 이 제곱" — comes
// out "…에이", which is the letter a: (-2/3) was heard as (-a/3), and the
// recognizer heard 일 (reported 2026-11-25). The 2 is said slower, which the
// recognizer hears as 이 in both places tried. A pause between the two did
// separate them but left 의 hanging before it, mumbled ("삼 분 이"). Runs
// before the numbers are spelled out.
// The same after 는/은 for "=": "y 는 이" came back as "와이 느니" (final pass).
const TWO_AFTER_UI = /((?<![가-힣])(?:분의|의|는|은)\s+)(2(?:\.\d+)?)(?![\d,])/g;
const slowTwo = (span) => span.replace(TWO_AFTER_UI, '$1<prosody rate="-25%">$2</prosody>');

// The voice trails off into a pause: measured on the audio, the word right
// before one is 4 to 9 dB under the rest (2026-11-25), and the 2 of (-2/3),
// a single vowel in front of the pause SRE puts before "괄호 닫고", was heard
// "mumbly and quiet" at -8.9 dB. Said straight into the closing bracket it
// is at full level (-0.6 dB). So nothing pauses before a closing bracket;
// the pause after it marks the boundary.
const PAUSE_BEFORE_CLOSE = /(?:\s*<break\b[^>]*\/>)+(\s*(?:중|대)?괄호 닫고)/g;
const closeBracketsTight = (span) => span.replace(PAUSE_BEFORE_CLOSE, '$1');

// In a product of letters, a power belongs to the letter right before it:
// xy² is "x y 제곱", which run together can be taken for (xy)². A slight pause
// before the letter that carries the power sets "y 제곱" apart from the x
// (asked for on (-3xy²)², 2026-11-25). Letters only: after a number ("3 y
// 제곱") or a power ("x 제곱 ‖ y 제곱") nothing is added.
const LETTER = '<say-as interpret-as="characters">[A-Za-z]</say-as>';
const POWERED_LETTER = new RegExp(`(${LETTER})(\\s+)(?=${LETTER}\\s+(?:(?:세|네)?제곱(?![가-힣])|의\\s))`, 'g');
const pauseBeforePoweredLetter = (span) => span.replace(POWERED_LETTER, '$1 <break time="120ms"/>$2');

// A denominator that is one letter is one short syllable in front of 분의: the
// b of (3a²/b)³ lasted 234 ms and the recognizer did not hear it at all
// (reported unclear, 2026-11-25). Said 25% slower (312 ms) it is heard as b.
// 40% slower came back as "d", and a pause after it dropped it 5.7 dB. Only a
// letter standing alone: in "9 a 분의" the number carries it.
const LETTER_DENOMINATOR = new RegExp(`(?<!(?:\\d|</say-as>)\\s{1,3})(${LETTER})(?=\\s+분의(?![가-힣]))`, 'g');
// And nothing pauses in front of it: after the pause that follows "괄호 열고"
// the b started cold and was heard as "d" (reported 2026-11-25; the recognizer
// agreed). Run on from the word before, it is heard as b.
const PAUSE_BEFORE_SLOWED_LETTER = new RegExp(`(?:\\s*<break\\b[^>]*\\/>)+(\\s*<prosody rate="-25%">${LETTER}</prosody>\\s+분의)`, 'g');
const slowLetterDenominator = (span) => span
  .replace(LETTER_DENOMINATOR, '<prosody rate="-25%">$1</prosody>')
  .replace(PAUSE_BEFORE_SLOWED_LETTER, '$1');

// A letter that is the last word before a comma is said as the tail of the
// phrase in front of it: "반지름의 길이가 r, …" ran 길이가 into 알 with 16 ms
// between them and the r 7.6 dB under the rest, heard as slurred (reported
// 2026-11-25). A slight pause before it makes it a word of its own (-2.4 dB).
// Slowing it did nothing. A letter the sentence goes on from ("상수 a 의 값")
// measured at full level and is left alone.
const LETTER_BEFORE_COMMA = new RegExp(`([가-힣])(\\s+)(${LETTER})(?=\\s*,)`, 'g');
const pauseBeforeLastLetter = (body) => body.replace(LETTER_BEFORE_COMMA, '$1 <break time="120ms"/>$2$3');

// 도 belongs to the number before it. SRE pauses between them after a
// function with a power ("사인 제곱 ‖ 60 ‖ 도" for sin²60°), which splits the
// angle from its unit (asked to remove, 2026-11-25).
const PAUSE_BEFORE_DEGREE = /(\d)(?:\s*<break\b[^>]*\/>)+(\s*도(?![가-힣]))/g;
const degreeWithNumber = (span) => span.replace(PAUSE_BEFORE_DEGREE, '$1$2');

// 는/은 for "=" belongs to the word before it, but SRE pauses in front of it
// after a longer left side: "삼 분의 y ‖ 는 이 ‖ 둘째". That left "는 이" as a
// two-syllable phrase of its own between two pauses, and its 2 at -11.8 dB
// (found in the final pass over the 30 problems, 2026-11-25). Without the
// pause the particle joins its word and the number after it starts at level.
const PAUSE_BEFORE_COPULA = /(?:\s*<break\b[^>]*\/>)+(\s*(?:는|은)(?=\s))/g;
const copulaWithItsWord = (span) => span.replace(PAUSE_BEFORE_COPULA, '$1');

// The y of "이차함수 y 는 …" came back from the recognizer as "i": after a
// syllable with no 받침 the glide of 와이 is swallowed ("수와이" -> "수아이"). A
// slight pause before the letter brings it back (same pass). Only a y that
// opens a formula right after a word of the sentence: inside a formula ("이 y"
// for 2y) a pause would cost the number before it.
const OPENS_WITH_Y = /^\s*<say-as interpret-as="characters">[yY]<\/say-as>/;
function pauseBeforeY(proseBefore, span) {
  const last = proseBefore.trimEnd().slice(-1);
  return OPENS_WITH_Y.test(span) && /[가-힣]/.test(last) && !hasJong(last) ? ` <break time="120ms"/>${span}` : span;
}

// A one-digit 순환마디 said twice is two identical syllables in a row: the "사
// 사" of 0.4̇ took 391 ms together, the second one 156 ms, and was heard as
// too fast (2026-11-25). The pair is said 40% slower (641 ms). A comma or a
// pause between the two was worse: the second syllable dropped 10 to 16 dB and
// the recognizer lost 반복. Longer 순환마디 ("이칠 이칠") are left alone.
const ONE_DIGIT_REPEAT = /(?<![가-힣])([영일이삼사오육칠팔구]) \1(?= 반복(?![가-힣]))/g;
const slowRepeat = (span) => span.replace(ONE_DIGIT_REPEAT, '<prosody rate="-40%">$1 $1</prosody>');

// "루트 이" right before a pause loses its 2: 트 and 이 run together and the
// recognizer hears "루트의" or just "루트" ((√5-√2) came back as "루트 오
// 마이너스 루트 괄호 닫고", 2026-11-25). A very short pause between the two
// keeps the number; with no pause after it the 2 is heard as it is.
const ROOT_TWO = /(루트)(\s+)(?=2(?![\d.,])\s*<break\b)/g;
const keepRootTwo = (span) => span.replace(ROOT_TWO, '$1 <break time="120ms"/>$2');

/* --------------------- repeating decimals (순환소수) --------------------- */

// #17, decided 2026-09-21: repeating decimals speak as reading C from the
// dot_reading_probe.py experiment — pattern twice, then 반복:
//   0.\dot{2}\dot{4}   -> "영 점 이사 이사 반복"
//   0.1\dot{2}\dot{3}  -> "영 점 일 이삼 이삼 반복"
// Known limit of this reading: on a PARTIAL repetend it separates 0.12̇3̇ from
// 0.1̇23̇ by phrasing alone ("일 이삼 이삼" vs "일이삼 일이삼"), which a TTS
// voice may flatten — the probe's case3-vs-case5 pair. Reading B marks the
// boundary with a word instead; swapping readRepeating() is the whole change.

const DIGIT_KO = { 0: '영', 1: '일', 2: '이', 3: '삼', 4: '사',
                   5: '오', 6: '육', 7: '칠', 8: '팔', 9: '구' };
const wordsKo = (digits) => [...digits].map((d) => DIGIT_KO[d]).join('');

/** Integer digits as a sino-Korean NUMBER, the way the integer part of a
 * decimal is read: "12" -> "십이", "105" -> "백오", "10000" -> "만",
 * "100000000" -> "일억". */
function numberKo(digits) {
  const n = digits.replace(/^0+(?=\d)/, '');
  if (n === '0') return '영';
  const PLACE = ['', '십', '백', '천'];
  const GROUP = ['', '만', '억', '조'];
  const groups = [];
  for (let end = n.length; end > 0; end -= 4) groups.unshift(n.slice(Math.max(0, end - 4), end));
  return groups.map((g, gi) => {
    const unit = GROUP[groups.length - 1 - gi];
    let out = '';
    [...g].forEach((d, i) => {
      if (d === '0') return;
      const place = PLACE[g.length - 1 - i];
      out += (d === '1' && place ? '' : DIGIT_KO[d]) + place;  // 십, not 일십
    });
    if (!out) return '';
    // 만, not 일만, when the number starts with it; but 일억, 일조, 일억 일만
    return (out === '일' && unit === '만' && gi === 0 ? '' : out) + unit;
  }).join('');
}

// dotted form 0.1\dot{2}\dot{3} (normalize.py's canonical output for 2̇) or
// overline form 1.\overline{23}
const REPDEC = /(\d+)\.((?:\d|\\dot\{\d\})*\\dot\{\d\}(?:\d|\\dot\{\d\})*|\d*\\overline\{\d+\})/g;

/** (integer digits, fractional latex) -> reading-C Korean text, or null when
 * the notation is invalid (digits after the last dot). The integer part is a
 * number ("십이 점 ..."); the digits after the point are read one by one. */
function readRepeating(intPart, fracRaw) {
  let pre;
  let rep;
  const over = fracRaw.match(/^(\d*)\\overline\{(\d+)\}$/);
  if (over) {
    [, pre, rep] = over;
  } else {
    const toks = [...fracRaw.matchAll(/\\dot\{(\d)\}|(\d)/g)]
      .map((m) => ({ d: m[1] ?? m[2], dotted: m[1] !== undefined }));
    const first = toks.findIndex((t) => t.dotted);
    const last = toks.length - 1 - [...toks].reverse().findIndex((t) => t.dotted);
    if (last !== toks.length - 1) return null; // trailing undotted digits: not valid notation
    pre = toks.slice(0, first).map((t) => t.d).join('');
    rep = toks.slice(first).map((t) => t.d).join('');
  }
  const r = wordsKo(rep);
  return `${numberKo(intPart)} 점${pre ? ` ${wordsKo(pre)}` : ''} ${r} ${r} 반복`;
}

/** Split a span's LaTeX at repeating decimals: [{latex}|{text}, ...] where
 * {text} is ready-made Korean prose that bypasses temml/SRE entirely. */
function splitRepeating(latex) {
  const segs = [];
  let last = 0;
  for (const m of latex.matchAll(REPDEC)) {
    const text = readRepeating(m[1], m[2]);
    if (text === null) continue;
    const before = latex.slice(last, m.index);
    if (before.trim()) segs.push({ latex: before });
    segs.push({ text });
    last = m.index + m[0].length;
  }
  if (!segs.length) return [{ latex }];
  const after = latex.slice(last);
  if (after.trim()) segs.push({ latex: after });
  return segs;
}

/* ------------------------- 선분 (\overline over letters) ------------------ */

// \overline over LETTERS is 선분 (line segment), not a decoration. SRE reads it
// as "A B 윗줄" — it names the bar and never says the word, 21 times in the
// current corpus (#20, ❌ list). Intercepted here rather than rewritten after
// SRE because the fix is a REORDER — Korean puts 선분 FIRST — and in the SSML
// path the letters sit inside <say-as> tags, so a regex moving the word would
// have to cross markup.
// The other marks over two points are read the same way (2026-12-12; before,
// "A B 오른쪽 화살표", "A B 좌우 화살표", "A B 곡절 악센트"): this reads school
// worksheets, where \overrightarrow{AB} is 반직선 AB, \overleftrightarrow{AB}
// 직선 AB and \widehat{AB} 호 AB. normalize.py has already turned an
// \overrightarrow used as a length into \overline. \vec is 벡터 (normalize.py).
const OVER_WORD = { overline: '선분', overrightarrow: '반직선', overleftrightarrow: '직선', widehat: '호' };
const SEGMENT = /\\(overline|overrightarrow|overleftrightarrow|widehat)\s*\{\s*([A-Z](?:\s*[A-Z]){1,3})\s*\}/g;

function splitSegments(latex) {
  const segs = [];
  let last = 0;
  for (const m of latex.matchAll(SEGMENT)) {
    const before = latex.slice(last, m.index);
    if (before.trim()) segs.push({ latex: before });
    segs.push({ text: `${OVER_WORD[m[1]]} ${[...m[2].replace(/\s+/g, '')].join(' ')}` });
    last = m.index + m[0].length;
  }
  if (!segs.length) return [{ latex }];
  const after = latex.slice(last);
  if (after.trim()) segs.push({ latex: after });
  return segs;
}

/* --------- the same two readings inside a fraction, a root, a power ------- */

// Cutting the span works only outside every brace: inside one the pieces are
// "\frac{" and "}{2}", which are not formulas, and the span fell back to SRE's
// own reading: "C D 윗줄 분의 A B 윗줄" for \frac{\overline{AB}}{\overline{CD}},
// "2 분의 0 마침표 3 위의 점" for \frac{0.\dot{3}}{2}. Inside braces the words
// are written into the LaTeX instead, as \text, and SRE reads them in place
// ("분모가 선분 C D 이고 분자가 선분 A B 인 분수"). Outside braces nothing changes.
const insideBraces = (latex, at) => {
  let depth = 0;
  for (let i = 0; i < at; i++) {
    if (latex[i] === '\\') i++;               // \{ and \} are characters
    else if (latex[i] === '{') depth++;
    else if (latex[i] === '}') depth--;
  }
  return depth > 0;
};

function nestedSpecials(latex) {
  const dec = latex.replace(REPDEC, (m, int, frac, at) => {
    const text = insideBraces(latex, at) ? readRepeating(int, frac) : null;
    return text === null ? m : `\\text{${text}}`;
  });
  return dec.replace(SEGMENT, (m, mark, points, at) =>
    (insideBraces(dec, at) ? `\\text{${OVER_WORD[mark]}}${points}` : m));
}

/* ------------- 순서쌍/구간 fences, and ⊥ word order (#20, ⚠ list) --------- */

// SRE-ko drops the fence around a NUMERIC tuple — "(3,4)" and "(-2,5)" both
// speak as bare "3 콤마 4" — while keeping it for a symbolic one, "(a,b)" ->
// "괄호 열고 a 콤마 b 괄호 닫고". So (3,4), [3,4] and a bare 3,4 are all the
// same sound, and the corpus has 50 real coordinate pairs plus one problem
// whose whole point is telling a 자릿점 comma from a 순서쌍 comma. Speaking
// the fence makes the numeric case consistent with the symbolic one.
const TUPLE = /([([])\s*(-?\d+(?:\.\d+)?(?:\s*,\s*-?\d+(?:\.\d+)?)+)\s*([)\]])/g;
const FENCE = { '(': ['괄호 열고', '괄호 닫고'], '[': ['대괄호 열고', '대괄호 닫고'] };
const MATCHING = { '(': ')', '[': ']' };
// SRE drops square brackets around a single number or letter too: [x] and
// [2.7] + [-1.2] (가우스 기호, 2026-12-17) came out "x" and "2.7 더하기 마이너스
// 1.2". Not the index of a root, \sqrt[3]{x}.
const LONE_BRACKET = /(?<!\\sqrt\s*)\[\s*(-?)\s*(\d+(?:\.\d+)?|[A-Za-z])\s*\]/g;

// SRE-ko renders a binary \perp with no particles at all — "l 수직이다 m" —
// though it gets \parallel right ("l 은 m 과 평행하다"). The words have to
// MOVE, so this is interception rather than a post-SRE rewrite. The particle
// follows the 받침 of the letter's KOREAN pronunciation, not its spelling, and
// only the LAST syllable counts: l is 엘 (받침 -> 은/과) but x is 엑스, ending
// in 스 with none -> 는/와. SRE's own binary readings corroborate the set
// ("x 는 3 보다", "s 는 3 보다", "f 는 3 보다"); an earlier version of this list
// wrongly included f/s/x by reading their spelling rather than their sound.
// r is 알 and takes 은 — SRE says "r 은 3" too.
const BATCHIM = new Set(['l', 'm', 'n', 'r']);
const PERP = /([A-Za-z])\s*\\perp\s*([A-Za-z])(?![A-Za-z])/g;
const hasBatchim = (w) => BATCHIM.has(w[w.length - 1].toLowerCase());

// 받침 of an actual Hangul syllable (for particles chosen across a split):
// (code - 0xAC00) % 28 is the final-consonant index, 0 meaning none.
const lastHangul = (s) => {
  const m = s.replace(/<[^>]*>/g, '').match(/[가-힣](?=[^가-힣]*$)/);
  return m ? m[0] : '';
};
const hasJong = (ch) => (ch.charCodeAt(0) - 0xac00) % 28 !== 0;

// Whether the last SPOKEN word ends in a 받침 — a trailing digit or letter is
// read aloud too, so "루트 x 더하기 1" ends in 일 (은), not in 기 from 더하기.
// Digits: 영 일 삼 육 칠 팔 have one, and a trailing 0 is 영/십/백/천/만.
// null when nothing tells (no Hangul, digit or letter at the end).
function endsWithJong(s) {
  const t = s.replace(/<[^>]*>|[\x01\x02]/g, ' ').trimEnd();  // markup, voice markers
  const c = t[t.length - 1] ?? '';
  if (/[0-9]/.test(c)) return '013678'.includes(c);
  if (/[A-Za-z]/.test(c)) return BATCHIM.has(c.toLowerCase());
  if (/[가-힣]/.test(c)) return hasJong(c);
  const h = lastHangul(t);
  return h ? hasJong(h) : null;
}

// A CHAIN of relations loses every particle: SRE reads "x \\leq 3" correctly as
// "x 는 3 보다 작거나 같다" but "p \\leq k < q" as a bare "p 작거나 같다 k 작다
// q". Splitting the chain into its overlapping binary pairs gets the particles
// back from SRE itself, so no 받침 table is involved — the pivot is simply
// spoken twice, which is how the relation is read aloud anyway.
const RELS = String.raw`\\(?:leq|geq|le|ge|lt|gt)(?![A-Za-z])|<|>`;
// a term may carry a superscript ("x^2 < y < z"); the lookbehind stops the
// match starting INSIDE one, which used to slice "x^2" into "x^" + "2".
// Besides plain letters/digits, a term may be a fraction, a root, a Greek
// letter or an absolute value — "0 < x < \\pi", "\\frac{1}{2} < x < \\frac{3}{2}"
// and "3 < |x-1| < 5" are as common as "1 < x < 3" (braces: one nesting level).
const BRACED = String.raw`\{(?:[^{}]|\{[^{}]*\})*\}`;
const ATOM = String.raw`(?:\\frac(?:${BRACED}${BRACED}|\d\d)|\\sqrt(?:\[[^\]]*\])?${BRACED}`
  + String.raw`|\\(?:pi|alpha|beta|theta|infty)(?![A-Za-z])|\|[^|<>=]+\||[A-Za-z0-9.]+)`;
const TERM = String.raw`-?${ATOM}(?:\^\{?[A-Za-z0-9]+\}?)?`;
const CHAIN = new RegExp(
  String.raw`(?<![A-Za-z0-9.^_{\\])` + `${TERM}(?:\\s*(?:${RELS})\\s*${TERM}){2,}`, 'g');
const CHAIN_TOKEN = new RegExp(`${RELS}|${TERM}`, 'g');

// The terms above are single atoms, so "0 \\leq \\theta < 2\\pi" used to match
// only up to the 2 and speak "쎄타 는 2 보다 작다 파이", and "a<x<b+1"
// "x 는 b 보다 작다 플러스 1" — a different statement (found 2026-11-11). When
// the whole span is one chain, it is cut at its top-level relations instead,
// whatever the operands are.
const REL_AT = new RegExp(RELS, 'y');
const NOT_ONE_CHAIN = /[;=|]|\\(?:text|quad|qquad|begin|left|right|mid|neq|ne|approx|to|sim|equiv)(?![A-Za-z])/;

function wholeChain(latex) {
  if (NOT_ONE_CHAIN.test(latex)) return null;
  const parts = [];   // operand, relation, operand, …
  let depth = 0;
  let start = 0;
  for (let i = 0; i < latex.length; i++) {
    const ch = latex[i];
    if (ch === '{' || ch === '(' || ch === '[') depth++;
    else if (ch === '}' || ch === ')' || ch === ']') depth--;
    REL_AT.lastIndex = i;
    const m = REL_AT.exec(latex);
    if (!m) continue;
    if (depth !== 0) return null;
    parts.push(latex.slice(start, i).trim(), m[0]);
    i += m[0].length - 1;
    start = i + 1;
  }
  parts.push(latex.slice(start).trim());
  if (parts.length < 5 || parts.some((t) => !t)) return null;
  // "c \\leq 3 4-2 \\leq d": two answers the OCR ran together, not one operand
  if (parts.some((t) => /\d\s+\d/.test(t))) return null;
  const segs = [];
  for (let i = 0; i + 2 < parts.length; i += 2) {
    if (i) segs.push({ text: ',' });
    segs.push({ latex: `${parts[i]} ${parts[i + 1]} ${parts[i + 2]}` });
  }
  return segs;
}

// What may stand right before / right after a chain found inside a longer
// span: anything else means the match stopped partway through an operand.
const CHAIN_MAY_FOLLOW = /(?:^|[,;(\[{]|\\(?:text\{[^{}]*\}|quad|qquad|,|;| ))\s*$/;
const MAY_FOLLOW_CHAIN = /^\s*(?:$|[,;)\]}]|\\(?:text|quad|qquad|,|;| ))/;

/** "a-b>a>0, b-a<b<0" -> its pieces at top-level commas, commas kept. */
function splitTopCommas(latex) {
  const out = [];
  let depth = 0;
  let start = 0;
  for (let i = 0; i < latex.length; i++) {
    const ch = latex[i];
    if (ch === '{' || ch === '(' || ch === '[') depth++;
    else if (ch === '}' || ch === ')' || ch === ']') depth--;
    else if (ch === ',' && depth === 0 && latex[i - 1] !== '\\') {
      out.push(latex.slice(start, i), ',');
      start = i + 1;
    }
  }
  out.push(latex.slice(start));
  return out;
}

function splitChains(latex) {
  // each comma-separated piece that is one chain on its own
  const pieces = splitTopCommas(latex);
  const cut = pieces.map((p) => (p === ',' ? null : wholeChain(p)));
  if (cut.some(Boolean)) {
    const segs = [];
    pieces.forEach((p, i) => {
      if (cut[i]) segs.push(...cut[i]);
      else if (p === ',') segs.push({ text: ',' });
      else if (p.trim()) segs.push(...splitChains(p));
    });
    return segs;
  }
  const segs = [];
  let last = 0;
  for (const m of latex.matchAll(CHAIN)) {
    if (!CHAIN_MAY_FOLLOW.test(latex.slice(0, m.index))
        || !MAY_FOLLOW_CHAIN.test(latex.slice(m.index + m[0].length))) continue;
    // the whole chain is consumed, however many links: a 3-relation chain used
    // to leave a dangling " \leq r" that spoke as a clause with no subject
    const tok = m[0].match(CHAIN_TOKEN);
    if (!tok || tok.length < 5 || tok.length % 2 === 0) continue;
    const before = latex.slice(last, m.index);
    if (before.trim()) segs.push({ latex: before });
    for (let i = 0; i + 2 < tok.length; i += 2) {
      if (i) segs.push({ text: ',' });
      // spaces matter: "p\\leqk" is an unknown command to temml
      segs.push({ latex: `${tok[i]} ${tok[i + 1]} ${tok[i + 2]}` });
    }
    last = m.index + m[0].length;
  }
  if (!segs.length) return [{ latex }];
  const after = latex.slice(last);
  if (after.trim()) segs.push({ latex: after });
  return segs;
}

// |x-2| reads "절댓값 x 빼기 2", so "|x-2|+3" becomes "절댓값 x 빼기 2 더하기 3"
// — indistinguishable from |x-2+3| (#20, ⚠ list). Korean prints the marker
// AFTER the operand, which scopes on its own: "x 빼기 2 의 절댓값 더하기 3".
// Only a COMPLEX operand moves; "절댓값 마이너스 4" for |-4| is already complete
// and unambiguous, and inbox_eval.py's judge prompt asserts exactly that.
const ABS = /\|([^|]+)\|/g;
const SIMPLE_OPERAND = /^\s*-?[A-Za-z0-9.]+\s*$/;
// Right after a relation the move would strand it: "3 < |x-1|" spoke as
// "3 은 보다 작다 x 빼기 1 의 절댓값" — Korean puts the verb LAST, so the
// relation needs its object inside the same SRE fragment. The prefix reading
// ("3 은 절댓값 x 빼기 1 보다 작다") is complete there, the verb closes it.
const ENDS_REL = new RegExp(`(?:${RELS})\\s*$`);
const HAS_REL = new RegExp(RELS);
// "2|x-1|": a coefficient glued to the bars. With 절댓값 moved after the
// operand, it would sound exactly like |2x-1| ("2 x 빼기 1 의 절댓값").
const ENDS_OPERAND = /[A-Za-z0-9.)}]\s*$/;

function splitAbs(latex) {
  const segs = [];
  let last = 0;
  for (const m of latex.matchAll(ABS)) {
    if (SIMPLE_OPERAND.test(m[1])) continue;   // prefix reading is already fine
    if (ENDS_REL.test(latex.slice(0, m.index))) continue;
    const before = latex.slice(last, m.index);
    if (before.trim()) segs.push({ latex: before });
    if (ENDS_OPERAND.test(before)) segs.push({ text: '곱하기' });
    segs.push({ latex: m[1] }, { text: '의 절댓값' });
    last = m.index + m[0].length;
  }
  if (!segs.length) return [{ latex }];
  const after = latex.slice(last);
  if (after.trim()) segs.push({ latex: after });
  return segs;
}

function splitFences(latex) {
  const segs = [];
  let last = 0;
  const push = (end, text) => {
    const before = latex.slice(last, end);
    if (before.trim()) segs.push({ latex: before });
    segs.push({ text });
  };
  const lone = [...latex.matchAll(LONE_BRACKET)].map((m) => Object.assign(m, { lone: true }));
  for (const m of [...latex.matchAll(TUPLE), ...latex.matchAll(PERP), ...lone]
                  .sort((a, b) => a.index - b.index)) {
    if (m.index < last) continue;                 // overlapping match already used
    if (m.lone) {                                 // [x], [-1.2]
      push(m.index, `대괄호 열고 ${m[1] ? '마이너스 ' : ''}${m[2]} 대괄호 닫고`);
    } else if (m[3] !== undefined) {              // TUPLE
      if (m[3] !== MATCHING[m[1]]) continue;      // mismatched pair: leave it
      const [open, close] = FENCE[m[1]];
      const nums = m[2].split(',')
        .map((n) => n.trim().replace(/^-/, '마이너스 '))
        .join(' 콤마 ');
      push(m.index, `${open} ${nums} ${close}`);
    } else {                                      // PERP
      push(m.index, `${m[1]} ${hasBatchim(m[1]) ? '은' : '는'} `
                  + `${m[2]} ${hasBatchim(m[2]) ? '과' : '와'} 수직이다`);
    }
    last = m.index + m[0].length;
  }
  if (!segs.length) return [{ latex }];
  const after = latex.slice(last);
  if (after.trim()) segs.push({ latex: after });
  return segs;
}

// A fragment ending in a SIGN minus ("y=-" before |x-1|, a lone "-" before
// 0.\dot{3} or a radical) is spoken by SRE as a dangling "빼기". The sign
// belongs to what follows, so it becomes its own word.
const SIGN_TAIL = /^(.*?)\s*-\s*$/s;
const SIGN_CONTEXT = /(?:^|[=<>(\[{,]|\\(?:leq|geq|le|ge|lt|gt|neq|ne)(?![A-Za-z]))\s*$/;
const SIGN = { text: '마이너스', sign: true };

function splitSignTails(segs) {
  const out = [];
  segs.forEach((seg, i) => {
    const m = seg.latex !== undefined && i + 1 < segs.length && seg.latex.match(SIGN_TAIL);
    // a fragment that is ONLY the minus ("\\sqrt{a}-\\sqrt{b}" splits around
    // it) takes its context from the segment before
    if (m && (m[1].trim() ? SIGN_CONTEXT.test(m[1]) : !endsOnOperand(out[out.length - 1]))) {
      if (m[1].trim()) out.push({ latex: m[1] });
      out.push(SIGN);
    } else {
      out.push(seg);
    }
  });
  return out;
}

/** True when `prev` (the segment before a fragment starting with +/-) ends on
 * an operand, so that sign is a binary operator: "\sqrt{a+b}+1", "|x-2|-3".
 * After nothing, a chain's comma, a relation or an opening bracket it is a
 * sign: "-2 < x" is 마이너스 2, never 빼기 2. */
function endsOnOperand(prev) {
  if (!prev) return false;
  if (prev.root !== undefined) return true;
  if (prev.text !== undefined) return !(prev.sign || prev.text === ',' || prev.text === '곱하기');
  return !/(?:[=<>(\[{,+\-]|\\(?:leq|geq|le|ge|lt|gt|neq|ne|pm|times|div|cdot)(?![A-Za-z]))\s*$/
    .test(prev.latex);
}

// A relation the cuts above leave on its own, between two pieces, has nothing
// for SRE to hang its particles on: "=" alone is "같다" and ">" alone "크다", so
// \overline{AB}=\overline{AC} was "선분 A B 같다 선분 A C" and |a-b|=|b-a|
// "a 빼기 b 의 절댓값 같다 b 빼기 a 의 절댓값" (found in the 2026-12 review; the
// first is in the held-out readings). And a fragment that ENDS in an inequality
// strands its verb ("x 는 보다 크다" for "x>" before a 선분). Such a relation is
// said here the way SRE says it between two terms: 은/는 where the sign is,
// and for an inequality or ≠ the verb after the right-hand side ("선분 A B 는
// 선분 C D 보다 크다"). The particle is chosen when the span is put together,
// from the 받침 of what was said before it (josa: [after a 받침, after none]).
// "x=" and "=2", ">2" at the START of a fragment are left to SRE, which reads
// them right ("x 는", "는 2 보다 크다").
const VERB_AFTER = {
  '<': '보다 작다', '\\lt': '보다 작다', '>': '보다 크다', '\\gt': '보다 크다',
  '\\leq': '보다 작거나 같다', '\\le': '보다 작거나 같다',
  '\\geq': '보다 크거나 같다', '\\ge': '보다 크거나 같다',
};
const NOT_EQUAL = { text: '같지 않다', josa: ['과', '와'] };
const ENDS_IN_RELATION = new RegExp(`^(.*?)\\s*(=|\\\\neq?(?![A-Za-z])|${RELS})\\s*$`, 's');
// "\leq 2" before a 선분: SRE closes it at once, "는 2 보다 작거나 같다 선분 C D"
const STARTS_WITH_INEQUALITY = new RegExp(`^\\s*(\\\\neq?(?![A-Za-z])|${RELS})\\s*(.*\\S.*)$`, 's');
const ANOTHER_STATEMENT = new RegExp(`[,;=]|\\\\neq?(?![A-Za-z])|${RELS}`);
const isComma = (seg) => seg.text === ',' || (seg.latex !== undefined && /^\s*,/.test(seg.latex));

function relationsBetweenPieces(segs) {
  // where the side that starts after segs[i] ends: at the end of the span or at
  // the comma before the next statement. -1 when another relation comes first
  // (a chain, "A > B > C"): that side is left as it was.
  const sideEnd = (i) => {
    let end = i + 1;
    while (end < segs.length && !isComma(segs[end])) {
      if (segs[end].latex !== undefined && ANOTHER_STATEMENT.test(segs[end].latex)) return -1;
      end++;
    }
    return end;
  };
  const topic = { text: '', josa: ['은', '는'], sign: true };   // sign: a "-" after it is 마이너스
  const out = [];
  let verb = null;                        // waiting for the end of its right-hand side
  let verbAt = -1;
  let chain = false;                      // this side has a relation that was left alone
  segs.forEach((seg, i) => {
    if (i === verbAt) { out.push(verb); verb = null; }
    if (isComma(seg)) chain = false;
    const prev = out[out.length - 1];
    const after = prev && !prev.sign && prev.text !== ',';   // something stands before it
    const last = i + 1 === segs.length;
    const end = seg.latex !== undefined && !last && seg.latex.match(ENDS_IN_RELATION);
    const start = seg.latex !== undefined && !last && after && seg.latex.match(STARTS_WITH_INEQUALITY);
    let left; let rel; let right;
    if (end && !end[1].trim()) {
      if (after) [, , rel] = end;                              // the relation alone
    } else if (end && end[2] !== '=' && !ANOTHER_STATEMENT.test(end[1])) {
      [, left, rel] = end;                                     // "x >" before a piece
    } else if (start && !ANOTHER_STATEMENT.test(start[2])) {
      [, rel, right] = start;                                  // "> 2" between two pieces
    }
    if (rel === undefined || (rel !== '=' && (chain || verb))) { out.push(seg); return; }
    if (rel !== '=') {
      const at = sideEnd(i);
      if (at === -1) chain = true;
      if (at === -1 || (right !== undefined && at === i + 1)) { out.push(seg); return; }
      verb = VERB_AFTER[rel] ? { text: VERB_AFTER[rel] } : NOT_EQUAL;
      verbAt = at;
    }
    if (left !== undefined) out.push({ latex: left });
    out.push(topic);
    if (right !== undefined) out.push({ latex: right });
  });
  if (verb) out.push(verb);
  return out;
}

/** Repeating-decimal + 선분 + fence/⊥ splits (both modes); radicals SSML only. */
// Asked for twice per span and mode (once to know what SRE has to read, once
// to put the span together) and again for every repeat of a span: the answer
// is kept. Nobody changes the segments they are given.
const SPECIALS = new Map();
function splitSpecials(latex, withRadicals) {
  const key = `${withRadicals ? 1 : 0}${latex}`;
  if (!SPECIALS.has(key)) {
    SPECIALS.set(key, relationsBetweenPieces(splitSignTails(splitSpecialsRaw(latex, withRadicals))));
  }
  return SPECIALS.get(key);
}

function splitSpecialsRaw(latex, withRadicals) {
  const out = [];
  for (const seg of splitRepeating(latex)) {
    if (seg.latex === undefined) {
      out.push(seg);
      continue;
    }
    for (const seg2 of splitSegments(seg.latex)) {
      if (seg2.latex === undefined) {
        out.push(seg2);
        continue;
      }
      for (const seg3 of splitFences(seg2.latex)) {
        if (seg3.latex === undefined) { out.push(seg3); continue; }
        for (const seg4 of splitChains(seg3.latex)) {
          if (seg4.latex === undefined) { out.push(seg4); continue; }
          for (const sub of splitAbs(seg4.latex)) {
            if (sub.latex === undefined || !withRadicals) { out.push(sub); continue; }
            for (const part of splitFractions(sub.latex)) {
              if (part.latex !== undefined && !part.inNum) out.push(...radicalSegments(part.latex));
              else out.push(part);
            }
          }
        }
      }
    }
  }
  return out;
}

/* --------------------- radical grouping by voice change ------------------ */

// Off for now (2026-11-25): everything is read in the one voice, and a root is
// read as SRE reads it, with its own grouping words. Set to true to bring the
// second voice back for radicands; nothing else has to change.
const VOICE_CHANGE = false;
const radicalSegments = (latex) => (VOICE_CHANGE ? splitRadicals(latex) : [{ latex }]);

// a radicand worth marking: contains an operator, a power or a nested
// structure, i.e. the "where does the root end?" ambiguity actually exists
// (√(4a²) and √4·a² were the same words, one pause apart). \sqrt{2}, \sqrt{ab}
// stay whole-span.
const COMPLEX_RADICAND = /[+\-±×÷^]|\\(?:frac|sqrt|pm|times|div|cdot)(?![A-Za-z])/;

const parenBalanced = (s) => {
  let d = 0;
  for (const c of s) {
    if (c === '(') d++;
    else if (c === ')' && --d < 0) return false;
  }
  return d === 0;
};

/**
 * Split a span's LaTeX at top-level complex radicals so the SSML stitcher can
 * speak each radicand in the alternate-gender voice: the voice change marks
 * where the root starts and ends, replacing spoken grouping parentheses
 * (a paren pair wrapping the whole radicand is dropped for the same reason).
 * Returns [{latex}|{root}, ...]; a single {latex} segment means nothing to do.
 * Only the OUTERMOST complex radical splits — a nested radical stays inside
 * its parent's segment, so voices don't ping-pong mid-expression.
 */
function splitRadicals(latex) {
  const segs = [];
  let plain = '';
  let i = 0;
  while (i < latex.length) {
    if (latex.startsWith('\\sqrt', i) && !/[a-zA-Z]/.test(latex[i + 5] ?? '')) {
      let j = i + 5;
      while (latex[j] === ' ') j++;
      if (latex[j] === '{') {
        let depth = 1;
        let k = j + 1;
        while (k < latex.length && depth) {
          if (latex[k] === '{') depth++;
          else if (latex[k] === '}') depth--;
          k++;
        }
        let inner = latex.slice(j + 1, k - 1);
        if (!depth && COMPLEX_RADICAND.test(inner)) {
          const m = inner.match(/^\((.*)\)$/s);
          if (m && parenBalanced(m[1])) inner = m[1]; // 괄호 words -> voice change
          if (plain.trim()) segs.push({ latex: plain });
          plain = '';
          segs.push({ root: inner });
          i = k;
          continue;
        }
      }
    }
    plain += latex[i++];
  }
  if (plain.trim()) segs.push({ latex: plain });
  return segs;
}

/* ------------------ fractions with a long denominator -------------------- */

// The denominator is said first, so one with several terms runs straight into
// 분의 and the numerator: a/(2²×3×5) was "이 제곱 곱하기 삼 곱하기 오 분의 a" in
// one breath, too fast to follow and no different from 2²×3×(a/5) (reported
// 2026-11-25). Such a denominator is its own segment: a pause before it when
// something comes first, one between its terms, a longer one before 분의, and
// one after it before the numerator.
// A numerator with several terms has the other half of the problem: (2x-1)/3
// and 2x/3-1 were the same audio. It is said in one run after a pause ("삼
// 분의 ‖ 이 x 마이너스 일"), where 2x/3-1 pauses before the 마이너스 instead,
// and what follows the fraction waits for a pause.
// SSML only, and only a fraction outside every bracket and brace, where the
// pieces around it still read on their own.
const LONG_TERM = /[+\-±×÷]|\\(?:pm|times|div|cdot)(?![A-Za-z])/;
const BUNUI = { text: '분의', sign: true, frac: true }; // sign: a "-" after it is 마이너스
const DEN_START_PAUSE = '<break time="400ms"/>';
const DEN_TERM_PAUSE = '<break time="250ms"/>';
const DEN_END_PAUSE = '<break time="400ms"/>';
const NUM_PAUSE = '<break time="300ms"/>';
const NUM_END_PAUSE = '<break time="350ms"/>';
const isLong = (latex) => LONG_TERM.test(latex.replace(/^\s*[+-]/, ''));

const braceGroup = (latex, at) => {
  let j = at;
  while (latex[j] === ' ') j++;
  if (latex[j] !== '{') return null;
  let depth = 1;
  let k = j + 1;
  while (k < latex.length && depth) {
    if (latex[k] === '{') depth++;
    else if (latex[k] === '}') depth--;
    k++;
  }
  return depth ? null : { inner: latex.slice(j + 1, k - 1), end: k };
};

function splitFractions(latex) {
  const segs = [];
  let plain = '';
  let depth = 0;
  let i = 0;
  while (i < latex.length) {
    const frac = !depth && latex.slice(i).match(/^\\[dt]?frac(?![A-Za-z])/);
    if (frac) {
      const num = braceGroup(latex, i + frac[0].length);
      const den = num && braceGroup(latex, num.end);
      // On the right of an inequality the split would strand its verb: SRE,
      // given "x-1>" alone, says "x 마이너스 일 은 보다 크다" and the fraction
      // comes after it (kma_sheet_13_8 problem 17, found 2026-12-10). Korean
      // puts the verb last, so the fraction stays in the same piece as the
      // relation and is read without its own pauses: "... 은 오 분의 이 x
      // 마이너스 삼 보다 크다". A fraction on the left of the relation still splits.
      const side = latex.slice(latex.lastIndexOf(',', i) + 1, i);
      if (!HAS_REL.test(side)
          && den && num.inner.trim() && den.inner.trim() && (isLong(den.inner) || isLong(num.inner))) {
        if (plain.trim()) segs.push({ latex: plain });
        plain = '';
        // the numerator may hold a root that takes the other voice
        const numSegs = isLong(num.inner)
          ? radicalSegments(num.inner).map((seg) => ({ ...seg, inNum: true })) : [{ latex: num.inner }];
        if (numSegs[0].inNum) numSegs[numSegs.length - 1].numEnd = true;
        segs.push({ den: den.inner, long: isLong(den.inner) }, BUNUI, ...numSegs);
        i = den.end;
        continue;
      }
    }
    if ('{(['.includes(latex[i])) depth++;
    else if ('})]'.includes(latex[i])) depth--;
    plain += latex[i++];
  }
  if (!segs.length) return [{ latex }];
  if (plain.trim()) segs.push({ latex: plain });
  return segs;
}

// a pause before each operator inside the denominator, unless one is there
// already or the word is a sign ("곱하기 마이너스 삼")
const OPERATOR_KO = '곱하기|나누기|더하기|빼기|플러스|마이너스';
const BEFORE_OPERATOR = new RegExp(`(\\S)(\\s+)(?=(?:${OPERATOR_KO})(?![가-힣]))`, 'g');
const ENDS_IN_OPERATOR = new RegExp(`(?:^|\\s)(?:${OPERATOR_KO})$`);
const pauseDenominator = (den) => den.replace(BEFORE_OPERATOR,
  (m, last, gap, at) => (last === '>' && /<break\b[^>]*>$/.test(den.slice(0, at + 1))
    || ENDS_IN_OPERATOR.test(den.slice(0, at + 1))
    ? m : `${last} ${DEN_TERM_PAUSE}${gap}`));

/**
 * Well-formedness check for the assembled SSML (issue #11). The Azure envelope
 * is built by string-joining regex-extracted markup, and nothing downstream
 * parses it until Azure does — so a stray '<', an unclosed tag or bad nesting
 * would only surface as a synthesis error in stage 4. Catch it here instead.
 * Returns null if well-formed, else a short error string.
 */
function checkWellFormed(xml) {
  // sticky (/y) so each token is matched in place — no per-token slicing
  const ENTITY = /&(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);/y;
  const TAG = /<(\/)?([A-Za-z_][A-Za-z0-9._:-]*)((?:\s+[A-Za-z_][A-Za-z0-9._:-]*\s*=\s*(?:"[^"<]*"|'[^'<]*'))*)\s*(\/)?>/y;
  const stack = [];
  let i = 0;
  while (i < xml.length) {
    const ch = xml[i];
    if (ch === '<') {
      TAG.lastIndex = i;
      const m = TAG.exec(xml);
      if (!m) return `unparseable tag at offset ${i}: ${JSON.stringify(xml.slice(i, i + 40))}`;
      const [whole, closing, name, , selfClosing] = m;
      if (closing) {
        if (stack[stack.length - 1] !== name)
          return `</${name}> closes <${stack[stack.length - 1] ?? '(nothing)'}>`;
        stack.pop();
      } else if (!selfClosing) {
        stack.push(name);
      }
      i += whole.length;
    } else if (ch === '&') {
      ENTITY.lastIndex = i;
      const m = ENTITY.exec(xml);
      if (!m) return `bare '&' at offset ${i}: ${JSON.stringify(xml.slice(i, i + 20))}`;
      i += m[0].length;
    } else if (ch === '>') {
      return `stray '>' at offset ${i}`;
    } else {
      i++;
    }
  }
  return stack.length ? `unclosed <${stack[stack.length - 1]}>` : null;
}

/**
 * Post-SRE speech rewrites for SRE-ko misreads with a known better Korean form.
 * Each pattern stays inside ONE text node, so the SSML path's <say-as> tags
 * around identifiers are never split by a rewrite.
 *
 *  - \Box (fill-in-the-blank □) is read "흰색 정사각형" (lit. "white square");
 *    Korean math speech calls the blank "네모".
 *  - a squared/cubed unit comes out in English order ("센티미터 제곱"); Korean
 *    puts the exponent FIRST (제곱센티미터). normalize.py wraps every metric
 *    unit in \mathrm{}, so this reaches all of them (issue #20, ⚠ list).
 *  - "흰색 상향 삼각형" is the Unicode name of △ leaking through; the word is
 *    just 삼각형. ∽ is read "역 물결표"; in this pipeline it only ever means
 *    닮음, so it reads 닮음이다 (both #20, ❌ list). normalize.py writes ∽ as
 *    \sim, which SRE reads "물결표" exactly like the accent \tilde{x} ("x 물결표
 *    더하기 1"), so similarLatex() turns \sim into \backsim before SRE and only
 *    "역 물결표" becomes 닮음이다.
 *  - SRE spells the trig functions 싸인/코싸인; textbooks write 사인/코사인.
 *  - a ratio colon is read "콜론"; 비례식 is spoken "대" — 3:4 is "삼 대 사", not
 *    "삼 콜론 사" (issue #20, ❌ list). Chains fall out for free: the matches
 *    do not overlap, so "3 콜론 4 콜론 5" becomes "3 대 4 대 5". A colon in
 *    고등학교 set-builder notation would also be caught, but none reaches this
 *    pipeline — every ':' in 초·중 print is a ratio.
 */
// \sim is the 닮음 sign here (see the note above): give it its own symbol, ∽,
// so its reading cannot be confused with the \tilde accent.
const similarLatex = (latex) => latex.replace(/\\sim(?![A-Za-z])/g, '\\backsim ');

// The complement of a set, Aᶜ (A^C, A^c), was read as a power, "A 의 C 제곱".
// It is a complement when the base is a set: one capital letter on its own,
// or a bracket holding ∪ or ∩, as in (A∪B)ᶜ. x^c, 2^c and A^2 stay powers.
const COMPLEMENT = /(?<![A-Za-z\\])([A-Z])\s*\^\s*(?:\{\s*[Cc]\s*\}|[Cc](?![A-Za-z0-9]))/g;
const SET_COMPLEMENT = /(\((?:[^()]*\\(?:cup|cap)(?![A-Za-z])[^()]*)\))\s*\^\s*(?:\{\s*[Cc]\s*\}|[Cc](?![A-Za-z0-9]))/g;
const complementLatex = (latex) => latex
  .replace(SET_COMPLEMENT, '$1\\text{ 의 여집합}')
  .replace(COMPLEMENT, '$1\\text{ 의 여집합}');

// \leqslant and \geqslant are \leq and \geq drawn with a slanted bar. SRE
// reads the slanted ones with no particles even between two terms ("x 작거나
// 같다 3"), and the chain rules above know only the short names, so they are
// given the short name before anything else looks at the span.
const plainRelations = (latex) => latex.replace(/\\(leq|geq)slant(?![A-Za-z])/g, '\\$1 ');

// A root says where it starts ("루트") but nothing says where it ends: √(x−a)+5
// and √(x−a+5) were the same words, and the pause at the end is lost on anyone
// reading the text. Asked 2026-12-18: say brackets around any radicand that has
// more than one piece in it (COMPLEX_RADICAND: an operator, a power, a
// fraction, a root), "루트 괄호 열고 x 빼기 a 괄호 닫고". √2 and √ab stay as they
// are; a radicand already in brackets is left alone.
function bracketRadicands(latex) {
  let out = '';
  let i = 0;
  while (i < latex.length) {
    if (latex.startsWith('\\sqrt', i) && !/[a-zA-Z]/.test(latex[i + 5] ?? '')) {
      let j = i + 5;
      let index = '';
      while (latex[j] === ' ') j++;
      if (latex[j] === '[') {                       // \sqrt[3]{…}
        const close = latex.indexOf(']', j);
        if (close < 0) { out += latex[i++]; continue; }
        index = latex.slice(j, close + 1);
        j = close + 1;
        while (latex[j] === ' ') j++;
      }
      if (latex[j] === '{') {
        let depth = 1;
        let k = j + 1;
        while (k < latex.length && depth) {
          if (latex[k] === '{') depth++;
          else if (latex[k] === '}') depth--;
          k++;
        }
        if (!depth) {
          const inner = bracketRadicands(latex.slice(j + 1, k - 1));
          const wrapped = /^\s*(?:\\left)?\(.*(?:\\right)?\)\s*$/s.test(inner) && parenBalanced(inner.trim().slice(1, -1));
          const body = COMPLEX_RADICAND.test(inner) && !wrapped ? `(${inner})` : inner;
          out += `\\sqrt${index}{${body}}`;
          i = k;
          continue;
        }
      }
    }
    out += latex[i++];
  }
  return out;
}

const UNIT_POWER = /(센티미터|밀리미터|킬로미터|미터) (세제곱|제곱)/g;

/** SRE speaks a Korean word inside \text one syllable at a time: "시 간 분의
 * 거 리 는 속 력" for (거리)/(시간)=(속력), shown that way and read haltingly
 * (found 2026-11-11). The words are known from the LaTeX, so each is put back
 * together. */
function joinTextWords(latex, speech) {
  let out = speech;
  for (const m of latex.matchAll(/\\(?:text|mathrm|operatorname)\s*\{([^{}]*)\}/g)) {
    for (const word of m[1].match(/[가-힣]{2,}/g) ?? []) {
      out = out.replace(new RegExp(`(?<![가-힣])${[...word].join('\\s+')}(?![가-힣])`, 'g'), word);
    }
  }
  return out;
}

/** SRE drops the brackets around a fraction of two single digits: (2/3)² came
 * out "3 분의 2 제곱", the same words as 2²/3 (found 2026-11-25). Where the
 * LaTeX has such a bracketed fraction under a power, the brackets are said. */
const BRACKETED_FRACTION = /(?:\\left\s*)?\(\s*\\[dt]?frac\s*\{\s*(\d)\s*\}\s*\{\s*(\d)\s*\}\s*(?:\\right\s*)?\)\s*\^/g;
function keepFractionBrackets(latex, speech) {
  let out = speech;
  let from = 0;
  for (const [, num, den] of latex.matchAll(BRACKETED_FRACTION)) {
    const GAP = '(?:\\s|<[^>]*>)+';
    // only the fraction a power follows ("… 제곱", "… 의 4 제곱"): the first
    // one in the speech may be another, "2/3 + (2/3)²" has the same words twice
    const said = new RegExp(`(?<![\\d.])${den}${GAP}분의${GAP}${num}(?=${GAP}(?:(?:세|네)?제곱(?![가-힣])|의${GAP}\\S))`, 'g');
    said.lastIndex = from;
    const m = said.exec(out);
    if (!m) continue;
    // already said only if the fraction is BETWEEN its own brackets: a "괄호
    // 열고" before it may open something larger, such as a radicand that
    // bracketRadicands put in (√((2/3)²) lost the fraction's brackets that way)
    if (/괄호 열고(?:\s|<[^>]*>)*$/.test(out.slice(0, m.index))
        && /^(?:\s|<[^>]*>)*괄호 닫고/.test(out.slice(m.index + m[0].length))) continue;
    const put = `괄호 열고 ${m[0]} 괄호 닫고`;
    out = out.slice(0, m.index) + put + out.slice(m.index + m[0].length);
    from = m.index + put.length;
  }
  return out;
}

// The same drop under a root, where bracketRadicands put the brackets in:
// √(3/7) came out "루트 7 분의 3", which is also 3/√7. A fraction of numbers or
// single letters right under a root gets its brackets said.
const ROOT_FRACTION = /\\sqrt(?:\[[^\]]*\])?\s*\{\s*\(\s*\\[dt]?frac\s*\{\s*([0-9.]+|[A-Za-z])\s*\}\s*\{\s*([0-9.]+|[A-Za-z])\s*\}\s*\)\s*\}/g;
function keepRootFractionBrackets(latex, speech) {
  let out = speech;
  let from = 0;
  const GAP = '(?:\\s|<[^>]*>)+';
  const tok = (t) => (/[A-Za-z]/.test(t) ? `(?:<say-as[^>]*>)?${t}(?:</say-as>)?` : t.replace('.', '\\.'));
  for (const [, num, den] of latex.matchAll(ROOT_FRACTION)) {
    const said = new RegExp(`(제곱근|루트)(${GAP})(${tok(den)}${GAP}분의${GAP}${tok(num)})(?![\\d.])`, 'g');
    said.lastIndex = from;
    const m = said.exec(out);
    if (!m) continue;
    const put = `${m[1]}${m[2]}괄호 열고 ${m[3]} 괄호 닫고`;
    out = out.slice(0, m.index) + put + out.slice(m.index + m[0].length);
    from = m.index + put.length;
  }
  return out;
}

/* ------------------------- figures and their relations ------------------- */

// SRE puts the relation word between the two figures, in the order of the
// symbols: "삼각형 A B C 닮음이다 삼각형 D E F 이고 …" for △ABC∽△DEF 이고. Korean
// says the relation last, and the sentence then goes on from it (reported as
// phrased wrong, 2026-11-25): "삼각형 A B C 와 삼각형 D E F 는 닮음 이고 …". The
// same for ≡, and for ⊥ and ∥ between two figures. One relation per span;
// a span with a comma or an equation in it is left as it was.
const RELATION = { 닮음이다: '닮음', 합동이다: '합동', 수직이다: '수직', 평행하다: '평행' };
const RELATION_WORD = '닮음이다|합동이다|수직이다|평행하다';
const GAP = '(?:\\s|<break\\b[^>]*\\/>)+';
const BETWEEN_FIGURES = new RegExp(`^(\\s*)(\\S[\\s\\S]*?)${GAP}(${RELATION_WORD})${GAP}(\\S[\\s\\S]*?)(\\s*)$`);
const NOT_ONE_STATEMENT = new RegExp(`${RELATION_WORD}|,|(?:^|\\s)(?:는|은|같다)(?:\\s|$)`);
function relationLast(speech) {
  const m = speech.match(BETWEEN_FIGURES);
  if (!m || NOT_ONE_STATEMENT.test(m[2]) || NOT_ONE_STATEMENT.test(m[4])) return speech;
  const [, lead, a, rel, b, tail] = m;
  return `${lead}${a} ${endsWithJong(a) ? '과' : '와'} ${b} ${endsWithJong(b) ? '은' : '는'} ${RELATION[rel]}${tail}`;
}

// A figure is named by its vertices, and SRE takes F, G and H for functions:
// △FGH was "삼각형 F 의 G H" and ∠FGH "각 F 의 G H" (found 2026-11-25). Between
// two capital letters that 의 is never a power's ("A 의 n 제곱" has the 제곱).
// And \square before vertices is a quadrilateral, not the blank 네모.
const CAP = '(?:<say-as interpret-as="characters">)?[A-Z](?:</say-as>)?';
// In SSML SRE pauses after that 의 ("F 의 <break/> G H"), so the gaps let a
// pause through: without that the audio still said "삼각형 F 의 G H" and "네모 F
// 의 G 의 H I" while the text was right (found in the 2026-12 review). The pause
// goes with the 의: a name is said in one run.
const UI_BETWEEN_CAPITALS = new RegExp(`(${CAP})${GAP}의${GAP}(?=(${CAP})(?!\\s+(?:세|네)?제곱))`, 'g');
const BLANK_BEFORE_VERTICES = new RegExp(`네모(?=${GAP}${CAP}${GAP}(?:의${GAP})?${CAP}${GAP}(?:의${GAP})?${CAP})`, 'g');
// A function written with its brackets, P(A) or F(X), is not a figure: there
// the 의 is SRE's "f 의 x" and stays ("P 의 A" in the formal reading; it was "P
// A" until the 2026-12 review). The speech is the same for FG and F(G), so the
// brackets are looked for in the span's LaTeX.
const letterOf = (cap) => cap.replace(/<[^>]*>/g, '');
const figureNames = (speech, latex = '') => speech.replace(BLANK_BEFORE_VERTICES, '사각형')
  .replace(UI_BETWEEN_CAPITALS, (m, a, b) =>
    (new RegExp(`${letterOf(a)}\\s*(?:\\\\left\\s*)?\\(\\s*${letterOf(b)}`).test(latex) ? m : `${a} `));

/** One span's finished speech (plain, or SSML without its envelope), and the
 * span's LaTeX when the caller has it. */
const figures = (speech, latex) => relationLast(figureNames(speech, latex));

const ROW_ORDINAL = ['첫째', '둘째', '셋째', '넷째', '다섯째'];

function fixMisreads(speech) {
  return speech
    .replace(/흰색 정사각형/g, '네모')
    .replace(/흰색 상향 삼각형/g, '삼각형')   // Unicode character name leaking
    .replace(/역 물결표/g, '닮음이다')         // ∽ (see note); a plain 물결표 is \tilde
    .replace(/코싸인/g, '코사인')              // textbook spelling (#20)
    .replace(/싸인/g, '사인')
    .replace(UNIT_POWER, '$2$1')
    // "(6+a)cm²": a unit after a closing bracket is not a factor (2026-12-16)
    .replace(/(괄호 닫고) 곱하기 (?=(?:세제곱|제곱)?(?:센티미터|밀리미터|킬로미터|미터|킬로그램|그램|밀리리터|리터)(?![가-힣]))/g, '$1 ')
    // (a^3)^3 comes out "a 세제곱 세제곱", which is also how a^(3^3) would sound
    .replace(/(제곱) (?=(?:세|네)?제곱(?![가-힣]))/g, '$1 의 ')
    // \langle a, b \rangle, a pair in angle brackets
    .replace(/구부러진 대괄호/g, '꺾쇠괄호')
    // (A∪B)ᶜ: SRE puts a 곱하기 between the bracket and complementLatex's words
    .replace(/곱하기((?:\s|<[^>]*>)+)의 여집합/g, '$1의 여집합')
    .replace(/(^|\s)콜론(?=\s|$)/g, '$1대')    // also a ':' rendered on its own
    // 은/는 after a Hangul word. SRE gets it right from a digit or a letter,
    // but after a symbol it speaks as a word (° → 도) it repeats whichever
    // particle it used LAST, in an earlier formula: "30 도 는 x" alone, "30 도
    // 은 x" once any "… 은 …" has been read (measured 2026-11-11).
    .replace(/([가-힣])((?:\s|<[^>]*>)+)(?:은|는)(?=\s|$)/g,
             (_m, syl, gap) => `${syl}${gap}${hasJong(syl) ? '은' : '는'}`)
    // A brace over several rows (연립방정식, a piecewise function) comes out as
    // "총 케이스 수 2 케이스 1: … 케이스 2: …"; say 첫째, … 둘째, … instead.
    .replace(/총 케이스 수 \d+\s*(?:<break[^>]*\/>\s*)?/g, '')
    .replace(/케이스 (\d+):/g, (_, n) => `${ROW_ORDINAL[n - 1] ?? `${n}번째`},`);
}

/**
 * Best-effort reading for LaTeX temml cannot parse (broken OCR output).
 * Keeps the human-readable content (\text bodies, numbers, operators) and
 * drops commands/braces — NEVER let a ParseError message reach the speech.
 */
const SALVAGE_KO = {
  pm: '플러스 마이너스', sqrt: '루트', times: '곱하기', div: '나누기',
  cdot: '곱하기', frac: '분수', pi: '파이', infty: '무한대',
  sin: '사인', cos: '코사인', tan: '탄젠트', leq: '작거나 같다', geq: '크거나 같다',
};

function salvage(latex) {
  return latex
    .replace(/\\text\s*\{([^{}]*)\}/g, ' $1 ')
    .replace(/\\([a-zA-Z]+)\*?/g, (m, c) => (SALVAGE_KO[c] ? ` ${SALVAGE_KO[c]} ` : ' '))
    .replace(/[\\{}$~&^_]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

/** True when SRE said nothing. In SSML mode its answer is never an empty
 * string, the <speak><prosody> envelope is always there: so the words are
 * looked for, not the string. Without this "$\quad$" was a placeholder and
 * a --strict failure in the plain pass and silently nothing in the SSML one. */
const saysNothing = (speech) => !speech.replace(/<[^>]*>/g, '').trim();

/** Split text into alternating prose / math-span parts, keeping order.
 * \text{..} bodies are masked first so a genuine math span whose only Hangul
 * lives in \text arguments (normalize.py preserves those) still matches SPAN's
 * no-Hangul rule, then restored so temml/SRE see the real content. */
function splitSpans(text) {
  const bodies = [];
  const masked = text.replace(/\\text\s*\{([^{}]*)\}/g, (_, b) => {
    bodies.push(b);
    return `\\text{\x00${bodies.length - 1}\x00}`;
  });
  const unmask = (s) => s.replace(/\x00(\d+)\x00/g, (_, i) => bodies[+i]);
  const parts = []; // {prose} | {latex}
  let last = 0;
  for (const m of masked.matchAll(SPAN)) {
    if (m.index > last) parts.push({ prose: unmask(masked.slice(last, m.index)) });
    const raw = m[0];
    const latex = raw.startsWith('$$') ? raw.slice(2, -2) : raw.slice(1, -1);
    // an empty "$ $" (stray-dollar pairing) is not math — keep it out of the
    // pipeline entirely or it would stitch as "[지원되지 않는 수식: ]"
    if (latex.trim()) parts.push({ latex: unmask(latex.trim()) });
    else parts.push({ prose: ' ' });
    last = m.index + raw.length;
  }
  if (last < masked.length) parts.push({ prose: unmask(masked.slice(last)) });
  return parts;
}

async function main() {
  const { files, combos, ssml: ssmlFlag, both, voice, altVoice, write, strict, casual } =
    parseArgs(process.argv.slice(2));
  // --casual (casual.js): simplified LaTeX in, shortened phrases out
  const spoken = casual ? casualSpeech : (s) => s;
  const modes = both ? [false, true] : [ssmlFlag];   // false = plain, true = SSML
  if (write) fs.mkdirSync(write, { recursive: true });
  const writeStitched = (file, content, ssml) => {
    if (!write) return;
    const base = path.basename(file).replace(/\.norm\.md$/, '');
    const dest = path.join(write, `${base}.stitched.${ssml ? 'ssml' : 'txt'}`);
    fs.writeFileSync(dest, content + '\n');
    console.log(`  -> wrote ${dest}`);
  };

  // Collect unique latex spans across all files first, then run combo-outer so
  // the (global) engine is set up once per combo instead of once per span.
  const docs = files.map((file) => {
    const text = fs.readFileSync(file, 'utf8').trim();
    const parts = splitSpans(text);
    for (const part of parts) {
      if (part.latex === undefined) continue;
      part.latex = bracketRadicands(nestedSpecials(plainRelations(similarLatex(complementLatex(part.latex)))));
      if (casual) part.latex = casualLatex(part.latex);
    }
    return { file, parts };
  });

  // Everything needing speech: each span whole, plus (SSML mode) its radical
  // segments — the whole span stays registered as the fallback if a segment
  // fails to convert.
  const wanted = new Set();
  for (const doc of docs) {
    for (const part of doc.parts) {
      if (part.latex === undefined) continue;
      wanted.add(part.latex);
      for (const ssml of modes) {
        for (const seg of splitSpecials(part.latex, ssml)) {
          if (seg.text === undefined) wanted.add(seg.root ?? seg.den ?? seg.latex);
        }
      }
    }
  }

  const mathml = new Map(); // latex -> {mathml} | {error}
  for (const latex of wanted) {
    try {
      // throwOnError so broken LaTeX lands in the catch; belt-and-suspenders
      // <merror> check in case temml still renders an inline error message
      // (SRE would read it aloud: "백슬래시 ParseError 콜론 ...").
      const xml = temml.renderToString(latex, { xml: true, throwOnError: true });
      if (xml.includes('<merror')) throw new Error('temml emitted <merror>');
      mathml.set(latex, { mathml: xml });
    } catch (err) {
      mathml.set(latex, { error: String(err) });
    }
  }

  // Failure accounting (issue #11): a span that stitched as salvage or a
  // placeholder used to be one console line scrolling past while the run
  // still finished "successfully". Count per doc, summarize, and let
  // --strict turn any failure into a non-zero exit for wrapper scripts.
  const totals = { salvaged: 0, unsupported: 0, badXml: 0 };

  for (const ssml of modes) {
    // speech.get(latex).get('domain/style') -> string | {error}
    const speech = new Map([...mathml.keys()].map((l) => [l, new Map()]));
    for (const { domain, style } of combos) {
      await sre.setupEngine({
        locale: 'ko', domain, style, modality: 'speech', markup: ssml ? 'ssml' : 'none',
      });
      await sre.engineReady();
      for (const [latex, conv] of mathml) {
        const key = `${domain}/${style}`;
        if (conv.error) {
          speech.get(latex).set(key, { error: `MathML conversion failed: ${conv.error}` });
          continue;
        }
        try {
          // the \text words are put back together first: the 은/는 fix in
          // fixMisreads takes a 는 standing alone for a particle, and "남 는"
          // (남는, said a syllable at a time) came out "남 은"
          speech.get(latex).set(key, keepRootFractionBrackets(latex, keepFractionBrackets(latex, fixMisreads(joinTextWords(latex, sre.toSpeech(conv.mathml))))));
        } catch (err) {
          speech.get(latex).set(key, { error: String(err) });
        }
      }
    }

    // The stitched view uses the FIRST combo's speech.
    const stitchKey = `${combos[0].domain}/${combos[0].style}`;

    for (const doc of docs) {
      console.log();
      console.log(HR);
      console.log(doc.file);
      console.log(HR);

      const seen = new Set();
      for (const part of doc.parts) {
        if (part.latex === undefined || seen.has(part.latex)) continue;
        seen.add(part.latex);
        console.log(`  $${part.latex}$`);
        for (const [key, out] of speech.get(part.latex)) {
          const tag = key.padEnd(22);
          if (typeof out === 'string') {
            const flag = saysNothing(out) ? '  << EMPTY OUTPUT' : '';
            console.log(`    ${tag} ${out}${flag}`);
          } else {
            console.log(`    ${tag} !! ${out.error}`);
          }
        }
      }

      // Render one span for the stitched view, recording how it went:
      // ok (real speech) / salvaged (best-effort words) / unsupported (placeholder).
      const stats = { spans: 0, ok: 0, salvaged: 0, unsupported: 0, badXml: 0 };
      const renderSpan = (latex, escape) => {
        stats.spans++;
        // Segment path: repeating decimals speak as ready-made Korean text in
        // BOTH modes (reading C, decided — see the #17 note above); a complex
        // radicand switches to the alternate-gender voice (SSML only). Any
        // segment without clean speech falls back to the whole-span path.
        const segs = splitSpecials(latex, ssml);
        if (segs.some((s) => s.text !== undefined || s.root !== undefined || s.den !== undefined)) {
          const rendered = [];
          for (const [si, seg] of segs.entries()) {
            if (seg.text !== undefined) {
              // a particle put in by relationsBetweenPieces follows the 받침 of
              // what has been said so far
              const josa = seg.josa ? `${seg.josa[endsWithJong(rendered.join('')) ? 0 : 1]} ` : '';
              rendered.push(seg.frac ? ` ${seg.text} ${NUM_PAUSE} ` : ` ${josa}${escape(seg.text)} `);
              continue;
            }
            let segOut = speech.get(seg.root ?? seg.den ?? seg.latex)?.get(stitchKey);
            if (typeof segOut !== 'string' || saysNothing(segOut)) {
              rendered.length = 0;
              break;
            }
            // A trailing fragment like "+1" is rendered on its own, so SRE reads
            // its leading sign as UNARY — "루트 a 더하기 b 플러스 1" for
            // \sqrt{a+b}+1. Continuing an expression, it is binary; at the
            // start, after a chain's comma or after '=' it is still a sign.
            if (seg.latex !== undefined && /^\s*[+-]/.test(seg.latex) && endsOnOperand(segs[si - 1])) {
              segOut = segOut.replace(/^((?:\s|<[^>]*>)*)플러스/, '$1더하기')
                             .replace(/^((?:\s|<[^>]*>)*)마이너스/, '$1빼기');
            }
            // SRE picks the copula 는/은 for '=' from the fragment alone, so a
            // reordering split can leave it disagreeing with what now precedes
            // it ("...의 절댓값 는 5"). Re-pick it from the real 받침.
            if (rendered.length) {
              const jong = endsWithJong(rendered.join(''));
              if (jong !== null) {
                segOut = segOut.replace(/^((?:\s|<[^>]*>)*)(?:는|은)(?=\s)/,
                                        (_m, pre) => pre + (jong ? '은' : '는'));
              }
            }
            // \x01/\x02 mark the alt-voice region; Azure forbids a <voice>
            // inside a <voice>, so the envelope assembly turns the markers
            // into SIBLING voice elements instead of nesting them.
            // a long numerator is one run: SRE's own pauses inside it go
            const inner = seg.inNum ? ssmlInner(segOut).replace(/\s*<break\b[^>]*\/>/g, '') : ssml && ssmlInner(segOut);
            const numEnd = seg.numEnd && si + 1 < segs.length ? ` ${NUM_END_PAUSE} ` : '';
            rendered.push(seg.root !== undefined
              ? ` 루트 \x01${inner}\x02 ${numEnd}`
              : seg.den !== undefined ? (seg.long
                ? ` ${rendered.length ? DEN_START_PAUSE : ''} ${pauseDenominator(inner)} ${DEN_END_PAUSE} ` : ` ${inner} `)
              : seg.inNum ? ` ${inner} ${numEnd}`
              : ssml ? ` ${inner} ` : ` ${segOut.trim()} `);
          }
          if (rendered.length) {
            stats.ok++;
            // a 곱하기 put in by splitAbs is a real product: casual must keep it
            const keepTimes = /\\(?:times|cdot)/.test(latex) || segs.some((s) => s.text === '곱하기');
            return spoken(rendered.join(''), { keepTimes });
          }
        }
        const out = speech.get(latex).get(stitchKey);
        if (typeof out === 'string' && !saysNothing(out)) {
          stats.ok++;
          return spoken(ssml ? ` ${ssmlInner(out)} ` : ` ${out.trim()} `,
                        { keepTimes: /\\(?:times|cdot)/.test(latex) });
        }
        const saved = salvage(latex);
        if (saved) {
          stats.salvaged++;
          return ` ${escape(saved)} `;
        }
        stats.unsupported++;
        return ` [지원되지 않는 수식: ${escape(latex)}] `;
      };

      console.log(hr);
      if (ssml) {
        console.log(`STITCHED SSML (${stitchKey}, Azure envelope, voice=${voice}):`);
        console.log(hr);
        const pieces = doc.parts.map((part) => ({
          math: part.latex !== undefined,
          text: part.latex === undefined ? escapeXml(part.prose) : spellNumbers(keepRootTwo(slowTwo(slowRepeat(slowLetterDenominator(degreeWithNumber(copulaWithItsWord(closeBracketsTight(slowPowers(pauseBeforePoweredLetter(figures(renderSpan(part.latex, escapeXml), part.latex))))))))))),
        }));
        const joined = pieces
          .map((piece, at) => (piece.math && at && !pieces[at - 1].math ? pauseBeforeY(pieces[at - 1].text, piece.text) : piece.text))
          .join('')
          .replace(/ +/g, ' ')
          .trim();
        // math speech included: a label inside a span ("… ⋯ ㉠") is as silent
        const body = speakMarks(speakProblemLabels(pauseBeforeLastLetter(joined)))
          .replace(CHOICE_VALUE, (_m, lead, n) => lead + sinoKorean(n))
          // alt-voice markers -> sibling <voice> elements (nesting is rejected
          // by Azure: "[voice] should not contain [voice]")
          .replaceAll('\x01', `</voice><voice name="${altVoice}">`)
          .replaceAll('\x02', `</voice><voice name="${voice}">`);
        // drop empty runs, but not the only one: an empty file is still a
        // <speak> with a <voice> in it, which is what Azure accepts
        const enveloped = AZURE_SSML(voice, body);
        const runs = enveloped.replace(/<voice name="[^"]*">\s*<\/voice>/g, '');
        const doc_ssml = slowDown(runs.includes('<voice') ? runs : enveloped);
        console.log(doc_ssml);
        const xmlErr = checkWellFormed(doc_ssml);
        if (xmlErr) {
          stats.badXml++;
          console.error(`  !! SSML NOT WELL-FORMED (${xmlErr}) — not writing this file`);
        } else {
          writeStitched(doc.file, doc_ssml, ssml);
        }
      } else {
        console.log(`STITCHED (${stitchKey}) — what a TTS voice would read:`);
        console.log(hr);
        const stitched = doc.parts
          .map((part) =>
            part.latex === undefined ? part.prose : figures(renderSpan(part.latex, (s) => s), part.latex)
          )
          .join('')
          .replace(/ +/g, ' ')
          .trim();
        console.log(stitched);
        writeStitched(doc.file, stitched, ssml);
      }

      // Same shape as stage 1's eval summary: one scannable line per doc.
      const flags = [
        stats.salvaged && `salvaged: ${stats.salvaged}`,
        stats.unsupported && `UNSUPPORTED (placeholder in output): ${stats.unsupported}`,
        stats.badXml && 'SSML MALFORMED',
      ].filter(Boolean);
      console.log(`${both && ssml ? '(ssml) ' : ''}SUMMARY: ${stats.spans} span(s), ok: ${stats.ok}` +
        (flags.length ? `   ${flags.join('   ')}` : ''));
      for (const k of Object.keys(totals)) totals[k] += stats[k];
    }
  }

  const failures = totals.salvaged + totals.unsupported + totals.badXml;
  if (failures) {
    console.error(`\n${failures} span(s)/doc(s) FAILED across ${docs.length} file(s) ` +
      `(salvaged: ${totals.salvaged}, unsupported: ${totals.unsupported}, malformed SSML: ${totals.badXml}).`);
    if (strict) process.exitCode = 2;
    else console.error('(exit 0 without --strict; pass --strict to fail the run on this)');
  }
}

module.exports = { SPAN, checkWellFormed, splitRadicals, splitRepeating, splitSegments,
                   splitFences, splitChains, splitAbs, splitSpecials, endsWithJong,
                   fixMisreads, joinTextWords, plainRelations, saysNothing, nestedSpecials, speakProblemLabels, capRate, slowDown, VOICE_CHANGE, figures, copulaWithItsWord, pauseBeforeY, degreeWithNumber, pauseBeforeLastLetter, slowPowers, pauseBeforePoweredLetter, closeBracketsTight, slowLetterDenominator, slowRepeat, slowTwo, keepRootTwo, keepFractionBrackets, splitFractions, pauseDenominator, speakMarks, sinoKorean, spellNumbers, bracketRadicands, complementLatex };

if (require.main === module) {
  main().catch((err) => {
    // The whole error first, for a person reading the log; then one line that
    // says what went wrong. It has to be the LAST line: backend/job.py reports
    // the last line of stderr as the reason, and that used to be the "}" that
    // closes Node's dump of the error object.
    console.error('FATAL:', err);
    console.error(`speak.js failed: ${String(err?.message ?? err).split('\n')[0]}`);
    process.exit(1);
  });
}
