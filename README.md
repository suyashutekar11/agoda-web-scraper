# Agoda Hotel Data Scraper - GUI + Standalone EXE

## What's in this folder

| File | Purpose |
|---|---|
| `agoda_scraper_core.py` | The scraping engine (Agoda name-first search, listing-page matching, city/country tie-break, Google fallback). Logic is unchanged from the working script. |
| `gui_app.py` | Tkinter front-end: file pickers, row range, Start/Stop, live progress table, log. |
| `main.py` | Entry point. This is what you run, and what PyInstaller packages into the .exe. |
| `requirements.txt` | Python packages needed to run or build. |
| `build.bat` | One-click Windows build script that produces the standalone .exe. |

## 1. Running it normally (with Python installed)

On a machine that already has Python 3.10+:

```
pip install -r requirements.txt
python -m playwright install chromium
python main.py
```

This opens the GUI. No further setup needed.

## 2. Building a standalone .exe (for machines with NO Python installed)

Run this once, on your own Windows PC (the one that DOES have Python):

```
build.bat
```

This script will:
1. Create a virtual environment.
2. Install all required Python packages.
3. Download the Playwright Chromium browser.
4. Bundle that browser INSIDE the packaged app folder (this is the part
   that lets the .exe run on a machine with no Python and no Playwright
   install at all - normally Playwright expects to find its browser in
   a per-user cache folder that won't exist on a fresh machine).
5. Run PyInstaller to produce the final app.

When it finishes, your app is at:

```
dist\AgodaScraper\AgodaScraper.exe
```

### IMPORTANT: copy the whole folder, not just the .exe

`dist\AgodaScraper\` contains the .exe plus all its supporting files
(Python runtime, libraries, and the bundled Chromium browser). Copy the
**entire `AgodaScraper` folder** to the target machine (USB drive, zip
file, shared folder - whatever you use). Copying only the `.exe` file by
itself will not work.

The folder will be fairly large (several hundred MB) because it includes
a full Chromium browser. That is expected and unavoidable - Playwright
needs a real browser to drive Agoda's site.

### Running on the target machine

On the machine with no Python:
1. Copy the `AgodaScraper` folder there.
2. Double-click `AgodaScraper.exe` inside that folder.
3. No installation, no Python, no pip needed.

## 3. Using the app

1. **Browse...** to select your input Excel file (must have `HotelName`,
   `City`, `Country` columns).
2. The output file path is auto-filled next to it (you can change it).
3. Enter a **Start row** and **End row** (1-based, matching your Excel
   data rows - row 1 is the first hotel row after the header).
4. Optionally tick **headless** to hide the browser window (leave this
   unticked if you may need to solve a CAPTCHA manually).
5. Click **Start**. The progress table fills in row by row, each row
   showing PENDING until it completes, then SUCCESS / PARTIAL / FAIL.
6. The output Excel file is saved to disk after every single row, so you
   always have a complete, up-to-date file even if you stop partway.
7. Click **Stop** at any time. The current hotel finishes first (so the
   browser is never left mid-click), then the run stops cleanly.

## Troubleshooting

**Build fails with "Playwright browser cache not found"**
Run `python -m playwright install chromium` manually in the same virtual
environment, then re-run `build.bat`.

**The .exe opens then closes immediately on the target machine**
Run it from a command prompt instead of double-clicking, so you can see
the error message: open `cmd`, `cd` into the `AgodaScraper` folder, then
run `AgodaScraper.exe` and read the output.

**Antivirus flags the .exe**
This is common and expected for PyInstaller-built executables that
launch a browser; it is a false positive. Add an exception for the
`AgodaScraper` folder if your antivirus blocks it.

**A CAPTCHA appears during a run**
If headless mode is off, a visible browser window appears - solve the
CAPTCHA there manually. The app detects when it's cleared and continues
on its own; you don't need to do anything in the GUI itself.
