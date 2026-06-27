"""
Core Agoda hotel-data scraping engine.
Name-first Agoda search -> listing page name match -> city/country
disambiguation only on a name tie -> Google fallback if Agoda fails.
Designed to be driven by gui_app.py via run_scrape().
"""

import re
import json
import logging

import pandas as pd
from rapidfuzz import fuzz
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeoutError


MAX_ITEMS_TO_SCAN = 30
NAV_TIMEOUT_MS = 60_000
RETRIES_PER_HOTEL = 1
CAPTCHA_POLL_SECONDS = 5
CAPTCHA_MAX_WAIT_SECONDS = 600
MIN_ACCEPT_SCORE = 60
SAME_NAME_CLUSTER_SCORE = 90

OUTPUT_COLUMNS = [
    "HotelName", "City", "Country",
    "AgodaURL", "AgodaHotelID", "AgodaHotelName",
    "Address", "Latitude", "Longitude",
    "Status", "ErrorMessage",
]

log = logging.getLogger("agoda_scraper")


def clean_text(s):
    """Collapse whitespace and strip a string; returns '' for falsy input."""
    if not s:
        return ""
    return re.sub(r"\s+", " ", s).strip()


def clean_city_fragment(s):
    """Trim a city string down to its first comma/dash-separated segment."""
    if not s:
        return ""
    s = s.strip()
    for sep in [" - ", ","]:
        if sep in s:
            s = s.split(sep)[0].strip()
    s = re.sub(r"\s+(Area|Region|Metro)$", "", s, flags=re.I).strip()
    return s


def normalize_url(href, base="https://www.agoda.com"):
    """Turn a relative Agoda href into an absolute URL."""
    if not href:
        return ""
    if href.startswith("http"):
        return href
    return base + href


def first_matching_locator(page_or_el, selectors, timeout=5000):
    """Try each selector in order and return the first one that attaches."""
    for sel in selectors:
        loc = page_or_el.locator(sel)
        try:
            loc.first.wait_for(state="attached", timeout=timeout)
            if loc.count() > 0:
                return loc, sel
        except PWTimeoutError:
            continue
    return None, None


def robust_click(page, locator, description="element"):
    """Click a locator reliably, retrying and falling back to a JS-dispatched click if needed."""
    url_before = page.url

    try:
        locator.click(force=True, timeout=8000)
    except Exception as e:
        log.warning("Normal click on %s raised %s; will retry.", description, e)

    page.wait_for_timeout(1500)
    if page.url != url_before:
        return True

    try:
        locator.click(force=True, timeout=8000)
        page.wait_for_timeout(1500)
    except Exception as e:
        log.info("Retry click on %s raised %s.", description, e)

    if page.url != url_before:
        return True

    try:
        locator.evaluate(
            "el => el.dispatchEvent(new MouseEvent('click', {bubbles: true}))",
            timeout=3000,
        )
        page.wait_for_timeout(1500)
    except Exception as e:
        log.info("JS-dispatched click on %s skipped/failed (%s).", description, e)

    return page.url != url_before


def dismiss_date_picker_if_present(page):
    """Detect and close Agoda's auto-opening date-picker overlay if present."""
    calendar_selectors = [
        "[data-selenium='checkin-checkout-calendar']",
        "[class*='Calendar']",
        "div:has-text('Overnight Stays') + div [class*='calendar']",
        "text=Calendar",
    ]
    calendar, _ = first_matching_locator(page, calendar_selectors, timeout=2000)
    if calendar is None:
        return False

    log.info("Date-picker calendar detected - attempting to dismiss it.")

    try:
        page.keyboard.press("Escape")
        page.wait_for_timeout(800)
    except Exception:
        pass

    calendar, _ = first_matching_locator(page, calendar_selectors, timeout=1200)
    if calendar is None:
        return True

    search_box_selectors = [
        "input[data-selenium='textInput']",
        "input[id='textInput']",
        "input[placeholder*='Search']",
    ]
    search_box, _ = first_matching_locator(page, search_box_selectors, timeout=1500)
    if search_box is not None:
        try:
            search_box.first.click(timeout=2000)
            page.wait_for_timeout(800)
            page.keyboard.press("Escape")
            page.wait_for_timeout(500)
        except Exception:
            pass

    calendar, _ = first_matching_locator(page, calendar_selectors, timeout=1200)
    if calendar is None:
        return True

    close_selectors = [
        "button[aria-label='Close']",
        "button[data-selenium='close']",
        "[class*='close-button']",
    ]
    close_btn, _ = first_matching_locator(page, close_selectors, timeout=1200)
    if close_btn is not None:
        try:
            close_btn.first.click(force=True, timeout=3000)
            page.wait_for_timeout(800)
        except Exception:
            pass

    calendar, _ = first_matching_locator(page, calendar_selectors, timeout=1200)
    if calendar is None:
        return True

    try:
        page.mouse.click(20, 20)
        page.wait_for_timeout(800)
    except Exception:
        pass

    calendar, _ = first_matching_locator(page, calendar_selectors, timeout=1000)
    if calendar is None:
        return True

    log.info("Calendar still present after dismiss attempts; continuing anyway.")
    return False


def is_captcha_present(page):
    """Detect a visible CAPTCHA / human-verification challenge on the page."""
    indicators = [
        "iframe[src*='recaptcha']",
        "iframe[title*='recaptcha' i]",
        "iframe[src*='hcaptcha']",
        "div.g-recaptcha",
        "#challenge-running",
        "#cf-challenge-running",
    ]
    for sel in indicators:
        try:
            loc = page.locator(sel)
            count = loc.count()
            for i in range(min(count, 3)):
                if loc.nth(i).is_visible():
                    return True
        except Exception:
            continue
    return False


def wait_out_captcha_if_present(page, context_label="", on_status=None):
    """Pause and wait for a manually-solved CAPTCHA before continuing."""
    if not is_captcha_present(page):
        return

    msg = f"CAPTCHA detected ({context_label}). Please solve it in the browser window."
    log.warning(msg)
    if on_status:
        on_status(msg)

    waited = 0
    while is_captcha_present(page) and waited < CAPTCHA_MAX_WAIT_SECONDS:
        page.wait_for_timeout(CAPTCHA_POLL_SECONDS * 1000)
        waited += CAPTCHA_POLL_SECONDS

    if is_captcha_present(page):
        log.error("CAPTCHA still present after %ds - giving up waiting.", CAPTCHA_MAX_WAIT_SECONDS)
    else:
        log.info("CAPTCHA cleared after %ds - continuing.", waited)
        if on_status:
            on_status("CAPTCHA cleared, continuing.")


def extract_hotel_details(page, agoda_url, fallback_hotel_id=""):
    """Pull hotel ID, name, address, latitude and longitude off a hotel page."""
    html = page.content()

    hotel_id = fallback_hotel_id
    hotel_name = ""
    address = ""
    latitude = ""
    longitude = ""

    m = re.search(r'hotel_id["\']?\s*[:=]\s*["\']?(\d+)', html, re.I)
    if m:
        hotel_id = m.group(1)
    if not hotel_id:
        m = re.search(r"-h(\d+)[/.]", agoda_url)
        if m:
            hotel_id = m.group(1)

    m = re.search(r'place:location:latitude["\']\s+content="([^"]+)"', html)
    if m:
        latitude = m.group(1)
    if not latitude:
        m = re.search(r'"latitude"\s*:\s*"?(-?\d+\.\d+)"?', html)
        if m:
            latitude = m.group(1)

    m = re.search(r'place:location:longitude["\']\s+content="([^"]+)"', html)
    if m:
        longitude = m.group(1)
    if not longitude:
        m = re.search(r'"longitude"\s*:\s*"?(-?\d+\.\d+)"?', html)
        if m:
            longitude = m.group(1)

    m = re.search(
        r'data-selenium="hotel-address-map"[^>]*>(.*?)</span>',
        html, re.I | re.S,
    )
    if m:
        address = clean_text(re.sub(r"<.*?>", "", m.group(1)))
    if not address:
        m = re.search(
            r'data-selenium="hotel-address"[^>]*>(.*?)</',
            html, re.I | re.S,
        )
        if m:
            address = clean_text(re.sub(r"<.*?>", "", m.group(1)))

    scripts = re.findall(
        r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>',
        html, re.I | re.S,
    )
    for script in scripts:
        try:
            data = json.loads(script)
        except Exception:
            continue
        if isinstance(data, dict):
            if data.get("@type") == "Hotel":
                hotel_name = data.get("name", "")
                break
            if "@graph" in data:
                for item in data["@graph"]:
                    if isinstance(item, dict) and item.get("@type") == "Hotel":
                        hotel_name = item.get("name", "")
                        break
                if hotel_name:
                    break
        elif isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get("@type") == "Hotel":
                    hotel_name = item.get("name", "")
                    break
            if hotel_name:
                break

    if not hotel_name:
        m = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.I | re.S)
        if m:
            hotel_name = clean_text(re.sub(r"<.*?>", "", m.group(1)))

    return {
        "AgodaURL": agoda_url,
        "AgodaHotelID": hotel_id,
        "AgodaHotelName": hotel_name,
        "Address": address,
        "Latitude": latitude,
        "Longitude": longitude,
    }


def looks_like_hotel_page(page):
    """Check whether the current page is a genuine Agoda hotel detail page."""
    indicator_selectors = [
        "[data-selenium='hotel-address-map']",
        "script[type='application/ld+json']",
        "h1",
    ]
    indicator, _ = first_matching_locator(page, indicator_selectors, timeout=5000)
    return indicator is not None


def score_candidate(compare_target_name, compare_city, candidate_text, compare_country=""):
    """Fuzzy-score a candidate string against the input hotel name (WRatio)."""
    return fuzz.WRatio(compare_target_name.lower(), candidate_text.lower())


def country_gate_passes(compare_country, candidate_text):
    """Return False only when the input country is clearly absent from candidate_text."""
    if not compare_country:
        return True

    country_clean = compare_country.strip().lower()
    if not country_clean:
        return True

    candidate_lower = candidate_text.lower()

    if country_clean in candidate_lower:
        return True

    aliases = {
        "united states": ["usa", "u.s.a", "us", "united states of america"],
        "united kingdom": ["uk", "u.k", "great britain", "england", "scotland", "wales"],
        "uae": ["united arab emirates"],
        "united arab emirates": ["uae"],
    }
    for alias in aliases.get(country_clean, []):
        if alias in candidate_lower:
            return True

    return False


def is_confident_match(compare_target_name, compare_city, candidate_text, compare_country=""):
    """Combined accept/reject decision: name score floor AND country gate."""
    score = score_candidate(compare_target_name, compare_city, candidate_text, compare_country)
    if score < MIN_ACCEPT_SCORE:
        return False, score
    if not country_gate_passes(compare_country, candidate_text):
        return False, score
    return True, score


def _cluster_top_ties(card_candidates):
    """From a best-first sorted list, return the subset that share the top result's name."""
    if not card_candidates:
        return []
    top_label = card_candidates[0][1]
    tied = []
    for cand in card_candidates:
        label = cand[1]
        if fuzz.WRatio(top_label.lower(), label.lower()) >= SAME_NAME_CLUSTER_SCORE:
            tied.append(cand)
        else:
            break
    return tied


def search_agoda_autosuggest(page, hotel_name_input, city, country="", on_status=None):
    """
    Name-first Agoda search: search by hotel name only, match the
    autosuggest dropdown by name only, then on the resulting listing page
    select by name first and only disambiguate using city/country if
    multiple cards share the same hotel name.
    """
    city_short = clean_city_fragment(city)

    page.goto("https://www.agoda.com/", wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
    page.wait_for_timeout(1200)
    wait_out_captcha_if_present(page, "Agoda homepage", on_status)

    search_box_selectors = [
        "input[data-selenium='textInput']",
        "input[id='textInput']",
        "input[placeholder*='Search']",
    ]
    search_box, _ = first_matching_locator(page, search_box_selectors, timeout=10000)
    if search_box is None:
        log.info("Agoda search box not found.")
        return None, None, -1

    search_box.first.click()
    search_box.first.fill(hotel_name_input)
    page.wait_for_timeout(1000)

    suggestion_selectors = [
        "li[data-element-name='search-box-sub-suggestion']",
        "li[data-selenium='autosuggest-item']",
        "[data-element-name='search-box-suggestion']",
    ]
    suggestions, _ = first_matching_locator(page, suggestion_selectors, timeout=8000)

    if suggestions is None or suggestions.count() == 0:
        search_box.first.click()
        search_box.first.fill("")
        search_box.first.fill(hotel_name_input)
        page.wait_for_timeout(1000)
        suggestions, _ = first_matching_locator(page, suggestion_selectors, timeout=7000)

    if suggestions is None or suggestions.count() == 0:
        log.info("No Agoda autosuggest results at all for '%s'.", hotel_name_input)
        return None, None, -1

    scored = []
    total = min(suggestions.count(), MAX_ITEMS_TO_SCAN)
    for i in range(total):
        item = suggestions.nth(i)
        label = item.get_attribute("data-element-suggestion-label") or clean_text(
            item.inner_text(timeout=1500)
        )
        score = fuzz.WRatio(hotel_name_input.lower(), (label or "").lower())
        scored.append((score, i, label or ""))

    scored.sort(key=lambda t: t[0], reverse=True)

    if not scored or scored[0][0] < MIN_ACCEPT_SCORE:
        top_score = scored[0][0] if scored else -1
        top_label = scored[0][2] if scored else ""
        log.info("No Agoda suggestion looked like '%s' by name (best: '%s' scored %s).",
                  hotel_name_input, top_label, top_score)
        return None, top_label, top_score

    best_score, best_idx, best_label = scored[0]
    best = suggestions.nth(best_idx)

    clicked = robust_click(page, best, description=f"suggestion '{best_label}'")
    page.wait_for_timeout(1000)

    dismiss_date_picker_if_present(page)
    wait_out_captcha_if_present(page, "after clicking Agoda suggestion", on_status)

    if not clicked:
        log.warning("Clicking suggestion '%s' did not appear to navigate anywhere.", best_label)

    if "/hotel" in page.url.lower() and looks_like_hotel_page(page):
        return page.url, best_label, best_score

    card_selectors_probe = [
        "li[data-selenium='hotel-item']",
        "li[data-element-name='property-card']",
        "div[data-selenium='hotel-item']",
        "[data-testid='PropertyCard']",
    ]
    already_on_results, _ = first_matching_locator(page, card_selectors_probe, timeout=1500)

    if already_on_results is None:
        search_button_selectors = [
            "button[data-element-name='search-button']",
            "button[data-selenium='searchButton']",
            "button[type='submit']:has-text('Search')",
        ]
        search_button, _ = first_matching_locator(page, search_button_selectors, timeout=2500)
        if search_button is not None:
            robust_click(page, search_button.first, description="search button")
            page.wait_for_timeout(2000)
            dismiss_date_picker_if_present(page)
            wait_out_captcha_if_present(page, "after clicking search button", on_status)

    if "/hotel" in page.url.lower() and looks_like_hotel_page(page):
        return page.url, best_label, best_score

    cards, _ = first_matching_locator(page, card_selectors_probe, timeout=10000)
    if cards is None:
        log.info("After search flow, no hotel cards found on a listing page (url=%s).", page.url)
        return None, best_label, best_score

    name_selectors = [
        "[data-selenium='hotel-name']",
        "h3[data-selenium='hotel-name']",
        "[data-element-name='property-card-name']",
        "h3",
    ]
    link_selectors = [
        "a[data-selenium='hotel-name-link']",
        "a[href*='/hotel/']",
        "a[href]",
    ]
    location_hint_selectors = [
        "[data-selenium='hotel-address']",
        "[data-element-name='property-card-address']",
        "[class*='address']",
    ]

    total = min(cards.count(), MAX_ITEMS_TO_SCAN)
    card_candidates = []

    for i in range(total):
        card = cards.nth(i)
        name_text = ""
        for nsel in name_selectors:
            try:
                el = card.locator(nsel).first
                if el.count() > 0:
                    name_text = clean_text(el.inner_text(timeout=1500))
                    if name_text:
                        break
            except Exception:
                continue
        if not name_text:
            continue

        name_score = fuzz.WRatio(hotel_name_input.lower(), name_text.lower())

        href = None
        for lsel in link_selectors:
            try:
                link_el = card.locator(lsel).first
                if link_el.count() > 0:
                    href = link_el.get_attribute("href")
                    if href:
                        break
            except Exception:
                continue
        if not href:
            continue

        location_hint = ""
        for lhsel in location_hint_selectors:
            try:
                lh_el = card.locator(lhsel).first
                if lh_el.count() > 0:
                    location_hint = clean_text(lh_el.inner_text(timeout=1000))
                    if location_hint:
                        break
            except Exception:
                continue

        card_candidates.append((name_score, name_text, href, location_hint))

    if not card_candidates:
        return None, best_label, best_score

    card_candidates.sort(key=lambda t: t[0], reverse=True)

    if card_candidates[0][0] < MIN_ACCEPT_SCORE:
        log.info("No hotel card on the listing page matched '%s' by name (best: '%s' scored %s).",
                  hotel_name_input, card_candidates[0][1], card_candidates[0][0])
        return None, card_candidates[0][1], card_candidates[0][0]

    tied = _cluster_top_ties(card_candidates)

    if len(tied) == 1:
        score, name_text, href, _ = tied[0]
        log.info("Listing page: unambiguous name match for '%s' -> '%s' (score=%s).",
                  hotel_name_input, name_text, score)
        return normalize_url(href), name_text, score

    log.info("Listing page: %d cards share the name '%s' for input '%s' - disambiguating with city/country.",
              len(tied), tied[0][1], hotel_name_input)

    best_tie = None
    best_tie_geo_score = -1
    for score, name_text, href, location_hint in tied:
        combined_text = f"{name_text} {location_hint}"
        geo_score = 0
        if city_short and city_short.lower() in combined_text.lower():
            geo_score += 1
        if country_gate_passes(country, combined_text):
            geo_score += 1
        if geo_score > best_tie_geo_score or best_tie is None:
            best_tie_geo_score = geo_score
            best_tie = (score, name_text, href, location_hint)

    score, name_text, href, location_hint = best_tie
    log.info("Listing page: selected '%s' among %d same-named candidates (geo_score=%s).",
              name_text, len(tied), best_tie_geo_score)
    return normalize_url(href), name_text, score


def search_google_fallback(page, hotel_name_input, city, country, on_status=None):
    """Last-resort fallback: Google search for the hotel and click the first genuine agoda.com result."""
    query = f"{hotel_name_input} {city} {country} agoda".strip()
    google_url = "https://www.google.com/search?q=" + query.replace(" ", "+")

    page.goto(google_url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
    page.wait_for_timeout(1200)
    wait_out_captcha_if_present(page, "Google search results", on_status)

    consent_selectors = [
        "button:has-text('I agree')",
        "button:has-text('Accept all')",
        "#L2AGLb",
    ]
    consent_btn, _ = first_matching_locator(page, consent_selectors, timeout=1500)
    if consent_btn is not None:
        try:
            consent_btn.first.click()
            page.wait_for_timeout(1000)
        except Exception:
            pass

    result_block_selectors = [
        "div#search div.g",
        "div#rso div.g",
        "div#search a[href*='agoda.com']",
        "a[href*='agoda.com']",
    ]

    blocks, used_sel = first_matching_locator(page, result_block_selectors, timeout=8000)
    if blocks is None:
        log.info("Google fallback: no results found at all for '%s'.", hotel_name_input)
        return None, None, -1

    city_short = clean_city_fragment(city)
    candidates = []
    total = min(blocks.count(), MAX_ITEMS_TO_SCAN)

    for i in range(total):
        block = blocks.nth(i)

        if "div.g" in used_sel:
            link = block.locator("a[href*='agoda.com']").first
            if link.count() == 0:
                continue
        else:
            link = block

        href = link.get_attribute("href") or ""
        if "agoda.com" not in href:
            continue
        if any(skip in href.lower() for skip in ["/search?", "page_textsearchresult"]):
            continue

        try:
            text = clean_text(link.inner_text(timeout=1200))
        except Exception:
            text = ""

        if "div.g" in used_sel:
            try:
                heading = clean_text(block.locator("h3").first.inner_text(timeout=1000))
                if heading:
                    text = heading
            except Exception:
                pass

        score = score_candidate(hotel_name_input, city_short, text or href)
        candidates.append((score, text or href, href))

    candidates.sort(key=lambda t: t[0], reverse=True)

    for score, text, href in candidates:
        if score < MIN_ACCEPT_SCORE:
            break
        if country_gate_passes(country, text):
            return href, text, score
        else:
            log.info("Google result '%s' scored %s but failed country gate (expected '%s') - skipping.",
                      text, score, country)

    top = candidates[0] if candidates else (-1, None, None)
    log.info("Google fallback: no candidate for '%s' passed both score floor and country gate "
              "(best overall: '%s' scored %s).", hotel_name_input, top[1], top[0])
    return None, top[1], top[0]


def scrape_one_hotel(page, hotel_name_input, city, country, on_status=None):
    """Run the full Agoda-first, Google-fallback flow for a single hotel row."""
    method_used = ""
    hotel_url, matched_name, score = search_agoda_autosuggest(page, hotel_name_input, city, country, on_status)

    if not hotel_url:
        log.info("Agoda search found no confident candidate for '%s' (best score %s). Trying Google fallback.",
                  hotel_name_input, score)
        href, g_matched_name, g_score = search_google_fallback(page, hotel_name_input, city, country, on_status)
        if not href:
            raise Exception(
                f"Could not confidently locate hotel via Agoda search (best score={score}) or "
                f"Google fallback (best score={g_score}) for '{hotel_name_input}' in '{city}, {country}'"
            )
        hotel_url = href
        matched_name = g_matched_name
        score = g_score
        method_used = "google_fallback"
    else:
        method_used = "agoda_search"

    if page.url != hotel_url:
        page.goto(hotel_url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
        page.wait_for_timeout(3000)
        wait_out_captcha_if_present(page, "hotel page", on_status)

    if not looks_like_hotel_page(page):
        raise Exception(
            f"Landed on a page (url={page.url}) via {method_used} that does not look like a valid Agoda hotel page"
        )

    fallback_id_match = re.search(r"-h(\d+)", page.url) or re.search(r"hotel_id=(\d+)", page.url)
    fallback_id = fallback_id_match.group(1) if fallback_id_match else ""

    details = extract_hotel_details(page, page.url, fallback_id)
    details["_match_score"] = score
    details["_matched_name"] = matched_name
    details["_method"] = method_used
    return details


def build_row_result(hotel_name_input, city, country, details=None, error=None):
    """Assemble one output-row dict in the fixed OUTPUT_COLUMNS shape."""
    if details is not None:
        mandatory = [
            details["AgodaHotelID"], details["AgodaHotelName"],
            details["Address"], details["Latitude"], details["Longitude"],
        ]
        status = "SUCCESS" if all(mandatory) else "PARTIAL"
        return {
            "HotelName": hotel_name_input,
            "City": city,
            "Country": country,
            "AgodaURL": details["AgodaURL"],
            "AgodaHotelID": details["AgodaHotelID"],
            "AgodaHotelName": details["AgodaHotelName"],
            "Address": details["Address"],
            "Latitude": details["Latitude"],
            "Longitude": details["Longitude"],
            "Status": status,
            "ErrorMessage": "" if status == "SUCCESS"
                            else f"Some fields missing (method={details.get('_method')}, score={details.get('_match_score')})",
        }
    return {
        "HotelName": hotel_name_input,
        "City": city,
        "Country": country,
        "AgodaURL": "",
        "AgodaHotelID": "",
        "AgodaHotelName": "",
        "Address": "",
        "Latitude": "",
        "Longitude": "",
        "Status": "FAIL",
        "ErrorMessage": str(error),
    }


def save_output(rows, output_path):
    """Write the accumulated result rows to the given Excel path."""
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.reindex(columns=OUTPUT_COLUMNS)
    else:
        df = pd.DataFrame(columns=OUTPUT_COLUMNS)
    df.to_excel(output_path, index=False)


def run_scrape(input_path, output_path, start_row, end_row, headless,
                stop_flag, on_row_done, on_status, on_log):
    """
    Drive the full scrape for rows start_row..end_row (1-based, inclusive,
    matching spreadsheet row numbers where row 1 is the first data row)
    from input_path, saving to output_path after every row.

    stop_flag: a callable returning True once the user has requested stop;
               checked between hotels (current hotel always finishes).
    on_row_done(row_number, total_rows, result_dict, meta_dict): called
               after each row. meta_dict carries matched_name/method/score
               for display purposes only; it is not written to the Excel
               output, which keeps the same fixed OUTPUT_COLUMNS shape.
    on_status(message): called for high-level status updates (e.g. captcha).
    on_log(message): called for every log line, for an optional log view.
    """
    class GuiLogHandler(logging.Handler):
        def emit(self, record):
            try:
                on_log(self.format(record))
            except Exception:
                pass

    handler = GuiLogHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)

    try:
        df = pd.read_excel(input_path)
        required_cols = {"HotelName", "City", "Country"}
        missing = required_cols - set(df.columns)
        if missing:
            raise ValueError(f"Input file is missing required column(s): {missing}")

        total_in_file = len(df)
        start_idx = max(start_row - 1, 0)
        end_idx = min(end_row, total_in_file)
        if start_idx >= end_idx:
            raise ValueError(f"Row range {start_row}-{end_row} is empty for a file with {total_in_file} rows.")

        subset = df.iloc[start_idx:end_idx]
        results = []
        save_output(results, output_path)

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=headless)
            page = browser.new_page(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
                )
            )

            for offset, (idx, row) in enumerate(subset.iterrows()):
                row_number = start_idx + offset + 1

                if stop_flag():
                    on_status(f"Stopped by user before row {row_number}.")
                    break

                hotel_name_input = str(row["HotelName"]).strip()
                city = str(row["City"]).strip()
                country = str(row["Country"]).strip()

                on_status(f"Row {row_number}/{end_idx}: searching '{hotel_name_input}'...")

                attempt = 0
                last_error = None
                details = None

                while attempt <= RETRIES_PER_HOTEL:
                    attempt += 1
                    try:
                        details = scrape_one_hotel(page, hotel_name_input, city, country, on_status)
                        break
                    except Exception as e:
                        last_error = e
                        log.warning("Attempt %d/%d failed for '%s': %s",
                                    attempt, RETRIES_PER_HOTEL + 1, hotel_name_input, e)
                        page.wait_for_timeout(2000)

                result = build_row_result(hotel_name_input, city, country, details, last_error)
                results.append(result)
                save_output(results, output_path)

                meta = {
                    "matched_name": details.get("_matched_name", "") if details else "",
                    "method": details.get("_method", "") if details else "",
                    "score": details.get("_match_score", "") if details else "",
                }
                on_row_done(row_number, end_idx, result, meta)

            browser.close()

        on_status(f"Done. Output saved to {output_path}")

    finally:
        log.removeHandler(handler)
