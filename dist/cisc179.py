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
TEMPLATE_HTML = "".join([   # the page (html_worksheet_template.html), inlined by bundle.py
    '<!DOCTYPE html>\n',
    '<html lang="en">\n',
    '<head>\n',
    '<meta charset="utf-8">\n',
    '<meta name="viewport" content="width=device-width, initial-scale=1">\n',
    '<title>__TITLE__</title>\n',
    '<link rel="icon" type="image/png" href="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAF40lEQVR42q2WeVTUVRTHx+wcMUsxXIuD5VJGQZnGDs6wK47AoC3WacVOirLIoqCiKCm5MYKQKZZiKpILGhQigoIwrMfMkB8muEB5ODaePAWDs3C7782bfQaV6Z1z/5n5vd/nvu/33fu7PN4jrHf3SsaLxBczQ7dfaBRuq+SEWyogJOMszN1UCsHpJRC4vkjml3qc800prJy98vAHuGUYxhO8/2OFiuv9wsS1sjDxRcAEQLi1AuZ9ReBnYE76TxC04UeSAPinHgff1T+AILkAvBP2V+JWW4wnrU4gLKumM1xcA0ckt4CszJIWCNmM8C9/huCNxQg/hfAT4LcG4SkFwF95GHwSD4L78m8O4XY7jKFWJRC+swbCdlSD/lLDUfq00xCw7iTCj4FvylHgrzoMs5O+B+/4A+AZkyfD7a9hjLBOgcxqKn35lTsUfrLhJvU9aAOBo/RrifSFIFh1hMJ9EvLBa8V34BGTB7idjzHGujuA8PlbK9H3cphLpdf3HaVnvs9eeQilJ/D94Bm7D9yj95AEgjAmWJXA/G0I31KOvpfpfE87BQHU92Po+1Gt797xCI/bh6ffC27LdpMEgq1OANezGC7sZSbBZ9J7JxwAr7hvKRwvILguzX28BCJym6JE2ZJOUVYthGUal1yptuQMfE8+opZe43tsHsL3gGvU1+CyZBdNoP/Pz6C/60Pov/0eKDpEMlmrMB9/f9qgOhZmN6UuyGkAUZYEwkm976gCKr2B70Yll0xK7pBOeua72zICz9ElwOCqmwtA1R4Kqt/nwv1Lghz8bzRNgna57AZZRHYdqEuOwM+j7+dMfTcuuURWckx64rvrUjVcm4ARXNUWAPIWH1KijrREF+bUZ0bsqgfRTiI9KbnzYNxqg1i9a6Q39F1dctT3qFwtXJMAhXfo4MpWPihbPOFykVMc/j+OF5EtOUekN2m1my23Wn3fPYnvRHrmuyZmfi7mWiuD0gzhAoR7gfKKK3RXORVgAlO0rVbfd+NWG2Cm1Wp894hWS++iJ/1bX2TJpgZGxj64JuRU10MQHmgAV15+E/6pc2zGBJzVrRalJ74Lie8ZZSj9w1utpuTclu+mJaeBz4rc3jwZ4X9fCSm2BFdccoJeyTSOlrem1RLpDXzXa7UesXsKpwR+uhg3zMOYY6knkGhD2Qc6OYErmqbDg7rJUnzeixe6Y+BW6xgaF8/VfbJReXdFJ9xLBBrSeIC70dDfvQT670RinX+EpbYIb/tCvHBhQOHXLMCbp4OiYQr0VtkTBXx4eONbzbfak+Adm1dI4FrwoOBuJnBFnQP0XJjAUQVCMs4UqX0vpb5rSs5v7TF4VZQYo/orQfrYcM4X4d6m8MapCJ8E8trnoOu0XSEm4MbDU683mW5YveMDQovwP4zh8xAeZAbujPBXDODyi2MhN3FYJL7fiRe87qB9cHqxzFyrJRdOB49B+FIz8HAL8JkW4f9WjOTYpXUgn4Kh/mtPbDDXaslDIE0whXe+j/C3TeFXLcDrdXB5lS2UZdqsxne7s+8BXU/5JOUn4VTL8ZMLpJrphiaghS9G+MeDhvdVjZH2VNhyZTsp3A/jRTY900VG6JEYUzFcMQQYgaRRDATH/xeRmWWgvqAXgey9LgxOZsUh+iMBScIGYxSb48aTYcQAfsv45H7qk/9mfPJpIKt1ID6/jGHPhpLx7L2j2MmHPNKgYgoXIjzYDPx1hDtSuKL+BeipnsixqfgZq+YxLfyGyAzcHZS/zqJwVXc+nZpVXWKQS56HnvNjSQKe+hdtUEt54x2pKdzHAE5Orr/kNePg/llb8rXzsDoBWVtomqrdAvwXnezK9njo77sNyo7VIK8eDeVZNim4fabVFuAafrfRN0l+VSC1BCeeyyX29OR9F2ylZ7bbrMF9/salNtilKdFp10vfSL1XM6Okt9GZe9A4XapofAlv+6TOnqqJXFexXeHxTSOi8bkQ+pEh046ZUrMmieEYY0kiGDOYvwJ2Uj7rbM7s1HaspB8K/w+CWPlbAkkDmAAAAABJRU5ErkJggg==">\n',
    '<link rel="preconnect" href="https://fonts.googleapis.com">\n',
    '<link href="https://fonts.googleapis.com/css2?family=Schibsted+Grotesk:wght@400;500;600;700&family=JetBrains+Mono:wght@400;600&display=swap" rel="stylesheet">\n',
    '<style>\n',
    '/* VOICE everyday study tool: calm, clear, nothing to decode\n',
    '   IDEA a printed lab workbook turned one page at a time: Start, one ruled card per problem, Finish\n',
    '   PICTURE the progress map: one tile per problem, grouped by set, filling in as you go; it is also the navigation\n',
    '   COLOUR stone ground, white panels, black ink (header strips stay white in dark mode too), brick for actions; blue = attempted, green = checked\n',
    '   TYPE Schibsted Grotesk for everything, JetBrains Mono for code and answers\n',
    '   LAYOUT sticky top bar (☰ at the far left, title, score, save status, centred map); the contents are a drawer that\n',
    '   slides over the page from ☰ at every width, so the page never shifts. The drawer lists Home, then categories (This\n',
    '   lab, All labs, Your answers file), each a header with a chevron that opens its list; one is open at a time.\n',
    '   HOME the launcher serves this same page at / with {"home": true} for its data: Getting started the first time, then\n',
    "   a dashboard of every lab, one card each with its progress. Only the drawer and the top bar's ☰ and title show. A problem card (900px and\n",
    '   up) is a fixed workspace like a coding site: its header on a rounded white strip under the top bar, then two panels\n',
    '   down to the bottom bar, each scrolling on its own, with a draggable divider: the question on the left, the work on\n',
    '   the right (parts (a), (b) as an accordion of white panels: attempt, solution, rating). Below 900px the page\n',
    '   scrolls, the panels stack and each part shows its own question. A bar fixed to the bottom of the screen holds\n',
    '   ← Set, ← Back, this set\'s tiles, Next →, Set → ("Finish →" in the last set); below 900px\n',
    '   it is two rows of buttons and the tiles stay in the top bar. Start and Finish are one 940px column.\n',
    '   The address (#start, #p1.2, #finish) says which card is shown. A VS Code part (step 2c) is a code part whose code\n',
    '   comes from a .py file the student edits in VS Code: a bar with Open in VS Code, the path and "Last synced", over a\n',
    '   read-only editor that still runs */\n',
    '/* ===== EASY COLOURS: change these to restyle the header strips (the problem heading and each "Part (a)" header).\n',
    '   A strip turns --att-bg (blue) once its problem or part is in progress or attempted, and --sol-bg (green) once checked.\n',
    '   Any CSS colour works: #rrggbb, a name like white, or rgb(...). The light-mode value is used when the computer is\n',
    '   in light mode, the dark-mode value when it is in dark mode. Text in the strips is always dark. ===== */\n',
    ':root{\n',
    '  --head-bg-light:#ffffff;   /* header strips, light mode */\n',
    '  --head-bg-dark:#e3e3e3;    /* header strips, dark mode (light grey) */\n',
    '  --head-ink:#141210;        /* header text, both modes */\n',
    '  --att-bg:#2457c5;          /* strong blue: attempted header strips and the Show solution button */\n',
    '  --sol-bg:#1f7a4d;          /* strong green: checked header strips */\n',
    '  --fix-bg:#c8620f;          /* strong orange (not used while the boxes use the light colours) */\n',
    '  --sol-ink:#ffffff;         /* text on the strong colours */\n',
    '  --att-lite:#a9c6f7;        /* light blue: the "First attempt" box */\n',
    '  --sol-lite:#a3dbbd;        /* light green: the "Solution" box */\n',
    '  --fix-lite:#f7c08a;        /* light orange: the "Your corrected answer" box */\n',
    '  --lite-ink:#141210;        /* text on the light colours. To go back to the strong boxes, use -bg and --sol-ink\n',
    '                                in the .attblk, .sol and .fixblk rules */\n',
    '  --callout:#e8811f;         /* orange: "How did your first attempt go?" */\n',
    '}\n',
    ':root{color-scheme:light dark;\n',
    '--bg:light-dark(#e7e4df,#171513);--panel:light-dark(#fff,#221f1c);--ink:light-dark(#141210,#eeeae4);--mute:light-dark(#5f5a53,#a8a198);\n',
    '--rule:light-dark(#d6d1c9,#3a3530);--soft:light-dark(#f4f2ee,#1c1a17);--brick:light-dark(#c8371e,#ff7a5c);\n',
    '--att:light-dark(#2457c5,#7aa2ff);--attbg:light-dark(#e3ebfb,#1d2740);--done:light-dark(#1f7a4d,#5fd39a);--donebg:light-dark(#dff2e7,#173126);\n',
    '--code:light-dark(#f6f4f0,#151311);--bi:light-dark(#0b6e8a,#6fd0e8);--kw:light-dark(#a1281a,#ff9b85);--str:light-dark(#1f6b45,#8fdcaf);--num:light-dark(#7a4bc4,#c3a3ff);--com:light-dark(#8a8378,#8a8378);--fn:light-dark(#1d4fa8,#8fb3ff)}\n',
    ':root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}\n',
    '*{box-sizing:border-box;min-width:0}\n',
    'html{scroll-padding-top:calc(var(--barh,110px) + 12px)}\n',
    'body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 "Schibsted Grotesk",system-ui,-apple-system,"Segoe UI",sans-serif;overflow-x:clip}\n',
    'button{font:inherit;color:inherit}\n',
    ':focus-visible{outline:3px solid var(--brick);outline-offset:2px}\n',
    'h1:focus:not(:focus-visible),h2:focus:not(:focus-visible){outline:none}\n',
    '.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}\n',
    '.bar{position:sticky;top:0;z-index:5;background:color-mix(in srgb,var(--bg) 92%,transparent);backdrop-filter:blur(6px);border-bottom:1px solid var(--rule);padding:8px max(12px,2vw) 10px 8px}\n',
    '/* Narrow: ☰, title, score and save status wrap as needed and the map takes its own row below. Wide (900px and up, see\n',
    '   the media query): one row with ☰, the title (up to two lines), the map and the score (points over problems); under\n',
    '   the map, on a problem, its set line (which then replaces the one above the problem heading) and the save status. */\n',
    '.barrow{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px}\n',
    '.bar .name{font-size:16px;flex:1 1 200px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}\n',
    '.barset{display:none}\n',
    '.barleft{display:contents}\n',
    '.barrow>.map{order:9;flex-basis:100%}\n',
    '.bar .stat{font-size:15px;font-weight:600;white-space:nowrap;font-variant-numeric:tabular-nums}\n',
    '.map{display:flex;flex-wrap:wrap;justify-content:center;gap:6px 14px}\n',
    '.grp{display:flex;flex-direction:column;gap:2px}\n',
    '.grp>span{font-size:12px;color:var(--mute);white-space:nowrap}\n',
    '.grp>span i{font-style:normal}\n',
    '.grp.met>span{color:var(--done);font-weight:600}\n',
    '.tiles{display:flex;flex-wrap:wrap;gap:4px}\n',
    '.tile{width:32px;height:26px;border-radius:6px;border:1.5px solid var(--rule);background:var(--panel);font-size:12px;font-weight:600;cursor:pointer;padding:0;color:var(--mute)}\n',
    '.tile.extra{border-style:dashed;border-color:var(--mute)}\n',
    '.tile.some{border-color:var(--att);color:var(--att);background:linear-gradient(90deg,var(--attbg) 50%,var(--panel) 50%)}\n',
    '.tile.att{border-color:var(--att);background:var(--att);color:#fff}\n',
    '.tile.done{border-color:var(--done);background:var(--done);color:#fff}\n',
    ':root:not([data-theme=light]) .tile.att,:root:not([data-theme=light]) .tile.done{color:light-dark(#fff,#111)}\n',
    '.tile.cur{outline:2.5px solid var(--ink);outline-offset:1.5px}\n',
    '.tile.cur:focus-visible{outline-color:var(--brick)}\n',
    '.legend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:13px;color:var(--mute);margin-top:18px}\n',
    '.legend i{display:inline-block;width:14px;height:14px;border-radius:4px;border:1.5px solid var(--rule);vertical-align:-2px;margin-right:6px;background:var(--panel)}\n',
    '.legend .l1{border-color:var(--att);background:linear-gradient(90deg,var(--attbg) 50%,var(--panel) 50%)}.legend .l2{background:var(--att);border-color:var(--att)}.legend .l3{background:var(--done);border-color:var(--done)}\n',
    '.side{position:fixed;top:0;left:0;bottom:0;width:min(320px,86vw);z-index:8;background:var(--bg);overflow-y:auto;overscroll-behavior:contain;border-right:1px solid var(--rule);padding:0 10px 30px;visibility:hidden;transform:translateX(-100%);transition:transform .2s,visibility 0s .2s}\n',
    'body.drawer .side{visibility:visible;transform:none;box-shadow:0 0 30px #0006;transition:transform .2s}\n',
    'body.drawer .shade{display:block;position:fixed;inset:0;z-index:7;background:#0005}\n',
    '.sidetop{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:10px 0 10px 8px}\n',
    '.sidename{font-size:12px;text-transform:uppercase;letter-spacing:.07em;color:var(--mute)}\n',
    "/* The drawer's categories: Home is a plain link; the others are a header button (icon, name, chevron) over a list\n",
    '   that shows only while the category is open. setCat() keeps one open at a time. */\n',
    '.cats{display:flex;flex-direction:column;gap:8px}\n',
    '.catgrp,a.cat{border:1px solid var(--rule);border-radius:10px;background:var(--panel);overflow:hidden}\n',
    '.cat{display:flex;align-items:center;gap:10px;width:100%;min-height:46px;padding:8px 12px;border:0;background:none;cursor:pointer;font-size:15px;font-weight:600;text-align:left;color:inherit;text-decoration:none}\n',
    '.cat:hover{background:var(--soft)}\n',
    '.cat .catic{width:20px;height:20px;flex:none;color:var(--mute)}\n',
    '.cat .cattx{flex:1}\n',
    '.cat .chev{width:20px;height:20px;color:var(--mute);transform:rotate(-90deg)}\n',
    '.cat[aria-expanded=true] .chev{transform:none}\n',
    '.cat[aria-expanded=true]{border-bottom:1px solid var(--rule)}\n',
    'a.cat[aria-current=page]{box-shadow:inset 0 0 0 1.5px var(--ink)}\n',
    '.cat .dot{width:10px;height:10px;border-radius:50%;background:var(--callout);flex:none}\n',
    '.catbody{padding:4px 4px 8px;background:var(--bg)}\n',
    '.catbody>h4:first-child{margin-top:6px}\n',
    '.side h4{font-size:13px;margin:12px 8px 2px;color:var(--mute);font-weight:600}\n',
    '.side h4.met{color:var(--done)}\n',
    '.item{display:flex;align-items:baseline;gap:8px;width:100%;background:none;border:0;border-radius:7px;padding:6px 8px;text-align:left;cursor:pointer;font-size:14px;line-height:1.35}\n',
    '.item:hover{background:var(--soft)}\n',
    '.item.cur{background:var(--panel);box-shadow:inset 0 0 0 1.5px var(--ink);font-weight:600}\n',
    '.item .ic{flex:none;width:1.1em;text-align:center;color:var(--mute)}\n',
    '.item .tx{flex:1}\n',
    '.item.some .ic,.item.att .ic{color:var(--att)}.item.done .ic{color:var(--done)}\n',
    '.tag{font-size:11px;font-weight:600;color:var(--mute);border:1px dashed var(--mute);border-radius:99px;padding:0 6px;white-space:nowrap}\n',
    '.item .prog{display:block;font-size:12px;font-weight:400;color:var(--mute)}\n',
    '/* the lab list (from the launcher): one .labitem per lab; an updated lab gets the orange "Updated" button and the note */\n',
    'a.item{color:inherit;text-decoration:none}.item.off{cursor:default;opacity:.75}\n',
    '.upd{padding:0 8px 8px;font-size:13px}.upd p{margin:4px 0 0;color:var(--mute)}.upd .updmsg.bad{color:var(--brick)}\n',
    '.upd .btn{border-color:var(--callout);white-space:normal;text-align:left}\n',
    '.labnote{font-size:13px;margin:2px 8px 8px;color:var(--mute)}.labnote.new{color:var(--ink);border-left:3px solid var(--callout);padding-left:8px}\n',
    '#menu{position:relative}#menu.flag::after{content:"";position:absolute;top:-4px;right:-4px;width:11px;height:11px;border-radius:50%;background:var(--callout)}\n',
    '.shade{display:none}\n',
    'main{width:100%;margin:0 auto;padding:20px 12px 0}\n',
    '#box{max-width:940px;margin-left:auto;margin-right:auto}#box.wide{max-width:none}\n',
    'body{padding-bottom:var(--navh,80px)}\n',
    '.box{background:var(--panel);border:1px solid var(--rule);border-radius:12px;border-left:5px solid var(--rule);padding:6px 22px 18px}\n',
    '.box.wide{background:none;border:0;border-radius:0;padding:0}\n',
    '/* Header strips use the EASY COLOURS at the top. They are light in both modes, so the colours inside them (pills,\n',
    "   tags, muted text) use their light values: light-dark() follows each element's color-scheme. */\n",
    ':root{--headbg:var(--head-bg-light)}\n',
    '@media(prefers-color-scheme:dark){:root:not([data-theme=light]){--headbg:var(--head-bg-dark)}}\n',
    ':root[data-theme=dark]{--headbg:var(--head-bg-dark)}\n',
    '.phead,.parthd{color-scheme:light;color:var(--head-ink);background:var(--headbg)!important}\n',
    '.parthd:hover{background:color-mix(in srgb,var(--headbg),var(--head-ink) 7%)!important}\n',
    '.phead .kind,.parthd .pill:not(.att):not(.done):not(.rate){border-color:color-mix(in srgb,var(--head-ink) 25%,transparent)}\n',
    'h1{font-size:clamp(28px,4.5vw,42px);line-height:1.08;letter-spacing:-.02em;margin:18px 0 6px;text-wrap:balance}\n',
    '.by{color:var(--mute);font-size:14px;margin:0 0 18px}\n',
    'h2{margin:0;font-size:clamp(21px,3vw,26px);line-height:1.2;letter-spacing:-.01em}\n',
    'h2.sub{font-size:18px;margin-top:22px}\n',
    '.btn.big{font-size:18px;min-height:52px;padding:12px 26px;margin-top:12px}\n',
    '.score{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:1px;background:var(--rule);border:1px solid var(--rule);border-radius:10px;overflow:hidden;margin:16px 0}\n',
    '.score div{background:var(--panel);padding:14px 16px}\n',
    '.score b{display:block;font-size:clamp(26px,4vw,36px);line-height:1;letter-spacing:-.02em;font-variant-numeric:tabular-nums;white-space:nowrap}\n',
    '.score b small{font-size:.5em;color:var(--mute);font-weight:500}\n',
    '.score span{font-size:14px;color:var(--mute)}\n',
    '.missing{list-style:none;padding:0;margin:8px 0;display:flex;flex-direction:column;gap:6px;align-items:flex-start}\n',
    '.allmet{color:var(--done);font-weight:600}\n',
    '.setline{font-size:14px;font-weight:600;color:var(--mute);margin:0 0 8px 4px}\n',
    '.setline.met{color:var(--done)}\n',
    '.phead{display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px;background:var(--panel);border:1px solid var(--rule);border-left:5px solid var(--rule);border-radius:12px;padding:12px 18px}\n',
    '.phead h2{display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px;flex:1 1 auto}\n',
    '.kind{font-size:13px;font-weight:600;letter-spacing:0;padding:2px 9px;border-radius:6px;border:1px solid var(--rule);color:var(--mute);white-space:nowrap}\n',
    '.ptitle{font-weight:500}\n',
    '.pst{font-size:14px;font-weight:600;white-space:nowrap;color:var(--mute)}\n',
    '/* Strips in progress or attempted (blue) and checked (green), with white text. */\n',
    '.s-some .phead,.s-att .phead,.parthd.p-att{--headbg:var(--att-bg);--head-ink:var(--sol-ink);--mute:#ffffffd9;border-color:var(--att-bg)}\n',
    '.s-done .phead,.parthd.p-done{--headbg:var(--sol-bg);--head-ink:var(--sol-ink);--mute:#ffffffd9;border-color:var(--sol-bg)}\n',
    '.s-some .pst,.s-att .pst,.s-done .pst{color:var(--sol-ink)}\n',
    '.nav{position:fixed;left:0;right:0;bottom:0;z-index:4;background:var(--panel);border-top:1px solid var(--rule);box-shadow:0 -4px 16px #0000000f;padding:10px 12px}\n',
    '.navin{margin:0 auto;display:grid;grid-template-columns:minmax(0,1fr) auto minmax(0,1fr);grid-template-areas:"l sb r";align-items:center;gap:8px 10px}\n',
    '.navl{grid-area:l;display:flex;gap:10px}.navr{grid-area:r;display:flex;justify-content:flex-end;gap:10px}\n',
    '#prevSet{grid-area:ps}#prev{grid-area:pr}#setbar{grid-area:sb}#fwd{grid-area:fw}#fwdSet{grid-area:fs}\n',
    '/* Buttons only as wide as their text; the free space stays between them and the set tiles. */\n',
    '#prevSet,#fwdSet{flex:none;max-width:100%}\n',
    '.nav .btn{overflow:hidden;text-overflow:ellipsis;text-align:left}\n',
    '.nav .btn.fwd{text-align:right}\n',
    '.missing .btn{white-space:normal;text-align:left}\n',
    '.setbar{display:flex;flex-direction:column;align-items:center;padding:0 8px}\n',
    '.setbar .tiles{gap:6px;flex-wrap:nowrap}\n',
    '.setbar .tile{width:44px;height:34px;font-size:13px;line-height:1.05}\n',
    '.setbar .tile small{display:block;font-size:9px;font-weight:600}\n',
    '.btn{min-height:40px;padding:8px 14px;border-radius:8px;border:1.5px solid var(--rule);background:var(--panel);cursor:pointer;font-size:15px;font-weight:500;white-space:nowrap}\n',
    '.btn:hover{border-color:var(--ink)}\n',
    '.btn:disabled{opacity:.4;cursor:default}\n',
    '.btn:disabled:hover{border-color:var(--rule)}\n',
    '.btn.pri:disabled:hover{background:var(--ink);border-color:var(--ink)}\n',
    '.btn.pri{background:var(--ink);color:var(--bg);border-color:var(--ink)}\n',
    '.btn.pri:hover{background:color-mix(in srgb,var(--ink) 72%,var(--bg));border-color:color-mix(in srgb,var(--ink) 72%,var(--bg))}\n',
    '.btn.small{min-height:36px;padding:6px 10px;font-size:14px}\n',
    '.saved{font-size:13px;color:var(--mute);white-space:nowrap}\n',
    "/* the connection line under the top bar's divider: red while answers can't be saved, green for a moment on reconnecting */\n",
    '.connbar{display:flex;flex-wrap:wrap;justify-content:center;align-items:center;gap:4px 12px;margin:10px calc(-1 * max(12px,2vw)) -10px -8px;padding:4px 12px;border-top:1px solid var(--rule);background:#c62318;color:#fff;font-size:14px;font-weight:600;text-align:center}\n',
    '.connbar.good{background:var(--sol-bg)}.connbar.hide{display:none}\n',
    '.connbar button{font-size:13px;font-weight:600;background:#fff;color:#141210;border:0;border-radius:6px;padding:2px 10px;cursor:pointer}\n',
    '.howto ol{padding-left:22px}.howto li{margin:6px 0}\n',
    '.video{font-size:14px;color:var(--mute);margin:12px 0 0}\n',
    '.md p{margin:.7em 0}.md ul,.md ol{padding-left:24px}.md li{margin:3px 0}\n',
    '.md code{font:14px/1.5 "JetBrains Mono",ui-monospace,Consolas,monospace;background:var(--code);padding:1px 5px;border-radius:4px;overflow-wrap:anywhere}\n',
    '.md pre{background:var(--code);border:1px solid var(--rule);border-radius:8px;padding:12px 14px;overflow-x:auto;margin:.8em 0}\n',
    '.md pre code{background:none;padding:0;overflow-wrap:normal;white-space:pre;display:block}\n',
    '.md pre.out{background:var(--soft);border-style:dashed}\n',
    '.md pre.out::before{content:"Output";display:block;font-size:12px;color:var(--mute);margin-bottom:4px;font-family:"Schibsted Grotesk",sans-serif}\n',
    '.tw{overflow-x:auto;margin:.8em 0}\n',
    '.md table{border-collapse:collapse;font-size:15px}\n',
    '.md th,.md td{border:1px solid var(--rule);padding:6px 10px;text-align:left}\n',
    '.md th{background:var(--soft)}\n',
    '.k{color:var(--kw);font-weight:600}.s{color:var(--str)}.c{color:var(--com);font-style:italic}.nu{color:var(--num)}.f{color:var(--fn)}\n',
    '.split{display:grid;gap:16px;margin-top:14px;align-items:start}\n',
    '.divider{display:none}\n',
    '.qpane{background:var(--panel);border:1px solid var(--rule);border-radius:12px;padding:4px 20px 14px}\n',
    '.qpane .video{margin-top:14px}\n',
    '.q{border-left:3px solid var(--rule);padding:2px 0 2px 14px;margin:14px 0;cursor:pointer;border-radius:2px}\n',
    '.q>b{display:block;font-size:15px}\n',
    '.q>.md>:first-child{margin-top:.3em}.q>.md>:last-child{margin-bottom:.2em}\n',
    '.q.on{border-left-color:var(--ink)}\n',
    '.q:not(.on){color:var(--mute)}\n',
    '.q:hover{border-left-color:var(--mute)}.q.on:hover{border-left-color:var(--ink)}\n',
    '.wpane>.part:first-child{margin-top:0}\n',
    '.part{margin-top:12px;background:var(--panel);border:1px solid var(--rule);border-radius:12px}\n',
    '.part.single{padding:4px 18px 16px}\n',
    '.split .q,.split .qsingle{display:none}.qpane.nostem{display:none}\n',
    '/* Wide: a fixed workspace. The header stays under the top bar; question and work fill the space down to the bottom\n',
    '   bar, each scrolling on its own, with a divider between them that can be dragged (or moved with the arrow keys). */\n',
    '@media(min-width:900px){\n',
    '/* Equal side columns keep the tiles and the set line centred on the window. */\n',
    '.barrow{display:grid;grid-template-columns:minmax(0,1fr) auto minmax(0,1fr);grid-template-areas:"l map st" "rb set sv";gap:0 16px;align-items:center}\n',
    '.barleft{grid-area:l;display:flex;align-items:center;gap:14px}.barrow>.map{grid-area:map;order:0}#miniStat{grid-area:st;text-align:right;line-height:1.3}#saved{grid-area:sv;justify-self:end}#runBadge{grid-area:rb;padding-top:6px}\n',
    '.bar .name{flex:1;font-size:15px;line-height:1.25;white-space:normal;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2}\n',
    '#miniStat .sep{display:none}#miniStat>span:not(.sep){display:block}\n',
    '.barset{grid-area:set;display:block;padding-top:7px;text-align:center;font-size:14px;font-weight:600;color:var(--mute);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.barset.met{color:var(--done)}\n',
    '.card>.setline{display:none}\n',
    '.barrow>.map{gap:4px 8px}.barrow>.map .tiles{gap:2px}.barrow>.map .tile{width:26px}\n',
    '.split{grid-template-columns:var(--qw,44%) 14px minmax(0,1fr);gap:0}\n',
    '.split .q,.split .qsingle,.qpane.nostem{display:block}.pin{display:none}\n',
    '.divider{display:block;align-self:stretch;position:relative;cursor:col-resize;touch-action:none;border-radius:4px}\n',
    '.divider::before{content:"";position:absolute;left:6px;top:0;bottom:0;width:2px;background:var(--rule)}\n',
    '.divider::after{content:"";position:absolute;left:4px;top:50%;width:6px;height:36px;margin-top:-18px;border-radius:3px;background:var(--mute);opacity:.55}\n',
    '.divider:hover::before,.divider.drag::before{background:var(--mute)}.divider:hover::after,.divider.drag::after{opacity:1}\n',
    'body.probmode{overflow:hidden}\n',
    'body.probmode main{position:fixed;top:var(--barh,110px);bottom:var(--navh,80px);left:0;right:0;max-width:none;padding:14px 12px 12px;display:flex;flex-direction:column}\n',
    'body.probmode #box{flex:1;min-height:0;width:100%;max-width:none;margin:0}\n',
    'body.probmode #sets,body.probmode .card.prob{height:100%}body.probmode .card.prob{display:flex;flex-direction:column}\n',
    'body.probmode .split{flex:1;min-height:0;margin-top:12px;align-items:stretch}\n',
    'body.probmode .qpane,body.probmode .wpane{min-height:0;overflow-y:auto;overscroll-behavior:contain}\n',
    'body.probmode .wpane{padding:0 6px 12px 0}\n',
    '}\n',
    '.acc:not(.closed){border-color:color-mix(in srgb,var(--ink) 45%,var(--rule))}\n',
    '.acc>h3{margin:0;font-size:inherit}\n',
    '.parthd{display:flex;align-items:center;gap:12px;width:100%;min-height:56px;background:var(--panel);border:0;border-radius:11px;padding:10px 16px;cursor:pointer;text-align:left}\n',
    '.parthd b{font-size:20px;white-space:nowrap}\n',
    '.parthd .first{flex:1;font-weight:400;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;color:var(--mute);font-size:15px}\n',
    '.parthd .first.mono{font-family:"JetBrains Mono",ui-monospace,Consolas,monospace;font-size:13px}\n',
    '.chev{width:22px;height:22px;flex:none;transition:transform .2s}\n',
    '.acc.closed .chev{transform:rotate(-90deg)}\n',
    '.acc:not(.closed) .parthd{border-radius:11px 11px 0 0;border-bottom:1px solid var(--rule)}\n',
    '.acc>.partbody{padding:0 16px 16px}\n',
    '.acc.closed>.partbody{display:none}\n',
    '.pill{font-size:12px;font-weight:600;padding:3px 10px;border-radius:99px;background:var(--panel);color:var(--mute);border:1px solid var(--rule);white-space:nowrap}\n',
    '.pill.att{background:var(--attbg);color:var(--att);border-color:transparent}.pill.done{background:var(--donebg);color:var(--done);border-color:transparent}\n',
    'textarea{width:100%;min-height:96px;resize:vertical;font:16px/1.5 "Schibsted Grotesk",system-ui,sans-serif;color:var(--ink);background:var(--soft);border:1.5px solid var(--rule);border-radius:8px;padding:10px 12px;display:block}\n',
    'textarea.mono{font:15px/1.5 "JetBrains Mono",ui-monospace,Consolas,monospace;tab-size:4;white-space:pre;overflow-x:auto}\n',
    'textarea:focus{border-color:var(--ink);background:var(--panel);outline:none}\n',
    '/* Table editor (text parts with a table to fill in): one input per cell, and a box for the rest of the answer. */\n',
    '.tged table{width:100%;border-collapse:collapse;font-size:15px}\n',
    '.tged th,.tged td{border:1px solid var(--rule);text-align:left}\n',
    '.tged th{background:var(--soft);padding:6px 8px}\n',
    '.tged th code{font:14px "JetBrains Mono",ui-monospace,Consolas,monospace}\n',
    '.tged td{padding:0}\n',
    '.tged input{width:100%;min-height:38px;border:0;border-radius:0;padding:6px 8px;background:var(--panel);color:var(--ink);font:14px "JetBrains Mono",ui-monospace,Consolas,monospace}\n',
    '.tged input:focus{outline:2px solid var(--ink);outline-offset:-2px}\n',
    '.tged input::placeholder{color:var(--mute)}\n',
    '.tgrest{display:block;font-size:13px;color:var(--mute);margin-top:12px}\n',
    '.tgrest textarea{margin-top:4px;min-height:72px}\n',
    '.why{margin:6px 0 0;font-size:14px;color:var(--brick)}\n',
    '.acts{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:10px}\n',
    '.nudge{font-size:14px;color:var(--brick);display:flex;flex-wrap:wrap;gap:8px;align-items:center}\n',
    '/* First attempt (blue), Solution (green) and Your corrected answer (orange): boxes with a coloured header strip. */\n',
    '.blk{margin-top:12px;border:1.5px solid var(--blk);border-radius:10px;padding:0 16px 14px;background:var(--panel)}\n',
    '.blkhd{display:flex;justify-content:space-between;align-items:center;gap:10px;margin:0 -16px 12px;padding:9px 16px;border-radius:8px 8px 0 0;font-size:20px;font-weight:700;background:var(--blk);color:var(--blk-ink)}\n',
    '.blkhd small{font-size:13px;font-weight:500;opacity:.9}\n',
    '.attblk{--blk:var(--att-lite);--blk-ink:var(--lite-ink)}\n',
    '.btn[data-act="show"]{background:var(--att-bg);border-color:var(--att-bg);color:var(--sol-ink)}\n',
    '.btn[data-act="show"]:hover{background:color-mix(in srgb,var(--att-bg) 82%,#000);border-color:color-mix(in srgb,var(--att-bg) 82%,#000)}\n',
    '.sol{--blk:var(--sol-lite);--blk-ink:var(--lite-ink)}.fixblk{--blk:var(--fix-lite);--blk-ink:var(--lite-ink)}\n',
    '.acc>.partbody>.attblk:nth-child(2),.part.single>.partbody>.attblk:nth-child(2){margin-top:14px}\n',
    '.ask{margin-top:14px;text-align:center;font-size:15px;font-weight:600}\n',
    '.ask>span{color:var(--callout);font-size:17px}\n',
    '.ask hr{border:0;border-top:1px solid var(--rule);margin:0 0 12px}\n',
    '.ask>div{display:flex;flex-wrap:wrap;justify-content:center;gap:8px;margin-top:8px;font-weight:400}\n',
    '.pill.rate{background:var(--attbg);color:var(--att);border:1px dashed var(--att)}\n',
    '.btn.on{background:var(--donebg);border-color:var(--done);color:var(--done)}\n',
    '.btn.on.fix{background:var(--attbg);border-color:var(--att);color:var(--att)}\n',
    '.ready{font-size:15px;margin:10px 0 0}\n',
    '.toast{position:fixed;left:50%;bottom:calc(var(--navh,80px) + 14px);transform:translateX(-50%);background:var(--ink);color:var(--bg);padding:10px 16px;border-radius:8px;font-size:15px;opacity:0;pointer-events:none;transition:opacity .2s;z-index:9;max-width:calc(100% - 32px)}\n',
    '.toast.show{opacity:1}\n',
    '.confirm{display:none;gap:8px;align-items:center;flex-wrap:wrap;font-size:14px}\n',
    '.confirm.show{display:flex}\n',
    "/* The footer is as wide as the main box and centred with it; its left padding (the box's border plus padding) puts\n",
    "   the text in line with the box's content. It shows on Start and Finish only, not on problems. */\n",
    'footer{color:var(--mute);font-size:14px;max-width:940px;margin:0 auto;padding:24px 23px 28px 27px;text-align:left}\n',
    'body.probmode footer{display:none}\n',
    '@media(max-width:700px){footer{padding-left:19px;padding-right:15px}}\n',
    '/* Save panel (drawer, Start, Finish): where the answers file is, when it was last saved, Open folder, Ready to submit. */\n',
    '.savebox{margin:18px 0 0;padding:12px 16px;border:1px solid var(--rule);border-radius:10px;background:var(--soft);font-size:14px}\n',
    '.savebox b{display:block}\n',
    '.sv-path{display:block;font:13px/1.45 "JetBrains Mono",ui-monospace,Consolas,monospace;overflow-wrap:anywhere;margin:2px 0}\n',
    '.sv-time{color:var(--mute)}\n',
    '.savebox .acts{margin-top:8px}\n',
    '.side .savebox{margin:4px 4px 0;background:var(--panel)}\n',
    '.saved.bad{color:var(--brick);font-weight:600;white-space:normal}\n',
    'button.saved{background:none;border:0;padding:0;cursor:pointer;text-align:right}\n',
    'button.saved:hover{text-decoration:underline}\n',
    '/* "Running in P1.2 · Stop" in the top bar while a program runs on another card. */\n',
    '.runbadge{display:flex;align-items:center;gap:6px;font-size:13px;font-weight:600;color:var(--att)}\n',
    '.runbadge .btn{min-height:30px;padding:3px 10px;font-size:13px}\n',
    '/* Code boxes: the editor (PYTHON EDITOR CSS below), then Run / Stop and the terminal. */\n',
    '.runrow{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:8px}\n',
    '.runst{font-size:13px;color:var(--mute)}\n',
    '.btn.runb{background:var(--ink);color:var(--bg);border-color:var(--ink);min-width:84px}\n',
    '.btn.runb:hover{background:color-mix(in srgb,var(--ink) 72%,var(--bg))}\n',
    '.errl{margin:6px 0 0;color:var(--brick);font-weight:600;font-size:14px}\n',
    '.tip{font-size:13px;color:var(--mute);margin:6px 0 0}\n',
    '/* Terminal: output and the live input line share one scrolling, pre-wrapped box so typed text sits right after the prompt. Dark in both modes. */\n',
    '.term{margin-top:8px;background:#1f1d1b;color:#f3f1ee;border-radius:8px;padding:10px 12px;min-height:60px;max-height:320px;overflow:auto;\n',
    '  font:14px/1.45 "JetBrains Mono",ui-monospace,Consolas,monospace;white-space:pre-wrap;word-break:break-word;cursor:text}\n',
    '.term .err{color:#ff8f7d}.term .echo{color:#ffd9a0;font-weight:bold}.term .dim{color:#9a948c}\n',
    '.tline{display:inline-block;width:2ch;min-width:2ch;max-width:100%;box-sizing:content-box;margin:0;padding:0;border:0;outline:0;\n',
    '  background:transparent;color:#ffd9a0;font:inherit;font-weight:bold;caret-color:#ffd9a0;vertical-align:baseline}\n',
    '.tline[hidden]{display:none}\n',
    "/* ==== PYTHON EDITOR CSS: start (lifted from server_prototype/prototype.html, recoloured with the page's variables) ====\n",
    '   Layout: .ed = [ line-number gutter | editor body ]. In the body, a transparent-text <textarea> sits exactly on top of\n',
    '   a <pre> that shows the same text coloured. Both MUST share font, size, line-height, padding, tab-size and\n',
    '   white-space, or the colours drift away from the caret. */\n',
    '.ed{display:flex;border:1.5px solid var(--rule);border-radius:8px;background:var(--code);overflow:hidden}\n',
    '.ed:focus-within{border-color:var(--ink)}\n',
    '.ed-gutter{flex:none;width:44px;background:var(--soft);border-right:1px solid var(--rule);overflow:hidden;position:relative;user-select:none}\n',
    '.ed-gnums{position:absolute;left:0;right:0;top:0;padding:8px 8px 8px 0;text-align:right;color:var(--mute)}\n',
    '.ed-gnums div{height:20px}\n',
    '.ed-gnums .ed-bad{color:var(--brick);font-weight:bold;background:color-mix(in srgb,var(--brick) 18%,transparent)}\n',
    '.ed-body{flex:1;min-width:0;position:relative}\n',
    '.ed-text,.ed .ed-ta{font:14px/20px "JetBrains Mono",ui-monospace,Consolas,monospace;font-variant-ligatures:none;letter-spacing:0;\n',
    '  tab-size:4;white-space:pre;word-wrap:normal;overflow-wrap:normal;text-align:left;padding:8px;margin:0;border:0;box-sizing:border-box}\n',
    '.ed-gnums{font:14px/20px "JetBrains Mono",ui-monospace,Consolas,monospace}\n',
    '.ed .ed-ta{position:relative;z-index:1;display:block;width:100%;height:100%;min-height:0;background:transparent;border-radius:0;\n',
    '  color:transparent;-webkit-text-fill-color:transparent;caret-color:var(--ink);resize:none;outline:none;overflow:auto}\n',
    '.ed .ed-ta::placeholder{-webkit-text-fill-color:var(--mute);color:var(--mute)}\n',
    '.ed .ed-ta::selection{background:color-mix(in srgb,var(--brick) 28%,transparent)}\n',
    '.ed-hl{position:absolute;inset:0;overflow:hidden;pointer-events:none}\n',
    '.ed-layer{position:absolute;left:0;top:0;min-width:100%}\n',
    '.ed-pre{position:relative;color:var(--ink)}\n',
    '.ed-band{position:absolute;left:0;right:0;height:20px;background:color-mix(in srgb,var(--brick) 14%,transparent);display:none}\n',
    '.tk-kw{color:var(--kw);font-weight:bold}.tk-bi{color:var(--bi)}.tk-str{color:var(--str)}.tk-fb{color:var(--num)}.tk-num{color:var(--num)}\n',
    '.tk-com{color:var(--com);font-style:italic}.tk-def{color:var(--fn);font-weight:bold}.tk-fn{color:var(--fn)}\n',
    '/* ==== PYTHON EDITOR CSS: end ==== */\n',
    '/* Change folder (save panel): the paste-a-path box and messages. */\n',
    '.sv-move label{display:block;font-size:13px;margin-top:10px}\n',
    '.sv-move input{display:block;width:100%;margin-top:4px;font:13px/1.4 "JetBrains Mono",ui-monospace,Consolas,monospace;padding:6px 8px;border:1.5px solid var(--rule);border-radius:6px;background:var(--panel);color:var(--ink)}\n',
    '.sv-msg{margin:8px 0 0;font-size:13px}\n',
    '.sv-msg.bad{color:var(--brick);font-weight:600}\n',
    '/* VS Code parts: the bar over the editor; while linked the editor is read-only (greyed, no caret) but Run works. */\n',
    '.vsbar{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;margin:0 0 10px;font-size:14px}\n',
    '.vs-path{font:13px/1.4 "JetBrains Mono",ui-monospace,Consolas,monospace;overflow-wrap:anywhere;color:var(--mute)}\n',
    '.vs-sync{color:var(--mute);font-size:13px}\n',
    '.linkb{background:none;border:0;padding:0;color:var(--att);text-decoration:underline;cursor:pointer;font-size:13px}\n',
    '.vs-msg{flex-basis:100%;margin:0;font-size:14px}\n',
    '.vs-msg.bad{color:var(--brick);font-weight:600}\n',
    '.vs-msg .btn{margin-left:6px}\n',
    '.ed:has(.ed-ta[readonly]){background:var(--soft)}\n',
    '.ed .ed-ta[readonly]{caret-color:transparent}\n',
    '.hide{display:none!important}\n',
    'body.drawer{overflow:hidden}\n',
    '/* Home: Getting started (first visit), then the dashboard: a grid of lab cards. The bar keeps only ☰ and the title. */\n',
    'body.home .barrow>:not(.barleft),body.home #box,body.home footer,body.home .nav{display:none!important}\n',
    '#home{max-width:1080px;margin:0 auto}\n',
    '.intro{max-width:660px;margin:4vh auto 0}\n',
    '.intro ol{padding-left:22px;margin:8px 0 4px}.intro li{margin:8px 0}\n',
    '.intro .tip{font-size:14px}\n',
    '.dashhd{display:flex;flex-wrap:wrap;align-items:flex-end;justify-content:space-between;gap:6px 16px}\n',
    '.dashhd h1{margin-bottom:2px}.dashhd .by{margin:0}\n',
    '.labgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(290px,100%),1fr));gap:14px;margin:18px 0 30px}\n',
    '.labcard{display:flex;flex-direction:column;gap:10px;background:var(--panel);border:1px solid var(--rule);border-left:5px solid var(--rule);border-radius:12px;padding:16px 18px}\n',
    '.labcard.started{border-left-color:var(--att)}.labcard.complete{border-left-color:var(--done)}\n',
    '.labcard h2{font-size:19px;line-height:1.25;margin:0;letter-spacing:-.01em}\n',
    '.labcard .meta{font-size:13px;color:var(--mute);margin:0}\n',
    '.labcard .tags{display:flex;flex-wrap:wrap;gap:6px}\n',
    '.labcard .tag.last{color:var(--ink);border-style:solid;border-color:var(--ink)}\n',
    '.meter{height:8px;border-radius:99px;background:var(--soft);border:1px solid var(--rule);overflow:hidden}\n',
    '.meter i{display:block;height:100%;background:var(--att);border-radius:99px}\n',
    '.labcard.complete .meter i{background:var(--done)}\n',
    '.labcard .prog{font-size:14px;margin:0;font-variant-numeric:tabular-nums}\n',
    '.labcard .upd{padding:0}\n',
    '.labcard .acts{margin-top:auto;padding-top:4px;display:flex;flex-wrap:wrap;gap:8px}\n',
    'a.btn{display:inline-flex;align-items:center;text-decoration:none;color:inherit}\n',
    '.dash .labnote{margin:12px 0 0}\n',
    '@media(max-width:899px){\n',
    '.navin{grid-template-columns:repeat(2,minmax(0,1fr));grid-template-areas:"pr fw" "ps fs"}\n',
    '.navl,.navr{display:contents}#prevSet,#prev{justify-self:start}#fwd,#fwdSet{justify-self:end}#prevSet,#prev,#fwd,#fwdSet{max-width:100%}\n',
    '#setbar{display:none}\n',
    '.nav .btn{min-height:36px;padding:6px 10px;font-size:14px}\n',
    '}\n',
    '@media(max-width:700px){.box{padding:4px 14px 14px}.score div{padding:10px}.score span{font-size:13px}.bar .name{flex-basis:calc(100% - 60px)}.bar .stat{font-size:13px;margin-right:auto}.map{gap:4px 6px;flex-wrap:nowrap}.map .grp{flex:var(--n) 1 0}.map .grp>span{font-size:11px;overflow:hidden}.map .grp>span i{display:none}.map .tiles{gap:2px;flex-wrap:nowrap}.map .tile{flex:1;min-width:0;width:auto;height:10px;border-radius:3px;font-size:0;border-width:1px}.map .tile.cur{outline-width:2px;outline-offset:0}.parthd{flex-wrap:wrap;gap:4px 10px}.parthd b{flex:1}.parthd .first{order:5;flex-basis:100%}.parthd .chev{order:4}}\n',
    '@media(prefers-reduced-motion:reduce){*{transition:none!important}}\n',
    '</style>\n',
    '</head>\n',
    '<body>\n',
    '<header class="bar" id="bar">\n',
    '  <div class="barrow">\n',
    '    <div class="barleft"><button class="btn small" id="menu" type="button" aria-controls="side" aria-expanded="false" aria-label="Contents" title="Contents">☰</button>\n',
    '    <b class="name" id="barTitle"></b></div>\n',
    '    <nav class="map" id="map" aria-label="Problems by set"></nav>\n',
    '    <span class="stat" id="miniStat" aria-live="polite"></span>\n',
    '    <span class="barset" id="barSet"></span>\n',
    '    <button type="button" class="saved" id="saved" aria-live="polite" title="Where your answers are saved">Not saved yet</button>\n',
    '    <span class="runbadge hide" id="runBadge"><button type="button" class="btn small" id="runWhere"></button><button type="button" class="btn small" id="runStopAll">Stop</button></span>\n',
    '  </div>\n',
    '  <div class="connbar hide" id="connbar" role="status"><span id="connText"></span><button type="button" class="hide" id="connReload">Reload this page</button></div>\n',
    '</header>\n',
    '<div class="shade" id="shade"></div>\n',
    '<aside class="side" id="side" aria-label="Contents">\n',
    '  <div class="sidetop"><span class="sidename">CISC 179 Practice Labs</span><button type="button" class="btn small" id="sideClose" aria-label="Close the contents">✕</button></div>\n',
    '  <div class="cats">\n',
    '    <a class="cat" id="catHome" href="/"><svg class="catic" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 11l8-7 8 7v9h-5v-6h-6v6H4z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/></svg><span class="cattx">Home</span></a>\n',
    '    <section class="catgrp" id="catLab">\n',
    '      <button type="button" class="cat" data-cat="lab" aria-expanded="false" aria-controls="catb-lab"><svg class="catic" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4h11l3 3v13H5z M9 10h6 M9 14h6" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/></svg><span class="cattx">This lab</span><svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg></button>\n',
    '      <div class="catbody" id="catb-lab" hidden><nav id="toc" aria-label="This lab"></nav></div>\n',
    '    </section>\n',
    '    <section class="catgrp" id="catLabs">\n',
    '      <button type="button" class="cat" data-cat="labs" aria-expanded="false" aria-controls="catb-labs"><svg class="catic" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16 M4 12h16 M4 18h16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg><span class="cattx">All labs</span><span class="dot hide" id="labsDot" title="News in the lab list"></span><svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg></button>\n',
    '      <div class="catbody" id="catb-labs" hidden><div id="labs"></div></div>\n',
    '    </section>\n',
    '    <section class="catgrp" id="catFile">\n',
    '      <button type="button" class="cat" data-cat="file" aria-expanded="false" aria-controls="catb-file"><svg class="catic" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h7l2 2h9v11H3z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/></svg><span class="cattx">Your answers file</span><svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg></button>\n',
    '      <div class="catbody" id="catb-file" hidden><div class="savebox"></div></div>\n',
    '    </section>\n',
    '  </div>\n',
    '</aside>\n',
    '<main>\n',
    '  <div id="home" class="hide">\n',
    '    <section class="box intro hide" id="introCard">\n',
    '      <h1 tabindex="-1">Getting started</h1>\n',
    '      <p class="by">Practice Python one problem at a time. This takes a minute to read.</p>\n',
    '      <ol>\n',
    '        <li><b>Pick a lab</b> on the next page. Each lab is a few sets of practice problems.</li>\n',
    '        <li><b>Try each part first</b>, then click <b>Show solution</b> and say how your attempt went.</li>\n',
    '        <li><b>Your answers save by themselves</b> to a file on this computer. Keep the terminal window open while you work.</li>\n',
    "        <li><b>When you're done</b>, go to <b>Finish</b>, click <b>Ready to submit</b> and upload your answers file to Canvas.</li>\n",
    '      </ol>\n',
    '      <p class="tip">☰ at the top left opens the menu: Home, this lab\'s problems, all labs and your answers file.</p>\n',
    '      <button type="button" class="btn pri big" id="introDone">Show my labs →</button>\n',
    '    </section>\n',
    '    <section class="dash hide" id="dash">\n',
    '      <div class="dashhd"><div><h1 tabindex="-1">Practice labs</h1><p class="by">Pick a lab to work on. Your progress is saved on this computer.</p></div>\n',
    '        <button type="button" class="btn small" id="introAgain">Getting started</button></div>\n',
    '      <div id="dashNotes"></div>\n',
    '      <div class="labgrid" id="labGrid"></div>\n',
    '    </section>\n',
    '  </div>\n',
    '  <div class="box" id="box">\n',
    '    <section class="card hide" id="card-start" data-card-id="start">\n',
    '      <h1 id="title" tabindex="-1"></h1>\n',
    '      <p class="by" id="byline"></p>\n',
    '      <div class="md" id="intro"></div>\n',
    '      <div class="howto">\n',
    '        <h2 class="sub">How this worksheet works</h2>\n',
    '        <ol>\n',
    '          <li>You see one problem at a time. Type your <b>First attempt</b> in the box. Every change saves by itself to your answers file (where it is: see the box below).</li>\n',
    '          <li>Then click <b>Show solution</b> and compare.</li>\n',
    '          <li>Say how it went: click <b>I got it right</b> or <b>It needed a fix</b>. The problem turns green (checked) once every part is rated; a part that needed a fix also needs a corrected answer that differs from your first attempt. If your first attempt was wrong, write the corrected answer in the <b>Your corrected answer</b> box that appears. If you got it right, leave that box empty.</li>\n',
    '          <li>For code, click <b>Run</b> (or press Ctrl+Enter) to try it. If your program asks for input, type in the black box under it and press Enter. In a code box, Tab indents; press Esc and then Tab to move to the next field.</li>\n',
    '          <li id="vsLine" class="hide">Some parts are written in VS Code. Click <b>Open in VS Code</b>: it makes the part\'s file in your lab folder and opens it. Write your code there and save (Ctrl+S); the page picks it up within a few seconds, and <b>Run</b> works here too.</li>\n',
    '          <li id="gradeLine"></li>\n',
    "          <li>When you're done, go to <b>Finish</b> and click <b>Ready to submit</b>. The folder with your answers file opens, with the file selected: upload that one file to Canvas. Don't write your name or student ID anywhere.</li>\n",
    '          <li>Keep the terminal that started this page open while you work. If you close it, a red line appears at the top and nothing saves until you run <code>cisc179.py</code> again.</li>\n',
    '        </ol>\n',
    '      </div>\n',
    '      <button type="button" class="btn pri big" id="begin"></button>\n',
    '      <div class="legend"><span><i></i>Not started</span><span><i class="l1"></i>Some parts written</span><span><i class="l2"></i>Attempted</span><span><i class="l3"></i>Checked against the solution</span></div>\n',
    '      <div class="savebox"></div>\n',
    '      <div class="acts">\n',
    '        <button class="btn small" id="reset" type="button">Clear all answers</button>\n',
    '        <span class="confirm" id="resetAsk">Erase every answer in your answers file? <button class="btn small pri" id="resetYes" type="button">Yes, erase</button><button class="btn small" id="resetNo" type="button">Cancel</button></span>\n',
    '      </div>\n',
    '    </section>\n',
    '    <div id="sets"></div>\n',
    '    <section class="card hide" id="card-finish" data-card-id="finish">\n',
    '      <h1 tabindex="-1">Finish</h1>\n',
    '      <div class="score">\n',
    '        <div><b id="scSets"></b><span>Points (sets complete)</span></div>\n',
    '        <div><b id="scAtt"></b><span>Problems attempted</span></div>\n',
    '        <div><b id="scDone"></b><span>Problems checked</span></div>\n',
    '      </div>\n',
    '      <div id="missing"></div>\n',
    '      <button type="button" class="btn pri big" id="download">Ready to submit</button>\n',
    '      <p class="why hide" id="readyNote" role="status"></p>\n',
    '      <div class="savebox" data-nosubmit></div>\n',
    '    </section>\n',
    '  </div>\n',
    '  <footer>Every change saves to your answers file. Ready to submit, on the Finish page, shows you that file to upload.</footer>\n',
    '</main>\n',
    '<nav class="nav" id="nav" aria-label="Previous and next">\n',
    '  <div class="navin">\n',
    '    <div class="navl"><button type="button" class="btn" id="prevSet"></button>\n',
    '    <button type="button" class="btn pri" id="prev"></button></div>\n',
    '    <div class="setbar hide" id="setbar" role="group"></div>\n',
    '    <div class="navr"><button type="button" class="btn pri fwd" id="fwd"></button>\n',
    '    <button type="button" class="btn fwd" id="fwdSet"></button></div>\n',
    '  </div>\n',
    '</nav>\n',
    '<div class="toast" id="toast" role="status"></div>\n',
    '<script>\n',
    '{\n',
    'const D = /*__DATA__*/null;\n',
    'const LAB = D.lab || D.id;\n',
    'const HOME = D.home === true;   // the home page (/): Getting started, then the dashboard. No lab, nothing to save\n',
    'const KEY = "ws:" + LAB;\n',
    '// The launcher (launcher/cisc179.py) fills in the token. Without it this is a --preview page:\n',
    "// it shows the lab, keeps answers in this tab only (sessionStorage, so Reload works while looking), and can't Run.\n",
    'var TOKEN = "__TOKEN__";\n',
    'const SERVED = !TOKEN.startsWith("__") && location.protocol.startsWith("http");\n',
    'const $ = id => document.getElementById(id);\n',
    'const esc = s => String(s).replace(/[&<>"\']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",\'"\':"&quot;","\'":"&#39;"}[c]));\n',
    'const CHEV = \'<svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>\';\n',
    'const probs = D.sets.flatMap(s => s.problems.map(p => ({...p, set: s.n})));\n',
    'const allParts = probs.flatMap(p => p.parts);\n',
    '\n',
    'const keys = ["start", ...probs.map(p => "p" + p.id), "finish"]; // the cards in order; also each one\'s #address\n',
    'const fresh = () => ({parts: {}, last: "start"});\n',
    'let st = fresh(), cur = "start";\n',
    'if (!SERVED) try { const raw = sessionStorage.getItem(KEY); if (raw) st = Object.assign(st, JSON.parse(raw)); } catch (e) {}\n',
    'const ps = l => st.parts[l] || (st.parts[l] = {a: null, s: "", shown: false, mark: null});\n',
    '\n',
    '// ---- the answers file (format in README step 4). Inside the page a part is {a, s, shown, mark}; a is null until the\n',
    "// student types (the box then shows the part's Start text). The file holds what the box shows.\n",
    "let otherParts = {};   // labels in the file that this version of the lab doesn't have: kept, never dropped\n",
    'function partsFromFile(f) {\n',
    '  const parts = {};\n',
    '  for (const [l, p] of Object.entries((f && f.parts) || {})) {\n',
    '    if (!p || typeof p !== "object") continue;\n',
    '    parts[l] = {a: typeof p.attempt === "string" ? p.attempt : null, s: typeof p.solution === "string" ? p.solution : "",\n',
    '                shown: p.shown === true, mark: p.mark === "right" || p.mark === "fix" ? p.mark : null};\n',
    '    if (typeof p.vscode === "boolean") parts[l].vs = p.vscode;   // a VS Code part: true = linked to its file, false = written here\n',
    '  }\n',
    '  return parts;\n',
    '}\n',
    'function applyFile(f) {\n',
    '  const parts = partsFromFile(f), known = new Set(allParts.map(x => x.label));\n',
    '  st = fresh(); otherParts = {};\n',
    '  for (const [l, p] of Object.entries(parts)) { if (known.has(l)) st.parts[l] = p; else otherParts[l] = f.parts[l]; }\n',
    '  const page = (f && f.page) || {};\n',
    '  if (typeof page.last === "string") st.last = page.last;\n',
    '  if (typeof page.qw === "number") st.qw = page.qw;\n',
    '}\n',
    'function toFile() {\n',
    '  const parts = Object.assign({}, otherParts);\n',
    '  for (const x of allParts) {\n',
    '    const s = st.parts[x.label];\n',
    '    if (!s || (s.a == null && !s.s && !s.shown && !s.mark && s.vs == null)) continue;   // never touched\n',
    '    parts[x.label] = {attempt: attemptText(x), solution: s.s || "", shown: !!s.shown, mark: s.mark || null};\n',
    '    if (x.type === "vscode" && s.vs != null) parts[x.label].vscode = s.vs;   // the code itself is in attempt\n',
    '  }\n',
    '  return {format: "cisc179-answers", format_version: 1, lab: LAB, lab_version: D.version || "", saved_at: new Date().toISOString(),\n',
    '          parts, page: {last: st.last, qw: st.qw || null}};   // "page": where the student was; not graded\n',
    '}\n',
    '\n',
    '// ---- talking to the server. Every /api/ call sends the token (see launcher/cisc179.py, "Security model"). The page is\n',
    '// served at /<lab>/, so "api/save" goes to /<lab>/api/save: the launcher knows which lab is asking.\n',
    'function api(path, body, keepalive) {\n',
    '  const opts = {headers: {"X-Worksheet-Token": TOKEN, "X-Worksheet-Tab": "1"}, keepalive: !!keepalive};\n',
    '  if (body !== undefined) { opts.method = "POST"; opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }\n',
    '  return fetch(path, opts).then(r => {\n',
    '    if (r.status === 403) { conn.stale = true; throw new Error("forbidden"); }\n',
    '    if (!r.ok) return r.json().catch(() => ({})).then(j => { const e = new Error(j.error || "HTTP " + r.status); e.http = r.status; throw e; });\n',
    '    return r.json();\n',
    '  });\n',
    '}\n',
    '// diskAt: saved_at of the answers file as this tab last read or wrote it. poke: counts "cisc179.py was run again".\n',
    'const conn = {ok: false, stale: false, loaded: false, path: "", folder: "", savedAt: null, error: "",\n',
    '              diskAt: "", conflict: false, back: "", poke: null};\n',
    'const BACK = "ws-back:" + LAB;\n',
    'const clock = d => d.toLocaleTimeString([], {hour: "numeric", minute: "2-digit"});\n',
    'function showSaved() {\n',
    '  const el = $("saved");\n',
    '  let text, bad = false;\n',
    '  if (!SERVED) text = "Preview: not saved to a file";\n',
    '  else if (conn.conflict) { text = "Not saved: your answers file changed while this tab was disconnected. Copy anything you need from here, then reload."; bad = true; }\n',
    '  else if (!conn.ok && conn.error) { text = "Not saved: " + conn.error; bad = true; }\n',
    '  else if (!conn.ok || conn.stale) { text = HOME ? "Not connected to the terminal. Run cisc179.py again: this page reconnects by itself."\n',
    '    : "Not connected to the terminal, so nothing is being saved. Run cisc179.py again: this page reconnects by itself."; bad = true; }\n',
    '  else if (conn.error) { text = "Not saved: " + conn.error; bad = true; }\n',
    '  else text = conn.savedAt ? "Saved " + clock(conn.savedAt) : "Not saved yet";\n',
    '  el.textContent = text; el.classList.toggle("bad", bad); el.classList.toggle("hide", bad);   // problems go in the red line\n',
    '  $("connbar").classList.toggle("hide", !(bad || conn.back));\n',
    '  $("connbar").classList.toggle("good", !bad);\n',
    '  const line = bad ? "⚠ " + text : conn.back;\n',
    '  if ($("connText").textContent !== line) $("connText").textContent = line;\n',
    '  $("connReload").classList.toggle("hide", !conn.conflict);\n',
    '  el.title = conn.path ? "Saved to " + conn.path + " (click for details)" : "Where your answers are saved";\n',
    '  document.querySelectorAll(".savebox").forEach(b => {\n',
    '    if (!b.firstChild) b.innerHTML = `<b>Your answers file</b><code class="sv-path"></code><span class="sv-time"></span>\n',
    '      <div class="acts"><button type="button" class="btn small" data-do="open">Open folder</button><button type="button" class="btn small" data-do="folder" title="Keep this lab\'s files in another folder">Change folder</button>${b.hasAttribute("data-nosubmit") ? "" : \'<button type="button" class="btn small pri" data-do="submit">Ready to submit</button>\'}</div>\n',
    '      <div class="sv-move hide"><label>Paste the path of the folder to use (in Explorer, click the address bar and copy it; on a Mac, hold Option and choose Copy as Pathname):<input type="text" class="sv-in" spellcheck="false" autocomplete="off"></label>\n',
    '        <div class="acts"><button type="button" class="btn small pri" data-do="move">Move my files there</button><button type="button" class="btn small" data-do="movecancel">Cancel</button></div></div>\n',
    '      <p class="sv-msg hide" role="status"></p>`;\n',
    '    b.querySelector(".sv-path").textContent = SERVED ? conn.path || "…" : "None: this is a preview. Start the page with cisc179.py to save.";\n',
    '    const t = b.querySelector(".sv-time"); t.textContent = SERVED ? text : ""; t.classList.toggle("why", bad);\n',
    '    b.querySelector(\'[data-do="open"]\').disabled = !(SERVED && conn.ok);\n',
    '    b.querySelector(\'[data-do="folder"]\').disabled = !(SERVED && conn.ok && conn.loaded && !conn.stale);\n',
    '  });\n',
    '  updateRunButtons();\n',
    '  allParts.forEach(x => { if (x.type === "vscode") vsUpdate(x); });\n',
    '}\n',
    '\n',
    '// Saves run one after another, each sending the latest state, so an older save never lands after a newer one.\n',
    'let saveT = null, dirty = false, chain = Promise.resolve(true);\n',
    'function write() {\n',
    '  clearTimeout(saveT); saveT = null;\n',
    '  if (!SERVED) {\n',
    '    try { sessionStorage.setItem(KEY, JSON.stringify(st)); } catch (e) {}\n',
    '    dirty = false; showSaved(); return Promise.resolve(true);\n',
    '  }\n',
    "  if (!conn.loaded) return Promise.resolve(false);   // never overwrite a file we couldn't read\n",
    '  chain = chain.then(() => {\n',
    '    dirty = false;\n',
    '    return api("api/save", toFile()).then(r => {\n',
    '      conn.ok = true; conn.error = ""; conn.path = r.path; conn.savedAt = new Date(); conn.diskAt = r.saved_at; showSaved(); return true;\n',
    '    }).catch(e => {\n',
    '      dirty = true; if (e.http) { conn.ok = true; conn.error = e.message; } else conn.ok = false;\n',
    '      showSaved(); return false;\n',
    '    });\n',
    '  });\n',
    '  return chain;\n',
    '}\n',
    'function save() { dirty = true; clearTimeout(saveT); saveT = setTimeout(write, SERVED ? 400 : 300); }\n',
    'addEventListener("pagehide", () => {\n',
    '  if (!saveT && !dirty) return;\n',
    '  if (!SERVED) { write(); return; }\n',
    '  if (conn.loaded && !conn.stale) api("api/save", toFile(), true).catch(() => {});   // keepalive: finishes after the tab closes\n',
    '});\n',
    'const plainTitle = document.title;\n',
    'let backT = null, pinged = 0, reconnecting = false;\n',
    "function welcomeBack(text) {   // the green line, and a mark on the tab so it's easy to find\n",
    '  conn.back = "✓ " + text; document.title = "✅ " + plainTitle; showSaved();\n',
    '  clearTimeout(backT); backT = setTimeout(() => { conn.back = ""; document.title = plainTitle; showSaved(); }, 8000);\n',
    '}\n',
    'function ping() {\n',
    '  if (!SERVED || conn.conflict) return;\n',
    '  if (conn.stale) { reconnect(); return; }\n',
    '  pinged = Date.now();\n',
    '  api("api/ping").then(r => {\n',
    '    const was = conn.ok, poked = conn.poke !== null && r.poke !== conn.poke;\n',
    '    conn.ok = true; conn.poke = r.poke;\n',
    '    if (conn.loaded && (!was || poked)) welcomeBack(poked ? "Connected to the terminal. This tab is your labs page." : "Connected to the terminal.");\n',
    '    else if (!was) showSaved();\n',
    '    if (dirty && !saveT) write();\n',
    '  }).catch(() => { const was = conn.ok; conn.ok = false; if (was || conn.stale) showSaved(); if (conn.stale) reconnect(); });\n',
    '}\n',
    "// cisc179.py was started again, so this tab's token is old. Get the new one from the page, save anything typed while\n",
    '// disconnected (unless the file has changed since this tab last saw it), and reload from the file.\n',
    'async function reconnect() {\n',
    '  if (reconnecting || conn.conflict) return;\n',
    '  reconnecting = true;\n',
    '  try {\n',
    '    const r = await fetch("./", {cache: "no-store", headers: {"X-Worksheet-Tab": "1"}});\n',
    '    const m = r.ok && (await r.text()).match(/var TOKEN = "([A-Za-z0-9_-]+)"/);\n',
    '    if (!m) return;\n',
    '    TOKEN = m[1]; conn.stale = false;\n',
    '    if (conn.loaded && dirty) {\n',
    '      const file = await api("api/state");\n',
    '      if (((file && file.saved_at) || "") !== conn.diskAt) { conn.conflict = true; conn.stale = true; showSaved(); return; }\n',
    '      if (!await write() || dirty) return;\n',
    '    }\n',
    '    clearTimeout(saveT); saveT = null; dirty = false; conn.loaded = false;   // nothing left to save on the way out\n',
    '    try { sessionStorage.setItem(BACK, "1"); } catch (e) {}\n',
    '    location.reload();\n',
    '  } catch (e) {   // not running yet, or gone again: the next tick tries again\n',
    '  } finally { reconnecting = false; }\n',
    '}\n',
    "// A worker keeps the time: browsers slow a hidden tab's own timers to once a minute, and this tab may well be hidden.\n",
    'function startPinging() {\n',
    '  const tick = () => { if (!conn.ok || conn.stale || Date.now() - pinged > 4500) ping(); };\n',
    '  try {\n',
    '    const w = new Worker(URL.createObjectURL(new Blob(["setInterval(() => postMessage(0), 1500)"], {type: "text/javascript"})));\n',
    '    w.onmessage = tick;\n',
    '  } catch (e) { setInterval(tick, 1500); }\n',
    '  ping();\n',
    '}\n',
    '$("connReload").onclick = () => location.reload();\n',
    'function toast(msg) { const t = $("toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), 2600); }\n',
    '\n',
    '// ---- table editor: a text part whose starting text has a Markdown table gets a grid to type in. The textarea stays\n',
    '// (hidden) and keeps the whole answer as Markdown, so saving, "attempted", the fix check and grading work unchanged.\n',
    '// Anything outside the table goes in the box under the grid. An empty cell that started as "?" is saved as "?".\n',
    'const SEP_ROW = /^\\s*\\|(\\s*:?-+:?\\s*\\|)+\\s*$/;\n',
    'const cellsOf = line => line.trim().replace(/^\\|/, "").replace(/(?<!\\\\)\\|$/, "").split(/(?<!\\\\)\\|/).map(c => c.trim().replace(/\\\\\\|/g, "|"));\n',
    'const rowOf = cells => "| " + cells.map(c => c.replace(/\\|/g, "\\\\|")).join(" | ") + " |";\n',
    'function parseTable(text) {\n',
    '  const lines = String(text).replace(/\\r/g, "").split("\\n");\n',
    '  const i = lines.findIndex((l, n) => /^\\s*\\|/.test(l) && SEP_ROW.test(lines[n + 1] || ""));\n',
    '  if (i < 0) return null;\n',
    '  let j = i + 2;\n',
    '  while (j < lines.length && /^\\s*\\|/.test(lines[j])) j++;\n',
    '  const head = cellsOf(lines[i]);\n',
    '  return {pre: lines.slice(0, i).join("\\n").replace(/\\n$/, ""), head, sep: lines[i + 1],\n',
    '          rows: lines.slice(i + 2, j).map(l => { const c = cellsOf(l); while (c.length < head.length) c.push(""); return c; }),\n',
    '          rest: lines.slice(j).join("\\n").replace(/^\\n/, "")};\n',
    '}\n',
    'function makeTable(ta, tpl, name) {\n',
    '  const box = document.createElement("div"); box.className = "tged";\n',
    '  ta.classList.add("hide"); ta.after(box);\n',
    '  let t;\n',
    '  const asked = (i, j) => !!tpl.rows[i] && tpl.rows[i][j] === "?";\n',
    '  const markdown = () => {\n',
    '    const rows = t.rows.slice();\n',
    '    while (rows.length > tpl.rows.length && rows[rows.length - 1].every(c => !c.trim())) rows.pop();   // unused added rows\n',
    '    const table = [rowOf(t.head), t.sep, ...rows.map((r, i) => rowOf(r.map((c, j) => !c && asked(i, j) ? "?" : c)))].join("\\n");\n',
    '    return (t.pre ? t.pre + "\\n\\n" : "") + table + (t.rest ? "\\n\\n" + t.rest : "");\n',
    '  };\n',
    '  const write = () => { ta.value = markdown(); ta.dispatchEvent(new Event("input", {bubbles: true})); };\n',
    '  const title = c => esc(c).replace(/`([^`]*)`/g, "<code>$1</code>");\n',
    '  const wide = v => `calc(${Math.min(32, Math.max(3, v.length))}ch + 18px)`;   // a cell is as wide as its text\n',
    '  function draw() {\n',
    '    box.innerHTML = `<div class="tw"><table><thead><tr>${t.head.map(c => `<th scope="col">${title(c)}</th>`).join("")}</tr></thead><tbody>${t.rows.map((r, i) =>\n',
    '      `<tr>${t.head.map((h, j) => { const v = asked(i, j) && r[j] === "?" ? "" : r[j] || "";\n',
    '        return `<td><input type="text" data-r="${i}" data-c="${j}" value="${esc(v)}" placeholder="${asked(i, j) ? "?" : ""}" style="min-width:${wide(v)}" spellcheck="false" autocomplete="off" aria-label="${esc(`${name}, row ${i + 1}, ${h.replace(/`/g, "")}`)}"></td>`; }).join("")}</tr>`).join("")}</tbody></table></div>\n',
    '      <div class="acts"><button type="button" class="btn small" data-row="add">+ Add row</button><button type="button" class="btn small" data-row="del"${t.rows.length > tpl.rows.length ? "" : " disabled"}>Remove last row</button></div>\n',
    '      <label class="tgrest">Rest of your answer (if the question asks for more)<textarea spellcheck="true"></textarea></label>`;\n',
    '    box.querySelector("textarea").value = t.rest;\n',
    '  }\n',
    '  function load() {\n',
    '    t = parseTable(ta.value) || {pre: "", head: tpl.head, sep: tpl.sep, rows: tpl.rows.map(r => r.slice()), rest: ta.value};\n',
    '    draw();\n',
    '  }\n',
    '  box.addEventListener("input", e => {\n',
    "    e.stopPropagation();   // only the hidden textarea's own input event saves\n",
    '    const el = e.target;\n',
    '    if (el.tagName === "TEXTAREA") t.rest = el.value;\n',
    '    else { t.rows[el.dataset.r][el.dataset.c] = el.value; el.style.minWidth = wide(el.value); }\n',
    '    write();\n',
    '    if (el.tagName === "TEXTAREA") grow(el);\n',
    '  });\n',
    '  box.addEventListener("keydown", e => {   // Enter and the up and down arrows move within a column\n',
    '    const el = e.target, step = e.key === "Enter" || e.key === "ArrowDown" ? 1 : e.key === "ArrowUp" ? -1 : 0;\n',
    '    if (el.tagName !== "INPUT" || !step || e.isComposing) return;\n',
    '    e.preventDefault();\n',
    '    const next = box.querySelector(`input[data-r="${+el.dataset.r + step}"][data-c="${el.dataset.c}"]`);\n',
    '    if (next) { next.focus(); next.select(); }\n',
    '  });\n',
    '  box.addEventListener("click", e => {\n',
    '    const b = e.target.closest("[data-row]"); if (!b) return;\n',
    '    if (b.dataset.row === "add") t.rows.push(t.head.map(() => "")); else t.rows.pop();\n',
    '    const add = b.dataset.row === "add";\n',
    '    draw(); write(); growIn(box);\n',
    '    (add ? box.querySelector(`input[data-r="${t.rows.length - 1}"]`) : box.querySelector(\'[data-row="add"]\')).focus();\n',
    '  });\n',
    '  load();\n',
    '  return {refresh: load, layout: () => growIn(box), focus: () => box.querySelector("input").focus()};\n',
    '}\n',
    '\n',
    '// ---- status\n',
    'const R = D.rules;\n',
    'const attemptText = part => { const v = ps(part.label).a; return v == null ? part.prefill : v; };\n',
    '// Same checks as grade_worksheet.py check_answer, so "attempted" here means it counts there.\n',
    'const compact = t => t.normalize("NFKC").replace(/[‘’]/g, "\'").replace(/[“”]/g, \'"\').replace(/\\s+/g, "");\n',
    "// In code, indentation and line breaks count as a change; spacing within a line, trailing spaces and blank lines don't.\n",
    'const codeKey = t => t.normalize("NFKC").replace(/[‘’]/g, "\'").replace(/[“”]/g, \'"\').split(/\\r\\n|\\r|\\n/)\n',
    '  .filter(l => l.trim()).map(l => {\n',
    '    const lead = [...l.match(/^\\s*/)[0]].reduce((s, c) => s + (c === "\\t" ? " ".repeat(4 - s.length % 4) : c), "");\n',
    '    return lead + l.replace(/\\s+/g, "");\n',
    '  }).join("\\n");\n',
    'const dedent = t => {\n',
    '  const lead = t.split("\\n").filter(l => l.trim()).map(l => l.match(/^[ \\t]*/)[0].length);\n',
    '  const n = lead.length ? Math.min(...lead) : 0;\n',
    '  return n ? t.split("\\n").map(l => l.slice(n)).join("\\n") : t;\n',
    '};\n',
    'const unchanged = (part, original) => {\n',
    '  const key = part.type === "text" ? compact : codeKey;\n',
    '  return key(attemptText(part)) === key(dedent(original));\n',
    '};\n',
    'function whyNot(part) {\n',
    '  const body = compact(attemptText(part));\n',
    '  if (!body) return "empty";\n',
    '  if (unchanged(part, part.prefill)) return "Change the starting " + (part.type === "text" ? "text" : "code") + " to count it.";\n',
    '  const key = body.toLowerCase();\n',
    '  if ((R.allowedShort[part.label] || []).some(a => compact(a).toLowerCase() === key)) return "";\n',
    '  if (R.placeholders.some(a => compact(a).toLowerCase() === key)) return "A placeholder doesn\'t count. Write your real answer.";\n',
    '  if (body.length < R.minLength) return `Too short to count yet. Write at least ${R.minLength} characters (not counting spaces).`;\n',
    '  const pid = part.label.split("(")[0];\n',
    '  if ((R.starter[pid] || []).some(s => unchanged(part, s))) return "That\'s the starter code unchanged. Change it to count it.";\n',
    '  return "";\n',
    '}\n',
    'const partAtt = part => whyNot(part) === "";\n',
    "// A corrected answer counts once it isn't empty and differs from the first attempt (the box starts as a copy of it). In\n",
    "// code, indentation counts as a change but trailing spaces and outer blank lines don't; in text, spacing doesn't.\n",
    'const sameText = (part, t) => part.type === "text" ? compact(t) : t.replace(/\\r/g, "").replace(/[ \\t]+$/gm, "").replace(/^\\n+|\\n+$/g, "");\n',
    'const fixWritten = part => { const s = ps(part.label).s; return s.trim() !== "" && sameText(part, s) !== sameText(part, attemptText(part)); };\n',
    'const partDone = part => { const x = ps(part.label); return partAtt(part) && x.shown && (x.mark === "right" || (x.mark === "fix" && fixWritten(part))); };\n',
    'function probState(p) {\n',
    '  const n = p.parts.length, a = p.parts.filter(partAtt).length, d = p.parts.filter(partDone).length;\n',
    '  if (d === n) return {k: "done", a, d, n, label: "Checked ✓"};\n',
    '  if (a === n) return {k: "att", a, d, n, label: n > 1 ? `Attempted · ${d} of ${n} checked` : "Attempted"};\n',
    '  if (a > 0) return {k: "some", a, d, n, label: `${a} of ${n} parts attempted`};\n',
    '  return {k: "none", a, d, n, label: "Not started"};\n',
    '}\n',
    '// Attempted and the solution shown, but not rated yet (or "needed a fix" with the corrected answer not changed): not checked.\n',
    'const toRate = part => { const x = ps(part.label); return partAtt(part) && x.shown && !partDone(part); };\n',
    'function partPill(part) {\n',
    '  if (partDone(part)) return ["done", "✓ Checked"];\n',
    '  if (toRate(part)) return ["rate", ps(part.label).mark === "fix" ? "◐ Attempted · write the fix" : "◐ Attempted · rate it"];\n',
    '  if (partAtt(part)) return ["att", "◐ Attempted"];\n',
    '  return ["", "○ Not started"];\n',
    '}\n',
    'const ICON = {none: "○", some: "◔", att: "◐", done: "✓"};\n',
    'function setState(s) {\n',
    '  const n = s.problems.filter(p => ["att", "done"].includes(probState(p).k)).length;\n',
    '  const rule = R.sets[s.n] || {needed: 1, points: 1}, met = n >= rule.needed;\n',
    '  return {n, rule, met, text: `${Math.min(n, rule.needed)} of ${rule.needed} problem${rule.needed > 1 ? "s" : ""} completed${met ? " ✓" : ""}`};\n',
    '}\n',
    '// In a set that is already complete, the problems not yet attempted are extra practice.\n',
    'const isExtra = (p, set) => set.met && ["none", "some"].includes(probState(p).k);\n',
    '// The part that is open on arriving at a card: the first not attempted, else the first not checked, else none.\n',
    'const partToOpen = p => p.parts.find(x => !partAtt(x)) || p.parts.find(x => !partDone(x)) || null;\n',
    "// The score, as Finish and the top bar show it. points = the sets complete (grade_worksheet.py's score).\n",
    'function tally() {\n',
    '  let points = 0, attempted = 0, checked = 0;\n',
    '  const sets = {}, missing = [];\n',
    '  for (const s of D.sets) {\n',
    '    const set = setState(s);\n',
    '    sets[s.n] = {attempted: set.n, needed: set.rule.needed, met: set.met, points: set.met ? set.rule.points : 0};\n',
    '    if (set.met) points += set.rule.points; else missing.push(s.n);\n',
    '    for (const p of s.problems) { const k = probState(p).k; if (k === "att" || k === "done") attempted++; if (k === "done") checked++; }\n',
    '  }\n',
    '  return {points, total: Object.values(R.sets).reduce((a, r) => a + r.points, 0), attempted, checked, problems: probs.length,\n',
    '          sets, missing, done: probs.filter(p => ["att", "done"].includes(probState(p).k)).map(p => p.id)};\n',
    '}\n',
    '// For tests (tests/page_score.py) and step 4: the score this page gives an answers file, without showing it.\n',
    'window.CISC179 = {\n',
    '  score(file) { const keep = st; st = fresh(); st.parts = partsFromFile(file); try { return tally(); } finally { st = keep; } },\n',
    '  answers: () => toFile(), lab: LAB, version: D.version || ""\n',
    '};\n',
    '\n',
    '// ---- python highlighting for code blocks\n',
    'const PY = /(#[^\\n]*)|("""[\\s\\S]*?"""|\'\'\'[\\s\\S]*?\'\'\'|"(?:\\\\.|[^"\\\\\\n])*"|\'(?:\\\\.|[^\'\\\\\\n])*\')|\\b(def|return|if|elif|else|while|for|in|and|or|not|import|from|as|True|False|None|break|continue|pass|class|try|except|finally|with|lambda|global|is)\\b|\\b([A-Za-z_]\\w*)(?=\\()|\\b(\\d+(?:\\.\\d+)?)\\b/g;\n',
    'function hl(code) {\n',
    '  let out = "", last = 0;\n',
    '  code.replace(PY, (m, c, s, k, f, n, i) => {\n',
    '    out += esc(code.slice(last, i));\n',
    '    const cls = c ? "c" : s ? "s" : k ? "k" : f ? "f" : "nu";\n',
    '    out += `<span class="${cls}">${esc(m)}</span>`;\n',
    '    last = i + m.length;\n',
    '    return m;\n',
    '  });\n',
    '  return out + esc(code.slice(last));\n',
    '}\n',
    'function finish(root) {\n',
    '  root.querySelectorAll("pre > code").forEach(c => {\n',
    '    if (c.classList.contains("language-python")) c.innerHTML = hl(c.textContent);\n',
    '    else c.parentElement.classList.add("out");\n',
    '  });\n',
    '  root.querySelectorAll("table").forEach(t => { if (!t.parentElement.classList.contains("tw")) { const w = document.createElement("div"); w.className = "tw"; t.replaceWith(w); w.appendChild(t); } });\n',
    '}\n',
    '\n',
    '// ---- render\n',
    'const named = p => `P${p.id}${p.title ? " " + p.title : ""}`;\n',
    'const byData = (root, attr, value) => root.querySelector(`[data-${attr}="${CSS.escape(value)}"]`);\n',
    'function render() {\n',
    '  document.title = D.title;\n',
    '  $("title").textContent = D.title;\n',
    '  $("barTitle").textContent = $("barTitle").title = D.title;\n',
    '  $("byline").textContent = D.byline;\n',
    '  $("intro").innerHTML = D.intro_html;\n',
    '  const need = [...new Set(Object.values(R.sets).map(r => r.needed))], total = Object.values(R.sets).reduce((a, r) => a + r.points, 0);\n',
    '  const per = need.length === 1 ? `<b>${need[0]} problem${need[0] > 1 ? "s" : ""} per set</b>` : "<b>the number of problems shown on each set</b>";\n',
    '  $("gradeLine").innerHTML = `How this is graded: attempt at least ${per} (every part of it), for a total of ${total} points. The rest are extra practice. A part counts once its box turns blue.`;\n',
    '  $("vsLine").classList.toggle("hide", !allParts.some(x => x.type === "vscode"));\n',
    '  $("begin").textContent = `Start with P${probs[0].id} →`;\n',
    '  $("begin").dataset.card = "p" + probs[0].id;\n',
    '  $("map").innerHTML = D.sets.map(s => `<div class="grp" data-set="${s.n}" style="--n:${s.problems.length}"><span title="${esc(s.title)}"><i>Set </i>${s.n}</span><div class="tiles">${s.problems.map(p => `<button type="button" class="tile" data-card="p${esc(p.id)}">${esc(p.id)}</button>`).join("")}</div></div>`).join("");\n',
    '  renderLabs();\n',
    '  const item = (key, text) => `<button type="button" class="item" data-card="${esc(key)}"><span class="ic" aria-hidden="true"></span><span class="tx">${esc(text)}</span><span class="tag hide">extra</span><span class="sr"></span></button>`;\n',
    '  $("toc").innerHTML = item("start", "Start") + D.sets.map(s => `<h4 data-set="${s.n}">Set ${s.n}: ${esc(s.title)}</h4>${s.problems.map(p => item("p" + p.id, named(p))).join("")}`).join("") + "<h4></h4>" + item("finish", "Finish");\n',
    '  if (runner.running) stopRun();   // the boxes are about to be rebuilt\n',
    '  closeStream(); runner.running = false; runner.box = null;\n',
    '  $("sets").innerHTML = D.sets.map(s => s.problems.map(p => probHTML(p, s)).join("")).join("");\n',
    '  finish($("sets"));\n',
    '  finish($("intro"));\n',
    '  editors.clear();\n',
    '  document.querySelectorAll("textarea[data-code]").forEach(t => editors.set(t.id, makeEditor(t)));\n',
    '  document.querySelectorAll("textarea[data-f]:not([data-code])").forEach(t => {\n',
    '    const x = partOf(t), tpl = parseTable(x.prefill);\n',
    '    if (tpl) editors.set(t.id, makeTable(t, tpl, `Part ${x.label} ${t.dataset.f === "a" ? "first attempt" : "corrected answer"}`));\n',
    '  });\n',
    '  showSaved();\n',
    '}\n',
    'function probHTML(p, s) {\n',
    '  const single = p.parts.length === 1;\n',
    '  return `<article class="card prob hide" id="p-${esc(p.id)}" data-card-id="p${esc(p.id)}">\n',
    '    <p class="setline" data-setline="${s.n}"></p>\n',
    '    <div class="phead"><h2 tabindex="-1"><span>P${esc(p.id)}</span>${p.kind ? `<span class="kind">${esc(p.kind)}</span>` : ""}<span class="ptitle">${esc(p.title)}</span></h2><span class="pst"></span></div>\n',
    '    <div class="split">\n',
    '      <section class="qpane${p.video || p.stem_html.trim() ? "" : " nostem"}" aria-label="Question">\n',
    '        ${p.video ? `<p class="video">${esc(p.video)}</p>` : ""}\n',
    '        <div class="md">${p.stem_html}</div>\n',
    '        ${single ? (p.parts[0].prompt_html.trim() ? `<div class="md qsingle">${p.parts[0].prompt_html}</div>` : "")\n',
    '          : p.parts.map(x => `<div class="q" data-q="${esc(x.label)}"><b>Part ${esc(x.short)}</b><div class="md">${x.prompt_html}</div></div>`).join("")}\n',
    '      </section>\n',
    '      <div class="divider" role="separator" aria-orientation="vertical" tabindex="0" aria-label="Width of the question column" aria-valuemin="25" aria-valuemax="70" aria-valuenow="44" title="Drag to resize · double-click to reset"></div>\n',
    '      <section class="wpane" aria-label="Your work">${p.parts.map(x => partHTML(x, single)).join("")}</section>\n',
    '    </div>\n',
    '  </article>`;\n',
    '}\n',
    "// The first line of a question, shown in a part's header.\n",
    'function firstLine(html) {\n',
    '  const d = document.createElement("div"); d.innerHTML = html;\n',
    '  let el = d.firstElementChild; if (!el) return {text: "", code: false};\n',
    '  if (/^(UL|OL)$/.test(el.tagName) && el.firstElementChild) el = el.firstElementChild;\n',
    '  return {text: el.textContent.trim().split("\\n")[0], code: el.tagName === "PRE"};\n',
    '}\n',
    "// Under each code box: Run, Stop, the run status and the terminal (shown from the first run). id = the box's id.\n",
    'function runnerHTML(id) {\n',
    '  const e = esc(id);\n',
    '  return `<div class="runrow"><button type="button" class="btn small runb" data-run="${e}">▶ Run</button><button type="button" class="btn small" data-stop="${e}" disabled>Stop</button><span class="runst" data-runst="${e}"></span></div>\n',
    '      <p class="errl hide" data-errl="${e}"></p>\n',
    '      <div class="term hide" data-term="${e}" aria-label="Program output and input"><span class="out" aria-live="polite"></span><input class="tline" type="text" hidden spellcheck="false" autocomplete="off" aria-label="Type input for your program, then press Enter"></div>`;\n',
    '}\n',
    "// A VS Code part's bar: Open in VS Code, when the file last changed, its path (with Copy), Write it here instead.\n",
    'function vsHTML(x) {\n',
    '  const l = esc(x.label);\n',
    '  return `<div class="vsbar" data-vs="${l}"><button type="button" class="btn small pri" data-vsopen="${l}">Open in VS Code</button><span class="vs-sync"></span>\n',
    '      <button type="button" class="linkb" data-vsunlink="${l}">Write it here instead</button>\n',
    '      <code class="vs-path"></code><button type="button" class="btn small" data-vscopy="${l}">Copy path</button><p class="vs-msg hide" role="status"></p></div>`;\n',
    '}\n',
    'function partHTML(x, single) {\n',
    '  const s = ps(x.label), code = x.type !== "text", vs = x.type === "vscode", mono = code || /\\|/.test(x.prefill);\n',
    '  const codeAttr = code ? " data-code" : "";\n',
    '  const kindNote = vs ? "VS Code" : code ? "Code" : "Text";\n',
    '  const first = single ? null : firstLine(x.prompt_html);\n',
    '  return `<div class="part${single ? " single" : " acc closed"}" data-label="${esc(x.label)}">\n',
    '    ${single ? "" : `<h3><button type="button" class="parthd" aria-expanded="false" aria-controls="b-${esc(x.label)}"><b>Part ${esc(x.short)}</b><span class="first${first.code ? " mono" : ""}">${esc(first.text)}</span><span class="pill"></span>${CHEV}</button></h3>`}\n',
    '    <div class="partbody" id="b-${esc(x.label)}">\n',
    '    <div class="md pin">${x.prompt_html}</div>\n',
    '    <div class="blk attblk">\n',
    '      <label class="blkhd" for="a-${esc(x.label)}"><span>${single ? "" : esc(x.short) + " "}First attempt</span><small>${kindNote}</small></label>\n',
    '      ${vs ? vsHTML(x) : ""}<textarea id="a-${esc(x.label)}" class="${mono ? "mono" : ""}" data-f="a"${codeAttr}${vs && s.vs !== false ? " readonly" : ""} spellcheck="${!code}" placeholder="${code ? "# Type your code here" : "Type your answer here"}">${esc(attemptText(x))}</textarea>\n',
    '      <p class="why hide"></p>\n',
    '      ${code ? runnerHTML("a-" + x.label) : ""}\n',
    '    </div>\n',
    '    <div class="acts">\n',
    '      <button type="button" class="btn" data-act="show">${s.shown ? "Hide solution" : "Show solution"}</button>\n',
    '      <span class="nudge hide">Write a first attempt before you look. A guess counts. <button type="button" class="btn small" data-act="force">Show anyway</button></span>\n',
    '    </div>\n',
    '    <div class="blk sol${s.shown ? "" : " hide"}">\n',
    '      <h4 class="blkhd">Solution${single ? "" : " " + esc(x.short)}</h4>\n',
    '      <div class="md">${x.solution_html}</div>\n',
    '      <div class="ask"><hr><span>How did your first attempt go?</span><div>\n',
    '        <button type="button" class="btn small${s.mark === "right" ? " on" : ""}" data-act="right" aria-pressed="${s.mark === "right"}">I got it right</button>\n',
    '        <button type="button" class="btn small${s.mark === "fix" ? " on fix" : ""}" data-act="fix" aria-pressed="${s.mark === "fix"}">It needed a fix</button>\n',
    '      </div></div>\n',
    '    </div>\n',
    '    <div class="blk fixblk${s.shown && s.mark === "fix" ? "" : " hide"}" data-fixbox>\n',
    '      <label class="blkhd" for="s-${esc(x.label)}"><span>${single ? "" : esc(x.short) + " "}Your corrected answer</span></label>\n',
    '      <textarea id="s-${esc(x.label)}" class="${mono ? "mono" : ""}" data-f="s"${codeAttr} spellcheck="${!code}" placeholder="${code ? "# Write the corrected code here" : "Write the corrected answer here"}">${esc(s.s)}</textarea>\n',
    '      ${code ? runnerHTML("s-" + x.label) : ""}\n',
    '    </div>\n',
    '    </div>\n',
    '  </div>`;\n',
    '}\n',
    '\n',
    'function refresh() {\n',
    '  let pts = 0, att = 0, done = 0;\n',
    '  const missing = [], rate = [];\n',
    '  for (const s of D.sets) {\n',
    '    const set = setState(s);\n',
    '    if (set.met) pts += set.rule.points; else missing.push({s, more: set.rule.needed - set.n});\n',
    '    document.querySelectorAll(`.grp[data-set="${s.n}"], #toc h4[data-set="${s.n}"]`).forEach(g => g.classList.toggle("met", set.met));\n',
    '    document.querySelectorAll(`[data-setline="${s.n}"]`).forEach(l => { l.textContent = `Set ${s.n}: ${s.title} · ${set.text}`; l.classList.toggle("met", set.met); });\n',
    '    for (const p of s.problems) {\n',
    '      const state = probState(p), extra = isExtra(p, set), key = "p" + p.id;\n',
    '      if (state.k === "att" || state.k === "done") att++;\n',
    '      if (state.k === "done") done++;\n',
    '      if (p.parts.some(toRate)) rate.push(p);\n',
    '      const tile = byData($("map"), "card", key);\n',
    '      tile.className = `tile ${state.k}${extra ? " extra" : ""}`;\n',
    '      tile.title = `${named(p)}: ${state.label}${extra ? ", extra" : ""}`; tile.setAttribute("aria-label", tile.title);\n',
    '      const item = byData($("toc"), "card", key);\n',
    '      item.className = "item " + state.k;\n',
    '      item.querySelector(".ic").textContent = ICON[state.k];\n',
    '      item.querySelector(".tag").classList.toggle("hide", !extra);\n',
    '      item.querySelector(".sr").textContent = state.label;\n',
    '      const card = $("p-" + p.id);\n',
    '      card.classList.remove("s-none", "s-some", "s-att", "s-done"); card.classList.add("s-" + state.k);\n',
    '      card.querySelector(".pst").textContent = state.label;\n',
    '      for (const x of p.parts) {\n',
    '        const el = byData(card, "label", x.label);\n',
    '        const pill = el.querySelector(".pill");\n',
    '        if (pill) {\n',
    '          const [c, t] = partPill(x), hd = el.querySelector(".parthd"); pill.className = "pill " + c; pill.textContent = t;\n',
    '          hd.classList.toggle("p-done", c === "done"); hd.classList.toggle("p-att", c === "att" || c === "rate");\n',
    '        }\n',
    '        el.querySelector(\'textarea[data-f="a"]\').classList.toggle("filled", partAtt(x));\n',
    '        const why = whyNot(x), w = el.querySelector(".why");\n',
    '        w.textContent = why === "empty" ? "" : why;\n',
    '        w.classList.toggle("hide", why === "" || why === "empty");\n',
    '      }\n',
    '    }\n',
    '  }\n',
    '  const t = tally(), T = t.total, P = t.problems;   // the same numbers CISC179.score() gives the answers file\n',
    '  pts = t.points; att = t.attempted; done = t.checked;\n',
    '  $("scSets").innerHTML = `${pts}<small> / ${T}</small>`;\n',
    '  $("scAtt").innerHTML = `${att}<small> / ${P}</small>`;\n',
    '  $("scDone").innerHTML = `${done}<small> / ${P}</small>`;\n',
    '  const stat = `${pts}/${T} points · ${att}/${P} problems attempted`;\n',
    '  if ($("miniStat").textContent !== stat) $("miniStat").innerHTML = `<span>${pts}/${T} points</span><span class="sep"> · </span><span>${att}/${P} problems attempted</span>`;\n',
    '  labStat = stat; if ($("labProg")) $("labProg").textContent = stat;\n',
    '  $("missing").innerHTML = missing.length\n',
    '    ? `<h2 class="sub">Sets still missing</h2><ul class="missing">${missing.map(({s, more}) => `<li><button type="button" class="btn" data-card="p${esc(s.problems[0].id)}">Set ${s.n}: ${esc(s.title)} · attempt ${more} more problem${more > 1 ? "s" : ""}</button></li>`).join("")}</ul>`\n',
    '    : \'<p class="allmet">Every set is complete ✓</p>\';\n',
    '  if (rate.length) $("missing").innerHTML += `<h2 class="sub">Still to rate</h2><p>You looked at the solution but didn\'t say how your first attempt went, or said it needed a fix and haven\'t changed the corrected answer yet. Rating doesn\'t change your points; it turns the problem green.</p><ul class="missing">${rate.map(p => `<li><button type="button" class="btn" data-card="p${esc(p.id)}">${esc(named(p))}</button></li>`).join("")}</ul>`;\n',
    '  refreshCurrent();\n',
    '}\n',
    '\n',
    "// What depends on which card is shown: the highlights, the card's edge colour, the buttons and the set bar.\n",
    'function refreshCurrent() {\n',
    '  document.querySelectorAll("#map [data-card], #toc [data-card]").forEach(b => {\n',
    '    const on = b.dataset.card === cur; b.classList.toggle("cur", on);\n',
    '    if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");\n',
    '  });\n',
    '  const i = keys.indexOf(cur), p = probs.find(p => "p" + p.id === cur) || null;\n',
    '  const si = cur === "start" ? -1 : cur === "finish" ? D.sets.length : D.sets.findIndex(s => s.n === p.set);\n',
    '  $("box").className = "box" + (p ? " wide" : "");\n',
    '  const button = (id, key, text) => { const b = $(id); b.textContent = text; b.disabled = !key; if (key) b.dataset.card = key; else delete b.dataset.card; };\n',
    '  const cardName = key => key === "start" ? "Start" : key === "finish" ? "Finish" : named(probs[keys.indexOf(key) - 1]);\n',
    '  const prev = keys[i - 1], next = keys[i + 1];\n',
    '  button("prev", prev, prev ? "← " + cardName(prev) : "← Back");\n',
    '  button("fwd", next, next ? cardName(next) + " →" : "Next →");\n',
    '  const before = D.sets[si - 1], after = D.sets[si + 1];\n',
    '  button("prevSet", before && "p" + before.problems[0].id, before ? `← Set ${before.n}` : "← Previous set");\n',
    '  const s = p && D.sets[si], set = p && setState(s);\n',
    "  // The Set → button: the next set's first problem, or Finish from a problem in the last set.\n",
    '  if (after) button("fwdSet", "p" + after.problems[0].id, `Set ${after.n} →`);\n',
    '  else button("fwdSet", p && "finish", p ? "Finish →" : "Next set →");\n',
    '  ["prev", "fwd", "prevSet", "fwdSet"].forEach(id => $(id).title = $(id).textContent);\n',
    '\n',
    '  showRunBadge();\n',
    '  const bs = $("barSet"); bs.textContent = p ? `Set ${s.n}: ${s.title} · ${set.text}` : ""; bs.classList.toggle("met", !!p && set.met);\n',
    '  const bar = $("setbar");\n',
    '  bar.classList.toggle("hide", !p);\n',
    '  if (!p) { bar.innerHTML = ""; return; }\n',
    '  const had = bar.contains(document.activeElement) && document.activeElement.dataset.card;\n',
    '  bar.classList.toggle("met", set.met);\n',
    '  bar.setAttribute("aria-label", `Set ${s.n} · ${set.text}`);\n',
    '  bar.innerHTML = `<div class="tiles">${s.problems.map(q => {\n',
    '    const state = probState(q), extra = isExtra(q, set), on = q.id === p.id, label = esc(`${named(q)}: ${state.label}${extra ? ", extra" : ""}`);\n',
    '    return `<button type="button" class="tile ${state.k}${extra ? " extra" : ""}${on ? " cur" : ""}" data-card="p${esc(q.id)}" title="${label}" aria-label="${label}"${on ? \' aria-current="page"\' : ""}>${esc(q.id)}${extra ? "<small>extra</small>" : ""}</button>`;\n',
    '  }).join("")}</div>`;\n',
    '  if (had) byData(bar, "card", had).focus({preventScroll: true});\n',
    '}\n',
    '\n',
    '// ---- which card is shown\n',
    'const fromHash = () => { const k = location.hash.slice(1); return keys.includes(k) ? k : null; };\n',
    'function show(key, moveFocus) {\n',
    '  cur = key; st.last = key;\n',
    '  drawer(false);\n',
    '  document.querySelectorAll(".card").forEach(c => c.classList.toggle("hide", c.dataset.cardId !== key));\n',
    '  const card = byData(document, "card-id", key);\n',
    '  const p = probs.find(p => "p" + p.id === key);\n',
    '  document.body.classList.toggle("probmode", !!p);\n',
    '  card.querySelectorAll(".qpane,.wpane").forEach(el => el.scrollTop = 0);\n',
    '  if (p && p.parts.length > 1) { const open = partToOpen(p); p.parts.forEach(x => setPart(x.label, x === open)); }\n',
    '  $("readyNote").classList.add("hide");\n',
    '  refresh();\n',
    '  growIn(card);\n',
    '  const side = $("side"), a = $("toc").querySelector(".cur").getBoundingClientRect(), b = side.getBoundingClientRect();\n',
    '  if (a.top < b.top || a.bottom > b.bottom) side.scrollTop += a.top - b.top - b.height / 3;\n',
    '  scrollTo({top: 0, behavior: "instant"});\n',
    '  if (moveFocus) card.querySelector("[tabindex]").focus({preventScroll: true});\n',
    '  save();\n',
    '  vsSync(vsOnScreen());\n',
    '}\n',
    "// Navigation goes through the address, so Reload stays put and the browser's Back button works.\n",
    'function go(key) {\n',
    '  if (key !== cur) { location.hash = key; return; }\n',
    '  drawer(false); scrollTo({top: 0, behavior: "instant"});\n',
    '  byData(document, "card-id", key).querySelector("[tabindex]").focus({preventScroll: true});\n',
    '}\n',
    'addEventListener("hashchange", () => { const k = fromHash() || "start"; if (k !== cur) show(k, true); });\n',
    '// Draw the page on the card in the address, else the one last viewed, else Start.\n',
    'function boot() {\n',
    '  render();\n',
    '  if (st.qw) setQw(st.qw, true);\n',
    '  const k = fromHash() || (keys.includes(st.last) ? st.last : "start");\n',
    '  try { history.replaceState(null, "", "#" + k); } catch (e) { location.hash = k; }\n',
    '  show(k, false);\n',
    '}\n',
    '// ---- the lab list, from the launcher: GET api/session at start, then api/labs when the drawer opens and every minute.\n',
    '// This lab opens its Start; another lab is a link to its own page (/<lab>/). "Updated" switches a lab to its newest version.\n',
    'let labList = [], labInfo = {source: null, launcher_update: ""}, labStat = "", labSig = "";\n',
    'const labHref = id => "/" + encodeURIComponent(id) + "/";   // a lab\'s page\n',
    'function renderLabs() {\n',
    '  const list = labList.length ? labList : HOME ? [] : [{lab: LAB, title: D.title, available: true}];\n',
    '  const mine = list.find(l => l.lab === LAB);\n',
    '  let h = labInfo.launcher_update ? `<p class="labnote new">${esc(labInfo.launcher_update)}</p>` : "";\n',
    '  if (labInfo.source && labInfo.source.message) h += `<p class="labnote">${esc(labInfo.source.message)}</p>`;\n',
    '  h += list.map(l => {\n',
    '    const me = l.lab === LAB, prog = me ? labStat : l.available ? l.progress || "" : "Needs the internet the first time you open it";\n',
    '    const tx = `<span class="tx">${esc(l.title || l.lab)}<span class="prog"${me ? \' id="labProg"\' : ""}>${esc(prog)}</span></span>`;\n',
    '    const head = me ? `<button type="button" class="item cur" data-card="start" aria-current="page">${tx}</button>`\n',
    '      : l.available ? `<a class="item" href="${labHref(l.lab)}">${tx}</a>` : `<div class="item off">${tx}</div>`;\n',
    '    const upd = l.updated ? `<div class="upd"><button type="button" class="btn small" data-update="${esc(l.lab)}">! Updated: click to update</button>`\n',
    '      + (l.note ? `<p>${esc(l.note)}</p>` : "") + `<p class="updmsg hide" role="status"></p></div>` : "";\n',
    '    return `<div class="labitem" data-lab="${esc(l.lab)}">${head}${upd}</div>`;\n',
    '  }).join("");\n',
    '  $("labs").innerHTML = h;\n',
    "  // The orange dot: this lab has an update, or there's a new launcher. On Home the dashboard shows it instead.\n",
    '  const flag = !HOME && (!!(mine && mine.updated) || !!labInfo.launcher_update);\n',
    '  $("menu").classList.toggle("flag", flag);\n',
    '  $("labsDot").classList.toggle("hide", !flag);\n',
    '  $("menu").setAttribute("aria-label", flag ? "Contents (news in the lab list)" : "Contents");\n',
    '  if (HOME) renderDash();\n',
    '}\n',
    'function takeLabs(r) {\n',
    '  if (!r || !Array.isArray(r.labs)) return;\n',
    '  const sig = JSON.stringify([r.labs, r.source, r.launcher_update]);\n',
    "  if (sig === labSig) return;   // unchanged: don't rebuild buttons under the student's mouse\n",
    '  labSig = sig; labList = r.labs; labInfo = {source: r.source || null, launcher_update: r.launcher_update || ""};\n',
    '  renderLabs();\n',
    '}\n',
    'function loadLabs() { if (SERVED && !conn.stale) api("api/labs").then(takeLabs).catch(() => {}); }\n',
    "// Update a lab: this lab's answers are saved first, then the launcher downloads the new version and the page reloads\n",
    "// with it (answers are kept: they're tied to part labels). Another lab: update it, then go to it.\n",
    'async function updateLab(id, btn) {\n',
    '  const msg = btn.closest(".upd").querySelector(".updmsg");\n',
    '  btn.disabled = true; msg.classList.remove("hide", "bad"); msg.textContent = "Getting the new version…";\n',
    '  if (id === LAB) await write();\n',
    '  try { await api(id === LAB ? "api/update" : labHref(id) + "api/update", {}); }\n',
    '  catch (e) { msg.textContent = e.message; msg.classList.add("bad"); btn.disabled = false; return; }\n',
    '  if (id === LAB) { conn.loaded = false; location.reload(); } else location.href = labHref(id);\n',
    '}\n',
    "// ---- Home (/): Getting started until it's closed once, then the dashboard: one card per lab from api/labs.\n",
    'function showHome(which, quiet) {   // quiet: on load, so focus stays where the browser put it\n',
    '  drawer(false);\n',
    '  $("introCard").classList.toggle("hide", which !== "intro");\n',
    '  $("dash").classList.toggle("hide", which !== "dash");\n',
    '  scrollTo({top: 0, behavior: "instant"});\n',
    '  if (!quiet) $(which === "intro" ? "introCard" : "dash").querySelector("h1").focus({preventScroll: true});\n',
    '}\n',
    'function renderDash() {\n',
    '  let notes = labInfo.launcher_update ? `<p class="labnote new">${esc(labInfo.launcher_update)}</p>` : "";\n',
    '  if (labInfo.source && labInfo.source.message) notes += `<p class="labnote">${esc(labInfo.source.message)}</p>`;\n',
    '  $("dashNotes").innerHTML = notes;\n',
    '  if (!labList.length) {\n',
    '    $("labGrid").innerHTML = `<p class="labnote">${D.why ? D.why : conn.ok ? "There are no labs yet. Check back later." : "Loading the labs…"}</p>`;\n',
    '    return;\n',
    '  }\n',
    '  $("labGrid").innerHTML = labList.map(l => {\n',
    '    const t = l.stats, started = !!t && t.attempted > 0, complete = !!t && t.total > 0 && t.points >= t.total;\n',
    '    const size = [l.sets && `${l.sets} set${l.sets > 1 ? "s" : ""}`, (t ? t.problems : l.problems) && `${t ? t.problems : l.problems} problems`].filter(Boolean).join(" · ");\n',
    '    const pct = t && t.problems ? Math.round(100 * t.attempted / t.problems) : 0;\n',
    '    const prog = !l.available ? `<p class="prog">Needs the internet the first time you open it.</p>`\n',
    '      : t ? `<div class="meter" role="img" aria-label="${pct}% of problems attempted"><i style="width:${pct}%"></i></div>\n',
    '             <p class="prog">${started ? `${t.attempted}/${t.problems} problems attempted · ${t.points}/${t.total} points` : "Not started"}</p>`\n',
    '      : `<p class="prog">${esc(l.progress || "Not started")}</p>`;\n',
    '    const tags = (l.lab === D.last ? \'<span class="tag last">Last opened</span>\' : "") + (complete ? \'<span class="tag">Every set complete ✓</span>\' : "");\n',
    '    const upd = l.updated ? `<div class="upd"><button type="button" class="btn small" data-update="${esc(l.lab)}">! Updated: click to update</button>`\n',
    '      + (l.note ? `<p>${esc(l.note)}</p>` : "") + `<p class="updmsg hide" role="status"></p></div>` : "";\n',
    '    const open = l.available ? `<a class="btn ${started ? "" : "pri"}" href="${labHref(l.lab)}">${started ? "Continue" : "Start"} →</a>` : "";\n',
    '    return `<article class="labcard${complete ? " complete" : started ? " started" : ""}" data-lab="${esc(l.lab)}">\n',
    '      <h2>${esc(l.title || l.lab)}</h2>${size ? `<p class="meta">${esc(size)}</p>` : ""}${tags ? `<div class="tags">${tags}</div>` : ""}\n',
    '      ${prog}${upd}<div class="acts">${open}</div></article>`;\n',
    '  }).join("");\n',
    '}\n',
    'function homeStart() {\n',
    '  document.body.classList.add("home");\n',
    '  $("home").classList.remove("hide");\n',
    '  $("barTitle").textContent = $("barTitle").title = D.title;\n',
    '  ["catLab", "catFile"].forEach(id => $(id).classList.add("hide"));\n',
    '  $("catHome").setAttribute("aria-current", "page");\n',
    '  setCat("labs");\n',
    '  renderLabs();\n',
    '  showHome(D.intro ? "intro" : "dash", true);\n',
    '  if (!SERVED) return;\n',
    '  api("api/labs").then(r => { conn.ok = conn.loaded = true; takeLabs(r); renderDash(); })\n',
    '    .catch(() => { conn.ok = false; showSaved(); })\n',
    '    .then(() => {\n',
    '      startPinging(); setInterval(loadLabs, 60000);\n',
    '      try { if (sessionStorage.getItem(BACK)) { sessionStorage.removeItem(BACK); if (conn.ok) welcomeBack("Connected to the terminal."); } } catch (e) {}\n',
    '    });\n',
    '}\n',
    '$("introDone").onclick = () => {\n',
    '  if (SERVED) api("api/intro-seen", {}).catch(() => {});   // if this fails, Getting started shows once more next time\n',
    '  showHome("dash");\n',
    '};\n',
    '$("introAgain").onclick = () => showHome("intro");\n',
    "// Served: read the answers file and the session (file path, lab list) first. If the file can't be read, the page still\n",
    "// opens but never saves, so it can't overwrite answers it didn't load.\n",
    'function start() {\n',
    '  if (HOME) { homeStart(); return; }\n',
    '  setCat("lab");\n',
    '  if (!SERVED) { $("catHome").classList.add("hide"); boot(); return; }   // a preview file has no Home to go to\n',
    '  Promise.all([api("api/state"), api("api/session")]).then(([file, session]) => {\n',
    '    if (file && file.format === "cisc179-answers") applyFile(file);\n',
    '    else if (file && Object.keys(file).length) throw new Error("not an answers file");\n',
    '    takeLabs(session); conn.path = session.answers_path || ""; conn.folder = session.folder || ""; vsFiles = session.files || {};\n',
    '    if (file && file.saved_at) { conn.savedAt = new Date(file.saved_at); conn.diskAt = file.saved_at; }\n',
    '    conn.ok = conn.loaded = true;\n',
    '  }).catch(e => { conn.ok = false; conn.error = "couldn\'t read your answers file (" + e.message + "). Press F5 to try again."; })\n',
    '    .then(() => {\n',
    '      boot(); startPinging();\n',
    '      try { if (sessionStorage.getItem(BACK)) { sessionStorage.removeItem(BACK); if (conn.ok) welcomeBack("Connected to the terminal."); } } catch (e) {}\n',
    '      setInterval(() => vsSync(vsOnScreen()), VS_POLL_MS); setInterval(loadLabs, 60000);\n',
    '    });\n',
    '}\n',
    '\n',
    'function setPart(label, open) {\n',
    '  const el = byData($("sets"), "label", label);\n',
    '  el.classList.toggle("closed", !open);\n',
    '  byData($("sets"), "q", label).classList.toggle("on", open);\n',
    '  el.querySelector(".parthd").setAttribute("aria-expanded", open);\n',
    '  if (open) { growIn(el); if (el.querySelector(".vsbar")) vsSync(vsOnScreen()); }\n',
    '}\n',
    '// open: show or hide the drawer. cat: the category to open with it ("lab", "labs" or "file"), else the one open last.\n',
    'function drawer(open, cat) {\n',
    '  const was = document.body.classList.contains("drawer");\n',
    '  if (open && cat) setCat(cat);\n',
    '  document.body.classList.toggle("drawer", open);\n',
    '  $("menu").setAttribute("aria-expanded", open);\n',
    '  if (open) {\n',
    '    const side = $("side"), to = side.querySelector(".catbody:not([hidden]) .cur") || side.querySelector(\'.cat[aria-expanded="true"]\')\n',
    '      || side.querySelector(\'a.cat[aria-current="page"]\') || side.querySelector(".cat");\n',
    '    to.focus({preventScroll: true});\n',
    '    if (!was) loadLabs();\n',
    '  }\n',
    '  else if (was && $("side").contains(document.activeElement)) $("menu").focus();\n',
    '}\n',
    "// The drawer's categories: one open at a time (null: all closed). Home has no list, so it isn't one of them.\n",
    'let openCat = null;\n',
    'function setCat(name) {\n',
    '  openCat = name;\n',
    '  document.querySelectorAll("#side [data-cat]").forEach(b => {\n',
    '    const on = b.dataset.cat === name, body = $("catb-" + b.dataset.cat);\n',
    '    b.setAttribute("aria-expanded", on); body.hidden = !on;\n',
    '    const c = on && body.querySelector(".cur");\n',
    '    if (c) c.scrollIntoView({block: "nearest"});\n',
    '  });\n',
    '}\n',
    '\n',
    "// A box can only be measured while it's on screen, so this runs again whenever one appears.\n",
    'function grow(t) {\n',
    '  if (editors.has(t.id)) { editors.get(t.id).layout(); return; }   // a code or table editor sizes itself\n',
    '  if (!t.offsetParent) return; t.style.height = "auto"; t.style.height = Math.max(96, t.scrollHeight + 4) + "px";\n',
    '}\n',
    'function growIn(el) { el.querySelectorAll("textarea").forEach(grow); }\n',
    'function partOf(el) { const d = el.closest(".part"); return d && allParts.find(x => x.label === d.dataset.label); }\n',
    '\n',
    '// ---- events\n',
    'document.addEventListener("click", e => {\n',
    '  const c = e.target.closest("#side [data-cat]");\n',
    '  if (c) { setCat(openCat === c.dataset.cat ? null : c.dataset.cat); return; }\n',
    '  if (HOME && e.target.closest("#catHome")) { e.preventDefault(); showHome("dash"); return; }   // already home\n',
    '  const u = e.target.closest("[data-update]");\n',
    '  if (u) { updateLab(u.dataset.update, u); return; }\n',
    '  const to = e.target.closest("[data-card]");\n',
    '  if (to) { go(to.dataset.card); return; }\n',
    '  const qq = e.target.closest(".q[data-q]");\n',
    '  if (qq && !e.target.closest("a")) {\n',
    '    const label = qq.dataset.q, el = byData($("sets"), "label", label);\n',
    '    if (el.classList.contains("acc")) setPart(label, true);\n',
    '    el.scrollIntoView({block: "nearest", behavior: "smooth"});\n',
    '    return;\n',
    '  }\n',
    '  const hd = e.target.closest(".parthd");\n',
    '  if (hd) { const el = hd.closest(".part"); setPart(el.dataset.label, el.classList.contains("closed")); return; }\n',
    '  const g = e.target.closest("[data-do],[data-run],[data-stop]");\n',
    '  if (g) {\n',
    '    if (g.dataset.run) run(g.dataset.run);\n',
    '    else if (g.dataset.stop) stopRun();\n',
    '    else if (g.dataset.do === "open") openFolder();\n',
    '    else if (g.dataset.do === "submit") submit();\n',
    '    else if (["folder", "move", "movecancel"].includes(g.dataset.do)) changeFolder(g.closest(".savebox"), g.dataset.do);\n',
    '    return;\n',
    '  }\n',
    '  const v = e.target.closest("[data-vsopen],[data-vsunlink],[data-vscopy],[data-vsrecreate],[data-vsforce]");\n',
    '  if (v) {\n',
    '    const x = allParts.find(y => y.label === Object.values(v.dataset)[0]);\n',
    '    if (v.dataset.vsopen || v.dataset.vsforce) vsOpen(x, !!v.dataset.vsforce);\n',
    '    else if (v.dataset.vsrecreate) vsOpen(x, true);\n',
    '    else if (v.dataset.vsunlink) vsUnlink(x);\n',
    '    else vsCopy(x);\n',
    '    return;\n',
    '  }\n',
    '  const b = e.target.closest("[data-act]"); if (!b) return;\n',
    '  const x = partOf(b), s = ps(x.label), el = b.closest(".part"), act = b.dataset.act;\n',
    '  if (act === "show" || act === "force") {\n',
    '    if (act === "show" && !s.shown && !partAtt(x)) { el.querySelector(".nudge").classList.remove("hide"); return; }\n',
    '    s.shown = act === "force" ? true : !s.shown;\n',
    '    el.querySelector(".nudge").classList.add("hide");\n',
    '    el.querySelector(".sol").classList.toggle("hide", !s.shown);\n',
    '    el.querySelector(\'[data-act="show"]\').textContent = s.shown ? "Hide solution" : "Show solution";\n',
    '    el.querySelector("[data-fixbox]").classList.toggle("hide", !(s.shown && s.mark === "fix"));\n',
    '    if (s.shown) { growIn(el.querySelector(".sol")); growIn(el.querySelector("[data-fixbox]")); }\n',
    '  } else if (act === "right" || act === "fix") {\n',
    '    s.mark = s.mark === act ? null : act;\n',
    '    el.querySelectorAll(\'[data-act="right"],[data-act="fix"]\').forEach(btn => { const on = s.mark === btn.dataset.act; btn.classList.toggle("on", on); btn.classList.toggle("fix", on && act === "fix" && btn.dataset.act === "fix"); btn.setAttribute("aria-pressed", on); });\n',
    '    const box = el.querySelector("[data-fixbox]"); box.classList.toggle("hide", s.mark !== "fix");\n',
    '    if (s.mark === "fix") {\n',
    '      const t = box.querySelector("textarea");\n',
    '      if (!t.value) { t.value = attemptText(x); s.s = t.value; if (editors.has(t.id)) editors.get(t.id).refresh(); }\n',
    '      grow(t); const ed = editors.get(t.id); if (ed && ed.focus) ed.focus(); else t.focus();\n',
    '    }\n',
    '  }\n',
    '  save(); refresh();\n',
    '});\n',
    'document.addEventListener("input", e => {\n',
    '  const t = e.target; if (t.tagName !== "TEXTAREA") return;\n',
    '  const x = partOf(t); if (!x) return;\n',
    '  ps(x.label)[t.dataset.f] = t.value;\n',
    '  if (t.dataset.f === "a" && partAtt(x)) t.closest(".part").querySelector(".nudge").classList.add("hide");\n',
    '  grow(t); save(); refresh();\n',
    '});\n',
    'let escTab = false;\n',
    'document.addEventListener("keydown", e => {\n',
    '  const t = e.target;\n',
    '  if (t.tagName !== "TEXTAREA" || !t.classList.contains("mono") || editors.has(t.id)) return;   // editors handle their own keys\n',
    '  if (e.key === "Escape") { escTab = true; return; }\n',
    '  if (e.key === "Tab" && !escTab) {\n',
    '    e.preventDefault();\n',
    '    const a = t.selectionStart, b = t.selectionEnd, v = t.value;\n',
    '    if (e.shiftKey) {\n',
    '      const ls = v.lastIndexOf("\\n", a - 1) + 1, m = v.slice(ls).match(/^ {1,4}/);\n',
    '      if (m) { t.value = v.slice(0, ls) + v.slice(ls + m[0].length); t.selectionStart = t.selectionEnd = Math.max(ls, a - m[0].length); }\n',
    '    } else { t.value = v.slice(0, a) + "    " + v.slice(b); t.selectionStart = t.selectionEnd = a + 4; }\n',
    '    t.dispatchEvent(new Event("input", {bubbles: true}));\n',
    '  }\n',
    '  if (e.key !== "Escape") escTab = false;\n',
    '});\n',
    '$("menu").onclick = () => drawer(true);\n',
    '// ---- the divider between the question and the work\n',
    'function setQw(v, keep) {\n',
    '  st.qw = Math.round(Math.min(70, Math.max(25, v)));\n',
    '  document.documentElement.style.setProperty("--qw", st.qw + "%");\n',
    '  document.querySelectorAll(".divider").forEach(d => d.setAttribute("aria-valuenow", st.qw));\n',
    '  if (!keep) { growIn($("box")); save(); }\n',
    '}\n',
    'document.addEventListener("pointerdown", e => {\n',
    '  const d = e.target.closest(".divider"); if (!d) return;\n',
    '  e.preventDefault(); d.setPointerCapture(e.pointerId); d.classList.add("drag");\n',
    '  const r = d.parentElement.getBoundingClientRect();\n',
    '  const move = ev => setQw((ev.clientX - r.left) / r.width * 100, true);\n',
    '  const up = () => { d.classList.remove("drag"); d.removeEventListener("pointermove", move); d.removeEventListener("pointerup", up); setQw(st.qw); };\n',
    '  d.addEventListener("pointermove", move); d.addEventListener("pointerup", up);\n',
    '});\n',
    'document.addEventListener("dblclick", e => { if (e.target.closest(".divider")) setQw(44); });\n',
    'document.addEventListener("keydown", e => {\n',
    '  if (!e.target.classList || !e.target.classList.contains("divider")) return;\n',
    '  if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); setQw((st.qw || 44) + (e.key === "ArrowLeft" ? -3 : 3)); }\n',
    '  if (e.key === "Home" || e.key === "End") { e.preventDefault(); setQw(e.key === "Home" ? 25 : 70); }\n',
    '});\n',
    '$("sideClose").onclick = () => drawer(false);\n',
    '$("shade").onclick = () => drawer(false);\n',
    'document.addEventListener("keydown", e => { if (e.key === "Escape" && document.body.classList.contains("drawer")) drawer(false); });\n',
    'addEventListener("resize", () => growIn($("box")));\n',
    'new ResizeObserver(() => document.documentElement.style.setProperty("--barh", $("bar").offsetHeight + "px")).observe($("bar"));\n',
    'new ResizeObserver(() => document.documentElement.style.setProperty("--navh", $("nav").offsetHeight + "px")).observe($("nav"));\n',
    '\n',
    '// ==== PYTHON EDITOR JS: start (lifted from server_prototype/prototype.html with the "PYTHON EDITOR CSS" block) ====\n',
    '// makeEditor(textarea) upgrades a plain <textarea> in place. The textarea stays the real control\n',
    '// (its .value is the code, "input" events still fire), so autosave and form code keep working.\n',
    '// Returns { refresh(), layout(), setErrorLine(n), clearError() }. layout() re-measures once the editor is on screen.\n',
    '// Call refresh() after you set textarea.value from code (no input event is fired by that).\n',
    '\n',
    'var PY_KEYWORDS = new Set(("and as assert async await break class continue def del elif else except finally for from " +\n',
    '  "global if import in is lambda nonlocal not or pass raise return try while with yield True False None").split(" "));\n',
    'var PY_BUILTINS = new Set(("print input len range int float str bool list dict set tuple round abs min max sum sorted " +\n',
    '  "reversed enumerate zip map filter type isinstance open format chr ord pow divmod any all id repr bin hex oct " +\n',
    '  "object super next iter slice bytes complex frozenset hash callable getattr setattr hasattr vars dir help exit quit").split(" "));\n',
    '\n',
    '// One regex, groups in order: 1 comment, 2 string (any prefix, incl. triple quotes; unterminated strings\n',
    "// stop at end of line so a typo doesn't colour the rest of the file), 3 def/class, 4 spaces, 5 the new name,\n",
    '// 6 identifier, 7 number.\n',
    'var PY_TOKEN = new RegExp(\n',
    '  "(#[^\\\\n]*)" +\n',
    '  "|((?<![\\\\w])[rRbBfFuU]{0,2}(?:\\"\\"\\"[\\\\s\\\\S]*?(?:\\"\\"\\"|$)|\'\'\'[\\\\s\\\\S]*?(?:\'\'\'|$)|\\"(?:\\\\\\\\.|[^\\"\\\\\\\\\\\\n])*(?:\\"|$|(?=\\\\n))|\'(?:\\\\\\\\.|[^\'\\\\\\\\\\\\n])*(?:\'|$|(?=\\\\n))))" +\n',
    '  "|\\\\b(def|class)([ \\\\t]+)([A-Za-z_]\\\\w*)" +\n',
    '  "|\\\\b([A-Za-z_]\\\\w*)\\\\b" +\n',
    '  "|(\\\\b\\\\d[\\\\d_]*(?:\\\\.\\\\d*)?(?:[eE][+-]?\\\\d+)?|\\\\.\\\\d+)", "g");\n',
    '\n',
    'function escHtml(s) { return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }\n',
    '\n',
    '// Colour the {name} parts inside an f-string.\n',
    'function highlightFString(s) {\n',
    '  var out = "", last = 0;\n',
    '  s.replace(/\\{\\{|\\{[^{}\\n]*\\}/g, function (b, i) {\n',
    '    out += escHtml(s.slice(last, i));\n',
    '    out += b === "{{" ? escHtml(b) : \'<span class="tk-fb">\' + escHtml(b) + "</span>";\n',
    '    last = i + b.length;\n',
    '    return b;\n',
    '  });\n',
    '  return out + escHtml(s.slice(last));\n',
    '}\n',
    '\n',
    '// Python source -> HTML with <span class="tk-..."> tokens. Same text, only wrapped, so it lines up with the textarea.\n',
    'function highlightPython(code) {\n',
    '  var out = "", last = 0;\n',
    '  code.replace(PY_TOKEN, function (m, com, str, defKw, ws, defName, id, num, at) {\n',
    '    out += escHtml(code.slice(last, at));\n',
    '    last = at + m.length;\n',
    '    if (com) out += \'<span class="tk-com">\' + escHtml(m) + "</span>";\n',
    '    else if (str) {\n',
    '      var prefix = str.match(/^[A-Za-z]*/)[0].toLowerCase();\n',
    '      out += \'<span class="tk-str">\' + (prefix.indexOf("f") >= 0 ? highlightFString(str) : escHtml(str)) + "</span>";\n',
    '    } else if (defKw) out += \'<span class="tk-kw">\' + defKw + "</span>" + ws + \'<span class="tk-def">\' + defName + "</span>";\n',
    '    else if (id) {\n',
    '      var isAttr = code.charAt(at - 1) === ".";   // obj.print is a method, not the builtin\n',
    '      if (!isAttr && PY_KEYWORDS.has(id)) out += \'<span class="tk-kw">\' + id + "</span>";\n',
    '      else if (!isAttr && PY_BUILTINS.has(id)) out += \'<span class="tk-bi">\' + id + "</span>";\n',
    '      else if (code.charAt(last) === "(") out += \'<span class="tk-fn">\' + id + "</span>";\n',
    '      else out += id;\n',
    '    } else out += \'<span class="tk-num">\' + m + "</span>";\n',
    '    return m;\n',
    '  });\n',
    '  return out + escHtml(code.slice(last));\n',
    '}\n',
    '\n',
    'function makeEditor(ta) {\n',
    '  var INDENT = "    ", MIN_ROWS = 5, MAX_ROWS = 24;\n',
    '  var OPEN_TO_CLOSE = { "(": ")", "[": "]", "{": "}" };\n',
    '  var CLOSERS = ")]}";\n',
    '  var leaving = false;   // true after Esc: the next Tab is allowed to leave the editor\n',
    '  var errorLine = 0;\n',
    '  var lineCount = 0, lastValue = null;\n',
    '\n',
    '  // ---- build the DOM: wrap > [gutter, body > [hl-layer(band, pre), textarea]]\n',
    '  function div(cls) { var d = document.createElement("div"); d.className = cls; return d; }\n',
    '  var wrap = div("ed"), gutter = div("ed-gutter"), gnums = div("ed-gnums");\n',
    '  var body = div("ed-body"), hl = div("ed-hl"), layer = div("ed-layer"), band = div("ed-band");\n',
    '  var pre = document.createElement("pre"); pre.className = "ed-pre ed-text";\n',
    '  gutter.setAttribute("aria-hidden", "true"); hl.setAttribute("aria-hidden", "true");\n',
    '  gutter.appendChild(gnums);\n',
    '  layer.appendChild(band); layer.appendChild(pre); hl.appendChild(layer);\n',
    '  ta.parentNode.insertBefore(wrap, ta);\n',
    '  body.appendChild(hl); body.appendChild(ta);\n',
    '  wrap.appendChild(gutter); wrap.appendChild(body);\n',
    '  ta.classList.add("ed-ta");\n',
    '  ta.setAttribute("wrap", "off");\n',
    '  ["autocapitalize", "autocomplete", "autocorrect"].forEach(function (a) { ta.setAttribute(a, "off"); });\n',
    '  ta.spellcheck = false;\n',
    '\n',
    '  // ---- rendering\n',
    '  function render() {\n',
    '    var v = ta.value;\n',
    '    if (v !== lastValue) {\n',
    '      lastValue = v;\n',
    '      // A trailing newline would collapse in the <pre>; a space keeps the last (empty) line the same height as in the textarea.\n',
    '      pre.innerHTML = highlightPython(v) + (v.slice(-1) === "\\n" ? " " : "");\n',
    '      var n = v.split("\\n").length;\n',
    '      if (n !== lineCount) { lineCount = n; buildGutter(n); }\n',
    '      grow(n);\n',
    '    }\n',
    '    syncScroll();\n',
    '  }\n',
    '  function buildGutter(n) {\n',
    '    var h = "";\n',
    '    for (var i = 1; i <= n; i++) h += "<div>" + i + "</div>";\n',
    '    gnums.innerHTML = h;\n',
    '    markError();\n',
    '  }\n',
    '  function lineHeight() { return parseFloat(getComputedStyle(ta).lineHeight) || 20; }\n',
    '  function padTop() { return parseFloat(getComputedStyle(ta).paddingTop) || 0; }\n',
    '  function grow(n) {   // auto-height: MIN_ROWS..MAX_ROWS lines, then the textarea scrolls\n',
    '    var rows = Math.max(MIN_ROWS, Math.min(MAX_ROWS, n));\n',
    '    var h = rows * lineHeight() + 2 * padTop();\n',
    '    body.style.height = h + "px";\n',
    '    if (ta.scrollWidth > ta.clientWidth) body.style.height = (h + ta.offsetHeight - ta.clientHeight) + "px";   // room for the horizontal scrollbar\n',
    '  }\n',
    '  function syncScroll() {\n',
    '    layer.style.transform = "translate(" + (-ta.scrollLeft) + "px," + (-ta.scrollTop) + "px)";\n',
    '    gnums.style.transform = "translateY(" + (-ta.scrollTop) + "px)";\n',
    '  }\n',
    '  function markError() {\n',
    '    var bad = gnums.querySelector(".ed-bad");\n',
    '    if (bad) bad.classList.remove("ed-bad");\n',
    '    if (errorLine >= 1 && errorLine <= lineCount) {\n',
    '      gnums.children[errorLine - 1].classList.add("ed-bad");\n',
    '      band.style.top = (padTop() + (errorLine - 1) * lineHeight()) + "px";\n',
    '      band.style.display = "block";\n',
    '    } else band.style.display = "none";\n',
    '  }\n',
    '\n',
    '  // ---- editing helpers. execCommand keeps native undo (Ctrl+Z) and fires "input" itself.\n',
    '  function replace(start, end, text) {\n',
    '    var old = ta.value, expected = old.slice(0, start) + text + old.slice(end);\n',
    '    if (expected === old) return;\n',
    '    ta.focus();   // execCommand edits only the focused element\n',
    '    ta.setSelectionRange(start, end);\n',
    '    try { if (text === "") document.execCommand("delete"); else document.execCommand("insertText", false, text); } catch (e) {}\n',
    '    if (ta.value !== expected) {   // execCommand unavailable or refused: edit directly (loses undo for this step)\n',
    '      ta.value = old;\n',
    '      ta.setRangeText(text, start, end, "end");\n',
    '      ta.dispatchEvent(new Event("input", { bubbles: true }));\n',
    '    }\n',
    '  }\n',
    '  function lineStart(pos) { return ta.value.lastIndexOf("\\n", pos - 1) + 1; }\n',
    '  function lineEnd(pos) { var i = ta.value.indexOf("\\n", pos); return i < 0 ? ta.value.length : i; }\n',
    "  // Whole lines touched by the selection (a selection ending at a line's very start does not include that line).\n",
    '  function selectedLines() {\n',
    '    var a = ta.selectionStart, b = ta.selectionEnd;\n',
    '    if (b > a && ta.value.charAt(b - 1) === "\\n") b--;\n',
    '    return { a: a, b: ta.selectionEnd, start: lineStart(a), end: lineEnd(b) };\n',
    '  }\n',
    '  // Replace the selected whole lines with fn(lines) and put the selection back, shifted by the\n',
    '  // change in the first line (startShift) and in total (endShift).\n',
    '  function rewriteLines(fn) {\n',
    '    var s = selectedLines(), lines = ta.value.slice(s.start, s.end).split("\\n");\n',
    '    var r = fn(lines);   // { lines, startShift, endShift }\n',
    '    replace(s.start, s.end, r.lines.join("\\n"));\n',
    '    var ns = Math.max(s.start, s.a + r.startShift);\n',
    '    ta.setSelectionRange(ns, Math.max(ns, s.b + r.endShift));\n',
    '  }\n',
    '  function indentLines() {\n',
    '    rewriteLines(function (lines) {\n',
    '      var n = 0;\n',
    '      var out = lines.map(function (l) { if (!l.trim()) return l; n++; return INDENT + l; });\n',
    '      return { lines: out, startShift: lines[0].trim() ? INDENT.length : 0, endShift: n * INDENT.length };\n',
    '    });\n',
    '  }\n',
    '  function outdentLines() {\n',
    '    rewriteLines(function (lines) {\n',
    '      var total = 0, first = 0;\n',
    '      var out = lines.map(function (l, i) {\n',
    '        var m = l.match(/^( {1,4}|\\t)/), k = m ? m[0].length : 0;\n',
    '        total += k; if (i === 0) first = k;\n',
    '        return l.slice(k);\n',
    '      });\n',
    '      return { lines: out, startShift: -first, endShift: -total };\n',
    '    });\n',
    '  }\n',
    '  function toggleComment() {\n',
    '    rewriteLines(function (lines) {\n',
    '      var real = lines.filter(function (l) { return l.trim(); });\n',
    '      if (!real.length) return { lines: lines, startShift: 0, endShift: 0 };\n',
    '      var allCommented = real.every(function (l) { return /^\\s*#/.test(l); });\n',
    '      var total = 0, first = 0;\n',
    '      var minIndent = Math.min.apply(null, real.map(function (l) { return l.match(/^\\s*/)[0].length; }));\n',
    '      var out = lines.map(function (l, i) {\n',
    '        var n = l;\n',
    '        if (l.trim()) n = allCommented ? l.replace(/^(\\s*)# ?/, "$1") : l.slice(0, minIndent) + "# " + l.slice(minIndent);\n',
    '        total += n.length - l.length; if (i === 0) first = n.length - l.length;\n',
    '        return n;\n',
    '      });\n',
    '      return { lines: out, startShift: first, endShift: total };\n',
    '    });\n',
    '  }\n',
    '\n',
    '  // ---- keyboard\n',
    '  function onEnter(e) {\n',
    '    var a = ta.selectionStart, v = ta.value;\n',
    '    var before = v.slice(lineStart(a), a);\n',
    '    var indent = before.match(/^[ \\t]*/)[0];\n',
    '    if (/:\\s*$/.test(before)) indent += INDENT;   // after "if x:" start the body indented\n',
    '    e.preventDefault();\n',
    '    replace(a, ta.selectionEnd, "\\n" + indent);\n',
    '  }\n',
    '  function onTab(e) {\n',
    '    e.preventDefault();\n',
    '    var a = ta.selectionStart, b = ta.selectionEnd, multi = ta.value.slice(a, b).indexOf("\\n") >= 0;\n',
    '    if (e.shiftKey) outdentLines();\n',
    '    else if (multi) indentLines();\n',
    '    else replace(a, b, INDENT);\n',
    '  }\n',
    '  function onBackspace(e) {\n',
    '    var a = ta.selectionStart, v = ta.value;\n',
    '    if (a !== ta.selectionEnd || a === 0) return;\n',
    '    var prev = v.charAt(a - 1), next = v.charAt(a);\n',
    '    if (OPEN_TO_CLOSE[prev] === next || ((prev === \'"\' || prev === "\'") && prev === next)) {   // empty pair: delete both\n',
    '      e.preventDefault(); replace(a - 1, a + 1, ""); return;\n',
    '    }\n',
    '    var before = v.slice(lineStart(a), a);\n',
    '    if (before.length > 1 && /^ +$/.test(before)) {   // inside leading spaces: back to the previous multiple of 4\n',
    '      var n = before.length % 4 || 4;\n',
    '      e.preventDefault(); replace(a - n, a, "");\n',
    '    }\n',
    '  }\n',
    '  function isWord(ch) { return /\\w/.test(ch); }\n',
    '  function onTypedChar(e) {   // auto-close brackets and quotes; returns true if handled\n',
    '    var k = e.key, a = ta.selectionStart, v = ta.value;\n',
    '    if (a !== ta.selectionEnd) return false;   // with a selection just let the character replace it\n',
    '    var prev = v.charAt(a - 1), next = v.charAt(a);\n',
    '    if (OPEN_TO_CLOSE[k]) {\n',
    '      if (next && !/\\s/.test(next) && CLOSERS.indexOf(next) < 0) return false;   // only auto-close before whitespace / closer / end\n',
    '      e.preventDefault(); replace(a, a, k + OPEN_TO_CLOSE[k]); ta.setSelectionRange(a + 1, a + 1); return true;\n',
    '    }\n',
    '    if (CLOSERS.indexOf(k) >= 0 && next === k) { e.preventDefault(); ta.setSelectionRange(a + 1, a + 1); return true; }   // type over\n',
    '    if (k === \'"\' || k === "\'") {\n',
    '      if (next === k) { e.preventDefault(); ta.setSelectionRange(a + 1, a + 1); return true; }   // type over\n',
    '      if (isWord(prev) || prev === k || isWord(next)) return false;   // don\'t, 3rd quote of """, or quote before a word\n',
    '      e.preventDefault(); replace(a, a, k + k); ta.setSelectionRange(a + 1, a + 1); return true;\n',
    '    }\n',
    '    return false;\n',
    '  }\n',
    '\n',
    '  ta.addEventListener("keydown", function (e) {\n',
    '    if (e.isComposing) return;\n',
    '    if (e.key === "Escape") { leaving = true; return; }                 // Esc, then Tab, leaves the editor\n',
    '    if (e.key === "Tab" && leaving) { leaving = false; return; }        // let the browser move focus\n',
    '    if (["Shift", "Control", "Alt", "Meta"].indexOf(e.key) < 0) leaving = false;\n',
    '    if (ta.readOnly) return;                                            // read-only (a VS Code part): Tab moves on, nothing edits\n',
    '    if ((e.ctrlKey || e.metaKey) && e.key === "/") { e.preventDefault(); toggleComment(); return; }\n',
    '    if (e.ctrlKey || e.metaKey || e.altKey) return;                     // Ctrl+Enter (run), Ctrl+Z etc. are not ours\n',
    '    if (e.key === "Enter") onEnter(e);\n',
    '    else if (e.key === "Tab") onTab(e);\n',
    '    else if (e.key === "Backspace") onBackspace(e);\n',
    '    else if (e.key.length === 1) onTypedChar(e);\n',
    '  });\n',
    '  ta.addEventListener("blur", function () { leaving = false; });\n',
    '  ta.addEventListener("input", function () { errorLine = 0; markError(); render(); });\n',
    '  ta.addEventListener("scroll", syncScroll);\n',
    '\n',
    '  render();\n',
    '  return {\n',
    '    refresh: function () { errorLine = 0; render(); markError(); },\n',
    '    layout: function () { grow(lineCount); syncScroll(); },\n',
    '    setErrorLine: function (n) { errorLine = n; markError(); },\n',
    '    clearError: function () { errorLine = 0; markError(); }\n',
    '  };\n',
    '}\n',
    '// ==== PYTHON EDITOR JS: end ====\n',
    '// ---- running code. The server keeps one program alive at a time, so the page has one runner; runner.box is the id of\n',
    '// the code box (a-<label> or s-<label>) whose terminal shows it. Moving to another card leaves the program running:\n',
    '// the top bar then says "Running in P1.2" with Stop (decided in step 2b).\n',
    'const editors = new Map();   // textarea id -> editor (makeEditor above)\n',
    'const QUIET_MS = 15000;      // no output for this long while running -> a gentle hint\n',
    'const runner = {box: null, seq: 0, runId: "", source: null, running: false, stderr: "", last: 0, quiet: null, hist: [], hpos: 0};\n',
    'const boxEls = id => { const term = byData(document, "term", id);\n',
    '  return {ta: $(id), term, out: term.querySelector(".out"), line: term.querySelector(".tline"), errl: byData(document, "errl", id)}; };\n',
    'const cardOfBox = id => "p" + id.slice(2).split("(")[0];\n',
    'const canRun = () => SERVED && conn.ok && !conn.stale;\n',
    'function updateRunButtons() {\n',
    '  const why = !SERVED ? "This preview can\'t run code. Start the page with cisc179.py." : canRun() ? "Run (Ctrl+Enter)" : "Not connected to the server";\n',
    '  document.querySelectorAll("[data-run]").forEach(b => { b.disabled = !canRun(); b.title = why; });\n',
    '  document.querySelectorAll("[data-stop]").forEach(b => { b.disabled = !(runner.running && runner.box === b.dataset.stop); });\n',
    '  document.querySelectorAll(".term .tline").forEach(l => { l.hidden = !(runner.running && l.closest(".term").dataset.term === runner.box); });\n',
    '  showRunBadge();\n',
    '}\n',
    'function showRunBadge() {\n',
    '  const key = runner.running && runner.box ? cardOfBox(runner.box) : null;\n',
    '  $("runBadge").classList.toggle("hide", !key || key === cur);\n',
    '  if (key) { $("runWhere").textContent = "▶ Running in P" + key.slice(1); $("runWhere").dataset.card = key; $("runWhere").title = "Go to the problem whose program is running"; }\n',
    '}\n',
    'function setRunStatus(id, text) { const s = byData(document, "runst", id); if (s) s.textContent = text; }\n',
    'function closeStream() { if (runner.source) { runner.source.close(); runner.source = null; } clearInterval(runner.quiet); }\n',
    'function put(el, text, cls) {   // consecutive text of the same kind shares one span\n',
    '  const last = el.out.lastElementChild;\n',
    '  if (last && last.className === cls) last.firstChild.appendData(text);\n',
    '  else { const s = document.createElement("span"); s.className = cls; s.appendChild(document.createTextNode(text)); el.out.appendChild(s); }\n',
    '  el.term.scrollTop = el.term.scrollHeight;\n',
    '}\n',
    '// The server rewrites the temp file\'s path to "your code"; the last such traceback line is the innermost frame in the student\'s code.\n',
    'function errorLineFrom(stderr) { const re = /File "your code", line (\\d+)/g; let m, n = 0; while ((m = re.exec(stderr)) !== null) n = parseInt(m[1], 10); return n; }\n',
    'function sizeLine(line) { line.style.width = Math.max(2, line.value.length + 1) + "ch"; }\n',
    'function run(id) {\n',
    '  if (!canRun()) return;\n',
    '  closeStream();   // the server stops the old program when the new one starts\n',
    '  if (runner.running && runner.box !== id) setRunStatus(runner.box, "Stopped: you ran another box");\n',
    '  const mine = ++runner.seq, el = boxEls(id);\n',
    '  Object.assign(runner, {box: id, running: true, stderr: "", last: Date.now(), runId: ""});\n',
    '  el.out.textContent = ""; el.line.value = ""; sizeLine(el.line);\n',
    '  el.term.classList.remove("hide"); el.errl.classList.add("hide");\n',
    '  if (editors.has(id)) editors.get(id).clearError();\n',
    '  setRunStatus(id, "Running…"); updateRunButtons(); el.line.focus({preventScroll: true});\n',
    '  api("api/run/start", {code: el.ta.value}).then(r => {\n',
    '    if (mine !== runner.seq) return;   // started again meanwhile\n',
    '    runner.runId = r.run_id;\n',
    '    const src = runner.source = new EventSource("api/run/stream?id=" + encodeURIComponent(r.run_id) + "&token=" + encodeURIComponent(TOKEN));\n',
    '    src.addEventListener("stdout", e => { runner.last = Date.now(); put(el, JSON.parse(e.data), ""); });\n',
    '    src.addEventListener("stderr", e => { runner.last = Date.now(); const t = JSON.parse(e.data); runner.stderr += t; put(el, t, "err"); });\n',
    '    src.addEventListener("exit", e => { if (mine === runner.seq) finishRun(id, JSON.parse(e.data)); });\n',
    '    src.onerror = () => {\n',
    '      if (mine !== runner.seq || !runner.running) return;\n',
    '      closeStream(); runner.running = false; conn.ok = false;\n',
    '      setRunStatus(id, "Lost the connection to the server. Is the terminal still open?"); showSaved();\n',
    '    };\n',
    '    runner.quiet = setInterval(() => {\n',
    '      if (runner.running && mine === runner.seq)\n',
    '        setRunStatus(id, Date.now() - runner.last > QUIET_MS ? "No output for a while. If your program is stuck, press Stop." : "Running…");\n',
    '    }, 1000);\n',
    '  }).catch(() => {\n',
    '    if (mine !== runner.seq) return;\n',
    '    runner.running = false; setRunStatus(id, "Couldn\'t start your code. Is the terminal still open?"); updateRunButtons();\n',
    '  });\n',
    '}\n',
    'function finishRun(id, r) {   // the exit event arrived\n',
    '  closeStream(); runner.running = false;\n',
    '  let msg = r.timed_out ? `Stopped after ${Math.round(r.seconds)} seconds (time limit; an infinite loop?)`\n',
    '    : r.output_cut ? "Stopped: too much output" : r.stopped ? "Stopped" : `Finished in ${r.seconds.toFixed(2)} s`;\n',
    '  if (r.hint) msg += ". " + r.hint;\n',
    '  setRunStatus(id, msg); updateRunButtons();\n',
    '  const n = errorLineFrom(runner.stderr), el = boxEls(id);\n',
    '  if (n) { if (editors.has(id)) editors.get(id).setErrorLine(n); el.errl.textContent = "Error on line " + n; el.errl.classList.remove("hide"); }\n',
    '}\n',
    'function stopRun() { if (runner.running && runner.runId) api("api/run/stop", {id: runner.runId}).catch(() => {}); }\n',
    'function sendLine(line) {\n',
    '  const el = boxEls(runner.box), text = line.value;\n',
    '  line.value = ""; sizeLine(line); put(el, text + "\\n", "echo");\n',
    '  if (text) runner.hist.push(text);\n',
    '  runner.hpos = runner.hist.length;\n',
    '  if (runner.runId) api("api/run/input", {id: runner.runId, text}).catch(() => {});   // if it already ended, the exit event says so\n',
    '}\n',
    'document.addEventListener("input", e => { if (e.target.classList && e.target.classList.contains("tline")) sizeLine(e.target); });\n',
    'document.addEventListener("keydown", e => {\n',
    '  const t = e.target;\n',
    '  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {   // Ctrl+Enter runs the box you\'re in\n',
    '    const box = t.closest && t.closest(".blk"), b = box && box.querySelector("[data-run]");\n',
    '    if (b) { e.preventDefault(); run(b.dataset.run); }\n',
    '    return;\n',
    '  }\n',
    '  if (!t.classList || !t.classList.contains("tline") || e.isComposing) return;\n',
    '  const h = runner.hist;\n',
    '  if (e.key === "Enter") { e.preventDefault(); sendLine(t); }\n',
    '  else if (e.key === "ArrowUp" && runner.hpos > 0) { e.preventDefault(); t.value = h[--runner.hpos]; sizeLine(t); }\n',
    '  else if (e.key === "ArrowDown" && runner.hpos < h.length) { e.preventDefault(); runner.hpos++; t.value = runner.hpos < h.length ? h[runner.hpos] : ""; sizeLine(t); }\n',
    '  else if (e.ctrlKey && (e.key === "c" || e.key === "C") && t.selectionStart === t.selectionEnd) { e.preventDefault(); put(boxEls(runner.box), "^C\\n", "dim"); stopRun(); }\n',
    '  else if (e.ctrlKey && (e.key === "d" || e.key === "D") && t.value === "") {\n',
    '    e.preventDefault(); put(boxEls(runner.box), "^D\\n", "dim");\n',
    '    if (runner.runId) api("api/run/input", {id: runner.runId, eof: true}).catch(() => {});\n',
    '  }\n',
    '});\n',
    'document.addEventListener("mouseup", e => {   // clicking the terminal focuses its input line, unless the student is selecting text\n',
    '  const term = e.target.closest && e.target.closest(".term");\n',
    '  if (term && runner.running && term.dataset.term === runner.box && String(getSelection()) === "") term.querySelector(".tline").focus();\n',
    '});\n',
    '$("runStopAll").onclick = stopRun;\n',
    '$("saved").onclick = () => drawer(true, "file");\n',
    '\n',
    '// ---- VS Code parts (step 2c). The server makes <lab folder>/<lab>/p8_2b.py for label 8.2(b) and opens it in VS Code;\n',
    '// the page only ever sends a label. While a part is linked (st.parts[l].vs !== false) its editor is read-only and shows\n',
    '// the file: the page asks for the file when it gets focus, on arriving at the card, and every 3 s while the part is open\n',
    '// on screen. A change becomes the part\'s attempt and autosaves, with "vscode": true in the answers file.\n',
    'const VS_POLL_MS = 3000;\n',
    "let vsFiles = {};          // label -> the file's path (from the server; changes with Change folder)\n",
    'const vsInfo = {};         // label -> {exists, mtime, checked, msg: {text, bad, recreate, force}}\n',
    'const vsName = x => (vsFiles[x.label] || "").split(/[\\\\/]/).pop() || "the file";\n',
    'const vsLinked = x => x.type === "vscode" && ps(x.label).vs !== false;\n',
    'function vsUpdate(x) {\n',
    '  const bar = byData(document, "vs", x.label); if (!bar) return;\n',
    '  const s = ps(x.label), info = vsInfo[x.label] || {}, on = s.vs !== false, ta = $("a-" + x.label);\n',
    '  ta.readOnly = on;\n',
    '  bar.querySelector(".vs-path").textContent = vsFiles[x.label] || "";\n',
    '  bar.querySelector("[data-vscopy]").classList.toggle("hide", !vsFiles[x.label]);\n',
    '  bar.querySelector("[data-vsopen]").disabled = !(SERVED && conn.ok && conn.loaded && !conn.stale);\n',
    '  bar.querySelector("[data-vsunlink]").classList.toggle("hide", !on);\n',
    '  bar.querySelector(".vs-sync").textContent = !on ? "Writing here in the page. Open in VS Code links the file again."\n',
    '    : info.exists && info.mtime ? "Last synced " + clock(new Date(info.mtime)) : "";\n',
    '  let m = info.msg;\n',
    '  if (!m && !SERVED) m = {text: "This preview can\'t open VS Code. Start the page with cisc179.py."};\n',
    '  else if (!m && on && info.checked && !info.exists)\n',
    "    m = s.vs === true ? {text: `${vsName(x)} isn't in your lab folder any more. The page kept your last synced code.`, bad: true, recreate: true}\n",
    '      : {text: `Click Open in VS Code: it makes ${vsName(x)} and opens it. Each time you save there (Ctrl+S), your code shows up here.`};\n',
    '  const msg = bar.querySelector(".vs-msg");\n',
    '  msg.classList.toggle("hide", !m); msg.classList.toggle("bad", !!(m && m.bad));\n',
    '  msg.innerHTML = m ? esc(m.text) + (m.recreate ? `<button type="button" class="btn small" data-vsrecreate="${esc(x.label)}">Recreate file</button>` : "")\n',
    '    + (m.force ? `<button type="button" class="btn small pri" data-vsforce="${esc(x.label)}">Use the file\'s code</button>` : "") : "";\n',
    '}\n',
    "// The file's state from the server; a change in a linked part's file becomes its attempt (and saves).\n",
    'function vsTake(x, f) {\n',
    '  const s = ps(x.label), info = vsInfo[x.label] = Object.assign(vsInfo[x.label] || {}, {exists: f.exists, mtime: f.mtime, checked: true});\n',
    '  if (f.path) vsFiles[x.label] = f.path;\n',
    '  if (f.exists && info.msg && info.msg.recreate) info.msg = null;\n',
    '  if (f.exists && s.vs !== false) {\n',
    '    let changed = s.vs !== true;\n',
    '    s.vs = true;\n',
    '    if (f.text !== attemptText(x)) {\n',
    '      s.a = f.text; changed = true;\n',
    '      const ta = $("a-" + x.label); ta.value = f.text;\n',
    '      if (editors.has(ta.id)) { editors.get(ta.id).refresh(); editors.get(ta.id).layout(); }\n',
    '    }\n',
    '    if (changed) { save(); refresh(); }\n',
    '  }\n',
    '  vsUpdate(x);\n',
    '}\n',
    "// Ask the server for these parts' files. Syncs run one after another, so an older answer never lands last.\n",
    'let vsChain = Promise.resolve();\n',
    'function vsSync(parts) {\n',
    '  if (!SERVED || !conn.loaded || conn.stale || !parts.length) return Promise.resolve();\n',
    '  vsChain = vsChain.then(async () => {\n',
    '    for (const x of parts) {\n',
    '      try { const f = await api("api/vscode/file", {label: x.label}); if (vsLinked(x)) vsTake(x, f); } catch (e) {}\n',
    '    }\n',
    '  });\n',
    '  return vsChain;\n',
    '}\n',
    'function vsOnScreen() {   // linked VS Code parts on the current card whose part is open\n',
    '  const p = probs.find(p => "p" + p.id === cur); if (!p) return [];\n',
    '  return p.parts.filter(x => vsLinked(x) && !byData($("sets"), "label", x.label).classList.contains("closed"));\n',
    '}\n',
    'addEventListener("focus", () => vsSync(vsOnScreen()));\n',
    'async function vsOpen(x, force) {\n',
    '  const s = ps(x.label), info = vsInfo[x.label] = vsInfo[x.label] || {};\n',
    "  if (s.vs === false && !force) {   // linking again: the file's code would replace what was written in the page\n",
    '    try {\n',
    '      const f = await api("api/vscode/file", {label: x.label});\n',
    '      if (f.exists && f.text.trim() !== attemptText(x).trim()) {\n',
    "        info.msg = {text: `${vsName(x)} has different code from what's written here. Linking shows the file's code here instead.`, force: true};\n",
    '        vsUpdate(x); return;\n',
    '      }\n',
    '    } catch (e) {}\n',
    '  }\n',
    '  info.msg = {text: "Opening VS Code…"}; vsUpdate(x);\n',
    '  try {\n',
    '    const r = await api("api/vscode/open", {label: x.label, text: attemptText(x)});\n',
    '    s.vs = true;\n',
    "    info.msg = r.opened ? null : {text: `VS Code didn't open by itself. Open this file in VS Code yourself: in VS Code choose File > Open File…, and paste the path (Copy path copies it).`, bad: true};\n",
    '    vsTake(x, r); save(); refresh();\n',
    '    if (r.opened) toast(`${r.created ? "Made" : "Opened"} ${vsName(x)} in VS Code. Save there (Ctrl+S) and it shows up here.`);\n',
    '  } catch (e) {\n',
    '    info.msg = {text: "Couldn\'t open the file: " + e.message, bad: true}; vsUpdate(x);\n',
    '  }\n',
    '}\n',
    'function vsUnlink(x) {\n',
    '  const s = ps(x.label); s.vs = false; s.a = attemptText(x);\n',
    '  if (vsInfo[x.label]) vsInfo[x.label].msg = null;\n',
    '  vsUpdate(x); save(); refresh();\n',
    '  $("a-" + x.label).focus();\n',
    '  toast(`You can type here now. ${vsName(x)} stays in your lab folder.`);\n',
    '}\n',
    'function vsCopy(x) {\n',
    '  const path = vsFiles[x.label] || "";\n',
    '  navigator.clipboard.writeText(path).then(() => toast("Copied: " + path), () => toast("Select the path and copy it: " + path));\n',
    '}\n',
    '\n',
    "// ---- Change folder: a native folder window (the server's tkinter), or a pasted path if this Python has no tkinter.\n",
    "// The answers file and the lab's code folder move there, and the choice is remembered.\n",
    'function folderMsg(box, text, bad) { const m = box.querySelector(".sv-msg"); m.textContent = text; m.classList.toggle("bad", !!bad); m.classList.toggle("hide", !text); }\n',
    'async function changeFolder(box, act) {\n',
    '  const move = box.querySelector(".sv-move"), input = box.querySelector(".sv-in");\n',
    '  if (act === "movecancel") { move.classList.add("hide"); folderMsg(box, ""); return; }\n',
    '  const body = act === "move" ? {path: input.value} : {pick: true};\n',
    '  if (act === "move" && !input.value.trim()) { folderMsg(box, "Paste a folder\'s path first.", true); return; }\n',
    '  await write();   // the file that moves is up to date\n',
    '  folderMsg(box, act === "move" ? "Moving…" : "A folder window opened (it may be behind this window). Choose the folder for this lab\'s files.");\n',
    '  let r;\n',
    '  try { r = await api("api/change-folder", body); }\n',
    '  catch (e) { folderMsg(box, e.message, true); return; }\n',
    '  if (r.cancelled) { folderMsg(box, ""); return; }\n',
    '  if (r.no_dialog) { move.classList.remove("hide"); folderMsg(box, "This computer can\'t show a folder window here, so paste the folder\'s path instead."); input.focus(); return; }\n',
    '  move.classList.add("hide"); input.value = "";\n',
    '  conn.path = r.answers_path; conn.folder = r.folder; vsFiles = r.files || {};\n',
    '  showSaved(); write();\n',
    '  folderMsg(box, (r.moved.length ? `Moved ${r.moved.join(" and ")} to ${r.folder}.` : `This lab\'s files now go in ${r.folder}.`)\n',
    '    + " New labs will use this folder too." + (r.moved.includes(LAB) ? " A file open in VS Code moved too: click Open in VS Code again to open it from here." : "")\n',
    '    + (r.warning ? " " + r.warning : ""), !!r.warning);\n',
    '}\n',
    '\n',
    '// ---- Ready to submit and Open folder\n',
    'function note(msg, bad) { const n = $("readyNote"); n.textContent = msg; n.classList.toggle("why", !!bad); n.classList.add("ready"); n.classList.remove("hide"); }\n',
    'async function submit() {\n',
    '  if (cur !== "finish") { history.pushState(null, "", "#finish"); show("finish", true); }\n',
    '  if (!SERVED) { note("This preview can\'t make the file to upload. Start the page with cisc179.py.", true); return; }\n',
    '  note("Saving…");\n',
    '  await vsSync(allParts.filter(x => x.type === "vscode" && ps(x.label).vs !== false));   // the latest saves in VS Code\n',
    '  if (!await write()) {\n',
    '    note(`Your answers couldn\'t be saved just now (${conn.error || "the terminal seems to be closed"}). Fix that, then click Ready to submit again.`, true);\n',
    '    return;\n',
    '  }\n',
    '  const t = tally(), name = conn.path.split(/[\\\\/]/).pop();\n',
    '  let msg = `Saved at ${clock(conn.savedAt)}. Score so far: ${t.points}/${t.total} points`\n',
    '    + (t.missing.length ? `; sets still missing: ${t.missing.map(n => "Set " + n).join(", ")}.` : "; every set is complete.");\n',
    '  try { await api("api/open-folder", {}); msg += ` The folder is open with ${name} selected: upload that file to Canvas.`; }\n',
    '  catch (e) { msg += ` Upload this file to Canvas: ${conn.path}`; }\n',
    '  note(msg);\n',
    '}\n',
    'function openFolder() {\n',
    '  api("api/open-folder", {}).then(() => toast("Opened the folder with your answers file."))\n',
    '    .catch(() => toast("Couldn\'t open the folder. Your file is at " + conn.path));\n',
    '}\n',
    '$("download").onclick = submit;\n',
    '$("reset").onclick = () => $("resetAsk").classList.add("show");\n',
    '$("resetNo").onclick = () => $("resetAsk").classList.remove("show");\n',
    '$("resetYes").onclick = () => { st = fresh(); otherParts = {}; render(); show("start", false); write(); $("resetAsk").classList.remove("show"); toast("All answers cleared."); };\n',
    '\n',
    'history.scrollRestoration = "manual";\n',
    'start();\n',
    '}\n',
    '</script>\n',
    '</body>\n',
    '</html>\n',
])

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
