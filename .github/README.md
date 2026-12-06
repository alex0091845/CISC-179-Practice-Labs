# CISC 179 practice labs

Python practice worksheets that run in a web page on your own computer.

**Students:** download `cisc179.py` from Canvas and run it. It fetches the labs from here by itself, so you don't need to download anything from this page.

**Instructors:** to edit, preview or publish labs, see [EDITING.md](../EDITING.md).

| Path | What it is |
|---|---|
| `labs/` | Each lab as Markdown (format in [labs/README.md](../labs/README.md)) and its built `.json` |
| `versions/` | Every published version of each lab |
| `index.json` | The lab list the launcher reads |
| `dist/cisc179.py` | The file students download: the launcher with the page inside it. Built by `launcher/bundle.py`; rebuild and commit it after changing the launcher or the page |
| `launcher/` | The launcher's source, and `bundle.py`, which builds `dist/cisc179.py`. `launcher/cisc179.py` doesn't run if you download it by itself |
| `html_worksheet_template.html` | The worksheet page |
| `build_lab.py` | Builds a lab's `.json` from its Markdown |
| `preview.py` | Shows your edits as you save them |
| `grade_worksheet.py` | The rules for what counts as an attempt, which the build uses |

Student answers and grading never go in this repository.
