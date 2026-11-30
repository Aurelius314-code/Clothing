"""Conservative, configurable eBay prefilters. Unknown attributes are retained."""
import json
import os
import tempfile
from pathlib import Path

CONFIG = Path(__file__).with_name("search_filters.json")
ALL_BUYING_OPTIONS = "buyingOptions:{FIXED_PRICE|AUCTION}"


def load_config(path=CONFIG):
    if not Path(path).exists():
        return {"enabled": False, "defaults": {}, "garment_types": {}}
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("search_filters.json must contain an object")
    return data


def options_for(config, garment_type):
    if not config.get("enabled", False):
        return {}
    return {**config.get("defaults", {}), **config.get("garment_types", {}).get(garment_type or "", {})}


def ebay_filters(options, country):
    """Only filters supported without ambiguous currency/category assumptions."""
    filters = [f"deliveryCountry:{country}"]
    maximum = options.get("max_item_price")
    currency = options.get("price_currency")
    if maximum is not None and currency:
        if float(maximum) <= 0 or not str(currency).isalpha() or len(currency) != 3:
            raise ValueError("Invalid price filter")
        filters.extend([f"price:[..{float(maximum):g}]", f"priceCurrency:{currency.upper()}"])
    if options.get("buying_options") in ("FIXED_PRICE", "AUCTION"):
        filters.append(f"buyingOptions:{{{options['buying_options']}}}")
    else:
        # Without this filter eBay's search returns only listings with Buy It Now, so auctions
        # (and Buy It Now auctions that have received a bid) would never be found.
        filters.append(ALL_BUYING_OPTIONS)
    return ",".join(filters)


def accept_item(item, options):
    """Fail open when eBay omits data. No model calls or photo downloads."""
    if not options:
        return True, "accepted"
    title = (item.get("title") or "").casefold()
    excluded = [str(word).casefold() for word in options.get("exclude_title_terms", []) if str(word).strip()]
    if any(word in title for word in excluded):
        return False, "excluded_title"
    required = [str(word).casefold() for word in options.get("require_any_title_terms", []) if str(word).strip()]
    if required and not any(word in title for word in required):
        return False, "required_title_missing"
    maximum = options.get("max_item_price")
    currency = options.get("price_currency")
    price = item.get("price") or item.get("currentBidPrice") or {}
    if maximum is not None and currency and price.get("currency") == str(currency).upper():
        try:
            if float(price["value"]) > float(maximum):
                return False, "over_budget"
        except (ValueError, TypeError, KeyError):
            pass
    # Seller size labels are notoriously unreliable for vintage; do not hard-reject unknown sizes.
    return True, "accepted"

def save_config(data, path=CONFIG):
    """Atomically persist filter settings without overwriting wardrobe.json."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".search-filters-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
