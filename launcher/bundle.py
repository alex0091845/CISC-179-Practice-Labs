"""Write the one file students download: dist/cisc179.py, the launcher with the page inlined.

    python launcher/bundle.py [-o dist/cisc179.py] [--labs-url URL]

Copies launcher/cisc179.py and puts html_worksheet_template.html into its TEMPLATE_HTML line, one source line per
page line, so the page stays readable in the file. --labs-url replaces LABS_URL (step 5 sets it in the source
instead). Post the result on Canvas.
"""
import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "cisc179.py"
TEMPLATE = HERE.parent / "html_worksheet_template.html"
MARK = "TEMPLATE_HTML = None"
URL_LINE = re.compile(r'^LABS_URL = ".*"$', re.M)


def bundle(source=SOURCE, template=TEMPLATE, labs_url=None):
    code = source.read_text(encoding="utf-8")
    page = template.read_text(encoding="utf-8")
    line = next((x for x in code.splitlines() if x.startswith(MARK)), None)
    if line is None:
        raise SystemExit(f"{source}: no line starting with {MARK!r}")
    lines = page.splitlines(keepends=True)
    inlined = "TEMPLATE_HTML = \"\".join([   # the page (html_worksheet_template.html), inlined by bundle.py\n" + \
        "".join("    " + repr(x) + ",\n" for x in lines) + "])"
    code = code.replace(line, inlined, 1)
    if labs_url:
        if not URL_LINE.search(code):
            raise SystemExit(f"{source}: no LABS_URL line")
        code = URL_LINE.sub(lambda m: "LABS_URL = " + json.dumps(labs_url), code, count=1)
    return code


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-o", "--out", type=Path, default=HERE.parent / "dist" / "cisc179.py")
    ap.add_argument("--labs-url", help="replace LABS_URL in the bundled file")
    a = ap.parse_args(argv)
    code = bundle(labs_url=a.labs_url)
    compile(code, str(a.out), "exec")   # a syntax error stops here, not on a student's computer
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(code, encoding="utf-8", newline="\n")
    print(f"Wrote {a.out} ({len(code) // 1024} KB). Post it on Canvas.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
