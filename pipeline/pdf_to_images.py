#!/usr/bin/env python3
import argparse
import sys
from pathlib import Path


def render(pdf_path, out_dir, dpi):
    import pypdfium2 as pdfium

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pdf = pdfium.PdfDocument(str(pdf_path))
    stem = Path(pdf_path).stem.replace(" ", "_")
    written = []
    for i, page in enumerate(pdf, start=1):
        bitmap = page.render(scale=dpi / 72)  # PDF user space is 72/inch
        dest = out / f"{stem}_p{i:02d}.png"
        bitmap.to_pil().save(dest)
        written.append(dest)
        print(f"  page {i} -> {dest}")
    return written


def main():
    ap = argparse.ArgumentParser(description="Render PDF pages to PNGs for ocr_vl.py.")
    ap.add_argument("pdf", help="path to a PDF")
    ap.add_argument("--out", default="./work/pages", help="output folder (default ./work/pages)")
    ap.add_argument("--dpi", type=int, default=200, help="render resolution (default 200)")
    a = ap.parse_args()

    if not Path(a.pdf).is_file():
        sys.exit(f"not a file: {a.pdf}")
    pages = render(a.pdf, a.out, a.dpi)
    print(f"{len(pages)} page(s) written to {a.out}")


if __name__ == "__main__":
    main()
