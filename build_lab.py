"""Check a lab's Markdown and build the page data the launcher serves.

    python build_lab.py labs/loops.md

Writes labs/loops.json (the current version) and versions/loops-<version>.json (kept forever, because the
grader grades each answers file against the version it was made from), and updates index.json, the lab list the
launcher reads (default: beside versions/, i.e. labs/../index.json). The format is in labs/README.md.

index.json: {"format": "cisc179-index", "format_version": 1, "updated_at", "labs": [{"lab", "title", "version",
"note", "built_at", "file" (the lab's .json, relative to index.json), "sets", "problems", "parts"}]}. A new lab is
added at the end (the launcher treats the last lab as the newest); a rebuilt lab keeps its place. Other keys, such
as "launcher": {"version": "2026.12.05", "note": "..."} (edit it by hand when a new cisc179.py is on Canvas), are kept.

Checks, and stops before writing anything if one fails: malformed headings, duplicate sets, problems or
labels, a part with no solution, a part of a multi-part problem with no question, and any label that the
previous build had but this one doesn't (a renamed or removed label orphans students' saved answers; pass
--allow-removed if you mean it).

Runs on the instructor's computer only. Needs: pip install markdown
"""
import argparse
import copy
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import markdown

# grade_worksheet.py holds the grading rules; the page counts a set complete exactly when the grader would.
# The instructor's master copy is one folder up (grader/). A download of the repo has only the copy beside this file.
HERE = Path(__file__).resolve().parent
RULES, MASTER = HERE / "grade_worksheet.py", HERE.parent / "grade_worksheet.py"
sys.path.insert(0, str(MASTER.parent if MASTER.exists() else HERE))
import grade_worksheet as gw  # noqa: E402

if MASTER.exists() and RULES.exists() and MASTER.read_text(encoding="utf-8") != RULES.read_text(encoding="utf-8"):
    print(f"Note: {RULES.name} here differs from ../{RULES.name}. Copy it over and commit it before you push:\n"
          f"      copy ..\\{RULES.name} .", file=sys.stderr)

SET_RE = re.compile(r"^##\s+Set\s+(\d+)\s*:?\s*(.*)$", re.I)
PROBLEM_RE = re.compile(r"^###\s+P(\d+)\.(\d+)\s*(?:\(([^)]*)\))?\s*(.*)$")
PART_RE = re.compile(r"^####\s+(\([^()\s]+\)\s+)?(code|text|vscode)\s*$", re.I)
SECTION_RE = re.compile(r"^#####\s+(start|solution)\s*$", re.I)
HEADING_RE = re.compile(r"^(#{1,5})\s")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
VIDEO_RE = re.compile(r"^\*(Video:.*)\*\s*$")
LAB_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")   # the launcher's rule: a lab id is part of an address
RESERVED = {"api", "hello"}   # the launcher's own addresses
INDEX_FORMAT = "cisc179-index"
PAGE_KEYS = {"byline", "note", "lab_id"}  # front-matter keys that aren't grading rules
CODE_TYPES = ("code", "vscode")  # a vscode part is a code part written in VS Code (the page links it to a .py file)
# The text a vscode part with no '##### Start' begins with: the first line of its .py file. Being the part's starting
# text, it doesn't count as an attempt, on the page or in the grader.
VSCODE_START = "# {label}: this file is linked to your lab page. Save (Ctrl+S) to send it to the page."


class LabError(Exception):
    pass


# ---------------------------------------------------------------------------
# Markdown to HTML (same as make_html_worksheet.py, so both render alike)
# ---------------------------------------------------------------------------
def tidy(md):
    """Jupyter renders lists and fences that touch the line above; Python-Markdown needs a blank line."""
    out, fence = [], False
    for line in md.split("\n"):
        is_fence = line.lstrip().startswith("```")
        is_list = re.match(r"^\s*([-*]|\d+\.)\s", line) and not fence
        prev = out[-1] if out else ""
        prev_list = re.match(r"^\s*([-*]|\d+\.)\s", prev) or prev.startswith("    ")
        if (is_fence and not fence or is_list and not prev_list) and prev.strip():
            out.append("")
        out.append(line)
        if is_fence:
            fence = not fence
            if not fence:
                out.append("")
    return "\n".join(out)


def html(md):
    return markdown.markdown(tidy(md), extensions=["fenced_code", "tables", "sane_lists"]) if md.strip() else ""


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------
def front_matter(lines):
    """('---', 'key: value', ..., '---', body...) -> ({key: value}, body start). Values are JSON when they parse."""
    if not lines or lines[0].strip() != "---":
        return {}, 0
    meta = {}
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return meta, i + 1
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise LabError(f"line {i + 1}: front matter lines look like 'key: value', got {line!r}")
        if key.strip() == "lab_id" and "lab_id" in meta:
            raise LabError(f"line {i + 1}: lab_id is specified more than once")
        value = value.strip()
        try:
            meta[key.strip()] = json.loads(value)
        except json.JSONDecodeError:
            meta[key.strip()] = value
    raise LabError("the front matter starting on line 1 has no closing '---' line")


def unfence(text):
    """The inside of a text that is exactly one fenced block, else None."""
    lines = text.strip("\n").split("\n")
    m = FENCE_RE.match(lines[0]) if lines else None
    if not m or len(lines) < 2 or lines[-1].strip() != m.group(1):
        return None
    inner = lines[1:-1]
    if any(line.strip().startswith(m.group(1)) for line in inner):
        return None
    return "\n".join(inner)


def parse(text):
    """Lab Markdown -> (meta, title, intro, sets) with raw Markdown in each field. Raises LabError listing every problem."""
    lines = text.replace("\r\n", "\n").split("\n")
    meta, start = front_matter(lines)
    errors, title, intro, sets = [], None, [], []
    prob = part = None
    section = None  # where body lines go: "intro", "stem", "question", "start", "solution"
    fence = None

    def where(i):
        return f"line {i + 1}"

    for i in range(start, len(lines)):
        line = lines[i]
        m = FENCE_RE.match(line)
        if fence:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line.strip()[len(m.group(1)):].strip():
                fence = None
        elif m:
            fence = m.group(1)
        elif HEADING_RE.match(line):
            level = len(HEADING_RE.match(line).group(1))
            if level == 1 and title is None and not sets:
                title, section = line[1:].strip(), "intro"
                continue
            if not sets and level >= 2 and not SET_RE.match(line):
                pass  # the intro may have its own headings
            elif level == 2:
                sm = SET_RE.match(line)
                if not sm:
                    errors.append(f"{where(i)}: after the first set, a '## ' heading must be '## Set N: title', got {line!r}")
                    continue
                n = int(sm.group(1))
                if any(s["n"] == n for s in sets):
                    errors.append(f"{where(i)}: Set {n} appears twice")
                sets.append({"n": n, "title": sm.group(2).strip(), "problems": [], "line": i + 1})
                prob = part = section = None
                continue
            elif level == 3:
                pm = PROBLEM_RE.match(line)
                if not pm:
                    errors.append(f"{where(i)}: a '### ' heading must be '### P<set>.<n> (Type) title', got {line!r}")
                    continue
                pid = f"{pm.group(1)}.{pm.group(2)}"
                if int(pm.group(1)) != sets[-1]["n"]:
                    errors.append(f"{where(i)}: P{pid} is under Set {sets[-1]['n']}")
                if any(p["id"] == pid for s in sets for p in s["problems"]):
                    errors.append(f"{where(i)}: P{pid} appears twice")
                prob = {"id": pid, "kind": (pm.group(3) or "").strip(), "title": pm.group(4).strip(), "video": "",
                        "stem": [], "parts": [], "line": i + 1}
                sets[-1]["problems"].append(prob)
                part, section = None, "stem"
                continue
            elif level == 4:
                qm = PART_RE.match(line)
                if not qm:
                    errors.append(f"{where(i)}: a '#### ' heading must be '#### (a) code', '#### (a) text', "
                                  f"'#### (a) vscode', or the same without '(a)', got {line!r}")
                    continue
                if prob is None:
                    errors.append(f"{where(i)}: part heading before any '### P' problem")
                    continue
                short = (qm.group(1) or "").strip()
                if qm.group(2).lower() == "vscode" and not re.fullmatch(r"(\([A-Za-z0-9]+\))?", short):
                    errors.append(f"{where(i)}: a vscode part's name may have only letters and digits, like '(b)', "
                                  f"because it names the student's .py file; got {short!r}")
                part = {"label": prob["id"] + short, "short": short, "type": qm.group(2).lower(),
                        "question": [], "start": None, "solution": None, "line": i + 1}
                prob["parts"].append(part)
                section = "question"
                continue
            elif level == 5:
                xm = SECTION_RE.match(line)
                if not xm:
                    errors.append(f"{where(i)}: a '##### ' heading must be '##### Start' or '##### Solution', got {line!r}")
                    continue
                if part is None:
                    errors.append(f"{where(i)}: '{line.strip()}' before any '#### ' part heading")
                    continue
                name = xm.group(1).lower()
                if part[name] is not None:
                    errors.append(f"{where(i)}: {part['label']} has two '##### {name.title()}' sections")
                elif name == "start" and part["solution"] is not None:
                    errors.append(f"{where(i)}: in {part['label']}, '##### Start' must come before '##### Solution'")
                part[name], section = [], name
                continue
            elif level == 1:
                errors.append(f"{where(i)}: only one '# ' title is allowed, at the top")
                continue
        # an ordinary line: add it to whatever we're in
        if section == "intro":
            intro.append(line)
        elif section == "stem":
            prob["stem"].append(line)
        elif section == "question":
            part["question"].append(line)
        elif section in ("start", "solution"):
            part[section].append(line)
        elif line.strip() and sets:
            errors.append(f"{where(i)}: text between '## Set {sets[-1]['n']}' and its first problem isn't shown; "
                          "move it into a problem")
        elif line.strip() and not sets and title is None:
            errors.append(f"{where(i)}: text before the '# ' title")

    if fence:
        errors.append(f"a ``` block is never closed (it opened with {fence})")
    if title is None:
        errors.append("no '# Title' line")
    if not sets:
        errors.append("no '## Set N: title' sections")

    # Join lines and check each problem and part.
    labels = {}
    for s in sets:
        if not s["problems"]:
            errors.append(f"line {s['line']}: Set {s['n']} has no problems")
        for p in s["problems"]:
            stem = "\n".join(p.pop("stem")).strip("\n")
            first = stem.strip().split("\n", 1)[0] if stem.strip() else ""
            vm = VIDEO_RE.match(first)
            if vm:
                p["video"], stem = vm.group(1), stem.strip().split("\n", 1)[1] if "\n" in stem.strip() else ""
            p["stem"] = stem.strip("\n")
            if not p["parts"]:
                errors.append(f"line {p['line']}: P{p['id']} has no parts (add '#### code', '#### text' or '#### vscode')")
            if len(p["parts"]) > 1 and any(not x["short"] for x in p["parts"]):
                errors.append(f"line {p['line']}: P{p['id']} has several parts, so each needs a name like '#### (a) code'")
            for x in p["parts"]:
                if x["label"] in labels:
                    errors.append(f"line {x['line']}: label {x['label']} also used on line {labels[x['label']]}")
                labels[x["label"]] = x["line"]
                x["question"] = "\n".join(x["question"]).strip("\n")
                if len(p["parts"]) > 1 and not x["question"].strip():
                    errors.append(f"line {x['line']}: {x['label']} has no question")
                if x["solution"] is None or not "\n".join(x["solution"]).strip():
                    errors.append(f"line {x['line']}: {x['label']} has no solution (add '##### Solution' and the answer)")
                x["solution"] = "\n".join(x["solution"] or []).strip("\n")
                prefill = "\n".join(x.pop("start") or []).strip("\n")
                if prefill and x["type"] in CODE_TYPES:
                    inner = unfence(prefill)
                    if inner is None:
                        errors.append(f"line {x['line']}: {x['label']} is a {x['type']} part, so its '##### Start' "
                                      "must be one ```python block and nothing else")
                    prefill = inner or ""
                if x["type"] == "vscode" and not prefill:
                    prefill = VSCODE_START.format(label=x["label"])
                x["prefill"] = prefill
    if errors:
        raise LabError("\n".join(errors))
    return meta, title, "\n".join(intro).strip("\n"), sets


# ---------------------------------------------------------------------------
# Rules and output
# ---------------------------------------------------------------------------
def lab_config(meta):
    """grade_worksheet.CONFIG with the lab's front-matter rules on top (merged like --settings)."""
    cfg = copy.deepcopy(gw.CONFIG)
    unknown = sorted(set(meta) - set(cfg) - PAGE_KEYS)
    if unknown:
        raise LabError(f"unknown front-matter key(s): {', '.join(unknown)}. "
                       f"Known: {', '.join(sorted(PAGE_KEYS))}, {', '.join(cfg)}")
    for key, value in meta.items():
        if key in PAGE_KEYS:
            continue
        if key == "problems_per_set" and isinstance(value, int):
            value = {"default": value}
        if isinstance(cfg[key], dict) and not isinstance(value, dict):
            raise LabError(f"front matter: {key} must be a JSON object like {{\"3\": 2}}, got {value!r}")
        cfg[key] = {**cfg[key], **value} if isinstance(cfg[key], dict) else value
    return cfg


def rules(sets, cfg):
    """The page's copy of the grading rules: same results as grade_worksheet.build_spec on the notebook."""
    starter = {}
    for s in sets:
        for p in s["problems"]:
            code = []
            if cfg["auto_starter_code"]:
                for md in [p["stem"]] + [x["question"] for x in p["parts"]]:
                    code += gw.CODE_BLOCK_RE.findall(md)
            code += cfg["starter_code"].get(p["id"], [])
            code = list(dict.fromkeys(c.strip("\n") for c in code if gw.compact(c)))
            if code:
                starter[p["id"]] = code
    per_set = {}
    for s in sets:
        needed = gw.for_set(cfg["problems_per_set"], s["n"], cfg["problems_per_set"].get("default", 1))
        per_set[str(s["n"])] = {"needed": min(needed, len(s["problems"])),
                                "points": gw.for_set(cfg["points"], s["n"], cfg["default_points"])}
    return {"minLength": cfg["min_length"], "starter": starter, "allowedShort": cfg["allowed_short_answers"],
            "placeholders": cfg["placeholders"], "sets": per_set}


def build(md_path):
    """Lab Markdown file -> page data (without version/built_at). Raises LabError."""
    md_path = Path(md_path)
    meta, title, intro, sets = parse(md_path.read_text(encoding="utf-8-sig"))
    lab = meta.get("lab_id")
    if not isinstance(lab, str) or not LAB_ID.fullmatch(lab) or lab.lower() in RESERVED:
        raise LabError("front matter must include a permanent lab_id: a string of 1-64 letters, digits, - or _, "
                       "starting with a letter or digit and not " + " or ".join(sorted(RESERVED)) + ". "
                       "For an existing lab use its original id; never change it after publishing.")
    cfg = lab_config(meta)
    out_sets = [{"n": s["n"], "title": s["title"], "problems": [
        {"id": p["id"], "kind": p["kind"], "title": p["title"], "video": p["video"], "stem_html": html(p["stem"]),
         "parts": [{"label": x["label"], "short": x["short"], "type": x["type"], "prefill": x["prefill"],
                    "prompt_html": html(x["question"]), "solution_html": html(x["solution"])} for x in p["parts"]]}
        for p in s["problems"]]} for s in sets]
    return {"lab": lab, "id": lab, "title": title, "byline": str(meta.get("byline", "")),
            "intro_html": html(intro), "note": str(meta.get("note", "")), "rules": rules(sets, cfg), "sets": out_sets}


def content_version(data):
    """Hash of everything students see or are graded on; the note and build time don't count."""
    body = {k: v for k, v in data.items() if k not in ("note", "version", "built_at")}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]


def labels(data):
    return [x["label"] for s in data["sets"] for p in s["problems"] for x in p["parts"]]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("lab", type=Path, help="the lab's .md file")
    output = ap.add_mutually_exclusive_group()
    output.add_argument("-o", "--out", type=Path, help="the .json to write (default: <lab_id>.json next to the .md)")
    output.add_argument("--out-dir", type=Path, help="write <lab_id>.json in this folder")
    ap.add_argument("--versions", type=Path, help="folder for old versions (default: versions/ beside the .json's folder)")
    ap.add_argument("--allow-removed", action="store_true", help="build even if labels were renamed or removed")
    ap.add_argument("--index", type=Path, help="the lab list to update (default: index.json beside versions/)")
    ap.add_argument("--no-index", action="store_true", help="don't update index.json")
    ap.add_argument("--preview", type=Path, metavar="HTML", help="also write a page to open in a browser and look at "
                    "(keeps answers in that tab only; Run and saving to a file need "
                    "launcher/cisc179.py)")
    a = ap.parse_args(argv)
    try:
        data = build(a.lab)
    except LabError as e:
        print(f"{a.lab}: not built. Fix these and run again:\n" + "\n".join("  " + x for x in str(e).split("\n")),
              file=sys.stderr)
        return 1
    out = a.out or (a.out_dir or a.lab.parent) / f"{data['lab']}.json"
    versions = a.versions or out.resolve().parent.parent / "versions"
    index_path = None if a.no_index else (a.index or out.resolve().parent.parent / "index.json")
    index = None
    if index_path:
        try:
            index = read_index(index_path)
        except ValueError as e:
            print(f"{a.lab}: not built. {e}", file=sys.stderr)
            return 1
    data["version"] = content_version(data)
    data["built_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    prev = None
    if out.exists():
        try:
            prev = json.loads(out.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            print(f"{a.lab}: not built. Can't read the previous build {out}; cannot check saved answers.", file=sys.stderr)
            return 1
    if out.exists():
        if not isinstance(prev, dict) or prev.get("lab") != data["lab"]:
            print(f"{a.lab}: not built. {out} belongs to another lab or isn't a lab; choose another output.",
                  file=sys.stderr)
            return 1
        gone = [x for x in labels(prev) if x not in set(labels(data))]
        if gone and not a.allow_removed:
            print(f"{a.lab}: not built. These labels were in the last build but are gone now: {', '.join(gone)}.\n"
                  "  Students' saved answers for them would be lost. Put them back, or run again with "
                  "--allow-removed if you mean it.", file=sys.stderr)
            return 1

    text = json.dumps(data, ensure_ascii=False, indent=1)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")
    versions.mkdir(parents=True, exist_ok=True)
    vfile = versions / f"{data['lab']}-{data['version']}.json"
    if not vfile.exists():
        vfile.write_text(text + "\n", encoding="utf-8")
    if index is not None:
        update_index(index_path, index, data, out)
    if a.preview:
        page = (Path(__file__).with_name("html_worksheet_template.html")).read_text(encoding="utf-8")
        payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
        a.preview.write_text(page.replace("__TITLE__", data["title"]).replace("/*__DATA__*/null", payload), encoding="utf-8")
        print(f"Preview: {a.preview}")
    n_probs = sum(len(s["problems"]) for s in data["sets"])
    what = ("unchanged" if prev and prev.get("version") == data["version"]
            else f"new, was {prev['version']}" if prev and prev.get("version") else "first build")
    print(f"Wrote {out}: {len(data['sets'])} sets, {n_probs} problems, {len(labels(data))} parts, "
          f"version {data['version']} ({what})")
    if index is not None:
        n = len(index["labs"])
        print(f"Updated {index_path} ({n} lab{'' if n == 1 else 's'})")
    return 0


def read_index(path):
    """The lab list at path, or a new empty one. Raises ValueError if the file is there but isn't a lab list."""
    if not path.exists():
        return {"format": INDEX_FORMAT, "format_version": 1, "updated_at": "", "labs": []}
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ValueError(f"Can't read the lab list {path} ({e}). Fix it, or delete it to start a new one.")
    if not isinstance(index, dict) or not isinstance(index.get("labs"), list):
        raise ValueError(f"{path} isn't a lab list (no \"labs\": [...]). Fix it, or delete it to start a new one.")
    return index


def index_entry(data, file):
    """A lab's line in index.json (the launcher's FolderSource makes the same from a lab file)."""
    return {"lab": data["lab"], "title": data["title"], "version": data["version"], "note": data["note"],
            "built_at": data["built_at"], "file": file, "sets": len(data["sets"]),
            "problems": sum(len(s["problems"]) for s in data["sets"]), "parts": len(labels(data))}


def update_index(path, index, data, out):
    """Put this lab's entry in the lab list (in its old place, or at the end) and write it."""
    file = os.path.relpath(out.resolve(), path.resolve().parent).replace(os.sep, "/")
    entry = index_entry(data, file)
    labs = index["labs"]
    at = next((i for i, e in enumerate(labs) if isinstance(e, dict) and e.get("lab") == data["lab"]), None)
    if at is None:
        labs.append(entry)
    else:
        labs[at] = entry
    index.setdefault("format", INDEX_FORMAT)
    index.setdefault("format_version", 1)
    index["updated_at"] = data["built_at"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(index, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
