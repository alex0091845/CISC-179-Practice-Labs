"""Edit labs and see the changes, without publishing anything.

    python preview.py

Builds every labs/*.md into a temporary folder, starts the launcher on it, and rebuilds a lab each time you save its
.md. In the page, open the lab list and click "Updated" to see the new version. Press Ctrl+C to stop.

labs/, versions/ and index.json aren't touched: run build_lab.py on a lab when you're ready to publish it.
Answers you type while previewing stay in the temporary folder too. Needs: pip install markdown
"""
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
LABS = HERE / "labs"
WORK = Path(tempfile.gettempdir()) / "cisc179-preview"


def sources():
    return {p: p.stat().st_mtime_ns for p in LABS.glob("*.md") if p.name != "README.md"}


def build(md):
    # --allow-removed: nobody has saved answers in a preview. The real build still refuses a renamed label.
    r = subprocess.run([sys.executable, str(HERE / "build_lab.py"), str(md), "--allow-removed",
                        "-o", str(WORK / "labs" / f"{md.stem}.json")])
    if r.returncode:
        print(f"{md.name} wasn't built. Fix it and save again.")
    sys.stdout.flush()


def main():
    # Start from the current files, so the page doesn't open on an older preview.
    for old in ("labs", "versions", "settings/labs-local"):
        shutil.rmtree(WORK / old, ignore_errors=True)
    (WORK / "index.json").unlink(missing_ok=True)
    (WORK / "labs").mkdir(parents=True)
    seen = sources()
    for md in sorted(seen):
        build(md)
    server = subprocess.Popen([sys.executable, str(HERE / "launcher" / "cisc179.py"), "--local", str(WORK / "labs"),
                               "--settings-dir", str(WORK / "settings"), "--data-dir", str(WORK / "answers")])
    print(f"\nWatching {LABS}. Save a .md file to rebuild it.", flush=True)
    try:
        while server.poll() is None:
            time.sleep(1)
            now = sources()
            for md in sorted(p for p in now if now[p] != seen.get(p)):
                print()
                build(md)
            seen = now
    except KeyboardInterrupt:
        pass
    finally:
        if server.poll() is None:
            server.terminate()


if __name__ == "__main__":
    sys.exit(main())
