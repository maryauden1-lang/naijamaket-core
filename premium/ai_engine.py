import json
import os
import re
from decimal import Decimal
from django.db.models import Q
from marketplace.models import Listing


def _extract_budget_ngn(text: str):
    lower = text.lower().replace(",", "")
    m_suffix = re.search(
        r"(?:under|below|max|budget|around|within)?\s*₦?\s*(\d+(?:\.\d+)?)\s*([km])\b",
        lower,
    )
    if m_suffix:
        num = Decimal(m_suffix.group(1))
        mult = Decimal("1000") if m_suffix.group(2) == "k" else Decimal("1000000")
        return num * mult

    for match in re.findall(r"\b(\d{4,9})\b", lower):
        val = Decimal(match)
        if val >= Decimal("1000"):
            return val
    return None


def _extract_location_hint(text: str):
    known_places = [
        "lagos", "abuja", "portharcourt", "port harcourt", "ibadan", "kano",
        "ikeja", "lekki", "ajah", "yaba", "surulere", "victoria island", "vi",
        "ogba", "abeokuta", "ogun", "enugu", "benin", "wuse", "gwarinpa",
    ]
    lower = text.lower()
    for place in known_places:
        if place in lower:
            return place
    return ""


def generate_advert_copy(
    raw_notes: str, category_name: str = "", condition_label: str = "", price_ngn: str = ""
) -> dict:
    cleaned_notes = (raw_notes or "").strip()
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()

    if api_key:
        try:
            from google import genai  # type: ignore

            client = genai.Client(api_key=api_key)
            prompt = (
                "You are an expert Nigerian e-commerce copywriter for NaijaSale. "
                "Turn the seller's rough notes into a high-converting, truthful product advert in Nigerian English.\n"
                f"Seller notes: {cleaned_notes}\n"
                f"Category hint: {category_name or 'Auto-detect'}\n"
                f"Condition hint: {condition_label or 'Not specified'}\n"
                f"Price hint (NGN): {price_ngn or 'Not specified'}\n\n"
                "Return ONLY valid JSON with keys: "
                "'title' (max 85 chars, crisp & catchy), "
                "'description' (clear bullet points/sections: Overview, Condition & Features, Buyer Safety & Inspection), "
                "'suggested_category' (string), "
                "'keywords' (list of 6 short search tags)."
            )
            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt,
            )
            raw_text = (response.text or "").strip()
            json_match = re.search(r"\{.*\}", raw_text, re.DOTALL)
            if json_match:
                data = json.loads(json_match.group(0))
                fallback = _fallback_advert(cleaned_notes, category_name, condition_label, price_ngn)
                return {
                    "title": str(data.get("title", "")).strip()[:100] or fallback["title"],
                    "description": str(data.get("description", "")).strip() or fallback["description"],
                    "suggested_category": str(data.get("suggested_category", category_name or "General")).strip(),
                    "keywords": list(data.get("keywords", []))[:8] or fallback["keywords"],
                    "used_fallback": False,
                }
        except Exception:
            pass

    return _fallback_advert(cleaned_notes, category_name, condition_label, price_ngn)


def _fallback_advert(notes: str, category_name: str, condition_label: str, price_ngn: str) -> dict:
    base = notes.rstrip(".")
    cond_text = condition_label or (
        "Foreign Used (Tokunbo)" if "tokunbo" in base.lower() else "Clean / Well-Kept"
    )
    cat_text = category_name or "Electronics & Gadgets"
    price_line = f"Asking Price: ₦{price_ngn}\n" if price_ngn else ""

    title = f"{cond_text} — {base[:60].title()}" if base else "Clean Verified Item Available on NaijaSale"
    title = title[:90]

    description = (
        f"{price_line}"
        f"Condition: {cond_text}\n\n"
        f"Item Highlights:\n"
        f"• {base.capitalize() if base else 'Carefully inspected unit ready for immediate pickup'}.\n"
        f"• Tested and working smoothly with zero hidden faults.\n"
        f"• Ideal for buyers seeking reliable value and clean presentation.\n\n"
        f"Inspection & Delivery:\n"
        f"• Physical inspection welcome in a safe, public location before payment.\n"
        f"• Serious buyers only—message or call to arrange inspection today."
    )

    words = [w.strip(".,!?()").lower() for w in base.split() if len(w) > 2]
    keywords = list(dict.fromkeys(words + [cat_text.lower(), "naijasale", "clean deal"]))[:7]

    return {
        "title": title,
        "description": description,
        "suggested_category": cat_text,
        "keywords": keywords,
        "used_fallback": True,
    }


def search_and_recommend_listings(query_text: str, limit: int = 6) -> dict:
    q_clean = (query_text or "").strip()
    budget = _extract_budget_ngn(q_clean)
    location_hint = _extract_location_hint(q_clean)

    qs = (
        Listing.objects.filter(status="active")
        .select_related("category", "state", "area", "seller")
        .prefetch_related("images")
    )

    if budget is not None and budget > 0:
        qs = qs.filter(price__lte=budget)

    if location_hint:
        qs = qs.filter(
            Q(state__name__icontains=location_hint) | Q(area__name__icontains=location_hint)
        )

    stop_words = {
        "i", "need", "want", "looking", "for", "a", "an", "the", "in", "at", "on",
        "under", "below", "max", "budget", "of", "with", "and", "or", "fairly", "used",
        "clean", "good", "cheap", "buy", "naira", "ngn", "k", "m",
    }
    raw_tokens = re.findall(r"[a-zA-Z0-9]+", q_clean.lower())
    keywords = [t for t in raw_tokens if t not in stop_words and not t.isdigit()]

    matched_qs = qs
    if keywords:
        keyword_q = Q()
        for kw in keywords:
            keyword_q |= (
                Q(title__icontains=kw)
                | Q(description__icontains=kw)
                | Q(category__name__icontains=kw)
                | Q(subcategory__name__icontains=kw)
            )
        filtered = qs.filter(keyword_q)
        if filtered.exists():
            matched_qs = filtered

    listings = list(matched_qs.live_and_promoted_first()[:limit])

    if not listings:
        listings = list(
            Listing.objects.filter(status="active")
            .select_related("category", "state", "area", "seller")
            .prefetch_related("images")
            .live_and_promoted_first()[:4]
        )
        summary = (
            f"No exact match found for '{q_clean}' under your exact filter—here are active listings "
            f"currently live on NaijaSale so you can compare prices and options."
        )
    else:
        prices = [item.price for item in listings if item.price and item.price > 0]
        if prices:
            lowest = min(prices)
            highest = max(prices)
            summary = (
                f"Found {len(listings)} matching listing(s) for '{q_clean}'. "
                f"Prices range from ₦{lowest:,.0f} to ₦{highest:,.0f}—compare condition, area, and seller details below."
            )
        else:
            summary = f"Found {len(listings)} matching listing(s) for '{q_clean}'."

    return {
        "summary": summary,
        "budget": budget,
        "location_hint": location_hint.title() if location_hint else "",
        "listings": listings,
    }