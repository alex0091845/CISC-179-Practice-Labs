"""cisc179.py: the CISC 179 lab launcher.

For students
    Run this file (double-click it, or `python cisc179.py` / `python3 cisc179.py` in a terminal). A page opens in your
    browser with your labs. Keep the terminal open while you work; close it (or press Ctrl+C) when you're done.
    Your answers are saved in Documents/CISC179/<lab>-answers.json, or in the folder you choose with Change folder.

For the instructor
    python cisc179.py [--local DIR] [--port 8179] [--no-browser] [--data-dir FOLDER] [--settings-dir FOLDER]
                      [--timeout 120]

    --local DIR     serve the labs in DIR (a folder of built lab .json files, or a folder with index.json) instead
                    of downloading them: a preview of labs you're editing. DIR is read again whenever the page asks,
                    so a rebuilt lab shows as "Updated".
    --port          preferred port (default 8179). If it is busy with another cisc179.py, that one's page is opened
                    instead; if it is busy with something else, a free port is used.
    --no-browser    don't open the page
    --data-dir      the default lab folder (default Documents/CISC179). A folder chosen with Change folder wins.
    --settings-dir  where settings.json and the lab cache are kept (default ~/.cisc179)
    --timeout       seconds one run of the student's code may last (default 120)
    Hidden, for tests: --labs-url URL (or the CISC179_LABS_URL environment variable) replaces LABS_URL.

    The launcher only downloads data (index.json and the lab .json files), never code, and never updates itself.
    If index.json names a newer launcher version, the page says a new version is on Canvas.

Where things are
    LABS_URL/index.json        the lab list (build_lab.py writes it): {"format": "cisc179-index", "format_version": 1,
                               "labs": [{"lab", "title", "version", "note", "built_at", "file", "sets", "problems",
                               "parts"}], "launcher": {"version", "note"} (optional, edited by hand)}. The last lab
                               in the list is the newest.
    LABS_URL/<file>            a lab's page data (build_lab.py output), e.g. labs/loops.json
    ~/.cisc179/settings.json   {"default_folder", "labs": {lab: folder}, "last_lab", "intro_seen"}
    ~/.cisc179/labs/           the cache: index.json (the last list downloaded) and in-use/<lab>.json, the version
                               of each lab this student works on. A lab is downloaded the first time it's opened and
                               then kept, so labs work offline. When the list has a newer version, the page's lab list
                               says "Updated" with the instructor's note; the student clicks it to switch. Answers are
                               tied to part labels, so they carry over. (--local keeps its cache in labs-local/.)
    <lab folder>/<lab>-answers.json and <lab folder>/<lab>/p8_2b.py (VS Code parts). The lab folder is, in order:
                               the folder chosen for this lab, the folder chosen last, --data-dir, Documents/CISC179.
                               A lab is pinned to its folder the first time its answers are saved.

Addresses
    GET  /                     the home page: the same page as a lab's, with {"home": true, ...} for its data. It
                               shows Getting started until the student closes it once ("intro_seen"), then a
                               dashboard of the labs. A lab id can't be "api" or "hello".
    GET  /api/ping, /api/labs  as under /<lab>/ below, for the home page
    POST /api/intro-seen       Getting started was closed: the home page opens on the dashboard from now on
    GET  /<lab>/               the page for that lab. Everything the page asks is relative to it:
    GET  /<lab>/api/ping, /api/state, /api/session, /api/labs, /api/run/stream?id=&token=
    POST /<lab>/api/save, /api/open-folder, /api/change-folder, /api/vscode/file, /api/vscode/open, /api/update,
         /api/run/start, /api/run/input, /api/run/stop
    GET  /hello                {"app": "cisc179", ...}: lets a second launcher find the first (no token, no data)
    GET  /hello?tab=1          the same after waiting up to TAB_WAIT for an open page to check in ("tab": true/false).
                               Pages send X-Worksheet-Tab. So a launcher started while a page is open doesn't open
                               another: a page left from an earlier run reconnects by itself (it reads the new token
                               from the page and reloads), and one connected to a running launcher turns its line green.
    The request bodies and answers are those of server_prototype/serve_worksheet.py (see its docstring), with these
    additions: /api/session also gives "labs" (the list below), "source" ({"online", "message"}) and
    "launcher_update" (text, or ""); /api/labs gives just those three. Each lab in "labs": {"lab", "title",
    "version" (in use, else the newest), "latest", "note", "updated" (a newer version is out), "available" (it can
    be opened now), "progress" (e.g. "3/8 points · 5/29 problems attempted", "Not started", or "")}.
    POST /<lab>/api/update downloads the newest version of <lab> and switches to it. A save whose lab_version isn't
    the version in use is refused (409), so a tab left open on the old version can't write over the switch.

Security model (as in serve_worksheet.py)
    127.0.0.1 only; a random token in the page that every /api/ request must send in the X-Worksheet-Token header
    (the run stream takes it as ?token=); no CORS headers and no OPTIONS handler, so other sites can't POST; the Host
    header must be 127.0.0.1:<port> or localhost:<port> (DNS rebinding). The page only ever sends lab ids and part
    labels; the launcher builds every path itself. Student code runs as the student, in a temp folder, with a time
    limit: not a sandbox, but students only run their own code.

Standard library only (Python 3.8+). bundle.py writes dist/cisc179.py with the page (html_worksheet_template.html)
inlined in TEMPLATE_HTML, so students download one file.
"""

import argparse
import codecs
import datetime
import http.server
import json
import os
import pathlib
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

LAUNCHER_VERSION = "2026.12.05"
# Where the labs live: the GitHub repo's raw address (ending in /).
LABS_URL = "https://raw.githubusercontent.com/alex0091845/CISC-179-Practice-Labs/main/"
TEMPLATE_HTML = None   # bundle.py puts the page here; while developing it's read from TEMPLATE_FILE

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_FILE = os.path.join(os.path.dirname(HERE), "html_worksheet_template.html")
SETTINGS_DIR = os.path.join(str(pathlib.Path.home()), ".cisc179")
ANSWERS_FORMAT = "cisc179-answers"
INDEX_FORMAT = "cisc179-index"
LAB_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")   # a lab id is a file name and part of an address
FETCH_TIMEOUT = 6           # seconds per download
MAX_DOWNLOAD = 20 * 1024 * 1024
TAB_WAIT = 6                # seconds to wait for an open page to check in (pages ping every 5 at most)
REFRESH_SECONDS = 120       # how often the lab list is checked again while the launcher runs
MAX_CODE_FILE = 1024 * 1024  # a VS Code part's file bigger than this isn't read
MAX_BODY = 2 * 1024 * 1024  # 2 MB cap on request bodies
MAX_OUTPUT = 200000         # chars of stdout + stderr per run, then the run is killed
CUT_NOTE = "\n...(output cut off)\n"
CLIENT_GRACE = 10.0         # seconds a run may go without any stream attached
EOF_HINT = "Your code asked for more input() after you ended the input with Ctrl+D."
VSCODE_COMMENT = "# {label}: this file is linked to your lab page. Save (Ctrl+S) to send it to the page."
OFFLINE = ("Couldn't reach the lab list, so this shows the labs saved on this computer. You can keep working; "
           "the list checks again by itself.")


# ======================================================================================================== runs
class Run:
    """One live (or finished) program. Output is kept as a list of events so any number of stream connections can
    replay it from the start. (Same as serve_worksheet.py.)"""

    def __init__(self, code, timeout):
        self.id = secrets.token_urlsafe(9)
        self.timeout = timeout
        self.cond = threading.Condition()   # guards events, done, clients, chars
        self.events = []
        self.done = False
        self.clients = 0
        self.last_client = time.monotonic()
        self.chars = 0
        self.stopped = False
        self.timed_out = False
        self.output_cut = False
        self.stdin_closed = False
        self.stderr_text = ""
        self.in_lock = threading.Lock()
        self.tmp = tempfile.mkdtemp(prefix="worksheet_")
        self.path = os.path.join(self.tmp, "student_code.py")
        with open(self.path, "w", encoding="utf-8", newline="\n") as f:
            f.write(code)
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        self.start_time = time.monotonic()
        self.proc = subprocess.Popen(
            # -I ignores PYTHON* variables, hence -X utf8 for UTF-8 pipes on Windows.
            [sys.executable, "-X", "utf8", "-u", "-I", self.path], cwd=self.tmp, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.readers = [
            threading.Thread(target=self.pump, args=(self.proc.stdout.fileno(), "stdout"), daemon=True),
            threading.Thread(target=self.pump, args=(self.proc.stderr.fileno(), "stderr"), daemon=True)]
        for t in self.readers:
            t.start()
        threading.Thread(target=self.supervise, daemon=True).start()

    def emit(self, name, payload):
        with self.cond:
            self.events.append((name, payload))
            if name == "exit":
                self.done = True
            self.cond.notify_all()

    def emit_text(self, name, text):
        if not text:
            return
        with self.cond:
            if self.output_cut:
                return
            room = MAX_OUTPUT - self.chars
            if len(text) > room:
                text, self.output_cut = text[:max(room, 0)], True
            self.chars += len(text)
            if name == "stderr":
                self.stderr_text += text
            if text:
                self.events.append((name, text))
            if self.output_cut:
                self.events.append(("stderr", CUT_NOTE))
            self.cond.notify_all()
            cut = self.output_cut
        if cut:
            self.kill()

    def pump(self, fd, name):
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        held_cr = ""
        line_buf = ""
        while True:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                chunk = b""
            final = not chunk
            text = held_cr + decoder.decode(chunk, final=final)
            held_cr = ""
            if text.endswith("\r") and not final:
                text, held_cr = text[:-1], "\r"
            text = text.replace("\r\n", "\n")
            if name == "stderr":
                line_buf += text
                if final:
                    text, line_buf = line_buf, ""
                else:
                    cut = line_buf.rfind("\n") + 1
                    text, line_buf = line_buf[:cut], line_buf[cut:]
                text = text.replace(self.path, "your code").replace(self.tmp, "your folder")
            self.emit_text(name, text)
            if final:
                return

    def kill(self):
        try:
            self.proc.kill()
        except OSError:
            pass

    def stop(self):
        if self.proc.poll() is None:
            self.stopped = True
            self.kill()

    def write(self, text=None, eof=False):
        with self.in_lock:
            if self.done or self.proc.poll() is not None:
                return "The program has finished."
            if self.stdin_closed:
                return "Input was already closed."
            try:
                if eof:
                    self.proc.stdin.close()
                    self.stdin_closed = True
                else:
                    self.proc.stdin.write(text.encode("utf-8") + b"\n")
                    self.proc.stdin.flush()
            except (OSError, ValueError):
                return "The program has finished."
        return None

    def supervise(self):
        while self.proc.poll() is None:
            now = time.monotonic()
            with self.cond:
                abandoned = self.clients == 0 and now - self.last_client > CLIENT_GRACE
            if now - self.start_time > self.timeout:
                self.timed_out = True
                self.kill()
            elif abandoned:
                self.stopped = True
                self.kill()
            time.sleep(0.05)
        seconds = round(time.monotonic() - self.start_time, 2)
        for t in self.readers:
            t.join(timeout=2)
        killed = self.timed_out or self.stopped or self.output_cut
        result = {"exit_code": None if killed else self.proc.returncode, "seconds": seconds,
                  "timed_out": self.timed_out, "stopped": self.stopped and not self.timed_out,
                  "output_cut": self.output_cut}
        if "EOFError" in self.stderr_text and self.stdin_closed and not killed:
            result["hint"] = EOF_HINT
        for f in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            try:
                f.close()
            except OSError:
                pass
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.emit("exit", result)


# ===================================================================================================== the labs
class SourceError(Exception):
    """The lab list or a lab can't be fetched; the message is for the student."""


def check_lab(data, lab):
    if not (isinstance(data, dict) and data.get("lab") == lab and isinstance(data.get("sets"), list)
            and isinstance(data.get("version"), str) and isinstance(data.get("rules"), dict)):
        raise SourceError(f"the file for {lab} isn't a lab")
    return data


def check_index(data):
    if not isinstance(data, dict) or not isinstance(data.get("labs"), list):
        raise SourceError("the lab list isn't a cisc179 index")
    labs, seen = [], set()
    for e in data["labs"]:
        if isinstance(e, dict) and isinstance(e.get("lab"), str) and LAB_ID.match(e["lab"]) and e["lab"] not in seen \
                and isinstance(e.get("version"), str):
            seen.add(e["lab"])
            labs.append(e)
    return dict(data, labs=labs)


class UrlSource:
    """Labs from a web address (LABS_URL, ending in /) or a file:// folder: index.json, then each entry's "file"."""
    live = False   # downloads are slow: the list is checked every REFRESH_SECONDS, in the background

    def __init__(self, base):
        self.base = base if base.endswith("/") else base + "/"

    def get(self, rel):
        url = urllib.parse.urljoin(self.base, rel)
        req = urllib.request.Request(url, headers={"User-Agent": f"cisc179-launcher/{LAUNCHER_VERSION}",
                                                   "Cache-Control": "no-cache"})
        try:
            with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as r:
                body = r.read(MAX_DOWNLOAD + 1)
        except urllib.error.HTTPError as e:
            raise SourceError(f"the lab site answered {e.code} for {rel}")
        except (urllib.error.URLError, OSError):
            raise SourceError("no internet connection, or the lab site isn't answering")
        if len(body) > MAX_DOWNLOAD:
            raise SourceError(f"{rel} is too big")
        try:
            return json.loads(body.decode("utf-8-sig"))
        except ValueError:
            raise SourceError(f"{rel} isn't valid JSON")

    def index(self):
        return check_index(self.get("index.json"))

    def load(self, entry):
        rel = entry.get("file") or f"labs/{entry['lab']}.json"
        if not isinstance(rel, str) or "://" in rel or rel.startswith(("/", "\\")):
            raise SourceError(f"the lab list has a bad file name for {entry['lab']}")
        return check_lab(self.get(rel), entry["lab"])


class FolderSource:
    """Labs from a folder on this computer (--local): its index.json if it has one, else every lab .json in it.
    Read again on every request, so a rebuilt lab shows up at once."""
    live = True

    def __init__(self, folder):
        self.folder = os.path.abspath(folder)
        self.seen = {}   # path -> (mtime, size, parsed lab or None)

    def read(self, path):
        st = os.stat(path)
        hit = self.seen.get(path)
        if hit and hit[:2] == (st.st_mtime_ns, st.st_size):
            return hit[2]
        try:
            with open(path, encoding="utf-8-sig") as f:
                data = json.load(f)
        except ValueError:
            data = None
        self.seen[path] = (st.st_mtime_ns, st.st_size, data)
        return data

    def index(self):
        try:
            ipath = os.path.join(self.folder, "index.json")
            if os.path.exists(ipath):
                data = self.read(ipath)
                if data is None:
                    raise SourceError(f"{ipath} isn't valid JSON")
                return check_index(data)
            labs = []
            for name in sorted(os.listdir(self.folder)):
                if not name.endswith(".json"):
                    continue
                d = self.read(os.path.join(self.folder, name))
                if isinstance(d, dict) and isinstance(d.get("lab"), str) and LAB_ID.match(d["lab"]) \
                        and isinstance(d.get("sets"), list) and isinstance(d.get("version"), str):
                    labs.append(index_entry(d, name))
            return {"format": INDEX_FORMAT, "format_version": 1, "labs": labs}
        except OSError as e:
            raise SourceError(f"can't read {self.folder} ({e})")

    def load(self, entry):
        rel = entry.get("file") or f"{entry['lab']}.json"
        path = os.path.normpath(os.path.join(self.folder, rel))
        try:
            data = self.read(path)
        except OSError as e:
            raise SourceError(f"can't read {path} ({e})")
        return check_lab(data, entry["lab"])


def index_entry(lab, file):
    """The index.json entry for a built lab (build_lab.py writes the same)."""
    return {"lab": lab["lab"], "title": lab.get("title", lab["lab"]), "version": lab["version"],
            "note": lab.get("note", ""), "built_at": lab.get("built_at", ""), "file": file,
            "sets": len(lab["sets"]), "problems": sum(len(s["problems"]) for s in lab["sets"]),
            "parts": sum(len(p["parts"]) for s in lab["sets"] for p in s["problems"])}


class LabStore:
    """The lab list and the version of each lab in use, cached in <cache_dir> (index.json, in-use/<lab>.json) so labs
    work offline. With no cache_dir (tests' default) the cache is in memory only."""

    def __init__(self, source, cache_dir=None):
        self.source = source
        self.cache_dir = cache_dir
        self.lock = threading.RLock()
        self.mem = {}          # the memory cache: relative name -> object
        self.in_use = {}       # lab -> lab JSON in use (loaded lazily)
        self.index = {"labs": []}
        self.online = None     # None until the first try
        self.error = ""
        self.last_try = 0.0
        self.refreshing = False
        cached = self.read_cache("index.json")
        if isinstance(cached, dict):
            try:
                self.index = check_index(cached)
            except SourceError:
                pass

    # ---- the cache
    def cache_path(self, name):
        return os.path.join(self.cache_dir, *name.split("/"))

    def read_cache(self, name):
        if not self.cache_dir:
            return self.mem.get(name)
        try:
            with open(self.cache_path(name), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def write_cache(self, name, obj):
        if not self.cache_dir:
            self.mem[name] = obj
            return
        try:
            write_json_atomic(self.cache_path(name), obj, indent=None)
        except OSError as e:
            print(f"Warning: couldn't save {name} in {self.cache_dir} ({e}).", file=sys.stderr)

    # ---- the list
    def refresh(self):
        """Fetch the lab list now. Returns True if it worked."""
        with self.lock:
            self.last_try = time.monotonic()
        try:
            idx = self.source.index()
        except SourceError as e:
            with self.lock:
                self.online, self.error = False, str(e)
            return False
        with self.lock:
            self.index, self.online, self.error = idx, True, ""
        if not self.source.live:
            self.write_cache("index.json", idx)
        return True

    def maybe_refresh(self):
        """Folders are read every time; a web list at most every REFRESH_SECONDS, in the background."""
        if self.source.live:
            self.refresh()
            return
        with self.lock:
            if self.refreshing or time.monotonic() - self.last_try < REFRESH_SECONDS:
                return
            self.refreshing = True

        def work():
            try:
                self.refresh()
            finally:
                with self.lock:
                    self.refreshing = False
        threading.Thread(target=work, daemon=True).start()

    def entries(self):
        with self.lock:
            return list(self.index["labs"])

    def entry(self, lab):
        return next((e for e in self.entries() if e["lab"] == lab), None)

    def using(self, lab):
        """The lab JSON this student works on, or None if the lab was never opened here."""
        if not isinstance(lab, str) or not LAB_ID.match(lab):
            return None
        with self.lock:
            if lab not in self.in_use:
                data = self.read_cache(f"in-use/{lab}.json")
                try:
                    self.in_use[lab] = check_lab(data, lab) if data is not None else None
                except SourceError:
                    self.in_use[lab] = None
            return self.in_use[lab]

    def known(self, lab):
        return isinstance(lab, str) and bool(LAB_ID.match(lab)) and (self.entry(lab) is not None
                                                                     or self.using(lab) is not None)

    def available(self, lab):
        return self.using(lab) is not None or (self.online is True and self.entry(lab) is not None)

    def fetch(self, lab):
        entry = self.entry(lab)
        if entry is None:
            raise SourceError(f"{lab} isn't in the lab list")
        data = self.source.load(entry)
        with self.lock:
            self.in_use[lab] = data
        self.write_cache(f"in-use/{lab}.json", data)
        return data

    def get(self, lab):
        """The lab in use, downloading the newest version the first time. Raises SourceError."""
        return self.using(lab) or self.fetch(lab)

    def extra(self, key):
        with self.lock:
            return self.index.get(key)


# ===================================================================================================== scoring
def compact(t):
    t = unicodedata.normalize("NFKC", t or "")
    t = t.replace("‘", "'").replace("’", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", "", t)


def code_key(t):
    t = unicodedata.normalize("NFKC", t or "")
    t = t.replace("‘", "'").replace("’", "'").replace("“", '"').replace("”", '"').expandtabs(4)
    return "\n".join(x[:len(x) - len(x.lstrip())] + re.sub(r"\s+", "", x) for x in t.splitlines() if x.strip())


def part_attempted(part, saved, rules):
    """The page's partAtt / whyNot() == "" (and grade_worksheet.py's check_answer): does this part count?"""
    a = saved.get("attempt") if isinstance(saved, dict) else None
    text = a if isinstance(a, str) else part.get("prefill", "")
    body = compact(text)
    key_of = code_key if part.get("type") in ("code", "vscode") else compact   # in code, indentation is a change
    unchanged = lambda original: key_of(text) == key_of(textwrap.dedent(original))
    if not body or unchanged(part.get("prefill", "")):
        return False
    key = body.lower()
    if any(compact(x).lower() == key for x in rules.get("allowedShort", {}).get(part["label"], [])):
        return True
    if any(compact(x).lower() == key for x in rules.get("placeholders", [])):
        return False
    if len(body) < rules.get("minLength", 0):
        return False
    pid = part["label"].split("(")[0]
    return not any(unchanged(s) for s in rules.get("starter", {}).get(pid, []))


def score(answers, lab):
    """The page's tally() for an answers dict: {"points", "total", "attempted", "problems", "missing"}.
    tests/test_launcher.py checks it against ../grade_lab.py on fake answers."""
    parts = answers.get("parts") if isinstance(answers, dict) and isinstance(answers.get("parts"), dict) else {}
    rules = lab["rules"]
    points = total = attempted = problems = 0
    missing = []
    for s in lab["sets"]:
        rule = rules.get("sets", {}).get(str(s["n"])) or {"needed": 1, "points": 1}
        total += rule["points"]
        n = 0
        for p in s["problems"]:
            problems += 1
            if all(part_attempted(x, parts.get(x["label"]), rules) for x in p["parts"]):
                n += 1
        attempted += n
        if n >= rule["needed"]:
            points += rule["points"]
        else:
            missing.append(s["n"])
    return {"points": points, "total": total, "attempted": attempted, "problems": problems, "missing": missing}


# =============================================================================================== one lab's files
class LabRoom:
    """One lab's page data and files: its answers file, its VS Code part files, its folder."""

    def __init__(self, server, lab):
        self.server = server
        self.lab = lab
        self.id = lab["lab"]
        self.save_lock = threading.Lock()   # also held while the lab's files move to another folder

    @property
    def data_dir(self):
        return self.server.lab_folder(self.id)

    @property
    def save_path(self):
        return os.path.join(self.data_dir, f"{self.id}-answers.json")

    # ---- VS Code parts
    def vscode_part(self, label):
        if not isinstance(label, str):
            return None
        for s in self.lab["sets"]:
            for p in s["problems"]:
                for x in p["parts"]:
                    if x["label"] == label and x.get("type") == "vscode":
                        return x
        return None

    def code_dir(self):
        return os.path.join(self.data_dir, self.id)

    def code_path(self, label):
        return os.path.join(self.code_dir(), code_file_name(label))

    def code_files(self):
        return {x["label"]: self.code_path(x["label"]) for s in self.lab["sets"] for p in s["problems"]
                for x in p["parts"] if x.get("type") == "vscode"}

    def read_code(self, label):
        path = self.code_path(label)
        try:
            st = os.stat(path)
            if st.st_size > MAX_CODE_FILE:
                raise OSError(f"{os.path.basename(path)} is over {MAX_CODE_FILE // 1024} KB")
            with open(path, "rb") as f:
                text = f.read().decode("utf-8", errors="replace").replace("\r\n", "\n")
        except FileNotFoundError:
            return {"exists": False, "path": path, "text": "", "mtime": None}
        if text.startswith("﻿"):
            text = text[1:]
        return {"exists": True, "path": path, "text": text, "mtime": st.st_mtime_ns // 1_000_000}

    def open_code(self, label, text):
        """Create the part's file if it's missing (never overwrite one), then open it in VS Code."""
        path, created = self.code_path(label), False
        if not os.path.exists(path):
            start = text if text.strip() else (self.vscode_part(label).get("prefill") or VSCODE_COMMENT.format(label=label))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            try:
                with open(path, "x", encoding="utf-8", newline="\n") as f:
                    f.write(start if start.endswith("\n") else start + "\n")
                created = True
            except FileExistsError:
                pass
        info = self.read_code(label)
        return dict(info, created=created, opened=open_in_vscode(path, self.server.open_url))

    # ---- the folder
    def change_folder(self, folder):
        """Move this lab's answers file and code folder to another folder, and remember it. Raises FolderError."""
        if not isinstance(folder, str) or not folder.strip():
            raise FolderError("Type or paste the path of a folder.")
        folder = os.path.abspath(os.path.expanduser(folder.strip().strip('"')))
        if not os.path.isdir(folder):
            raise FolderError(f"There's no folder {folder}. Make it first (in Explorer or Finder), or pick another.")
        try:
            fd, probe = tempfile.mkstemp(dir=folder, suffix=".tmp")
            os.close(fd)
            os.unlink(probe)
        except OSError:
            raise FolderError(f"This page can't save files in {folder}. Pick a folder of your own, like one in Documents.")
        settings = self.server.settings
        warning = ""
        with self.save_lock:   # no save lands in the old folder while the files move
            old = self.data_dir
            same = os.path.normcase(os.path.realpath(old)) == os.path.normcase(os.path.realpath(folder))
            moves = [] if same else [(src, os.path.join(folder, os.path.basename(src)))
                                     for src in (self.save_path, self.code_dir())]
            inside = os.path.normcase(os.path.realpath(self.code_dir())) + os.sep
            if moves and os.path.normcase(os.path.realpath(folder)).startswith(inside):
                raise FolderError(f"{folder} is inside this lab's code folder. Pick another folder.")
            for src, dst in moves:
                if os.path.lexists(dst):
                    raise FolderError(f"{dst} is already there, so nothing was moved. Pick another folder, or "
                                      "move or rename that one first.")
            moves = [(src, dst) for src, dst in moves if os.path.exists(src)]
            done = []
            try:
                for src, dst in moves:
                    move_retry(src, dst)
                    done.append((src, dst))
            except OSError as e:
                for s, d in reversed(done):
                    try:
                        move_retry(d, s)
                    except OSError:
                        pass
                raise FolderError(f"Couldn't move {os.path.basename(src)} ({e}), so nothing was moved. Is the file "
                                  "open in another program?")
            try:   # remember() changes the choice in memory first, so the move holds even if the file can't be written
                settings.remember(self.id, folder, default=True)
            except OSError as e:
                warning = f"Moved, but the choice couldn't be saved in the settings ({e}); it lasts until the page closes."
        return {"ok": True, "folder": folder, "answers_path": self.save_path, "files": self.code_files(),
                "moved": [os.path.basename(dst) for _, dst in moves], "warning": warning}

    # ---- answers
    def bad_answers(self, body):
        """(status, message) if a save body isn't an answers file for this lab version, else None."""
        if not isinstance(body, dict) or body.get("format") != ANSWERS_FORMAT:
            return 400, f"need a {ANSWERS_FORMAT!r} object"
        if body.get("lab") != self.id:
            return 400, f"this page saves lab {self.id!r}, not {body.get('lab')!r}"
        if not isinstance(body.get("parts"), dict):
            return 400, "need 'parts': {label: {...}}"
        if body.get("lab_version") not in (None, "", self.lab["version"]):
            return 409, "this lab was updated in another tab or window. Press F5 to load it; your answers are kept."
        return None

    def load_state(self):
        try:
            with open(self.save_path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def save_state(self, state):
        saved_at = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        state["saved_at"] = saved_at   # the launcher's clock, not the page's
        with self.save_lock:
            where = self.save_path
            write_json_atomic(where, state)
        settings = self.server.settings
        if settings.folder_for(self.id, own=True) is None:
            try:   # pin the lab to its folder, so a later choice for another lab doesn't strand this file
                settings.remember(self.id, os.path.dirname(where))
            except OSError:
                pass
        return saved_at, where


class FolderError(Exception):
    """A Change folder request that can't be done; the message is for the student."""


# ================================================================================================ the web server
class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "cisc179"

    def log_message(self, fmt, *args):
        pass   # keep the student's terminal readable

    def log_error(self, fmt, *args):
        print("Server error:", fmt % args, file=sys.stderr)

    # ---- helpers
    def send_bytes(self, status, body, ctype, extra=()):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, obj, status=200):
        self.send_bytes(status, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8")

    def send_message(self, status, title, text):
        self.send_bytes(status, message_page(title, text), "text/html; charset=utf-8")

    def redirect(self, where):
        self.send_bytes(302, b"", "text/plain", [("Location", where)])

    def host_ok(self):
        port = self.server.server_address[1]
        return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def authorized(self, sent=None):
        if sent is None:
            sent = self.headers.get("X-Worksheet-Token", "")
        return secrets.compare_digest(sent.encode("utf-8"), self.server.token.encode("utf-8"))

    def read_json_body(self):
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self.send_json({"error": "Content-Length required"}, 411)
            return None
        if length < 0 or length > MAX_BODY:
            self.send_json({"error": "body too large"}, 413)
            return None
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self.send_json({"error": "bad JSON"}, 400)
            return None

    def route(self):
        """Split /<lab>/rest. Returns (lab, rest) or None after sending a reply."""
        url = urllib.parse.urlsplit(self.path)
        if not self.host_ok():
            self.send_json({"error": "forbidden"}, 403)
            return None
        bits = url.path.split("/", 2)
        lab = bits[1] if len(bits) > 1 else ""
        rest = "/" + bits[2] if len(bits) > 2 else ""
        return lab, rest, url

    def room_or_reply(self, lab):
        try:
            return self.server.room(lab)
        except SourceError as e:
            self.send_json({"ok": False, "error": f"Couldn't download {lab}: {e}."}, 503)
            return None

    # ---- GET
    def do_GET(self):
        r = self.route()
        if r is None:
            return
        lab, rest, url = r
        srv = self.server
        if self.headers.get("X-Worksheet-Tab"):
            srv.saw_tab()
        if lab == "" and rest == "":
            self.send_bytes(200, srv.home_bytes(), "text/html; charset=utf-8")
            return
        if lab == "api":   # the home page's calls
            if not self.authorized():
                self.send_json({"error": "forbidden"}, 403)
            elif rest == "/ping":
                self.send_json({"ok": True, "poke": srv.poke})
            elif rest == "/labs":
                srv.store.maybe_refresh()
                self.send_json(srv.lab_list())
            else:
                self.send_json({"error": "not found"}, 404)
            return
        if lab == "hello" and rest == "":
            info = {"app": "cisc179", "version": LAUNCHER_VERSION, "settings": srv.settings_dir or ""}
            if urllib.parse.parse_qs(url.query).get("tab"):
                srv.poke += 1   # the page's next ping sees this and shows its green line
                info["tab"] = srv.wait_for_tab(time.monotonic(), TAB_WAIT)
            self.send_json(info)
            return
        if not srv.store.known(lab):
            self.send_message(404, "No such lab", "This address isn't a lab. Go to the <a href=\"/\">labs</a>.")
            return
        if rest == "":
            self.redirect(f"/{lab}/")
            return
        if rest == "/":
            try:
                room = srv.room(lab)
            except SourceError as e:
                self.send_message(503, "Can't open this lab yet",
                                  f"Couldn't download this lab: {html_escape(str(e))}. It needs the internet the first "
                                  "time you open it. Check your connection and reload this page, or go back to the "
                                  "<a href=\"/\">labs</a>.")
                return
            srv.settings.set_last(lab)
            self.send_bytes(200, srv.page_bytes(room), "text/html; charset=utf-8")
            return
        query = urllib.parse.parse_qs(url.query)
        token = query.get("token", [""])[0] if rest == "/api/run/stream" else None
        if not rest.startswith("/api/") or not self.authorized(token):
            self.send_json({"error": "forbidden" if rest.startswith("/api/") else "not found"},
                           403 if rest.startswith("/api/") else 404)
            return
        if rest == "/api/ping":
            self.send_json({"ok": True, "poke": srv.poke})
        elif rest == "/api/labs":
            srv.store.maybe_refresh()
            self.send_json(srv.lab_list())
        elif rest in ("/api/state", "/api/session"):
            if rest == "/api/session":
                srv.store.maybe_refresh()
            room = self.room_or_reply(lab)
            if room:
                self.send_json(room.load_state() if rest == "/api/state" else srv.session(room))
        elif rest == "/api/run/stream":
            self.stream(query.get("id", [""])[0])
        else:
            self.send_json({"error": "not found"}, 404)

    def stream(self, run_id):
        """Server-Sent Events: replay the run's events, then follow it until exit."""
        run = self.server.get_run(run_id)
        if run is None:
            self.send_json({"error": "no such run"}, 404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        with run.cond:
            run.clients += 1
        index = 0
        try:
            while True:
                with run.cond:
                    if index >= len(run.events) and not run.done:
                        run.cond.wait(1.0)
                    batch = run.events[index:]
                    index += len(batch)
                    finished = run.done and index >= len(run.events)
                if batch:
                    msg = "".join(f"event: {n}\ndata: {json.dumps(p)}\n\n" for n, p in batch)
                else:
                    msg = ": keep-alive\n\n"
                self.wfile.write(msg.encode("utf-8"))
                if finished:
                    break
        except OSError:
            pass
        finally:
            with run.cond:
                run.clients -= 1
                run.last_client = time.monotonic()

    # ---- POST
    POSTS = ("/api/save", "/api/open-folder", "/api/change-folder", "/api/vscode/file", "/api/vscode/open",
             "/api/update", "/api/run/start", "/api/run/input", "/api/run/stop")

    def do_POST(self):
        r = self.route()
        if r is None:
            return
        lab, rest, _ = r
        srv = self.server
        if lab == "api" and rest == "/intro-seen":
            if not self.authorized():
                self.send_json({"error": "forbidden"}, 403)
            else:
                srv.settings.set_intro_seen()
                self.send_json({"ok": True})
            return
        if rest not in self.POSTS or not srv.store.known(lab):
            self.send_json({"error": "not found"}, 404)
            return
        if not self.authorized():
            self.send_json({"error": "forbidden"}, 403)
            return
        body = self.read_json_body()
        if body is None:
            return
        if rest.startswith("/api/run/"):
            self.run_route(rest, body)
            return
        if rest == "/api/update":
            try:
                data = srv.update(lab)
            except SourceError as e:
                self.send_json({"ok": False, "error": f"Couldn't download the update ({e}). You can keep working on "
                                                      "the version you have and try again later."}, 503)
                return
            self.send_json({"ok": True, "lab": lab, "version": data["version"]})
            return
        room = self.room_or_reply(lab)
        if room is None:
            return
        if rest == "/api/save":
            problem = room.bad_answers(body)
            if problem:
                self.send_json({"ok": False, "error": problem[1]}, problem[0])
                return
            try:
                saved_at, where = room.save_state(body)
            except OSError as e:
                self.send_json({"ok": False, "error": str(e)}, 500)
                return
            self.send_json({"ok": True, "saved_at": saved_at, "path": where})
            return
        if rest == "/api/open-folder":
            try:
                srv.reveal(room.save_path)
            except OSError as e:
                self.send_json({"ok": False, "error": str(e)}, 500)
                return
            self.send_json({"ok": True, "path": room.save_path})
            return
        if not isinstance(body, dict):
            self.send_json({"error": "need a JSON object"}, 400)
            return
        if rest == "/api/change-folder":
            self.change_folder(room, body)
            return
        label = body.get("label")   # /api/vscode/...
        if not room.vscode_part(label):
            self.send_json({"ok": False, "error": f"{label!r} isn't a VS Code part of this lab"}, 404)
            return
        text = body.get("text")
        try:
            if rest == "/api/vscode/file":
                self.send_json(dict(room.read_code(label), ok=True))
            else:
                self.send_json(dict(room.open_code(label, text if isinstance(text, str) else ""), ok=True))
        except OSError as e:
            self.send_json({"ok": False, "error": str(e)}, 500)

    def change_folder(self, room, body):
        srv = self.server
        if not srv.folder_lock.acquire(blocking=False):
            self.send_json({"ok": False, "error": "A Change folder window is already open."}, 409)
            return
        try:
            if body.get("pick") is True:
                chosen = srv.ask_folder(room.data_dir)
                if chosen is None:
                    self.send_json({"ok": False, "no_dialog": True})
                    return
                if not chosen:
                    self.send_json({"ok": False, "cancelled": True})
                    return
            else:
                chosen = body.get("path")
            try:
                self.send_json(room.change_folder(chosen))
            except FolderError as e:
                self.send_json({"ok": False, "error": str(e)}, 409)
        finally:
            srv.folder_lock.release()

    def run_route(self, rest, body):
        srv = self.server
        if not isinstance(body, dict):
            self.send_json({"error": "need a JSON object"}, 400)
            return
        if rest == "/api/run/start":
            if not isinstance(body.get("code"), str):
                self.send_json({"error": "need {'code': str}"}, 400)
                return
            self.send_json({"run_id": srv.start_run(body["code"]).id})
            return
        run = srv.get_run(body.get("id"))
        if run is None:
            self.send_json({"ok": False, "error": "no such run"}, 404)
        elif rest == "/api/run/stop":
            run.stop()
            self.send_json({"ok": True})
        else:
            if body.get("eof") is True:
                error = run.write(eof=True)
            elif isinstance(body.get("text"), str):
                error = run.write(text=body["text"])
            else:
                self.send_json({"error": "need {'text': str} or {'eof': true}"}, 400)
                return
            if error:
                self.send_json({"ok": False, "error": error}, 409)
            else:
                self.send_json({"ok": True})


class Launcher(http.server.ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR (http.server's default) lets a second server bind a port that is already in use, and
    # the first one keeps getting the requests. So there the port is taken exclusively, and a busy port fails to bind.
    allow_reuse_address = sys.platform != "win32"

    def server_bind(self):
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, port, store, data_dir, settings_dir=None, run_timeout=120.0):
        self.current = None   # the one Run that may be alive (set first: a failed bind calls server_close)
        super().__init__(("127.0.0.1", port), Handler)   # loopback only
        self.token = secrets.token_urlsafe(24)
        self.store = store
        self.settings_dir = settings_dir
        # settings_dir None (the tests' default): choices are kept in memory only, never in the real ~/.cisc179.
        self.settings = Settings(settings_dir)
        self.default_dir = data_dir
        self.rooms = {}
        self.rooms_lock = threading.Lock()
        self.reveal = reveal   # tests replace these three, so no Explorer, VS Code or dialog opens
        self.open_url = open_url
        self.ask_folder = ask_folder
        self.run_timeout = run_timeout
        self.folder_lock = threading.Lock()   # one Change folder at a time
        self.run_lock = threading.Lock()
        self.current = None   # the one Run that may be alive, whichever lab started it
        self.tab_check = threading.Condition()
        self.tab_at = None    # when an open page last checked in
        self.poke = 0

    @property
    def port(self):
        return self.server_address[1]

    # ---- open pages
    def saw_tab(self):
        with self.tab_check:
            self.tab_at = time.monotonic()
            self.tab_check.notify_all()

    def wait_for_tab(self, since, seconds):
        """True once a page has checked in at or after `since` (time.monotonic()), False after `seconds` without."""
        with self.tab_check:
            return self.tab_check.wait_for(lambda: self.tab_at is not None and self.tab_at >= since, seconds)

    def lab_folder(self, lab):
        return self.settings.folder_for(lab) or self.default_dir

    # ---- labs
    def room(self, lab):
        """The LabRoom for a lab, loading (or downloading) its version in use. Raises SourceError."""
        with self.rooms_lock:
            room = self.rooms.get(lab)
        if room is None:
            data = self.store.get(lab)
            with self.rooms_lock:
                room = self.rooms.setdefault(lab, LabRoom(self, data))
        return room

    def update(self, lab):
        data = self.store.fetch(lab)
        with self.rooms_lock:
            if lab in self.rooms:
                self.rooms[lab].lab = data
        return data

    def home(self):
        """(lab to open, None) or (None, why there's none): the lab used last, else the newest one that can open."""
        store = self.store
        last = self.settings.data.get("last_lab")
        if last and store.available(last):
            return last, None
        entries = store.entries()
        for e in reversed(entries):
            if store.available(e["lab"]):
                return e["lab"], None
        if not entries:
            if store.online is False:
                return None, ("Couldn't download the list of labs: " + html_escape(store.error) + ". Check your "
                              "internet connection, then reload this page.")
            return None, "There are no labs yet. Check back later, then reload this page."
        return None, ("Couldn't download the labs: " + html_escape(store.error or "no connection") + ". Check your "
                      "internet connection, then reload this page.")

    def home_bytes(self):
        """The home page: the lab page's template with no lab in it (see "home" in the page)."""
        lab, why = self.home()   # a lab to open, or why there's none (shown when the list is empty)
        last = self.settings.data["last_lab"]
        data = {"home": True, "lab": "", "title": "CISC 179 Practice Labs", "sets": [],
                "intro": not self.settings.data["intro_seen"], "last": last if last and lab else "",
                "why": "" if lab else why}
        return self.fill_page(data)

    def lab_list(self):
        store = self.store
        listed = store.entries()
        names = [e["lab"] for e in listed]
        for name in self.rooms:   # a lab in use that the list no longer has stays listed
            if name not in names:
                listed.append({"lab": name})
        labs = []
        for e in listed:
            lab = e["lab"]
            mine = store.using(lab)
            latest = e.get("version", "")
            labs.append({"lab": lab, "title": (mine or e).get("title") or lab,
                         "version": mine["version"] if mine else latest, "latest": latest,
                         "note": e.get("note", "") if mine is None or latest != mine["version"] else mine.get("note", ""),
                         "updated": bool(mine and latest and latest != mine["version"]),
                         "available": store.available(lab), "progress": self.progress(lab, mine),
                         "stats": self.stats(lab, mine), **self.size(e, mine)})
        if store.online is False:
            message = OFFLINE
        elif store.online is None:
            message = "Checking the lab list…"
        else:
            message = ""
        return {"labs": labs, "source": {"online": store.online is not False, "message": message,
                                         "error": store.error},
                "launcher_update": self.launcher_update()}

    def read_answers(self, lab):
        """The lab's answers file: (dict, None), or (None, "missing") or (None, "bad")."""
        path = os.path.join(self.lab_folder(lab), f"{lab}-answers.json")
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f), None
        except FileNotFoundError:
            return None, "missing"
        except (OSError, ValueError):
            return None, "bad"

    def progress(self, lab, data):
        if data is None:
            return ""
        answers, why = self.read_answers(lab)
        if why:
            return "Not started" if why == "missing" else "Can't read the answers file"
        t = score(answers, data)
        return f"{t['points']}/{t['total']} points · {t['attempted']}/{t['problems']} problems attempted"

    @staticmethod
    def size(entry, data):
        """{"sets", "problems"}: counted in the lab in use, else as the lab list gives them (0 if it doesn't)."""
        if data is not None:
            return {"sets": len(data["sets"]), "problems": sum(len(s["problems"]) for s in data["sets"])}
        return {k: entry[k] if isinstance(entry.get(k), int) else 0 for k in ("sets", "problems")}

    def stats(self, lab, data):
        """{"points", "total", "attempted", "problems"} for the dashboard's bars, or None if there's nothing to count."""
        if data is None:
            return None
        answers, why = self.read_answers(lab)
        if why == "bad":
            return None
        t = score(answers or {}, data)
        return {k: t[k] for k in ("points", "total", "attempted", "problems")}

    def launcher_update(self):
        info = self.store.extra("launcher")
        if not isinstance(info, dict) or not isinstance(info.get("version"), str):
            return ""
        if version_key(info["version"]) <= version_key(LAUNCHER_VERSION):
            return ""
        note = info.get("note") if isinstance(info.get("note"), str) else ""
        return ("A new version of cisc179.py is on Canvas. Download it and use it instead of this one; your answers "
                "stay where they are." + (" " + note if note else ""))

    def session(self, room):
        lab = room.lab
        return dict(self.lab_list(), lab=room.id, version=lab["version"], answers_path=room.save_path,
                    folder=room.data_dir, files=room.code_files())

    def page_bytes(self, room):
        return self.fill_page(room.lab)

    def fill_page(self, data):
        page = TEMPLATE_HTML
        if page is None:
            with open(TEMPLATE_FILE, encoding="utf-8") as f:
                page = f.read()
        page = page.replace("__TOKEN__", self.token)   # first, so lab text can't hold the placeholder
        payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
        return page.replace("__TITLE__", html_escape(data["title"])).replace("/*__DATA__*/null", payload).encode("utf-8")

    # ---- runs (one at a time, whichever lab started it)
    def start_run(self, code):
        with self.run_lock:
            if self.current is not None:
                self.current.stop()
            self.current = Run(code, self.run_timeout)
            return self.current

    def get_run(self, run_id):
        run = self.current
        return run if run is not None and isinstance(run_id, str) and run.id == run_id else None

    def server_close(self):
        if self.current is not None:
            self.current.stop()
            with self.current.cond:
                self.current.cond.wait_for(lambda: self.current.done, 2)
        super().server_close()


# ===================================================================================================== helpers
def html_escape(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def message_page(title, html):
    return (f"<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>{html_escape(title)}</title>"
            "<style>body{font:17px/1.5 system-ui,sans-serif;max-width:640px;margin:60px auto;padding:0 20px;"
            "color-scheme:light dark}</style></head>"
            f"<body><h1>{html_escape(title)}</h1><p>{html}</p></body></html>").encode("utf-8")


def version_key(v):
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", v))


def replace_retry(src, dst, move=os.replace):
    """os.replace (or a move), retried a few times: OneDrive or a virus scanner can lock a file for a moment."""
    for attempt in range(5):
        try:
            return move(src, dst)
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.2)


def move_retry(src, dst):
    replace_retry(src, dst, shutil.move)


def write_json_atomic(path, obj, indent=2):
    """Temp file in the same folder + os.replace = atomic: a crash mid-write never leaves a half-written file."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=indent, ensure_ascii=False)
        replace_retry(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


class Settings:
    """<settings dir>/settings.json: {"default_folder": str or null, "labs": {lab: folder}, "last_lab": str or null,
    "intro_seen": bool}.
    Kept outside the student's folders, so moving a folder doesn't lose it. No settings dir: in memory only."""

    def __init__(self, folder):
        self.path = os.path.join(folder, "settings.json") if folder else None
        self.lock = threading.Lock()
        self.data = {"default_folder": None, "labs": {}, "last_lab": None, "intro_seen": False}
        if self.path and os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    saved = json.load(f)
                for key in ("default_folder", "last_lab"):
                    if isinstance(saved.get(key), str):
                        self.data[key] = saved[key]
                self.data["intro_seen"] = saved.get("intro_seen") is True
                if isinstance(saved.get("labs"), dict):
                    self.data["labs"] = {k: v for k, v in saved["labs"].items() if isinstance(v, str)}
            except (OSError, ValueError, AttributeError) as e:
                print(f"Warning: can't read {self.path} ({e}); using the default folder.", file=sys.stderr)

    def folder_for(self, lab, own=False):
        """The folder chosen for this lab, else (unless own) the folder chosen last; None if neither."""
        return self.data["labs"].get(lab) or (None if own else self.data["default_folder"])

    def write(self):
        if self.path:
            write_json_atomic(self.path, self.data)

    def remember(self, lab, folder, default=False):
        with self.lock:
            self.data["labs"][lab] = folder
            if default:
                self.data["default_folder"] = folder
            self.write()

    def set_intro_seen(self):
        with self.lock:
            if self.data["intro_seen"]:
                return
            self.data["intro_seen"] = True
            try:
                self.write()
            except OSError:
                pass

    def set_last(self, lab):
        with self.lock:
            if self.data["last_lab"] == lab:
                return
            self.data["last_lab"] = lab
            try:
                self.write()
            except OSError:
                pass


def default_data_dir():
    """Documents/CISC179, in the real Documents folder (on Windows from the registry, because OneDrive moves it)."""
    if sys.platform == "win32":
        try:
            import winreg
            key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                docs = os.path.expandvars(winreg.QueryValueEx(k, "Personal")[0])
            if os.path.isabs(docs) and os.path.isdir(docs):
                return os.path.join(docs, "CISC179")
        except OSError:
            pass
    return os.path.join(str(pathlib.Path.home()), "Documents", "CISC179")


def code_file_name(label):
    """8.2(b) -> p8_2b.py, 1.4 -> p1_4.py. Anything but letters and digits becomes _, so it is always a plain name."""
    return "p" + re.sub(r"[^A-Za-z0-9]", "_", label.replace("(", "").replace(")", "").replace(".", "_")) + ".py"


def open_in_vscode(path, url_opener):
    """Open a file in VS Code. Returns how ("code", "open -a", "link") or None if nothing worked.
    Arguments go as a list, never through a shell; the one exception is Windows' code.cmd (see below)."""
    code = shutil.which("code")
    if code:
        try:
            quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if sys.platform == "win32" and code.lower().endswith((".cmd", ".bat")):
                # A .cmd only runs through cmd.exe, which would read & or ^ in an unquoted path. So every argument is
                # quoted, /s keeps those quotes, and a path with % (cmd would expand it) skips this way.
                if "%" in path or "%" in code:
                    raise OSError("a % in the path")
                comspec = os.environ.get("COMSPEC", "cmd.exe")
                proc = subprocess.Popen(f'"{comspec}" /d /s /c ""{code}" "{path}""',
                                        creationflags=subprocess.CREATE_NO_WINDOW, **quiet)
            else:
                proc = subprocess.Popen([code, path], **quiet)
            try:
                if proc.wait(5) == 0:
                    return "code"
            except subprocess.TimeoutExpired:
                return "code"
        except OSError:
            pass
    if sys.platform == "darwin":
        try:
            if subprocess.run(["open", "-a", "Visual Studio Code", path], capture_output=True, timeout=10).returncode == 0:
                return "open -a"
        except (OSError, subprocess.TimeoutExpired):
            pass
    url = "vscode://file" + ("" if path.startswith("/") else "/") + urllib.parse.quote(path.replace("\\", "/"), safe="/:")
    return "link" if url_opener(url) else None


def open_url(url):
    """Open a vscode:// link with the system's handler. False if there is none (VS Code isn't installed)."""
    try:
        if sys.platform == "win32":
            import winreg
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "vscode"))
            os.startfile(url)
            return True
        opener = ["open", url] if sys.platform == "darwin" else ["xdg-open", url]
        return subprocess.run(opener, capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


ASK_FOLDER = r"""
import sys
try:
    import tkinter
    from tkinter import filedialog
    root = tkinter.Tk()
except Exception:
    sys.exit(3)
root.withdraw()
root.attributes("-topmost", True)
root.update()
path = filedialog.askdirectory(parent=root, initialdir=sys.argv[1], mustexist=True, title=sys.argv[2])
root.destroy()
sys.stdout.write(path or "")
"""


def ask_folder(start):
    """A native folder dialog in a child Python (tkinter wants its own main thread, a must on a Mac).
    Returns the folder, "" if cancelled, or None if this Python has no tkinter (the page then asks for a path)."""
    try:
        r = subprocess.run([sys.executable, "-X", "utf8", "-I", "-c", ASK_FOLDER, start if os.path.isdir(start) else
                            str(pathlib.Path.home()), "Choose a folder for this lab's files"],
                           capture_output=True, text=True, encoding="utf-8")
    except OSError:
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def reveal(path):
    """Open the file's folder with the file selected (just the folder if the file doesn't exist yet)."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    exists = os.path.exists(path)
    if sys.platform == "win32":
        subprocess.Popen(f'explorer /select,"{path}"' if exists else f'explorer "{folder}"')
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path] if exists else ["open", folder])
    else:
        subprocess.Popen(["xdg-open", folder])


def make_server(source, port=8179, data_dir=None, settings_dir=None, cache_dir=None, run_timeout=120.0):
    """A launcher on the preferred port, or on a free one if it's busy. settings_dir None: settings in memory only;
    cache_dir None: the lab cache in memory only (the tests' defaults)."""
    store = LabStore(source, cache_dir)
    data_dir = data_dir or default_data_dir()
    try:
        return Launcher(port, store, data_dir, settings_dir, run_timeout)
    except OSError:
        return Launcher(0, store, data_dir, settings_dir, run_timeout)


def open_unless_open(server, url, since):
    """Opens the labs page, unless a page left open from an earlier run reconnects first."""
    if server.wait_for_tab(since, TAB_WAIT):
        print(f"Your labs page is already open in your browser: switch to that tab. (Can't find it? Open {url})")
        sys.stdout.flush()
    else:
        webbrowser.open(url)


def tab_is_open(url):
    """Asks the launcher already running at url whether a page is open on it."""
    try:
        with urllib.request.urlopen(url + "hello?tab=1", timeout=TAB_WAIT + 4) as r:
            return json.loads(r.read().decode("utf-8")).get("tab") is True
    except (OSError, ValueError, AttributeError):
        return False


def running_launcher(port, settings_dir):
    """The address of a cisc179.py already serving on this port with the same settings, or None."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/hello", timeout=2) as r:
            info = json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(info, dict) and info.get("app") == "cisc179" and info.get("settings") == (settings_dir or ""):
        return f"http://127.0.0.1:{port}/"
    return None


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="The CISC 179 lab launcher: run it, and your labs open in the browser.")
    ap.add_argument("--local", metavar="DIR", help="serve the labs in this folder (instructor preview)")
    ap.add_argument("--port", type=int, default=8179)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--data-dir", default=None, help="the default lab folder (default Documents/CISC179)")
    ap.add_argument("--settings-dir", default=None, help="where settings and the lab cache go (default ~/.cisc179)")
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--labs-url", default=None, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    if TEMPLATE_HTML is None and not os.path.isfile(TEMPLATE_FILE):   # the source file, copied on its own
        print("This copy of cisc179.py is missing the worksheet page, so it can't run on its own.\n"
              "Students: download cisc179.py from Canvas.\n"
              "Instructors: run `python launcher/bundle.py` and use dist/cisc179.py.", file=sys.stderr)
        if not args.no_browser and sys.stdin and sys.stdin.isatty():
            input("Press Enter to close.")   # a double-clicked window would vanish with the message
        return 2

    settings_dir = os.path.abspath(args.settings_dir or SETTINGS_DIR)
    if args.local:
        if not os.path.isdir(args.local):
            print(f"There's no folder {args.local}.", file=sys.stderr)
            return 2
        source, cache_dir = FolderSource(args.local), os.path.join(settings_dir, "labs-local")
        where = os.path.abspath(args.local)
    else:
        url = args.labs_url or os.environ.get("CISC179_LABS_URL") or LABS_URL
        source, cache_dir, where = UrlSource(url), os.path.join(settings_dir, "labs"), url

    if args.port:
        other = running_launcher(args.port, settings_dir)
        if other:
            print(f"cisc179.py is already running in another terminal: {other}")
            if not args.no_browser:
                print("Looking for your open labs page...", flush=True)
                if tab_is_open(other):
                    print(f"It's already open in your browser: switch to that tab. (Can't find it? Open {other})", flush=True)
                    if sys.stdin and sys.stdin.isatty():
                        time.sleep(8)   # a double-clicked terminal closes on exit; leave time to read this
                else:
                    webbrowser.open(other)
            return 0
    server = make_server(source, args.port, os.path.abspath(args.data_dir) if args.data_dir else None,
                         settings_dir, cache_dir, args.timeout)
    print(f"CISC 179 labs (launcher {LAUNCHER_VERSION})")
    if server.store.refresh():
        print(f"  Labs:     {len(server.store.entries())} from {where}")
    else:
        print(f"  Labs:     couldn't reach the lab list ({server.store.error}).")
        print(f"            Using the {len(server.store.entries())} labs saved on this computer.")
    note = server.launcher_update()
    if note:
        print("  " + note)
    url = f"http://127.0.0.1:{server.port}/"
    print(f"  Page:     {url}")
    print(f"  Answers:  {server.default_dir if not server.settings.data['default_folder'] else server.settings.data['default_folder']}"
          " (or the folder you choose with Change folder)")
    print("Keep this terminal open while you work. Close it or press Ctrl+C to stop.")
    sys.stdout.flush()
    if not args.no_browser:
        if server.settings.data["last_lab"] or server.settings.data["intro_seen"]:   # used before: a page may be open
            print("Looking for your open labs page...")
            sys.stdout.flush()
            threading.Thread(target=open_unless_open, args=(server, url, time.monotonic()), daemon=True).start()
        else:
            threading.Timer(0.3, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped. Your answers are saved in your answers files.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
