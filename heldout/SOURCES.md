# Held-out pages: sources

Collected 2026-12-12. Publisher of every document: 한국교육과정평가원 (KICE).
Board: https://www.kice.re.kr/boardCnts/list.do?boardID=1500211&s=kice&m=030305 (초졸ㆍ중졸ㆍ고졸 검정고시 기출문제).
A row opens at `https://www.kice.re.kr/boardCnts/view.do?boardID=1500211&boardSeq=<row>&lev=0&m=030305&s=kice`;
the file comes from a POST of `fileSeq=<file id>` to `https://www.kice.re.kr/boardCnts/fileDown.do`.

Rule: pages 1-3 of each document, in order, nothing skipped. Every document has only 2 pages, so 6 documents make the 12 pages.
Rendered with `pipeline/pdf_to_images.render` at 200 DPI (the pipeline's default), PNG, 2025 x 2867 px.
The pages were not opened, read, or run through OCR or any model while collecting.

## exams/ (12 pages)

| page image | document | page | board row | file id | posted | sha256 of PDF (first 16) |
|---|---|---|---|---|---|---|
| exams/kice_2026_1_middle_math_p01.png | 2026년도 제1회(1차시험) 중졸학력 검정고시 수학 | 1 | 5100390 | b81a27dcc96a8a18519f100141929537 | 2026-04-06 | bd3acc433151d860 |
| exams/kice_2026_1_middle_math_p02.png | 2026년도 제1회(1차시험) 중졸학력 검정고시 수학 | 2 | 5100390 | b81a27dcc96a8a18519f100141929537 | 2026-04-06 | bd3acc433151d860 |
| exams/kice_2026_2_middle_math_p01.png | 2026년도 제2회(2차시험) 중졸학력 검정고시 수학 | 1 | 5100921 | 950e65df32ed247442a57e9067cc23cf | 2026-08-13 | 71b24fb33dc3b27a |
| exams/kice_2026_2_middle_math_p02.png | 2026년도 제2회(2차시험) 중졸학력 검정고시 수학 | 2 | 5100921 | 950e65df32ed247442a57e9067cc23cf | 2026-08-13 | 71b24fb33dc3b27a |
| exams/kice_2025_2_middle_math_p01.png | 2025년도 제2회(2차시험) 중졸학력 검정고시 수학 | 1 | 5095707 | be3a27fbf6247756e740b7a300b7a4f4 | 2025-08-14 | 158f38a1cde67cb1 |
| exams/kice_2025_2_middle_math_p02.png | 2025년도 제2회(2차시험) 중졸학력 검정고시 수학 | 2 | 5095707 | be3a27fbf6247756e740b7a300b7a4f4 | 2025-08-14 | 158f38a1cde67cb1 |
| exams/kice_2024_2_middle_math_p01.png | 2024년도 제2회(2차시험) 중졸학력 검정고시 수학 | 1 | 5090512 | 8eb6e366d21bedb5a6c7a58faac92c31 | 2024 | ac95aaa17204b76b |
| exams/kice_2024_2_middle_math_p02.png | 2024년도 제2회(2차시험) 중졸학력 검정고시 수학 | 2 | 5090512 | 8eb6e366d21bedb5a6c7a58faac92c31 | 2024 | ac95aaa17204b76b |
| exams/kice_2026_2_high_math_p01.png | 2026년도 제2회(2차시험) 고졸학력 검정고시 수학 | 1 | 5100933 | ec16999d8f88d4176784d7263547c687 | 2026-08-13 | 38d0847ed3150c0f |
| exams/kice_2026_2_high_math_p02.png | 2026년도 제2회(2차시험) 고졸학력 검정고시 수학 | 2 | 5100933 | ec16999d8f88d4176784d7263547c687 | 2026-08-13 | 38d0847ed3150c0f |
| exams/kice_2025_1_high_math_p01.png | 2025년도 제1회(1차시험) 고졸학력 검정고시 수학 | 1 | 5094542 | 92841325800234db7b47da6097caf20a | 2025-04-07 | c8429dc87921eb55 |
| exams/kice_2025_1_high_math_p02.png | 2025년도 제1회(1차시험) 고졸학력 검정고시 수학 | 2 | 5094542 | 92841325800234db7b47da6097caf20a | 2025-04-07 | c8429dc87921eb55 |

Note: the board's file name for row 5100390 says "2차시험", but the row itself is labelled 1차시험 and dated 2026-04-06; the row label is used here.

## unit_tests/ (0 pages)

Empty. No officially published middle-school unit tests (단원평가) were found; see the deviations below.

## textbook/, photos/

Empty; filled by hand.

## Deviations from the collection plan

- The two 고1 전국연합학력평가 papers on the approved list were not taken: EBSi, their only official channel, puts the question papers behind a login. Replaced by KICE 검정고시 papers.
- 2024년 제2회 and 2026년 제1회 중졸 were on the approved list; 2026년 제2회 중졸, 2025년 제2회 중졸, 2026년 제2회 고졸 and 2025년 제1회 고졸 were added to reach 12 pages, because each document has 2 pages, not 3 or more.
- 고졸 검정고시 stands in for "high school year 1": it is a graduation-equivalency paper, not a year-1 paper.
- All 12 exam pages are one exam series from one publisher.
- The source PDFs are kept in heldout/src/ (git-ignored, like heldout/pages/).

## textbook/ (9 pages) — added 2026-12-12

Source: `heldout/src/202237.pdf` (20 pages), supplied by the project owner; no URL.
Its own first page reads "중학교 수학 3 … 교육부 검정 2019".

Rule: PDF pages 12-20 (printed pages 10-18), every page from the first page of
unit I onward, in order, nothing skipped. PDF pages 1-11 were left out as front
matter: cover, hand-down record, title, two preface pages, two how-to-use pages,
two contents pages, and the two-page unit opener. The split was made from the
PDF's embedded text layer (no OCR, no model), not from how hard a page looks.
Rendered at 200 DPI like the exam pages.

| page image | PDF page | printed page |
|---|---|---|
| textbook/textbook_202237_p12.png | 12 | 10 |
| textbook/textbook_202237_p13.png | 13 | 11 |
| textbook/textbook_202237_p14.png | 14 | 12 |
| textbook/textbook_202237_p15.png | 15 | 13 |
| textbook/textbook_202237_p16.png | 16 | 14 |
| textbook/textbook_202237_p17.png | 17 | 15 |
| textbook/textbook_202237_p18.png | 18 | 16 |
| textbook/textbook_202237_p19.png | 19 | 17 |
| textbook/textbook_202237_p20.png | 20 | 18 |
