'use strict';

// SRE's clearspeak reads x_1 as "x 아래첨자 1", the group x{1} as "x 1", and a{1}' as "a 1 피트" (feet).
const SIMPLE_SUB = /(?<![\\A-Za-z])([A-Za-z])_(?:\{\s*([A-Za-z]|\d+)\s*\}|([A-Za-z0-9]))(?!\s*')/;
// SRE's clearspeak reads \mathrm{A{1}} as "암페어 곱하기 1".
const UPRIGHT = String.raw`\\(?:text|mathrm|textrm|mbox|operatorname)\s*\{[^{}]*\}`;
const LATEX_RE = new RegExp(`${UPRIGHT}|${SIMPLE_SUB.source}`, 'g');

function casualLatex(latex) {
  return latex.replace(LATEX_RE, (m, base, braced, bare) =>
    base === undefined ? m : `${base}{${braced ?? bare}}`);
}

// SRE's SSML has <prosody> and <say-as> tags between the words; deleting one of a pair breaks the XML.
const SOFT = String.raw`(?:\s|<break[^>]*/>)*`;
const GAP = String.raw`(?:\s|<[^>]*>)*`;
const re = (s, flags = 'g') => new RegExp(s.replace(/ /g, SOFT), flags);
const LETTER = String.raw`(?:<say-as[^>]*>[A-Za-z]</say-as>|(?<![A-Za-z])[A-Za-z](?![A-Za-z]))`;
const PART = String.raw`((?:(?!분모가|분자가|분수).)+?)`;

function hasJong(s) {
  const t = s.replace(/<[^>]*>/g, ' ').trimEnd();
  const c = t[t.length - 1] ?? '';
  if (/[0-9]/.test(c)) return '013678'.includes(c);
  if (/[A-Za-z]/.test(c)) return 'lmnrLMNR'.includes(c);
  if (/[가-힣]/.test(c)) return (c.charCodeAt(0) - 0xac00) % 28 !== 0;
  return null;
}
const fraction = (_m, den, num, gap, particle) => {
  if (!particle) return ` ${den} 분의 ${num} ${gap}`;
  const jong = hasJong(num);
  return ` ${den} 분의 ${num} ${gap}${jong === null ? particle : jong ? '은' : '는'}`;
};
const ENDS_ARG = '는|은|이고|이상|이하|보다|아니다|콤마|,|과|와|괄호';

const RULES = [
  [re(`분모가 ${PART} 이고 분자가 ${PART} 인 분수(${GAP})(는|은)?(?=\\s|<|$)`, 'gs'), fraction],
  [/더하기/g, '플러스'],
  [/빼기/g, '마이너스'],
  // SRE's clearspeak says 곱하기 before a bracket for a written × and for an implied product alike.
  [new RegExp(`(?<=(?:\\d|(?<![A-Za-z])[A-Za-z]|</say-as>)${GAP})곱하기${SOFT}(?=괄호 열고)`, 'g'), '', 'times'],
  [re(`보다 크거나 같다`), ' 이상 '],
  [re(`보다 작거나 같다`), ' 이하 '],
  [re(`과 같지 않다`), ' 이 아니다 '],
  [re(`와 같지 않다`), ' 가 아니다 '],
  // SRE's SSML writes the base a as <say-as interpret-as="character">a</say-as>, a tag with a space in it.
  [re(`밑이 ((?:<say-as[^>]*>[^<]*</say-as>|\\S)+?) 인 로그`), ' 로그 $1 '],
  // SRE's clearspeak reads the power x^{n+1} as "x 의 n 더하기 1 제곱" and f(x) as "f 의 x".
  [new RegExp(`(?<!로그${GAP})(${LETTER}|프라임)(${GAP})의${SOFT}(?=${GAP}${LETTER}`
              + `(?!${GAP}의)(?!(?:(?!${ENDS_ARG}).)*?제곱))`, 'gs'),
   '$1$2 '],
  [/ 콤마 /g, ', '],
];

function casualSpeech(speech, opts = {}) {
  let out = speech;
  for (const [pattern, to, kind] of RULES) {
    if (kind === 'times' && opts.keepTimes) continue;
    out = out.replace(pattern, to);
  }
  return out.replace(/ {2,}/g, ' ');
}

module.exports = { casualLatex, casualSpeech };
