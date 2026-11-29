import re
import urllib.request
import urllib.error
from urllib.parse import urljoin

BASE_URL = "http://127.0.0.1:8000/"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; NaijaSaleScraperTest/1.0)"}


def fetch(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, resp.headers, resp.read().decode("utf-8", errors="ignore")


try:
    status, _, home_html = fetch(BASE_URL)
    print(f"1. Homepage Status: {status}")

    # Automatically find the first /item/<slug>/ link on the homepage
    match = re.search(r'href=["\'](/item/[^"\']+)["\']', home_html)
    if not match:
        print("No listing links (/item/...) found on the homepage yet. Post at least 1 ad locally first.")
        raise SystemExit(0)

    listing_url = urljoin(BASE_URL, match.group(1))
    print(f"2. Testing Listing URL: {listing_url}\n")

    l_status, l_headers, html = fetch(listing_url)
    print(f"Listing Page Status: {l_status}")

    print("\n--- Security Headers on Listing Page ---")
    for h in ["X-Frame-Options", "X-Content-Type-Options", "Referrer-Policy", "Set-Cookie"]:
        print(f"{h}: {l_headers.get(h) or 'NOT SET'}")

    emails = set(re.findall(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", html))
    print("\n--- Emails Visible to Scraper ---")
    print(emails if emails else "None found")

    wa_links = set(re.findall(r"https://wa\.me/\d+", html))
    tel_links = set(re.findall(r"tel:\+?\d+", html))
    print("\n--- Direct Contact Links Visible to Unauthenticated Scraper ---")
    print("WhatsApp links:", wa_links if wa_links else "None")
    print("Phone (tel:) links:", tel_links if tel_links else "None")

    debug_clues = [k for k in ["Traceback", "DJANGO_SETTINGS_MODULE", "SECRET_KEY"] if k in html]
    print("\n--- Debug / Leak Clues ---")
    print(debug_clues if debug_clues else "Clean")

except urllib.error.HTTPError as e:
    print("HTTP Error:", e.code)
except Exception as e:
    print("Error:", e)