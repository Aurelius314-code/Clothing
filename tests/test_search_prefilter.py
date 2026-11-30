"""No-network tests for the eBay prefilter layer."""
import search_prefilter as pf


def test_disabled_config_is_nonrestrictive():
    assert pf.options_for({"enabled": False, "garment_types": {"knitwear": {"max_item_price": 5}}}, "knitwear") == {}


def test_per_type_options_override_defaults():
    config = {"enabled": True, "defaults": {"max_item_price": 50, "price_currency": "GBP"},
              "garment_types": {"knitwear": {"max_item_price": 100}}}
    options = pf.options_for(config, "knitwear")
    assert options["max_item_price"] == 100
    assert pf.options_for(config, "trousers")["max_item_price"] == 50


def test_ebay_price_filter_requires_currency():
    assert pf.ebay_filters({"max_item_price": 100}, "NO") == (
        "deliveryCountry:NO,buyingOptions:{FIXED_PRICE|AUCTION}")
    assert pf.ebay_filters({"max_item_price": 100, "price_currency": "GBP"}, "NO") == (
        "deliveryCountry:NO,price:[..100],priceCurrency:GBP,buyingOptions:{FIXED_PRICE|AUCTION}")


def test_ebay_search_asks_for_auctions_unless_one_format_is_chosen():
    # eBay's Browse search returns only Buy It Now listings when no buyingOptions filter is sent
    # (documented on the search method); auctions need to be asked for explicitly.
    assert pf.ebay_filters({}, "NO") == "deliveryCountry:NO,buyingOptions:{FIXED_PRICE|AUCTION}"
    assert pf.ebay_filters({"buying_options": "FIXED_PRICE"}, "NO") == "deliveryCountry:NO,buyingOptions:{FIXED_PRICE}"
    assert pf.ebay_filters({"buying_options": "AUCTION"}, "NO") == "deliveryCountry:NO,buyingOptions:{AUCTION}"


def test_local_filter_excludes_only_explicit_matches():
    options = {"exclude_title_terms": ["women"], "max_item_price": 100, "price_currency": "GBP"}
    assert not pf.accept_item({"title": "Women's jumper"}, options)[0]
    assert not pf.accept_item({"title": "Wool jumper", "price": {"value": "110", "currency": "GBP"}}, options)[0]
    assert pf.accept_item({"title": "Wool jumper", "price": {"value": "110", "currency": "USD"}}, options)[0]
    assert pf.accept_item({"title": "Wool jumper"}, options)[0]
