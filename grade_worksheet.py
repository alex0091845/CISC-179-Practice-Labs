#!/usr/bin/env python3
"""Practice worksheet grader: effort and completion only, for any worksheet in the course format.

The worksheet's structure (sets, problems, parts, starter code, pre-filled answer text) is read from the
blank worksheet notebook you gave students, so nothing about a particular week is hard-coded here.

Usage:
    python grade_worksheet.py --worksheet <blank.ipynb> <submissions.zip | folder>
                              [--gradebook <canvas_export.csv> --column NAME] [--per-set N]
                              [--settings FILE.json] [--out DIR] [--answers]
    python grade_worksheet.py --worksheet <blank.ipynb> --describe          # show what was found, then stop
    python grade_worksheet.py --worksheet <blank.ipynb> --make-checker      # student self-check script

Writes into --out (default ./grader_output):
    gradebook_import.csv   scores to import into Canvas (the input CSV is never changed)
    review.md              unparseable files, flags, etc. for the instructor to skim
    dashboard.html         the same in one browser page: sortable scores, every answer beside the worksheet's
                           answer key (double-click to open)
    students/*.md          one page per student with all of their answers
    results.json           full results, used by grader-fixtures/check_grader.py

Python 3.10+, standard library only. Requirements: grader-spec.md.
"""
import argparse
import copy
import csv
import hashlib
import html
import itertools
import json
import pprint
import re
import sys
import textwrap
import tempfile
import unicodedata
import zipfile
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# Config: grading rules you might want to change (AC7.1). The worksheet structure is NOT here; it is
# read from --worksheet. Any key can be overridden per assignment with --settings FILE.json.
# ---------------------------------------------------------------------------
CONFIG = {
    # A set is complete when at least this many of its problems are done (any type). "default" applies to
    # every set; add a set number to change one set, e.g. {"default": 1, "3": 2}. Never more than the
    # number of problems in that set. --per-set N on the command line changes "default" for one run.
    "problems_per_set": {"default": 1},
    # Points per set; sets not listed get "default_points", e.g. "points": {"8": 2}.
    "default_points": 1,
    "points": {},
    # Canvas gradebook column. Matches "Lab: Week 2" or "Lab: Week 2 (987654)". --column overrides it.
    "gradebook_column": "",
    # An answer needs at least this many non-whitespace characters to count.
    "min_length": 3,
    # If fewer than this fraction of labels are found, the file is unparseable (wrong notebook).
    "label_threshold": 0.5,
    # Short answers that still count, per part, e.g. {"1.1(a)": ["30 23"], "5.1(c)": ["No"]}.
    # Compared ignoring case and whitespace. Empty = every answer under min_length is flagged.
    "allowed_short_answers": {},
    # Answers treated as empty and flagged "placeholder", e.g. ["todo", "idk"]. Compared like the above.
    "placeholders": [],
    # Starter code is found automatically: every ``` code block in a problem's prompt cells (not in the
    # <details> solutions). A First attempt that is an unchanged copy is flagged and not counted.
    # Add more per problem here, e.g. {"8.1": ["# a function to calculate a tip"]}.
    "starter_code": {},
    "auto_starter_code": True,
}

FLAG_NAMES = {
    "too_short": "too short",
    "starter_code": "unchanged starter code",
    "image": "image/screenshot",
    "placeholder": "placeholder",
    "missing_label": "missing label",
    "duplicate_label": "duplicate label",
    "solution_same_as_attempt": "Solution identical to First attempt",
}
TRUNCATE = 200


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------
QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})
IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)|<img\b[^>]*>?", re.I)


def normalize(text):
    """NFKC (turns non-breaking spaces into spaces), straight quotes, trimmed."""
    return unicodedata.normalize("NFKC", text).translate(QUOTES).strip()


def compact(text):
    """Normalized text with all whitespace removed."""
    return re.sub(r"\s+", "", normalize(text))


def code_key(text):
    """Code with indentation and line breaks kept; spacing within a line, trailing spaces and blank lines ignored."""
    lines = unicodedata.normalize("NFKC", text).translate(QUOTES).expandtabs(4).splitlines()
    return "\n".join(line[:len(line) - len(line.lstrip())] + re.sub(r"\s+", "", line) for line in lines if line.strip())


def unchanged(text, original, code):
    """Is an answer still the worksheet's own text? In code, changing indentation is a change."""
    key = code_key if code else compact
    return key(text) == key(textwrap.dedent(original))


def lines_key(text):
    """Normalized text, keeping indentation but ignoring trailing spaces and blank lines."""
    return "\n".join(line.rstrip() for line in normalize(text).splitlines() if line.strip())


def short_key(text):
    return compact(text).casefold()


def label_key(line):
    """A label line ignoring case, '*', '#', ':' and spaces: '**7.2 (a) first attempt**' -> '7.2(a)firstattempt'."""
    return re.sub(r"[\s*#:]", "", line).casefold()


def cell_source(cell):
    src = cell.get("source", "")
    return "".join(src) if isinstance(src, list) else str(src)


def first_line(text):
    return next((line for line in text.splitlines() if line.strip()), "")


def text_hash(text):
    """Short fingerprint of a cell's text, ignoring whitespace; None for an empty cell."""
    body = compact(text)
    return hashlib.sha1(body.encode("utf-8")).hexdigest()[:16] if body else None


def truncate(text):
    text = " ⏎ ".join(line.rstrip() for line in normalize(text).splitlines() if line.strip())
    return text if len(text) <= TRUNCATE else text[:TRUNCATE] + "…"


# ---------------------------------------------------------------------------
# Worksheet structure, read from the blank notebook (US14)
# ---------------------------------------------------------------------------
TAG_RE = re.compile(r"^(\d+\.\d+)(\([^()]+\))?-(attempt|solution)$")
LABEL_RE = re.compile(r"^[\s*#]*(\d+\.\d+)\s*(\(\s*[^()]+?\s*\))?\s*(first\s*attempt|solution)\b", re.I)
SET_RE = re.compile(r"^##\s*Set\s+(\d+)\b[ \t]*[:.\-–—]?[ \t]*(.*)$", re.I)
PROBLEM_RE = re.compile(r"^###\s*P(\d+)\.(\d+)\b[ \t]*(?:\(([^)]*)\))?[ \t]*(.*)$")
CODE_BLOCK_RE = re.compile(r"```[^\n`]*\n(.*?)```", re.S)


def for_set(table, set_no, default):
    """table[set_no], accepting the set number as an int or a string (JSON keys are strings)."""
    return table.get(str(set_no), table.get(set_no, default))


def answer_tag(cell, text):
    """'1.1(a)-attempt' for a worksheet answer cell (from its metadata tag, else its label line), else None."""
    meta = cell.get("metadata") if isinstance(cell.get("metadata"), dict) else {}
    for tag in meta.get("tags") or []:
        if isinstance(tag, str) and TAG_RE.match(tag):
            return tag
    m = LABEL_RE.match(first_line(text))
    if m:
        kind = "attempt" if m[3].lower().startswith("f") else "solution"
        part = re.sub(r"\s", "", m[2] or "")
        return f"{m[1]}{part}-{kind}"
    return None


def without_label(text):
    """Cell text minus its first non-blank line if that line is an answer label."""
    lines = text.splitlines()
    first = next((n for n, line in enumerate(lines) if line.strip()), None)
    if first is not None and LABEL_RE.match(lines[first]):
        lines = lines[first + 1:]
    return "\n".join(lines)


DETAILS_TAG_RE = re.compile(r"</?details[^>]*>|<summary>.*?</summary>", re.I | re.S)


def details_body(text):
    """A '<details><summary>Show solution</summary>...</details>' cell's text without the wrapper tags."""
    return DETAILS_TAG_RE.sub("", text).strip("\n").strip()


def build_spec(cells, cfg, name):
    """Reads the blank worksheet's cells and returns everything grading needs, as plain JSON-able data.

    Sets come from '## Set N: title' cells, problems from '### P<set>.<num> (Type) title' cells, parts from the
    '<label>-attempt' / '<label>-solution' cell tags (or the visible label line). Text already in an answer cell
    is "prefill" (e.g. a trace table to fill in). Code blocks in a problem's prompt cells are starter code.
    Every other worksheet cell is a "boundary" that ends a student's added cells (AC3.3).
    """
    title, set_titles, problems, current = "", {}, {}, None
    tags, prefill, starter, ids, hashes = [], {}, {}, [], set()
    solutions, pending = {}, []  # answer key: a '<details>' cell goes to every part whose attempt came since the last one

    def problem(pid):
        return problems.setdefault(pid, {"set": int(pid.split(".")[0]), "pid": pid, "type": "", "title": "",
                                         "parts": []})

    for cell in cells:
        text = cell_source(cell)
        tag = answer_tag(cell, text)
        if tag:
            label, kind = tag.rsplit("-", 1)
            pid = label.split("(")[0]
            if tag not in tags:
                tags.append(tag)
            if kind == "attempt" and label not in problem(pid)["parts"]:
                problem(pid)["parts"].append(label)
            if kind == "attempt" and label not in solutions and label not in pending:
                pending.append(label)
            if compact(without_label(text)):
                prefill[tag] = without_label(text)
            continue
        if text_hash(text):
            hashes.add(text_hash(text))
        if cell.get("id"):
            ids.append(cell["id"])
        if cell.get("cell_type") != "markdown":
            continue
        line = first_line(text).strip()
        if not title and line.startswith("# "):
            title = line[2:].strip()
        if line.startswith("<details"):
            if compact(details_body(text)):
                for label in pending:
                    solutions[label] = details_body(text)
            pending = []
            continue
        if m := SET_RE.match(line):
            set_titles[int(m[1])], current, pending = m[2].strip(), None, []
            continue
        if m := PROBLEM_RE.match(line):
            current, pending = f"{m[1]}.{m[2]}", []
            problem(current).update(type=(m[3] or "").strip(), title=m[4].strip())
        if current and not line.startswith("<details") and cfg["auto_starter_code"]:
            starter.setdefault(current, []).extend(CODE_BLOCK_RE.findall(text))

    probs = [p for p in problems.values() if p["parts"]]
    if not probs:
        sys.exit("No answer cells found in the worksheet. Answer cells need a tag like '1.1(a)-attempt' "
                 "or a first line like '**1.1(a) First attempt:**'.")
    pids = {p["pid"] for p in probs}
    for pid, extra in cfg["starter_code"].items():
        starter.setdefault(pid, []).extend(extra)
    starter = {pid: list(dict.fromkeys(s.strip("\n") for s in code if compact(s)))
               for pid, code in starter.items() if pid in pids}
    sets = []
    for set_no in sorted({p["set"] for p in probs}):
        n_problems = sum(1 for p in probs if p["set"] == set_no)
        needed = for_set(cfg["problems_per_set"], set_no, cfg["problems_per_set"].get("default", 1))
        sets.append({"set": set_no, "title": set_titles.get(set_no, ""), "problems": n_problems,
                     "needed": min(needed, n_problems), "points": for_set(cfg["points"], set_no, cfg["default_points"])})
    return {"name": name, "title": title or name, "sets": sets, "problems": probs,
            "tags": [t for t in tags if t.split("(")[0].rsplit("-", 1)[0] in pids],
            "prefill": prefill, "starter_code": {k: v for k, v in starter.items() if v},
            "solutions": {k: v for k, v in solutions.items() if k.split("(")[0] in pids},
            "boundary_ids": ids, "boundary_hashes": sorted(hashes),
            "min_length": cfg["min_length"], "label_threshold": cfg["label_threshold"],
            "allowed_short_answers": cfg["allowed_short_answers"], "placeholders": cfg["placeholders"]}


def label_index(spec):
    """label_key of each visible label line -> tag, e.g. '1.1(a)firstattempt' -> '1.1(a)-attempt'."""
    index = {}
    for tag in spec["tags"]:
        label, kind = tag.rsplit("-", 1)
        index[label_key(f"{label} {'First attempt' if kind == 'attempt' else 'Solution'}")] = tag
    return index


# ---------------------------------------------------------------------------
# Notebook parsing (US3)
# ---------------------------------------------------------------------------
class Unparseable(Exception):
    pass


def load_notebook(path):
    if path.suffix.lower() != ".ipynb":
        raise Unparseable(f"not .ipynb ({path.suffix or 'no extension'})")
    try:
        nb = json.loads(path.read_bytes().decode("utf-8-sig"))
    except UnicodeDecodeError:
        raise Unparseable("not UTF-8 text")
    except json.JSONDecodeError as e:
        raise Unparseable(f"invalid JSON ({e.msg}, line {e.lineno})")
    if not isinstance(nb, dict) or not isinstance(nb.get("cells"), list):
        raise Unparseable("no cells list")
    return [c for c in nb["cells"] if isinstance(c, dict)]


def is_boundary(cell, text, ids, hashes):
    """Original worksheet cells that end a student's extra cells (AC3.3, AC14.4)."""
    if cell.get("id") in ids or text_hash(text) in hashes:
        return True
    if cell.get("cell_type") != "markdown":
        return False
    s = text.lstrip()
    return s.startswith("### P") or s.startswith("## ") or s.startswith("<details")


def has_image(cell, text):
    return cell.get("cell_type") == "markdown" and bool(cell.get("attachments") or IMAGE_RE.search(text))


def parse_notebook(cells, spec):
    """Returns {tag: [answer, ...]} with one answer per cell that has that label (AC3.2-3.4, AC3.7).

    Each answer is {"text": ..., "image": bool, "text_no_image": ..., "code": bool}. An answer that is still
    exactly the worksheet's pre-filled text counts as blank (AC14.3).
    """
    tag_by_key, all_tags = label_index(spec), set(spec["tags"])
    ids, hashes = set(spec["boundary_ids"]), set(spec["boundary_hashes"])
    texts = [cell_source(c) for c in cells]
    by_tag, by_label = {}, {}
    labeled = [False] * len(cells)
    for i, cell in enumerate(cells):
        meta = cell.get("metadata") if isinstance(cell.get("metadata"), dict) else {}
        tags = [t for t in meta.get("tags") or [] if t in all_tags]
        label_tag = tag_by_key.get(label_key(first_line(texts[i])))
        if tags:
            by_tag.setdefault(tags[0], []).append(i)
        elif label_tag:
            by_label.setdefault(label_tag, []).append(i)
        labeled[i] = bool(tags or label_tag)

    def extract(i, tag):
        lines = texts[i].splitlines()
        first = next((n for n, line in enumerate(lines) if line.strip()), None)
        if first is not None and label_key(lines[first]) in tag_by_key:
            lines = lines[first + 1:]
        pieces, image = ["\n".join(lines)], has_image(cells[i], texts[i])
        j = i + 1
        while j < len(cells) and not labeled[j] and not is_boundary(cells[j], texts[j], ids, hashes):
            pieces.append(texts[j])
            image = image or has_image(cells[j], texts[j])
            j += 1
        text = "\n".join(pieces)
        if tag in spec["prefill"] and unchanged(text, spec["prefill"][tag], cells[i].get("cell_type") == "code"):
            text, image = "", False  # the worksheet's own pre-filled text, untouched
        return {"text": text, "image": image, "text_no_image": IMAGE_RE.sub("", text),
                "code": cells[i].get("cell_type") == "code"}

    found = {}
    for tag in spec["tags"]:
        cells_for_tag = by_tag.get(tag) or by_label.get(tag) or []  # label is only a fallback
        if cells_for_tag:
            found[tag] = [extract(i, tag) for i in cells_for_tag]
    return found


# ---------------------------------------------------------------------------
# Scoring (US4)
# ---------------------------------------------------------------------------
def check_answer(answer, label, pid, spec):
    """Returns (filled, flag or None) for a First attempt answer."""
    if answer is None:
        return False, None
    text = answer["text_no_image"] if answer["image"] else answer["text"]
    body = compact(text)
    min_len = spec["min_length"]
    if answer["image"] and len(body) < min_len:
        return False, "image"
    if not body:
        return False, None
    if body.casefold() in {short_key(a) for a in spec["allowed_short_answers"].get(label, [])}:
        return True, None
    if body.casefold() in {short_key(p) for p in spec["placeholders"]}:
        return False, "placeholder"
    if len(body) < min_len:
        return False, "too_short"
    if any(unchanged(text, s, answer["code"]) for s in spec["starter_code"].get(pid, [])):
        return False, "starter_code"
    if answer["image"]:
        return True, "image"  # has text too, so it counts, but the instructor may want to look
    return True, None


def pick(answers, label, pid, spec):
    """First non-empty occurrence of a label (AC3.6)."""
    if not answers:
        return None
    for a in answers:
        if check_answer(a, label, pid, spec)[0]:
            return a
    return next((a for a in answers if compact(a["text"])), answers[0])


def grade_cells(cells, spec):
    found = parse_notebook(cells, spec)
    n_tags = len(spec["tags"])
    if len(found) < spec["label_threshold"] * n_tags:
        raise Unparseable(f"fewer than {spec['label_threshold']:.0%} of labels found ({len(found)}/{n_tags})")
    return grade_found(found, spec)


def grade_found(found, spec):
    """Scores {tag: [answer, ...]} (parse_notebook's result, or grade_lab.py's answers file) against the spec."""
    all_tags = set(spec["tags"])
    flags, done, answers, code_tags = [], [], {}, []
    for prob in spec["problems"]:
        pid, all_filled = prob["pid"], True
        for label in prob["parts"]:
            attempt = ""
            for kind in ("attempt", "solution"):
                tag = f"{label}-{kind}"
                if tag not in all_tags:
                    continue
                occ = found.get(tag, [])
                if len(occ) > 1:
                    flags.append((tag, "duplicate_label", f"{len(occ)} cells have this label"))
                answer = pick(occ, label, pid, spec)
                answers[tag] = answer["text"] if answer else None
                if answer and answer["code"]:
                    code_tags.append(tag)
                if kind == "attempt":
                    if answer is None:
                        flags.append((tag, "missing_label", ""))
                    filled, flag = check_answer(answer, label, pid, spec)
                    all_filled = all_filled and filled
                    if flag:
                        flags.append((tag, flag, answer["text"]))
                    attempt = lines_key(answer["text"]) if answer else ""
                elif answer and attempt and lines_key(answer["text"]) == attempt:
                    flags.append((tag, "solution_same_as_attempt", answer["text"]))
        if all_filled:
            done.append(pid)

    sets_complete, sets_incomplete, set_problems, score = [], {}, {}, 0
    for s in spec["sets"]:
        set_no = s["set"]
        n_done = sum(1 for p in spec["problems"] if p["set"] == set_no and p["pid"] in done)
        set_problems[set_no] = [n_done, s["problems"]]  # display only (US12)
        if n_done < s["needed"]:
            sets_incomplete[set_no] = {"done": n_done, "needed": s["needed"]}
        else:
            sets_complete.append(set_no)
            score += s["points"]  # all-or-nothing, no extra for more
    return {"score": score, "sets_complete": sets_complete, "sets_incomplete": sets_incomplete, "done": done,
            "problems_done": [len(done), len(spec["problems"])], "set_problems": set_problems,
            "flags": flags, "answers": answers, "code_tags": code_tags}


def progress_text(info):
    """{"done": 1, "needed": 2} -> '1 of 2 problems done'"""
    return f"{info['done']} of {info['needed']} problem{'' if info['needed'] == 1 else 's'} done"


def set_name(s):
    """{"set": 1, "title": "while loops"} -> 'Set 1: while loops'"""
    return f"Set {s['set']}: {s['title']}" if s["title"] else f"Set {s['set']}"


def rules_text(spec):
    """One sentence describing how sets are scored, e.g. for the top of the report."""
    n = max(s["needed"] for s in spec["sets"])
    capped = [s for s in spec["sets"] if s["needed"] < n]
    points = sorted({s["points"] for s in spec["sets"]})
    if all(s["needed"] == s["problems"] for s in capped):  # sets with fewer than n problems need all of them
        need = (f"at least {n} of its problems {'is' if n == 1 else 'are'} done"
                + (" (all of them if it has fewer)" if capped else ""))
    else:
        need = "enough of its problems are done (see each set)"
    pts = f"{fmt(points[0])} point{'' if points[0] == 1 else 's'} per set" if len(points) == 1 else "points vary by set"
    return f"A set is complete when {need}; {pts}, {fmt(max_score(spec))} total."


def ratio(pair):
    """[3, 4] -> '3/4'"""
    return f"{pair[0]}/{pair[1]}"


def max_score(spec):
    return sum(s["points"] for s in spec["sets"])


# ---------------------------------------------------------------------------
# Canvas file names (US2)
# ---------------------------------------------------------------------------
CANVAS_RE = re.compile(r"^(?P<name>[^_]+)_(?:(?P<late>LATE)_)?(?P<uid>\d+)_(?P<sid>\d+)_(?P<orig>.+)$")
RESUB_RE = re.compile(r"-(\d+)$")


def parse_filename(name):
    m = CANVAS_RE.match(name)
    if not m:
        return None
    resub = RESUB_RE.search(Path(m["orig"]).stem)
    return {"name": m["name"], "uid": m["uid"], "late": bool(m["late"]),
            "order": (int(resub[1]) if resub else 0, int(m["sid"]))}


def list_files(folder):
    return sorted(p for p in folder.rglob("*")
                  if p.is_file() and not p.name.startswith(".") and "__MACOSX" not in p.parts)


# ---------------------------------------------------------------------------
# Gradebook (US5)
# ---------------------------------------------------------------------------
def read_gradebook(path, cfg):
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    if not rows:
        sys.exit(f"Gradebook {path} is empty.")
    header = rows[0]
    want = cfg["gradebook_column"]
    if not want:
        sys.exit(f"Which gradebook column? Pass --column \"<name>\". Columns: {', '.join(header)}")
    cols = [i for i, h in enumerate(header) if h.strip() == want or h.strip().startswith(want + " (")]
    if len(cols) != 1:
        sys.exit(f"Expected one gradebook column named '{want}', found {len(cols)}. "
                 f"Columns: {', '.join(header)}\nPass --column (or set gradebook_column in --settings).")
    if "ID" not in header:
        sys.exit("Gradebook has no 'ID' column.")
    return rows, cols[0]


def write_gradebook(rows, col, scores, out_path):
    """Canvas import: identity columns plus the assignment column. No submission -> blank (AC5.3)."""
    header = rows[0]
    keep = [i for i, h in enumerate(header) if h in ("Student", "ID", "SIS User ID", "SIS Login ID", "Section")]
    keep.append(col)
    id_col = header.index("ID")
    output = {}
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow([header[i] for i in keep])
        for row in rows[1:]:
            row = row + [""] * (len(header) - len(row))
            uid = row[id_col].strip()
            if uid:  # student row (the "Points Possible" row has no ID and is copied as is)
                row[col] = fmt(scores[uid]) if uid in scores else ""
                output[uid] = row[col]
            w.writerow([row[i] for i in keep])
    return output


def fmt(n):
    return f"{n:g}"


# ---------------------------------------------------------------------------
# Review report (US6)
# ---------------------------------------------------------------------------
def md(text):
    return text.replace("<", "&lt;").replace("|", "\\|").replace("`", "'")


def write_review(r, spec, out_path, show_answers):
    who, total = r["display"], max_score(spec)
    L = [f"# Grader review: {spec['title']}", "",
         f"Generated {datetime.now():%Y-%m-%d %H:%M} from `{r['input']}`. {rules_text(spec)}", "",
         f"- Graded: {len(r['graded'])}",
         f"- Unparseable (score 0): {len(r['unparseable'])}",
         f"- With flags: {sum(1 for g in r['graded'].values() if g['flags'])}",
         f"- Superseded: {len(r['superseded'])}",
         f"- File names not matching Canvas pattern: {len(r['unmatched_filename'])}",
         f"- Submissions not in gradebook: {len(r['not_in_gradebook'])}",
         f"- In gradebook with no submission (left blank): {len(r['no_submission'])}", ""]

    def section(title, items, empty="None."):
        L.extend([f"## {title}", ""])
        L.extend(items or [empty])
        L.append("")

    section("Unparseable files (score 0, ask student to revise)",
            [f"- {who(u)}: `{u_['file']}`: {u_['reason']}" for u, u_ in r["unparseable"].items()])
    section("File names that don't match the Canvas pattern (not graded)",
            [f"- `{f}`" for f in r["unmatched_filename"]])
    section("Submissions whose user ID isn't in the gradebook",
            [f"- {who(u)}: `{f}` (score {fmt(r['graded'][u]['score']) if u in r['graded'] else 0})"
             for u, f in r["not_in_gradebook"].items()])
    section("Superseded (older) submissions, not graded", [f"- `{f}`" for f in r["superseded"]])
    section("In gradebook with no submission (left blank)", [f"- {who(u)}" for u in r["no_submission"]])

    rows = ["Click a student to see all of their answers.", "",
            "| Student | Score | Problems | Sets complete | Flags | Late |", "|---|---|---|---|---|---|"]
    for u, g in sorted(r["graded"].items(), key=lambda kv: who(kv[0])):
        rows.append(f"| [{md(who(u))}]({page_path(who(u))}) | {fmt(g['score'])}/{fmt(total)} "
                    f"| {ratio(g['problems_done'])} | {', '.join(map(str, g['sets_complete'])) or '-'} "
                    f"| {len(g['flags']) or ''} | {'LATE' if g['late'] else ''} |")
    for u, u_ in sorted(r["unparseable"].items(), key=lambda kv: who(kv[0])):
        rows.append(f"| {md(who(u))} | 0/{fmt(total)} | - | unparseable | | {'LATE' if u_['late'] else ''} |")
    section("Scores", rows)

    flagged = []
    for u, g in sorted(r["graded"].items(), key=lambda kv: who(kv[0])):
        if not g["flags"]:
            continue
        flagged.extend([f"### {md(who(u))}: {fmt(g['score'])}/{fmt(total)}", "",
                        f"File: `{g['file']}` · [All answers]({page_path(who(u))})", ""])
        for tag, kind, text in g["flags"]:
            label, part = tag.rsplit("-", 1)
            part = "First attempt" if part == "attempt" else "Solution"
            flagged.append(f"- **{label}** {part}: {FLAG_NAMES[kind]}" + (f': "{md(truncate(text))}"' if text.strip() else ""))
        flagged.append("")
    section("Flags by student", flagged)

    if show_answers:
        L.extend(["## Answers by problem part", ""])
        for prob in spec["problems"]:
            for label in prob["parts"]:
                L.extend([f"### {label} First attempt ({prob['type'] or 'problem'})", ""])
                for u, g in sorted(r["graded"].items(), key=lambda kv: who(kv[0])):
                    text = g["answers"].get(f"{label}-attempt")
                    L.append(f"- {md(who(u))}: " + (f'"{md(truncate(text))}"' if text and text.strip() else "*(empty)*"))
                L.append("")
    out_path.write_text("\n".join(L), encoding="utf-8")


# ---------------------------------------------------------------------------
# One readable page per student
# ---------------------------------------------------------------------------
def page_path(display):
    """'Ortiz, Jamie (1009)' -> 'students/Ortiz_Jamie_1009.md'"""
    return "students/" + re.sub(r"\W+", "_", display).strip("_") + ".md"


def fenced(text, code):
    """Answer text as a code block, keeping indentation, so it reads like it did in VS Code."""
    lines = text.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    fence = "```"
    while fence in text:
        fence += "`"
    return [fence + ("python" if code else "text"), *lines, fence]


def answer_parts(prob, g):
    """Yields (label, part name, text or None if blank, is code, flag names) for each answer to show (AC8.4)."""
    flags = {}
    for tag, kind, _ in g["flags"]:
        flags.setdefault(tag, []).append(FLAG_NAMES[kind])
    for label in prob["parts"]:
        for kind, name in (("attempt", "First attempt"), ("solution", "Solution")):
            tag = f"{label}-{kind}"
            text = g["answers"].get(tag)
            blank = not (text and text.strip())
            if kind == "solution" and blank and tag not in flags:
                continue  # Solution is optional; skip empty ones
            yield label, name, None if blank else text, tag in g["code_tags"], flags.get(tag, [])


def type_text(prob):
    """' (Trace)' or '' when the heading has no type."""
    return f" ({prob['type']})" if prob["type"] else ""


def write_student_page(display, g, spec, out_path):
    sets_text = ", ".join(map(str, g["sets_complete"])) or "none"
    L = [f"# {display}: {fmt(g['score'])}/{fmt(max_score(spec))}", "",
         f"- File: `{g['file']}`" + ("  (**LATE**)" if g["late"] else ""),
         f"- Problems done: {ratio(g['problems_done'])}",
         f"- Sets complete: {sets_text}", ""]
    for s in spec["sets"]:
        incomplete = g["sets_incomplete"].get(s["set"])
        status = "complete" if not incomplete else f"**incomplete**: {progress_text(incomplete)}"
        L.extend([f"## {set_name(s)} ({ratio(g['set_problems'][s['set']])} done): {status}", ""])
        for prob in (p for p in spec["problems"] if p["set"] == s["set"]):
            L.extend([f"### P{prob['pid']}{type_text(prob)}: {'done' if prob['pid'] in g['done'] else '**not done**'}", ""])
            for label, name, text, code, flags in answer_parts(prob, g):
                L.append(f"**{label} {name}**" + "".join(f" ⚠️ *{f}*" for f in flags))
                L.append("")
                L.extend(["*(empty)*"] if text is None else fenced(text, code))
                L.append("")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(L), encoding="utf-8")


# ---------------------------------------------------------------------------
# HTML dashboard (US10)
# ---------------------------------------------------------------------------
DASHBOARD_CSS = """
:root { --bg: #fff; --fg: #1b1b1f; --muted: #62626b; --line: #dcdce2; --card: #f5f5f8;
        --ok: #1d7a3a; --bad: #b3261e; --warn: #8a5a00; --warn-bg: #fff4d6; --accent: #2f5fd0; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #17171a; --fg: #e8e8ec; --muted: #a0a0aa; --line: #34343b; --card: #222227;
          --ok: #6fd08c; --bad: #ff8a80; --warn: #ffd27a; --warn-bg: #3a2f12; --accent: #8fb0ff; }
}
* { box-sizing: border-box; }
body { margin: 0; padding: 24px 16px 64px; background: var(--bg); color: var(--fg);
       font: 15px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 1100px; margin: 0 auto; }
h1 { font-size: 1.5rem; margin: 0 0 4px; }
.meta { color: var(--muted); margin: 0 0 20px; word-break: break-all; }
.counts { display: grid; grid-template-columns: repeat(auto-fill, minmax(130px, 1fr)); gap: 8px; margin-bottom: 20px; }
.count { background: var(--card); border: 1px solid var(--line); border-radius: 8px; padding: 8px 12px; }
.count b { display: block; font-size: 1.4rem; }
.count span { color: var(--muted); font-size: .85rem; }
.lists details { border: 1px solid var(--line); border-radius: 8px; margin-bottom: 8px; padding: 6px 12px; }
.lists summary { cursor: pointer; font-weight: 600; }
.lists ul { margin: 6px 0; padding-left: 20px; }
.tools { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin: 24px 0 8px; }
.tools input[type=search] { flex: 1 1 220px; padding: 6px 10px; font: inherit; color: var(--fg);
                            background: var(--card); border: 1px solid var(--line); border-radius: 6px; }
.row, .head { display: grid; grid-template-columns: minmax(0, 3fr) 80px 80px minmax(0, 2fr) 60px 60px; gap: 8px;
              align-items: center; padding: 8px 12px; }
.head { font-weight: 600; color: var(--muted); border-bottom: 2px solid var(--line); }
.head button { all: unset; cursor: pointer; color: var(--accent); }
.student { border-bottom: 1px solid var(--line); }
.student > summary { list-style: none; cursor: pointer; }
.student > summary::-webkit-details-marker { display: none; }
.student > summary:hover, .student[open] > summary { background: var(--card); }
.student > summary .name::before { content: "▸ "; color: var(--muted); }
.student[open] > summary .name::before { content: "▾ "; }
.detail { padding: 4px 16px 16px 28px; }
.detail h3 { font-size: 1.05rem; margin: 18px 0 6px; }
.detail h4 { font-size: .95rem; margin: 12px 0 4px; }
.part { margin: 6px 0 2px; font-weight: 600; font-size: .9rem; }
pre { margin: 0 0 6px; padding: 8px 10px; background: var(--card); border: 1px solid var(--line); border-radius: 6px;
      white-space: pre-wrap; overflow-wrap: anywhere; font: 13px/1.4 ui-monospace, Consolas, monospace; }
.empty { color: var(--muted); font-style: italic; margin: 0 0 6px; }
.ok { color: var(--ok); } .bad { color: var(--bad); }
.flag { display: inline-block; margin-left: 6px; padding: 0 6px; border-radius: 4px; font-size: .8rem;
        font-weight: 500; color: var(--warn); background: var(--warn-bg); }
.late { font-weight: 600; color: var(--warn); }
.type { color: var(--muted); font-weight: 400; }
.cmp { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 12px; align-items: start; }
.key .part { color: var(--ok); }
.key pre { white-space: pre-wrap; border-left: 3px solid var(--ok); }
body.nokey .key { display: none; }
body.nokey .cmp { grid-template-columns: minmax(0, 1fr); }
@media (max-width: 800px) { .cmp { grid-template-columns: minmax(0, 1fr); gap: 0; } }
@media (max-width: 640px) {
  .row, .head { grid-template-columns: minmax(0, 1fr) 64px 56px 48px; }
  .row > :nth-child(4), .row > :nth-child(6), .head > :nth-child(4), .head > :nth-child(6) { display: none; }
}
"""

DASHBOARD_JS = """
const list = document.getElementById("students");
const rows = [...list.children];
const search = document.getElementById("search"), flagged = document.getElementById("flagged");
let sortKey = "name", asc = true;
function render() {
  const q = search.value.trim().toLowerCase();
  rows.sort((a, b) => {
    const d = sortKey === "score" ? a.dataset.score - b.dataset.score : a.dataset.name.localeCompare(b.dataset.name);
    return asc ? d : -d;
  });
  for (const r of rows) {
    r.hidden = (q && !r.dataset.name.toLowerCase().includes(q)) || (flagged.checked && r.dataset.flags === "0");
    list.appendChild(r);
  }
  document.getElementById("shown").textContent = rows.filter(r => !r.hidden).length;
}
for (const b of document.querySelectorAll("[data-sort]")) {
  b.addEventListener("click", () => {
    asc = sortKey === b.dataset.sort ? !asc : b.dataset.sort === "name";
    sortKey = b.dataset.sort;
    render();
  });
}
search.addEventListener("input", render);
flagged.addEventListener("change", render);
const keys = document.getElementById("keys");
if (keys) keys.addEventListener("change", () => document.body.classList.toggle("nokey", !keys.checked));
render();
"""


def write_dashboard(r, spec, out_path):
    """One self-contained page: inline CSS/JS, no network. All student text goes through html.escape (AC10.6)."""
    e = html.escape
    who, total = r["display"], max_score(spec)
    entries = [*r["graded"].items(), *r["unparseable"].items()]
    counts = [("Graded", len(r["graded"])), ("Unparseable", len(r["unparseable"])),
              ("Flagged", sum(1 for g in r["graded"].values() if g["flags"])),
              ("Late", sum(1 for _, x in entries if x["late"])), ("Superseded", len(r["superseded"])),
              ("Unmatched names", len(r["unmatched_filename"])), ("Not in gradebook", len(r["not_in_gradebook"])),
              ("No submission", len(r["no_submission"]))]
    lists = [("Unparseable files (score 0, ask student to revise)",
              [f"{who(u)}: {x['file']}: {x['reason']}" for u, x in r["unparseable"].items()]),
             ("File names that don't match the Canvas pattern (not graded)", r["unmatched_filename"]),
             ("Superseded (older) submissions, not graded", r["superseded"]),
             ("Submissions whose user ID isn't in the gradebook", [f"{who(u)}: {f}" for u, f in r["not_in_gradebook"].items()]),
             ("In gradebook with no submission (left blank)", [who(u) for u in r["no_submission"]])]

    def detail(g):
        H = [f'<p class="meta">Problems done: {ratio(g["problems_done"])}</p>']
        for s in spec["sets"]:
            incomplete = g["sets_incomplete"].get(s["set"])
            status = ('<span class="ok">complete</span>' if not incomplete
                      else f'<span class="bad">incomplete: {e(progress_text(incomplete))}</span>')
            H.append(f"<h3>{e(set_name(s))} ({ratio(g['set_problems'][s['set']])} done): {status}</h3>")
            for prob in (p for p in spec["problems"] if p["set"] == s["set"]):
                done = ('<span class="ok">done</span>' if prob["pid"] in g["done"]
                        else '<span class="bad">not done</span>')
                H.append(f'<h4>P{e(prob["pid"])} <span class="type">{e(type_text(prob))}</span>: {done}</h4>')
                for label, parts in itertools.groupby(answer_parts(prob, g), key=lambda p: p[0]):
                    mine = []
                    for _, name, text, _, flags in parts:
                        mine.append(f'<div class="part">{e(label)} {name}'
                                    + "".join(f'<span class="flag">⚠ {e(f)}</span>' for f in flags) + "</div>")
                        mine.append('<p class="empty">(empty)</p>' if text is None else f"<pre>{e(text.strip(chr(10)))}</pre>")
                    key = spec.get("solutions", {}).get(label)
                    if key is None:
                        H.extend(mine)
                        continue
                    H.append(f'<div class="cmp"><div>{"".join(mine)}</div><div class="key">'
                             f'<div class="part">{e(label)} Answer key</div><pre>{e(key)}</pre></div></div>')
        return "\n".join(H)

    students = []
    for u, x in sorted(entries, key=lambda kv: who(kv[0])):
        graded = u in r["graded"]
        n_flags = len(x["flags"]) if graded else 0
        sets = e(", ".join(map(str, x["sets_complete"])) or "none") if graded else '<span class="bad">unparseable</span>'
        body = (detail(x) if graded else f'<p class="bad">Unparseable: {e(x["reason"])}</p>')
        students.append(
            f'<details class="student" data-name="{e(who(u))}" data-score="{x["score"]}" data-flags="{n_flags}">'
            f'<summary class="row"><span class="name">{e(who(u))}</span><span>{fmt(x["score"])}/{fmt(total)}</span>'
            f'<span>{ratio(x["problems_done"]) if graded else "-"}</span><span>{sets}</span><span>{n_flags or ""}</span><span class="late">{"LATE" if x["late"] else ""}</span>'
            f'</summary><div class="detail"><p class="meta">File: {e(x["file"])}</p>\n{body}</div></details>')

    sections = "".join(f"<details><summary>{e(t)} ({len(items)})</summary>"
                       + ("<ul>" + "".join(f"<li>{e(i)}</li>" for i in items) + "</ul>" if items else "<p>None.</p>")
                       + "</details>" for t, items in lists)
    keys_toggle = ('<label><input type="checkbox" id="keys" checked> Answer key</label>'
                   if spec.get("solutions") else "")
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Grader Dashboard</title><style>{DASHBOARD_CSS}</style></head>
<body><main>
<h1>{e(spec["title"])}</h1>
<p class="meta">Grader dashboard · generated {datetime.now():%Y-%m-%d %H:%M} from {e(r["input"])}. {e(rules_text(spec))}</p>
<div class="counts">{"".join(f'<div class="count"><b>{n}</b><span>{e(t)}</span></div>' for t, n in counts)}</div>
<div class="lists">{sections}</div>
<div class="tools"><input type="search" id="search" placeholder="Filter by name" aria-label="Filter by name">
<label><input type="checkbox" id="flagged"> Flagged only</label>{keys_toggle}<span class="meta" style="margin:0">
<span id="shown">{len(students)}</span> shown · click a student to see their answers</span></div>
<div class="head"><button data-sort="name">Student ↕</button><button data-sort="score">Score ↕</button>
<span>Problems</span><span>Sets complete</span><span>Flags</span><span>Late</span></div>
<div id="students">
{chr(10).join(students)}
</div>
</main><script>{DASHBOARD_JS}</script></body></html>
"""
    out_path.write_text(page, encoding="utf-8")


# ---------------------------------------------------------------------------
# Settings, worksheet summary, student checker
# ---------------------------------------------------------------------------
def load_config(settings_path=None, per_set=None, column=None):
    """CONFIG, then the --settings JSON file on top, then command-line options (US15)."""
    cfg = copy.deepcopy(CONFIG)
    if settings_path:
        try:
            settings = json.loads(Path(settings_path).read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as e:
            sys.exit(f"Can't read settings file {settings_path}: {e}")
        unknown = sorted(set(settings) - set(CONFIG) - {"_note"})
        if unknown:
            sys.exit(f"Unknown setting(s) in {settings_path}: {', '.join(unknown)}. Known: {', '.join(CONFIG)}")
        for key, value in settings.items():
            if key == "_note":
                continue
            cfg[key] = {**cfg[key], **value} if isinstance(cfg[key], dict) else value
    if per_set is not None:
        cfg["problems_per_set"]["default"] = per_set
    if column:
        cfg["gradebook_column"] = column
    return cfg


def load_spec(worksheet, cfg):
    try:
        cells = load_notebook(Path(worksheet))
    except (OSError, Unparseable) as e:
        sys.exit(f"Can't read the blank worksheet {worksheet}: {e}")
    return build_spec(cells, cfg, Path(worksheet).stem)


def describe(spec):
    """What the grader found in the worksheet, so you can check it before grading."""
    L = [spec["title"], rules_text(spec), ""]
    for s in spec["sets"]:
        L.append(f"{set_name(s)}: {s['problems']} problem(s), {s['needed']} needed, {fmt(s['points'])} point(s)")
        for p in (p for p in spec["problems"] if p["set"] == s["set"]):
            notes = [f"starter code x{len(spec['starter_code'][p['pid']])}"] if p["pid"] in spec["starter_code"] else []
            notes += [f"{t} pre-filled" for t in spec["prefill"] if t.split("(")[0].rsplit("-", 1)[0] == p["pid"]]
            L.append(f"  P{p['pid']}{type_text(p)} {p['title']}".rstrip()
                     + f"  parts: {', '.join(p['parts'])}" + (f"  [{'; '.join(notes)}]" if notes else ""))
    L.append(f"\n{len(spec['problems'])} problems, {len(spec['tags'])} answer cells.")
    return "\n".join(L)


CHECKER_TEMPLATE = Path(__file__).with_name("check_worksheet.py")
CHECKER_MARKER = "SPEC = None  # filled in by grade_worksheet.py --make-checker"


def make_checker(spec, out_path, worksheet):
    """Writes the student self-check script: check_worksheet.py with this worksheet's spec built in (US13)."""
    source = CHECKER_TEMPLATE.read_text(encoding="utf-8")
    if CHECKER_MARKER not in source:
        sys.exit(f"{CHECKER_TEMPLATE} has no line '{CHECKER_MARKER}'.")
    student_spec = {k: v for k, v in spec.items() if k != "solutions"}  # the checker doesn't need the key
    body = (f"# Built {datetime.now():%Y-%m-%d %H:%M} from {Path(worksheet).name} by grade_worksheet.py --make-checker.\n"
            f"# {rules_text(spec)}\nSPEC = {pprint.pformat(student_spec, width=110, sort_dicts=False)}")
    out_path.write_text(source.replace(CHECKER_MARKER, body), encoding="utf-8")
    return out_path


# ---------------------------------------------------------------------------
# Main (US1)
# ---------------------------------------------------------------------------
def grade_folder(folder, spec, grade=None):
    """Grades each student's latest file. grade(path) -> result dict (default: the notebook grader with spec);
    it raises Unparseable for a file it can't read (grade_lab.py passes its own)."""
    grade = grade or (lambda path: grade_cells(load_notebook(path), spec))
    r = {"graded": {}, "unparseable": {}, "superseded": [], "unmatched_filename": [], "names": {}}
    latest = {}
    for path in list_files(folder):
        info = parse_filename(path.name)
        if info is None:
            r["unmatched_filename"].append(path.name)
            continue
        r["names"].setdefault(info["uid"], info["name"])
        prev = latest.get(info["uid"])
        if prev is None or info["order"] > prev[1]["order"]:
            if prev:
                r["superseded"].append(prev[0].name)
            latest[info["uid"]] = (path, info)
        else:
            r["superseded"].append(path.name)

    for uid, (path, info) in latest.items():
        try:  # one bad file never stops the batch (AC1.3)
            g = grade(path)
            r["graded"][uid] = {"file": path.name, "late": info["late"], **g}
        except Unparseable as e:
            r["unparseable"][uid] = {"file": path.name, "late": info["late"], "score": 0, "reason": str(e)}
        except Exception as e:
            r["unparseable"][uid] = {"file": path.name, "late": info["late"], "score": 0,
                                     "reason": f"grader error: {type(e).__name__}: {e}"}
    r["superseded"].sort()
    return r


def main(argv=None):
    ap = argparse.ArgumentParser(description="Grade practice worksheets for completion.")
    ap.add_argument("submissions", nargs="?", type=Path, help="Canvas 'Download Submissions' zip, or a folder of files")
    ap.add_argument("--worksheet", required=True, type=Path,
                    help="the blank worksheet .ipynb you gave students (sets, problems, and parts are read from it)")
    ap.add_argument("--gradebook", type=Path, help="Canvas gradebook export CSV")
    ap.add_argument("--column", help="gradebook assignment column (or gradebook_column in --settings)")
    ap.add_argument("--per-set", type=int, metavar="N",
                    help="problems a student must finish for a set to count (default: CONFIG, currently "
                         f"{CONFIG['problems_per_set']['default']})")
    ap.add_argument("--settings", type=Path, help="JSON file overriding CONFIG for this assignment")
    ap.add_argument("--out", type=Path, default=Path("grader_output"), help="output folder")
    ap.add_argument("--answers", action="store_true", help="add a section with every student's answer per part")
    ap.add_argument("--describe", action="store_true", help="print what was found in the worksheet and stop")
    ap.add_argument("--make-checker", nargs="?", type=Path, const=True, metavar="FILE",
                    help="write the student self-check script (default: check_<worksheet name>.py)")
    args = ap.parse_args(argv)
    try:  # worksheet titles and answers can contain any character; don't crash on Windows consoles
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        pass
    cfg = load_config(args.settings, args.per_set, args.column)
    spec = load_spec(args.worksheet, cfg)

    if args.describe:
        print(describe(spec))
        return
    if args.make_checker:
        path = Path(f"check_{spec['name']}.py") if args.make_checker is True else args.make_checker
        print(f"Student checker: {make_checker(spec, path, args.worksheet)}  ({rules_text(spec)})")
    if not args.submissions:
        if not args.make_checker:
            ap.error("give the submissions zip or folder (or --describe / --make-checker)")
        return
    if not args.submissions.exists():
        sys.exit(f"Not found: {args.submissions}")
    gradebook = read_gradebook(args.gradebook, cfg) if args.gradebook else None
    r = grade_submissions(args.submissions, spec)
    write_outputs(r, spec, args.out, gradebook, args.gradebook, args.submissions,
                  {"file": str(args.worksheet), "title": spec["title"], "max_score": max_score(spec),
                   "rules": rules_text(spec), "sets": spec["sets"]}, args.answers)


def grade_submissions(submissions, spec, grade=None):
    """grade_folder on a folder, or on a zip extracted to a temp folder (the zip is untouched)."""
    with tempfile.TemporaryDirectory() as tmp:
        if submissions.is_file():
            with zipfile.ZipFile(submissions) as z:
                z.extractall(tmp)
            return grade_folder(Path(tmp), spec, grade)
        return grade_folder(submissions, spec, grade)


def write_outputs(r, spec, out, gradebook, gradebook_path, submissions, worksheet_info, show_answers):
    """Gradebook import CSV, review.md, student pages, dashboard.html and results.json, then a summary."""
    out.mkdir(parents=True, exist_ok=True)
    scores = {u: g["score"] for u, g in r["graded"].items()} | {u: 0 for u in r["unparseable"]}
    gb_names, gb_out, out_csv = {}, {}, None
    if gradebook:
        rows, col = gradebook
        h = rows[0]
        id_col, name_col = h.index("ID"), h.index("Student") if "Student" in h else None
        for row in rows[1:]:
            if len(row) > id_col and row[id_col].strip() and name_col is not None:
                gb_names[row[id_col].strip()] = row[name_col].strip()
        out_csv = out / "gradebook_import.csv"
        if out_csv.resolve() == Path(gradebook_path).resolve():
            sys.exit("Output CSV would overwrite the input gradebook; choose another --out.")
        gb_out = write_gradebook(rows, col, scores, out_csv)
    r["not_in_gradebook"] = {u: (r["graded"].get(u) or r["unparseable"][u])["file"]
                             for u in sorted(scores) if gradebook and u not in gb_names}
    r["no_submission"] = [u for u in gb_names if u not in scores]
    r["gradebook_output"] = gb_out
    r["display"] = lambda u: f"{gb_names.get(u) or r['names'].get(u, '?')} ({u})"
    r["input"] = str(submissions)
    r["worksheet"] = worksheet_info

    for u, entry in [*r["graded"].items(), *r["unparseable"].items()]:
        entry["student"] = r["display"](u)

    review = out / "review.md"
    write_review(r, spec, review, show_answers)
    students = out / "students"
    for old in students.glob("*.md"):  # pages from an earlier run
        old.unlink()
    for u, g in r["graded"].items():
        write_student_page(r["display"](u), g, spec, out / page_path(r["display"](u)))
    dashboard = out / "dashboard.html"
    write_dashboard(r, spec, dashboard)
    results = out / "results.json"
    results.write_text(json.dumps({k: v for k, v in r.items() if k != "display"}, indent=1, ensure_ascii=False),
                       encoding="utf-8")

    print(f"Worksheet:   {spec['title']}. {rules_text(spec)}")
    print(f"Graded:      {len(r['graded'])}")
    print(f"Unparseable: {len(r['unparseable'])}")
    print(f"Flagged:     {sum(1 for g in r['graded'].values() if g['flags'])}")
    print(f"Superseded:  {len(r['superseded'])}   Unmatched names: {len(r['unmatched_filename'])}   "
          f"Not in gradebook: {len(r['not_in_gradebook'])}")
    if out_csv:
        print(f"Gradebook import: {out_csv}")
    else:
        print("No --gradebook given, so no Canvas import CSV was written.")
    print(f"Review:           {review}")
    print(f"Student pages:    {students}")
    print(f"Dashboard:        {dashboard}")
    print(f"Results:          {results}")


if __name__ == "__main__":
    main()
