# Agoda Hotel Data Extraction Automation

Automated tool that looks up hotels on [Agoda](https://www.agoda.com), identifies the correct listing for each one, and extracts structured data (hotel name, address, latitude, longitude, and Agoda Hotel ID) directly into Excel — replacing a manual, one-hotel-at-a-time lookup process.

Built with **Python** and **Playwright**, with a **Tkinter GUI** for non-technical users and a **PyInstaller** build pipeline that packages everything (including the browser) into a single standalone Windows application.

---

## Table of Contents

- [The Problem](#the-problem)
- [What This Tool Does](#what-this-tool-does)
- [How Hotel Matching Works](#how-hotel-matching-works)
- [Architecture](#architecture)
- [Project Structure](#project-structure)
- [Getting Started](#getting-started)
- [Using the GUI](#using-the-gui)
- [Building a Standalone .exe](#building-a-standalone-exe)
- [Input / Output Format](#input--output-format)
- [Design Decisions Worth Knowing](#design-decisions-worth-knowing)
- [Limitations](#limitations)
- [Disclaimer](#disclaimer)

---

## The Problem

In hotel data enrichment work, it's common to receive spreadsheets containing hundreds or thousands of hotel names with little else — no IDs, no coordinates, no standardized addresses. To make that data usable, each hotel has to be:

1. Searched for on a booking platform (in this case, Agoda).
2. Matched to the correct listing — non-trivial when hotel names repeat across chains, cities, or even countries.
3. Read for its address, coordinates, and platform-specific ID.
4. Copied back into the spreadsheet.

Done manually, this is slow, error-prone, and almost entirely repetitive — the kind of work that doesn't require judgment so much as it requires patience. This project automates that entire loop.

## What This Tool Does

Given an Excel file with `HotelName`, `City`, and `Country` columns, the tool:

1. Opens Agoda and searches using the hotel name.
2. Walks through the search flow (autosuggest → listing page) to find the listing that actually matches.
3. If Agoda's own search can't produce a confident match, falls back to a Google search scoped to Agoda results.
4. Opens the matched hotel's page and extracts:
   - Agoda Hotel Name (as listed)
   - Address
   - Latitude / Longitude
   - Agoda Hotel ID
   - The Agoda URL itself
5. Writes the result back to an output Excel file — **one row at a time, after every hotel**, so partial progress is never lost even if the run is stopped or crashes.

A GUI wraps this with file pickers, a row-range selector, a live progress table, and Start/Stop controls, so it can be operated without touching any code.

## How Hotel Matching Works

The hardest part of this problem isn't the scraping — it's correctly identifying *which* hotel a vague text name actually refers to. The matching logic is staged on purpose, in order of how a person would actually search:

```
1. SEARCH BY NAME ONLY
   Query Agoda's search box with just the hotel name — no city, no country.

2. MATCH THE AUTOSUGGEST DROPDOWN BY NAME
   Score every suggestion against the input name using fuzzy string
   matching (RapidFuzz's WRatio). Click the best match. This usually
   lands on a listing/results page rather than the hotel directly.

3. ON THE LISTING PAGE, MATCH BY NAME FIRST
   Score every hotel card on the results page against the input name.
   If exactly one card is a clear match, select it — city and country
   are never consulted for this case.

4. DISAMBIGUATE BY CITY + COUNTRY, ONLY ON A NAME TIE
   If multiple cards share essentially the same hotel name (a chain
   with several branches, or two unrelated hotels with near-identical
   names), THIS is where city and country are used — strictly as a
   tie-breaker among the tied candidates, not as part of the initial
   search or scoring.

5. GOOGLE FALLBACK
   If Agoda's own search/listing flow can't produce a confident match
   at all, search Google for "<hotel name> <city> <country> agoda" and
   take the first genuine agoda.com result that passes the same
   confidence checks.
```

This mirrors how a person actually disambiguates a hotel — by name first, and only by location when the name alone is ambiguous. Confidence is enforced at two points: a minimum fuzzy-match score (`MIN_ACCEPT_SCORE`) before any candidate is accepted at all, and a stricter same-name clustering threshold (`SAME_NAME_CLUSTER_SCORE`) used only to decide whether city/country disambiguation is even necessary. If nothing clears the relevant threshold, the row is marked `FAIL` rather than guessed at.

## Architecture

```
Excel input (HotelName, City, Country)
        │
        ▼
┌─────────────────────────┐
│   agoda_scraper_core.py │   Playwright-driven scraping engine
│   - search/match logic  │   (headless or visible browser)
│   - HTML field extraction│
│   - Excel I/O            │
└───────────┬─────────────┘
            │ callbacks: on_status / on_row_done / on_log
            ▼
┌─────────────────────────┐
│      gui_app.py         │   Tkinter front-end
│   - file pickers        │   runs the scraper on a background
│   - row range, Start/Stop│  thread so the UI never freezes
│   - live progress table │
└───────────┬─────────────┘
            │
            ▼
┌─────────────────────────┐
│       main.py           │   Entry point; also what PyInstaller
│   (+ PLAYWRIGHT_BROWSERS │  packages into the .exe. Points
│    _PATH shim for .exe) │   Playwright at the bundled browser
└─────────────────────────┘   when running as a frozen build.
            │
            ▼
   Excel output (saved after every row)
```

The scraping engine has no GUI dependency — it's a plain importable module driven through `run_scrape()`, which takes a row range, a stop-flag callable, and three callbacks (`on_status`, `on_row_done`, `on_log`). The GUI is just one consumer of that interface; a CLI script or a scheduled job could drive the same engine without any changes.

## Project Structure

| File | Responsibility |
|---|---|
| `agoda_scraper_core.py` | Core scraping engine: Agoda search, listing-page matching, city/country disambiguation, Google fallback, field extraction (regex + JSON-LD parsing), CAPTCHA detection/wait, and Excel I/O. No UI code. |
| `gui_app.py` | Tkinter front-end. Threading, live progress table, Start/Stop control, log panel. |
| `main.py` | Application entry point. Also configures the bundled-browser path when running as a packaged executable. |
| `requirements.txt` | Python dependencies. |
| `build.bat` | One-shot Windows build script: creates a venv, installs dependencies, downloads the Playwright Chromium browser, bundles it, and runs PyInstaller. |

## Getting Started

Requires Python 3.10+.

```bash
git clone <this-repo-url>
cd <repo-folder>
pip install -r requirements.txt
python -m playwright install chromium
python main.py
```

This opens the GUI directly — no further configuration required.

## Using the GUI

1. **Browse** to select an input Excel file (must contain `HotelName`, `City`, `Country` columns).
2. Choose or confirm the output file path (auto-suggested next to the input).
3. Set **Start row** / **End row** — 1-based, matching spreadsheet data rows (row 1 = first hotel after the header).
4. Optionally enable **headless** mode to hide the browser window. Leave it visible if you may need to solve a CAPTCHA manually.
5. Click **Start**. Each row shows `PENDING` until it resolves to `SUCCESS`, `PARTIAL` (some fields missing), or `FAIL`.
6. The output file is written to disk after **every single row** — stopping or crashing mid-run never loses completed work.
7. Click **Stop** at any point. The hotel currently in progress is allowed to finish before the run halts, so the browser is never left in a half-clicked state.

## Building a Standalone .exe

The GUI can be packaged into a single distributable folder that runs on a Windows machine with **no Python installation at all**.

```bash
build.bat
```

This script:
1. Creates an isolated virtual environment.
2. Installs all dependencies.
3. Downloads the Playwright Chromium browser.
4. Bundles that browser **inside** the packaged app folder — this is the part that makes the executable self-contained. Playwright normally expects its browser in a per-user cache directory that won't exist on a machine that's never had Python or Playwright installed; `main.py` redirects `PLAYWRIGHT_BROWSERS_PATH` to the bundled copy at runtime when running as a frozen build.
5. Runs PyInstaller to produce the final app at `dist\AgodaScraper\AgodaScraper.exe`.

**Copy the entire `dist\AgodaScraper` folder**, not just the `.exe` — it includes the Python runtime, dependencies, and the bundled browser, and won't run without them. Expect several hundred MB; that size comes from bundling a full Chromium browser, which is unavoidable since Playwright needs a real browser to drive Agoda's pages.

## Input / Output Format

**Input** (`.xlsx`), required columns:

| HotelName | City | Country |
|---|---|---|

**Output** (`.xlsx`), written automatically:

| HotelName | City | Country | AgodaURL | AgodaHotelID | AgodaHotelName | Address | Latitude | Longitude | Status | ErrorMessage |
|---|---|---|---|---|---|---|---|---|---|---|

`Status` is one of `SUCCESS`, `PARTIAL` (matched, but one or more fields couldn't be extracted), or `FAIL` (no confident match found via either Agoda or the Google fallback). `ErrorMessage` is populated for `PARTIAL`/`FAIL` rows for debugging.

## Design Decisions Worth Knowing

- **Best-effort over silence, but never a guess past the confidence floor.** A row that can't be confidently matched is marked `FAIL` rather than populated with a low-confidence guess — a wrong answer is worse than an honest "not found."
- **Save-after-every-row, not save-at-the-end.** The output file is written to disk after each hotel, not batched at the end of the run. A long run that's interrupted (browser crash, network blip, manual stop) still leaves a complete, valid output file for everything processed so far.
- **Stop is cooperative, not preemptive.** The stop flag is checked between hotels, not mid-action, so the browser never gets killed in the middle of a click or page load.
- **CAPTCHA handling is a pause, not a bypass.** If Agoda or Google presents a CAPTCHA, the script detects it and waits (polling) for it to be cleared — by a human, if the browser window is visible — rather than attempting to circumvent it programmatically.
- **The matching logic is decoupled from the UI.** `agoda_scraper_core.py` has no Tkinter import and no knowledge that a GUI exists; it communicates purely through callbacks. This makes it straightforward to drive from a script, a scheduled task, or a different front-end entirely.

## Limitations

- Depends on Agoda's and Google's current page structure (CSS selectors). Site redesigns may require selector updates.
- Not designed to defeat anti-automation measures — CAPTCHAs are waited out, not bypassed, and the tool is not intended for high-volume/aggressive scraping that would trigger them in the first place.
- Matching quality depends on how clean the input hotel names are; extremely abbreviated or misspelled names lower match confidence the same way they would for a human searcher.

## Disclaimer

This project was built for internal data-entry automation on data the team was already manually collecting from Agoda. It is shared here as a portfolio piece demonstrating the automation approach and matching logic. Use of this tool against any website should comply with that site's Terms of Service and applicable laws; the author is not responsible for misuse.

---

*Built with Python, Playwright, and a fair amount of AI-assisted development — the workflow design, matching logic, and debugging were done by hand; AI tools were used to accelerate writing and refining code.*
