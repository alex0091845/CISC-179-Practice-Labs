# CISC 179 practice labs

Python practice worksheets that run in a web page on your own computer.

**Students:** download `cisc179.py` from Canvas and run it. It fetches the labs from here by itself, so you don't need to download anything from this page.

| Path | What it is |
|---|---|
| `labs/` | Each lab as Markdown (format in [labs/README.md](../labs/README.md)) and its built `.json` |
| `versions/` | Every published version of each lab |
| `index.json` | The lab list the launcher reads |
| `launcher/` | The launcher's source, and `bundle.py`, which builds `cisc179.py` |
| `html_worksheet_template.html` | The worksheet page |
| `build_lab.py` | Builds a lab's `.json` from its Markdown. It uses the instructor's grader, which isn't in this repo. |

Student answers and grading never go in this repository.
