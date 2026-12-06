# Editing, previewing and publishing labs

For instructors. Students only need `cisc179.py`.

## Set up once

1. Install [Python](https://www.python.org/downloads/) and [Git](https://git-scm.com/downloads).
2. In a terminal:
   ```
   git clone https://github.com/alex0091845/CISC-179-Practice-Labs.git
   cd CISC-179-Practice-Labs
   pip install markdown
   ```

Run every command below from that folder. On a Mac, type `python3` and `pip3` instead of `python` and `pip`.

## Edit and see your changes

1. Start the preview:
   ```
   python preview.py
   ```
   A page opens with every lab in `labs/`. Leave the terminal running.
2. Edit a lab, such as `labs/loops.md`, and save. The format is in [labs/README.md](labs/README.md).
3. Look at the terminal. It shows either the new version or a list of mistakes with line numbers.
4. In the page, click ☰, open **All labs**, then click **! Updated: click to update** on the lab (on the home page it is on the lab's card). Each save that changes the lab makes a new version, so click it again after the next save.
5. Press Ctrl+C in the terminal when you're done.

To add a lab, make a new file in `labs/`, such as `labs/strings.md`, and put a unique permanent `lab_id: strings` in its front matter. See [labs/README.md](labs/README.md) for the format. Restart the preview if the new lab doesn't appear in the list.

The preview changes nothing in this folder. Code you run and answers you type stay in a temporary folder.

## Publish

Only people with write access to the repository can publish to it. To publish your own labs, see the next section.

1. If students should see a message about the change, add a line under `byline:` at the top of the lab:
   ```
   note: Fixed the expected output in P1.2.
   ```
2. Build each lab you changed:
   ```
   python build_lab.py labs/loops.md
   ```
3. Send it to GitHub:
   ```
   git add -A -- labs index.json versions
   git status
   git commit -m "Week 3: fixed P1.2"
   git push
   ```
   `git status` shows what is about to be published. Check it before you commit.

Students see **Updated** within a few minutes. Their answers carry over, and those who don't click it keep the old version.
You can rename a Markdown file and rebuild using its new name; keep its `lab_id` unchanged. The generated JSON still uses the ID, and a filename-only rename does not create an update.

Rules that protect students' answers:

- **Don't rename or remove a part label** (such as `1.2(a)`) once students have started. The build refuses unless you add `--allow-removed`.
- **Never change or reuse a published `lab_id`.** It identifies students' answers, settings, and grading versions. A new lab needs its own ID.
- **Never delete a published file in `versions/`.** Grading needs the version each student worked on.
- **Never put student work in this folder.**

## Publish your own labs

1. [Fork the repository](https://github.com/alex0091845/CISC-179-Practice-Labs/fork) on GitHub, keeping it public, and clone your fork instead.
2. Turn on two-factor login for your GitHub account. Students' pages trust whatever is in your repository.
3. Change the labs, then publish as above.
4. Build your own copy of the student file, with your repository's address:
   ```
   python launcher/bundle.py --labs-url https://raw.githubusercontent.com/YOUR-NAME/YOUR-REPO/main/
   ```
5. Give students `dist/cisc179.py`. Commit it to your repository too, so anyone can download it from GitHub.

## Changing the address later

The address is built into each student's `cisc179.py`. If the repository is renamed or moved:

1. Change `LABS_URL` in `launcher/cisc179.py` (it ends in `/`), and raise `LAUNCHER_VERSION` there.
2. Run `python launcher/bundle.py` and give students the new `dist/cisc179.py`. Commit it as well; the test `tests/test_dist_current.py` fails when the committed copy doesn't match the source.
3. Keep the old repository in place until nobody uses the old file. To tell them a new one exists, add this to the old repository's `index.json`, with the new version number:
   ```
   "launcher": {"version": "2027.01.15", "note": "Download the new cisc179.py from Canvas."}
   ```

## Testing it as a student

Build the student file with `python launcher/bundle.py`, copy `dist/cisc179.py` to any folder, and run `python cisc179.py` there. It loads the labs published on GitHub. Answers are saved in `Documents/CISC179/` unless you choose another folder in the page.

When something looks wrong, note the lab, the problem number, your operating system, and what the terminal printed.
