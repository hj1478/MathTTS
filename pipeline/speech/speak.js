'use strict';

const fs = require('fs');
const path = require('path');
const sre = require('speech-rule-engine');
const temml = require('temml');
const { casualLatex, casualSpeech } = require('./casual');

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
  altVoice ??= voice.includes('InJoon') ? 'ko-KR-SunHiNeural' : 'ko-KR-InJoonNeural';
  return { files, combos, ssml, both, voice, altVoice, write, strict, casual };
}

const escapeXml = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

// SRE writes interpret-as="character", which Azure does not document; Azure's value is "characters".
function ssmlInner(s) {
  const pros = s.match(/<prosody[^>]*>([\s\S]*)<\/prosody>/);
  const inner = pros ? pros[1] : (s.match(/<speak[^>]*>([\s\S]*)<\/speak>/) ?? [, s])[1];
  return capRate(inner).replace(/interpret-as="character"/g, 'interpret-as="characters"').trim();
}

// SRE's clearspeak wraps an implied product ("3x", "ab") in <prosody rate="+25%">; the Azure voice rushes it.
function capRate(s) {
  const kept = [];
  return s.replace(/<prosody\b([^>]*)>|<\/prosody>/g, (tag, attrs) => {
    if (attrs === undefined) return kept.pop() === false ? '' : tag;
    const faster = /\brate="(\+(?!0+(\.0+)?%)[\d.]+%|x?-?fast)"/.test(attrs);
    // SRE's clearspeak raises the pitch 30% on capital letters ("삼각형 A B C").
    const drop = faster || /\bpitch=/.test(attrs);
    kept.push(!drop);
    return drop ? '' : tag;
  });
}

// The Azure voice passes over ① ⑴ ㉠ ㈎ ⓐ and the blanks ○ □ "( )" "___" in silence.
const JAMO_KO = ['기역', '니은', '디귿', '리을', '미음', '비읍', '시옷', '이응', '지읒', '치읓', '키읔', '티읕', '피읖', '히읗'];
const GANA_KO = [...'가나다라마바사아자차카타파하'];
// Azure reads a digit before 번 as a count ("2번" is "두 번", twice), so the number is spelled out.
const SINO_KO = ['일', '이', '삼', '사', '오', '육', '칠', '팔', '구', '십', '십일', '십이', '십삼',
  '십사', '십오', '십육', '십칠', '십팔', '십구', '이십'];
const SILENT_MARK = new RegExp([
  '[\\u2460-\\u2473]',
  '[\\u2474-\\u2487]',
  '[\\u3260-\\u327b]',
  '[\\u3200-\\u321b]',
  '[\\u24d0-\\u24e9]',
  '[○◯□]',
  '[㎜㎝㎞㎟㎠㎡㎢㎣㎤㎥㎦㎎㎏㎖㎗ℓ㎘℃]',
  '\\(\\s+\\)|_{3,}',
].join('|'), 'g');

// Given a digit, the Azure voice picks 하나/둘 or 일/이 by the word after it ("4 마이너스" is "네 마이너스").
const digitsKo = (d) => [...d].map((c) => DIGIT_KO[c]).join(' ');

function sinoKorean(num) {
  const [int, frac] = num.replace(/,/g, '').split('.');
  const whole = (int.length > 1 && int[0] === '0') || int.length > 16
    ? digitsKo(int)
    : numberKo(int);
  return frac === undefined ? whole : `${whole} 점 ${digitsKo(frac)}`;
}

const COUNTER = '(?!\\s*(?:개|명|마리|권|장|자루|송이|그루|켤레|살|배|가지|시간|시)(?![가-힣]))';
const NUMBER_OR_TAG = new RegExp(
  `<[^>]*>|\\d+(?:,\\d{3})+(?:\\.\\d+)?(?![가-힣\\d])${COUNTER}|\\d+(?:\\.\\d+)?(?![가-힣\\d.])${COUNTER}`, 'g');
const spellNumbers = (s) => s.replace(NUMBER_OR_TAG, (m) => (m[0] === '<' ? m : sinoKorean(m)));

const CHOICE_VALUE = /(<sub alias="[^"]*">[\u2460-\u2473]<\/sub><break time="250ms"\/>[ \t]*)(\d+(?:\.\d+)?)(?=[ \t]*(?:<|\n|$))/g;

// The Azure voice skips ㎖ and reads ㎠ and ㎤ in English ("스퀘어 센티미터", "큐빅센티미터").
const UNIT_KO = {
  '㎜': '밀리미터', '㎝': '센티미터', '㎞': '킬로미터', '㎟': '제곱밀리미터', '㎠': '제곱센티미터',
  '㎡': '제곱미터', '㎢': '제곱킬로미터', '㎣': '세제곱밀리미터', '㎤': '세제곱센티미터',
  '㎥': '세제곱미터', '㎦': '세제곱킬로미터', '㎎': '밀리그램', '㎏': '킬로그램', '㎖': '밀리리터',
  '㎗': '데시리터', 'ℓ': '리터', '㎘': '킬로리터', '℃': '도씨',
};

// Azure reads "10번" as "열 번" (ten times), so the number in the alias is spelled out.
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

// Azure allows <prosody> only inside a <voice>, so each <voice> run gets its own.
const MAX_RATE = '-15%';
const slowDown = (ssml) => ssml
  .replace(/<voice name="[^"]*">/g, (v) => `${v}<prosody rate="${MAX_RATE}">`)
  .replace(/<\/voice>/g, '</prosody></voice>');

// Before a pause the Azure voice does not release the ㅂ of 제곱 (it sounds like "제고"), so it is slowed instead.
const POWER = /(?<![가-힣])((?:세|네)?제곱)(?![가-힣])(?:\s*<break time="(?:[1-9]\d?|[12]\d\d|300)ms"\/>)*/g;
const slowPowers = (span) => span.replace(POWER, '<prosody rate="-15%">$1</prosody>');

// The Azure voice runs 의 (said [에]), 는 or 은 into a 2 after it: "분의 이" sounds like "…에이", the letter a.
const TWO_AFTER_UI = /((?<![가-힣])(?:분의|의|는|은)\s+)(2(?:\.\d+)?)(?![\d,])/g;
const slowTwo = (span) => span.replace(TWO_AFTER_UI, '$1<prosody rate="-25%">$2</prosody>');

// The Azure voice says the word before a pause quieter; SRE's clearspeak pauses before "괄호 닫고".
const PAUSE_BEFORE_CLOSE = /(?:\s*<break\b[^>]*\/>)+(\s*(?:중|대)?괄호 닫고)/g;
const closeBracketsTight = (span) => span.replace(PAUSE_BEFORE_CLOSE, '$1');

const LETTER = '<say-as interpret-as="characters">[A-Za-z]</say-as>';
const POWERED_LETTER = new RegExp(`(${LETTER})(\\s+)(?=${LETTER}\\s+(?:(?:세|네)?제곱(?![가-힣])|의\\s))`, 'g');
const pauseBeforePoweredLetter = (span) => span.replace(POWERED_LETTER, '$1 <break time="120ms"/>$2');

// The Azure voice says a one-letter denominator too briefly to be heard ("b 분의").
const LETTER_DENOMINATOR = new RegExp(`(?<!(?:\\d|</say-as>)\\s{1,3})(${LETTER})(?=\\s+분의(?![가-힣]))`, 'g');
// After a pause the Azure voice starts the letter cold, and b is heard as "d".
const PAUSE_BEFORE_SLOWED_LETTER = new RegExp(`(?:\\s*<break\\b[^>]*\\/>)+(\\s*<prosody rate="-25%">${LETTER}</prosody>\\s+분의)`, 'g');
const slowLetterDenominator = (span) => span
  .replace(LETTER_DENOMINATOR, '<prosody rate="-25%">$1</prosody>')
  .replace(PAUSE_BEFORE_SLOWED_LETTER, '$1');

// The Azure voice slurs a letter before a comma into the word in front of it ("길이가 r,").
const LETTER_BEFORE_COMMA = new RegExp(`([가-힣])(\\s+)(${LETTER})(?=\\s*,)`, 'g');
const pauseBeforeLastLetter = (body) => body.replace(LETTER_BEFORE_COMMA, '$1 <break time="120ms"/>$2$3');

// SRE's clearspeak pauses between an angle and its 도 after a function with a power ("사인 제곱 60 ‖ 도").
const PAUSE_BEFORE_DEGREE = /(\d)(?:\s*<break\b[^>]*\/>)+(\s*도(?![가-힣]))/g;
const degreeWithNumber = (span) => span.replace(PAUSE_BEFORE_DEGREE, '$1$2');

// SRE's clearspeak pauses before the 는/은 it says for "=" after a fraction, a root or "2x" ("3 분의 y ‖ 는 2").
const PAUSE_BEFORE_COPULA = /(?:\s*<break\b[^>]*\/>)+(\s*(?:는|은)(?=\s))/g;
const copulaWithItsWord = (span) => span.replace(PAUSE_BEFORE_COPULA, '$1');

// After a syllable with no 받침 the Azure voice swallows the glide of 와이: "수 y" is heard as "수아이".
const OPENS_WITH_Y = /^\s*<say-as interpret-as="characters">[yY]<\/say-as>/;
function pauseBeforeY(proseBefore, span) {
  const last = proseBefore.trimEnd().slice(-1);
  return OPENS_WITH_Y.test(span) && /[가-힣]/.test(last) && !hasJong(last) ? ` <break time="120ms"/>${span}` : span;
}

// The Azure voice rushes two identical syllables in a row ("사 사"); a pause between them quiets the second.
const ONE_DIGIT_REPEAT = /(?<![가-힣])([영일이삼사오육칠팔구]) \1(?= 반복(?![가-힣]))/g;
const slowRepeat = (span) => span.replace(ONE_DIGIT_REPEAT, '<prosody rate="-40%">$1 $1</prosody>');

// Before a pause the Azure voice runs "루트 이" together and the 2 is lost: it sounds like "루트의".
const ROOT_TWO = /(루트)(\s+)(?=2(?![\d.,])\s*<break\b)/g;
const keepRootTwo = (span) => span.replace(ROOT_TWO, '$1 <break time="120ms"/>$2');

const DIGIT_KO = { 0: '영', 1: '일', 2: '이', 3: '삼', 4: '사',
                   5: '오', 6: '육', 7: '칠', 8: '팔', 9: '구' };
const wordsKo = (digits) => [...digits].map((d) => DIGIT_KO[d]).join('');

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
      out += (d === '1' && place ? '' : DIGIT_KO[d]) + place;
    });
    if (!out) return '';
    return (out === '일' && unit === '만' && gi === 0 ? '' : out) + unit;
  }).join('');
}

const REPDEC = /(\d+)\.((?:\d|\\dot\{\d\})*\\dot\{\d\}(?:\d|\\dot\{\d\})*|\d*\\overline\{\d+\})/g;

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
    if (last !== toks.length - 1) return null;
    pre = toks.slice(0, first).map((t) => t.d).join('');
    rep = toks.slice(first).map((t) => t.d).join('');
  }
  const r = wordsKo(rep);
  return `${numberKo(intPart)} 점${pre ? ` ${wordsKo(pre)}` : ''} ${r} ${r} 반복`;
}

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

// SRE's clearspeak names the mark, not the figure: \overline{AB} is "A B 윗줄" and \widehat{AB} "A B 곡절 악센트".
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

const insideBraces = (latex, at) => {
  let depth = 0;
  for (let i = 0; i < at; i++) {
    if (latex[i] === '\\') i++;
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

// temml takes "3,4" with no space for one number; SRE's clearspeak drops its brackets: "(3,4)" is "3 콤마 4".
const TUPLE = /([([])\s*(-?\d+(?:\.\d+)?(?:\s*,\s*-?\d+(?:\.\d+)?)+)\s*([)\]])/g;
const FENCE = { '(': ['괄호 열고', '괄호 닫고'], '[': ['대괄호 열고', '대괄호 닫고'] };
const MATCHING = { '(': ')', '[': ']' };
// SRE's clearspeak drops square brackets around a single number or letter: [x] is "x" and [-1.2] "마이너스 1.2".
const LONE_BRACKET = /(?<!\\sqrt\s*)\[\s*(-?)\s*(\d+(?:\.\d+)?|[A-Za-z])\s*\]/g;

// SRE's clearspeak reads \perp between letters with no particles, "l 수직이다 m"; \parallel is "l 은 m 과 평행하다".
const BATCHIM = new Set(['l', 'm', 'n', 'r']);
const PERP = /([A-Za-z])\s*\\perp\s*([A-Za-z])(?![A-Za-z])/g;
const hasBatchim = (w) => BATCHIM.has(w[w.length - 1].toLowerCase());

const lastHangul = (s) => {
  const m = s.replace(/<[^>]*>/g, '').match(/[가-힣](?=[^가-힣]*$)/);
  return m ? m[0] : '';
};
const hasJong = (ch) => (ch.charCodeAt(0) - 0xac00) % 28 !== 0;

function endsWithJong(s) {
  const t = s.replace(/<[^>]*>|[\x01\x02]/g, ' ').trimEnd();
  const c = t[t.length - 1] ?? '';
  if (/[0-9]/.test(c)) return '013678'.includes(c);
  if (/[A-Za-z]/.test(c)) return BATCHIM.has(c.toLowerCase());
  if (/[가-힣]/.test(c)) return hasJong(c);
  const h = lastHangul(t);
  return h ? hasJong(h) : null;
}

// SRE reads a chain of relations with no particles: "p \leq k < q" is "p 작거나 같다 k 작다 q".
const RELS = String.raw`\\(?:leq|geq|le|ge|lt|gt)(?![A-Za-z])|<|>`;
const BRACED = String.raw`\{(?:[^{}]|\{[^{}]*\})*\}`;
const ATOM = String.raw`(?:\\frac(?:${BRACED}${BRACED}|\d\d)|\\sqrt(?:\[[^\]]*\])?${BRACED}`
  + String.raw`|\\(?:pi|alpha|beta|theta|infty)(?![A-Za-z])|\|[^|<>=]+\||[A-Za-z0-9.]+)`;
const TERM = String.raw`-?${ATOM}(?:\^\{?[A-Za-z0-9]+\}?)?`;
const CHAIN = new RegExp(
  String.raw`(?<![A-Za-z0-9.^_{\\])` + `${TERM}(?:\\s*(?:${RELS})\\s*${TERM}){2,}`, 'g');
const CHAIN_TOKEN = new RegExp(`${RELS}|${TERM}`, 'g');

const REL_AT = new RegExp(RELS, 'y');
const NOT_ONE_CHAIN = /[;=|]|\\(?:text|quad|qquad|begin|left|right|mid|neq|ne|approx|to|sim|equiv)(?![A-Za-z])/;

function wholeChain(latex) {
  if (NOT_ONE_CHAIN.test(latex)) return null;
  const parts = [];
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
  // The OCR runs two answers together: in "c \leq 3 4-2 \leq d" the "3 4-2" is not one operand.
  if (parts.some((t) => /\d\s+\d/.test(t))) return null;
  const segs = [];
  for (let i = 0; i + 2 < parts.length; i += 2) {
    if (i) segs.push({ text: ',' });
    segs.push({ latex: `${parts[i]} ${parts[i + 1]} ${parts[i + 2]}` });
  }
  return segs;
}

const CHAIN_MAY_FOLLOW = /(?:^|[,;(\[{]|\\(?:text\{[^{}]*\}|quad|qquad|,|;| ))\s*$/;
const MAY_FOLLOW_CHAIN = /^\s*(?:$|[,;)\]}]|\\(?:text|quad|qquad|,|;| ))/;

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
    const tok = m[0].match(CHAIN_TOKEN);
    if (!tok || tok.length < 5 || tok.length % 2 === 0) continue;
    const before = latex.slice(last, m.index);
    if (before.trim()) segs.push({ latex: before });
    for (let i = 0; i + 2 < tok.length; i += 2) {
      if (i) segs.push({ text: ',' });
      segs.push({ latex: `${tok[i]} ${tok[i + 1]} ${tok[i + 2]}` });
    }
    last = m.index + m[0].length;
  }
  if (!segs.length) return [{ latex }];
  const after = latex.slice(last);
  if (after.trim()) segs.push({ latex: after });
  return segs;
}

// SRE's clearspeak reads |x-2|+3 as "절댓값 x 빼기 2 더하기 3", the same words as |x-2+3|.
const ABS = /\|([^|]+)\|/g;
const SIMPLE_OPERAND = /^\s*-?[A-Za-z0-9.]+\s*$/;
// SRE's clearspeak closes a relation inside the piece it is given: "3 <" before |x-1| is "3 은 보다 작다".
const ENDS_REL = new RegExp(`(?:${RELS})\\s*$`);
const HAS_REL = new RegExp(RELS);
const ENDS_OPERAND = /[A-Za-z0-9.)}]\s*$/;

function splitAbs(latex) {
  const segs = [];
  let last = 0;
  for (const m of latex.matchAll(ABS)) {
    if (SIMPLE_OPERAND.test(m[1])) continue;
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
    if (m.index < last) continue;
    if (m.lone) {
      push(m.index, `대괄호 열고 ${m[1] ? '마이너스 ' : ''}${m[2]} 대괄호 닫고`);
    } else if (m[3] !== undefined) {
      if (m[3] !== MATCHING[m[1]]) continue;
      const [open, close] = FENCE[m[1]];
      const nums = m[2].split(',')
        .map((n) => n.trim().replace(/^-/, '마이너스 '))
        .join(' 콤마 ');
      push(m.index, `${open} ${nums} ${close}`);
    } else {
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

// SRE reads a piece that ends in a sign, "y=-" before |x-1|, as "y 는 빼기".
const SIGN_TAIL = /^(.*?)\s*-\s*$/s;
const SIGN_CONTEXT = /(?:^|[=<>(\[{,]|\\(?:leq|geq|le|ge|lt|gt|neq|ne)(?![A-Za-z]))\s*$/;
const SIGN = { text: '마이너스', sign: true };

function splitSignTails(segs) {
  const out = [];
  segs.forEach((seg, i) => {
    const m = seg.latex !== undefined && i + 1 < segs.length && seg.latex.match(SIGN_TAIL);
    if (m && (m[1].trim() ? SIGN_CONTEXT.test(m[1]) : !endsOnOperand(out[out.length - 1]))) {
      if (m[1].trim()) out.push({ latex: m[1] });
      out.push(SIGN);
    } else {
      out.push(seg);
    }
  });
  return out;
}

function endsOnOperand(prev) {
  if (!prev) return false;
  if (prev.root !== undefined) return true;
  if (prev.text !== undefined) return !(prev.sign || prev.text === ',' || prev.text === '곱하기');
  return !/(?:[=<>(\[{,+\-]|\\(?:leq|geq|le|ge|lt|gt|neq|ne|pm|times|div|cdot)(?![A-Za-z]))\s*$/
    .test(prev.latex);
}

// SRE's clearspeak reads a relation cut off from both sides as "같다" or "크다", and "x>" as "x 는 보다 크다".
const VERB_AFTER = {
  '<': '보다 작다', '\\lt': '보다 작다', '>': '보다 크다', '\\gt': '보다 크다',
  '\\leq': '보다 작거나 같다', '\\le': '보다 작거나 같다',
  '\\geq': '보다 크거나 같다', '\\ge': '보다 크거나 같다',
};
const NOT_EQUAL = { text: '같지 않다', josa: ['과', '와'] };
const ENDS_IN_RELATION = new RegExp(`^(.*?)\\s*(=|\\\\neq?(?![A-Za-z])|${RELS})\\s*$`, 's');
const STARTS_WITH_INEQUALITY = new RegExp(`^\\s*(\\\\neq?(?![A-Za-z])|${RELS})\\s*(.*\\S.*)$`, 's');
const ANOTHER_STATEMENT = new RegExp(`[,;=]|\\\\neq?(?![A-Za-z])|${RELS}`);
const isComma = (seg) => seg.text === ',' || (seg.latex !== undefined && /^\s*,/.test(seg.latex));

function relationsBetweenPieces(segs) {
  const sideEnd = (i) => {
    let end = i + 1;
    while (end < segs.length && !isComma(segs[end])) {
      if (segs[end].latex !== undefined && ANOTHER_STATEMENT.test(segs[end].latex)) return -1;
      end++;
    }
    return end;
  };
  const topic = { text: '', josa: ['은', '는'], sign: true };
  const out = [];
  let verb = null;
  let verbAt = -1;
  let chain = false;
  segs.forEach((seg, i) => {
    if (i === verbAt) { out.push(verb); verb = null; }
    if (isComma(seg)) chain = false;
    const prev = out[out.length - 1];
    const after = prev && !prev.sign && prev.text !== ',';
    const last = i + 1 === segs.length;
    const end = seg.latex !== undefined && !last && seg.latex.match(ENDS_IN_RELATION);
    const start = seg.latex !== undefined && !last && after && seg.latex.match(STARTS_WITH_INEQUALITY);
    let left; let rel; let right;
    if (end && !end[1].trim()) {
      if (after) [, , rel] = end;
    } else if (end && end[2] !== '=' && !ANOTHER_STATEMENT.test(end[1])) {
      [, left, rel] = end;
    } else if (start && !ANOTHER_STATEMENT.test(start[2])) {
      [, rel, right] = start;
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

const VOICE_CHANGE = false;
const radicalSegments = (latex) => (VOICE_CHANGE ? splitRadicals(latex) : [{ latex }]);

const COMPLEX_RADICAND = /[+\-±×÷^]|\\(?:frac|sqrt|pm|times|div|cdot)(?![A-Za-z])/;

const parenBalanced = (s) => {
  let d = 0;
  for (const c of s) {
    if (c === '(') d++;
    else if (c === ')' && --d < 0) return false;
  }
  return d === 0;
};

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
          if (m && parenBalanced(m[1])) inner = m[1];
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

const LONG_TERM = /[+\-±×÷]|\\(?:pm|times|div|cdot)(?![A-Za-z])/;
const BUNUI = { text: '분의', sign: true, frac: true };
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
      // SRE's clearspeak closes a relation inside the piece it is given: "x-1>" alone is "x 빼기 1 은 보다 크다".
      const side = latex.slice(latex.lastIndexOf(',', i) + 1, i);
      if (!HAS_REL.test(side)
          && den && num.inner.trim() && den.inner.trim() && (isLong(den.inner) || isLong(num.inner))) {
        if (plain.trim()) segs.push({ latex: plain });
        plain = '';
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

const OPERATOR_KO = '곱하기|나누기|더하기|빼기|플러스|마이너스';
const BEFORE_OPERATOR = new RegExp(`(\\S)(\\s+)(?=(?:${OPERATOR_KO})(?![가-힣]))`, 'g');
const ENDS_IN_OPERATOR = new RegExp(`(?:^|\\s)(?:${OPERATOR_KO})$`);
const pauseDenominator = (den) => den.replace(BEFORE_OPERATOR,
  (m, last, gap, at) => (last === '>' && /<break\b[^>]*>$/.test(den.slice(0, at + 1))
    || ENDS_IN_OPERATOR.test(den.slice(0, at + 1))
    ? m : `${last} ${DEN_TERM_PAUSE}${gap}`));

function checkWellFormed(xml) {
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

// SRE's clearspeak reads \sim as "물결표", its word for the accent \tilde{x}; \backsim is "역 물결표".
const similarLatex = (latex) => latex.replace(/\\sim(?![A-Za-z])/g, '\\backsim ');

const COMPLEMENT = /(?<![A-Za-z\\])([A-Z])\s*\^\s*(?:\{\s*[Cc]\s*\}|[Cc](?![A-Za-z0-9]))/g;
const SET_COMPLEMENT = /(\((?:[^()]*\\(?:cup|cap)(?![A-Za-z])[^()]*)\))\s*\^\s*(?:\{\s*[Cc]\s*\}|[Cc](?![A-Za-z0-9]))/g;
const complementLatex = (latex) => latex
  .replace(SET_COMPLEMENT, '$1\\text{ 의 여집합}')
  .replace(COMPLEMENT, '$1\\text{ 의 여집합}');

// SRE's clearspeak reads \leqslant with no particles, "x 작거나 같다 3"; \leq is "x 는 3 보다 작거나 같다".
const plainRelations = (latex) => latex.replace(/\\(leq|geq)slant(?![A-Za-z])/g, '\\$1 ');

// SRE's clearspeak says no word at the end of a root: \sqrt{x-a}+5 and \sqrt{x-a+5} are the same words.
function bracketRadicands(latex) {
  let out = '';
  let i = 0;
  while (i < latex.length) {
    if (latex.startsWith('\\sqrt', i) && !/[a-zA-Z]/.test(latex[i + 5] ?? '')) {
      let j = i + 5;
      let index = '';
      while (latex[j] === ' ') j++;
      if (latex[j] === '[') {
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

// SRE says a Hangul word inside \text one syllable at a time: \text{거리} is "거 리".
function joinTextWords(latex, speech) {
  let out = speech;
  for (const m of latex.matchAll(/\\(?:text|mathrm|operatorname)\s*\{([^{}]*)\}/g)) {
    for (const word of m[1].match(/[가-힣]{2,}/g) ?? []) {
      out = out.replace(new RegExp(`(?<![가-힣])${[...word].join('\\s+')}(?![가-힣])`, 'g'), word);
    }
  }
  return out;
}

// SRE's clearspeak drops the brackets around a fraction of 1 to 19 over 1 to 10: (2/3)² is "3 분의 2 제곱".
const BRACKETED_FRACTION = /(?:\\left\s*)?\(\s*\\[dt]?frac\s*\{\s*(\d)\s*\}\s*\{\s*(\d)\s*\}\s*(?:\\right\s*)?\)\s*\^/g;
function keepFractionBrackets(latex, speech) {
  let out = speech;
  let from = 0;
  for (const [, num, den] of latex.matchAll(BRACKETED_FRACTION)) {
    const GAP = '(?:\\s|<[^>]*>)+';
    const said = new RegExp(`(?<![\\d.])${den}${GAP}분의${GAP}${num}(?=${GAP}(?:(?:세|네)?제곱(?![가-힣])|의${GAP}\\S))`, 'g');
    said.lastIndex = from;
    const m = said.exec(out);
    if (!m) continue;
    if (/괄호 열고(?:\s|<[^>]*>)*$/.test(out.slice(0, m.index))
        && /^(?:\s|<[^>]*>)*괄호 닫고/.test(out.slice(m.index + m[0].length))) continue;
    const put = `괄호 열고 ${m[0]} 괄호 닫고`;
    out = out.slice(0, m.index) + put + out.slice(m.index + m[0].length);
    from = m.index + put.length;
  }
  return out;
}

// SRE's clearspeak drops the same brackets right under a root: \sqrt{(\frac{3}{7})} is "루트 7 분의 3".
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

// SRE's clearspeak takes F, G and H for functions: △FGH is "… F 의 G 의 H"; in SSML a pause can follow the 의.
const CAP = '(?:<say-as interpret-as="characters">)?[A-Z](?:</say-as>)?';
const UI_BETWEEN_CAPITALS = new RegExp(`(${CAP})${GAP}의${GAP}(?=(${CAP})(?!\\s+(?:세|네)?제곱))`, 'g');
const BLANK_BEFORE_VERTICES = new RegExp(`네모(?=${GAP}${CAP}${GAP}(?:의${GAP})?${CAP}${GAP}(?:의${GAP})?${CAP})`, 'g');
// SRE's clearspeak says the same words for FG and F(G), "F 의 G".
const letterOf = (cap) => cap.replace(/<[^>]*>/g, '');
const figureNames = (speech, latex = '') => speech.replace(BLANK_BEFORE_VERTICES, '사각형')
  .replace(UI_BETWEEN_CAPITALS, (m, a, b) =>
    (new RegExp(`${letterOf(a)}\\s*(?:\\\\left\\s*)?\\(\\s*${letterOf(b)}`).test(latex) ? m : `${a} `));

const figures = (speech, latex) => relationLast(figureNames(speech, latex));

const ROW_ORDINAL = ['첫째', '둘째', '셋째', '넷째', '다섯째'];

function fixMisreads(speech) {
  return speech
    .replace(/흰색 정사각형/g, '네모')
    .replace(/흰색 상향 삼각형/g, '삼각형')
    .replace(/역 물결표/g, '닮음이다')
    .replace(/코싸인/g, '코사인')
    .replace(/싸인/g, '사인')
    .replace(UNIT_POWER, '$2$1')
    .replace(/(괄호 닫고) 곱하기 (?=(?:세제곱|제곱)?(?:센티미터|밀리미터|킬로미터|미터|킬로그램|그램|밀리리터|리터)(?![가-힣]))/g, '$1 ')
    .replace(/(제곱) (?=(?:세|네)?제곱(?![가-힣]))/g, '$1 의 ')
    .replace(/구부러진 대괄호/g, '꺾쇠괄호')
    .replace(/곱하기((?:\s|<[^>]*>)+)의 여집합/g, '$1의 여집합')
    .replace(/(^|\s)콜론(?=\s|$)/g, '$1대')
    // After a symbol it says as a word (° is 도), SRE's clearspeak repeats the 은 or 는 it said last.
    .replace(/([가-힣])((?:\s|<[^>]*>)+)(?:은|는)(?=\s|$)/g,
             (_m, syl, gap) => `${syl}${gap}${hasJong(syl) ? '은' : '는'}`)
    .replace(/총 케이스 수 \d+\s*(?:<break[^>]*\/>\s*)?/g, '')
    .replace(/케이스 (\d+):/g, (_, n) => `${ROW_ORDINAL[n - 1] ?? `${n}번째`},`);
}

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

// SRE's SSML answer is never an empty string: for "\quad" it is still the <speak><prosody> envelope.
const saysNothing = (speech) => !speech.replace(/<[^>]*>/g, '').trim();

function splitSpans(text) {
  const bodies = [];
  const masked = text.replace(/\\text\s*\{([^{}]*)\}/g, (_, b) => {
    bodies.push(b);
    return `\\text{\x00${bodies.length - 1}\x00}`;
  });
  const unmask = (s) => s.replace(/\x00(\d+)\x00/g, (_, i) => bodies[+i]);
  const parts = [];
  let last = 0;
  for (const m of masked.matchAll(SPAN)) {
    if (m.index > last) parts.push({ prose: unmask(masked.slice(last, m.index)) });
    const raw = m[0];
    const latex = raw.startsWith('$$') ? raw.slice(2, -2) : raw.slice(1, -1);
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
  const spoken = casual ? casualSpeech : (s) => s;
  const modes = both ? [false, true] : [ssmlFlag];
  if (write) fs.mkdirSync(write, { recursive: true });
  const writeStitched = (file, content, ssml) => {
    if (!write) return;
    const base = path.basename(file).replace(/\.norm\.md$/, '');
    const dest = path.join(write, `${base}.stitched.${ssml ? 'ssml' : 'txt'}`);
    fs.writeFileSync(dest, content + '\n');
    console.log(`  -> wrote ${dest}`);
  };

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

  const mathml = new Map();
  for (const latex of wanted) {
    try {
      const xml = temml.renderToString(latex, { xml: true, throwOnError: true });
      if (xml.includes('<merror')) throw new Error('temml emitted <merror>');
      mathml.set(latex, { mathml: xml });
    } catch (err) {
      mathml.set(latex, { error: String(err) });
    }
  }

  const totals = { salvaged: 0, unsupported: 0, badXml: 0 };

  for (const ssml of modes) {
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
          speech.get(latex).set(key, keepRootFractionBrackets(latex, keepFractionBrackets(latex, fixMisreads(joinTextWords(latex, sre.toSpeech(conv.mathml))))));
        } catch (err) {
          speech.get(latex).set(key, { error: String(err) });
        }
      }
    }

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

      const stats = { spans: 0, ok: 0, salvaged: 0, unsupported: 0, badXml: 0 };
      const renderSpan = (latex, escape) => {
        stats.spans++;
        const segs = splitSpecials(latex, ssml);
        if (segs.some((s) => s.text !== undefined || s.root !== undefined || s.den !== undefined)) {
          const rendered = [];
          for (const [si, seg] of segs.entries()) {
            if (seg.text !== undefined) {
              const josa = seg.josa ? `${seg.josa[endsWithJong(rendered.join('')) ? 0 : 1]} ` : '';
              rendered.push(seg.frac ? ` ${seg.text} ${NUM_PAUSE} ` : ` ${josa}${escape(seg.text)} `);
              continue;
            }
            let segOut = speech.get(seg.root ?? seg.den ?? seg.latex)?.get(stitchKey);
            if (typeof segOut !== 'string' || saysNothing(segOut)) {
              rendered.length = 0;
              break;
            }
            // SRE's clearspeak reads a sign that starts a piece as unary: "+1" alone is "플러스 1".
            if (seg.latex !== undefined && /^\s*[+-]/.test(seg.latex) && endsOnOperand(segs[si - 1])) {
              segOut = segOut.replace(/^((?:\s|<[^>]*>)*)플러스/, '$1더하기')
                             .replace(/^((?:\s|<[^>]*>)*)마이너스/, '$1빼기');
            }
            // SRE's clearspeak reads "=5" alone as "는 5", or "은 5" when the particle it said last was 은.
            if (rendered.length) {
              const jong = endsWithJong(rendered.join(''));
              if (jong !== null) {
                segOut = segOut.replace(/^((?:\s|<[^>]*>)*)(?:는|은)(?=\s)/,
                                        (_m, pre) => pre + (jong ? '은' : '는'));
              }
            }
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
        const body = speakMarks(speakProblemLabels(pauseBeforeLastLetter(joined)))
          .replace(CHOICE_VALUE, (_m, lead, n) => lead + sinoKorean(n))
          // Azure rejects a <voice> inside a <voice>: "[voice] should not contain [voice]".
          .replaceAll('\x01', `</voice><voice name="${altVoice}">`)
          .replaceAll('\x02', `</voice><voice name="${voice}">`);
        // Azure's <speak> must contain at least one <voice>.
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
    // Node prints an error object over several lines; the last one can be a lone "}".
    console.error('FATAL:', err);
    console.error(`speak.js failed: ${String(err?.message ?? err).split('\n')[0]}`);
    process.exit(1);
  });
}
