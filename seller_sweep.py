"""Sweep one eBay seller's shop: everything they list that could belong to your plan, not only what your
search terms happen to match.

The normal search finds a listing only when its title shares the words of a search term ("vintage cashmere
v neck jumper"). A shop that writes "Vtg ... V-Neck Sweater" is missed. A sweep asks eBay for the seller's
listings by garment word instead, a few broad queries per garment type in your plan (sellers:{name}, so a
query costs one call per 200 results), and sorts each result into a wardrobe target here:

1. the title must name the garment type (TYPES[kind]['title']) and none of its look-alikes
   (TYPES[kind]['not']): a hockey jersey is not a jumper, a T-shirt is not a shirt, a sweater vest is not a
   waistcoat;
2. among the enabled targets of that type, the one whose name, search terms and notes share the most words
   with the title wins (garment nouns and filler words don't count); ties go to the target first in the
   search order (priority). A coat target named by the coat routing (garment_route.COATS, "duffle" -> W002)
   comes first;
3. a title sharing no words with any target goes to the first target of its type that has no required title
   words: the sweep is for looking through the whole shop, and the text check decides what fits.

This is discovery only. A title never proves a size, material or era, and nothing here touches measurements
or the traffic lights. Garments bought by size (shoes, accessories) are not swept.
"""
import re

import garment_route
import measure
import search_prefilter
import shortlist

# eBay user IDs: letters, digits and . _ - (no | , { } that would break out of the sellers:{...} filter).
SELLER = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')
DEFAULT_LIMIT = 1000  # most results per query; each 200 is one eBay call

# Per garment type: the eBay queries (OR within parentheses: one word each, so the meaning is plain), the
# words the title must have, and look-alikes that are left out.
TYPES = {
    'jacket': {
        'queries': ('(blazer, sportcoat, sportscoat, tuxedo)', 'sport coat', 'sports jacket', 'suit jacket',
                    'suit'),
        'title': garment_route.TAILORED + r'|\bsuits?\b',
        'not': r'track ?suit|swim|wet ?suit|ski suit|snow ?suit|jogging|sweat ?suit|jump ?suit|boiler ?suit|'
               r'halloween|cosplay|fancy dress',
    },
    'coat': {
        'queries': ('(overcoat, topcoat, trench, duffle, duffel, raincoat, peacoat, mackintosh, balmacaan)',
                    'top coat', 'pea coat', 'car coat', 'wax jacket', 'waxed jacket'),
        'title': r'overcoat|over coat|top ?coat|trench|duffle|duffel|raincoat|rain coat|mackintosh|balmacaan|'
                 r'pea ?coat|pea jacket|car coat|crombie|chesterfield|great ?coat|covert coat|british warm|'
                 r'wax(?:ed)? jacket|bedale|beaufort',
        'not': r'dog coat|doll|toy',
    },
    'waistcoat': {
        'queries': ('waistcoat', 'vest'),
        'title': r'waistcoat|\bvests?\b',
        'not': r'sweater|knit|cardigan|puffer|down vest|fleece|fishing|hunting|safety|tank|\btee\b|'
               r'quilted|gilet|running|cycling|life ?vest',
    },
    'knitwear': {
        'queries': ('(sweater, jumper, cardigan, pullover, guernsey, gansey)',),
        'title': r'sweater|jumper|cardigan|pullover|guernsey|gansey',
        'not': r'sweatshirt|\bvests?\b|sleeveless|hockey|football|baseball|soccer|basketball',
    },
    'trousers': {
        'queries': ('(trousers, pants, slacks, chinos, jeans, corduroys)',),
        'title': r'trousers|\bpants\b|slacks|\bchinos?\b|jeans|corduroys|\bcords\b',
        'not': r'sweat ?pants|track ?pants|joggers|jogging|pajama|pyjama|lounge|shorts|snow ?pants|ski pants|'
               r'rain ?pants|leggings',
    },
    'shirt': {
        'queries': ('shirt',),
        'title': r'\bshirts?\b',
        'not': r't-? ?shirts?|\btees?\b|polo shirt|jersey|sweatshirt|tank top|henley|rugby|graphic|hawaiian|'
               r'bowling|camp shirt',
    },
}
# Women's and children's clothes, whatever search_filters.json says: a shop sells everything.
NOT_MENS = r"\bwomen|\bwoman|\bladies|\blady'?s\b|\bgirls?\b|\bboys?\b|\bkids?\b|\bchildren|\byouth\b|" \
           r"\btoddler|\bbaby\b|\binfant"
# Words that say nothing about which target a garment belongs to.
FILLER = {'vintage', 'vtg', 'mens', 'men', 'man', 'wool', 'the', 'and', 'with', 'for', 'size', 'made', 'heavy',
          'plain', 'classic', 'blazer', 'jacket', 'coat', 'sport', 'sports', 'suit', 'jumper', 'sweater',
          'cardigan', 'pullover', 'trousers', 'pants', 'shirt', 'shirts', 'waistcoat', 'vest', 'jeans'}


def parse_sellers(text):
    """['retroreserve', ...] from "retroreserve, other_shop". Raises ValueError on a name eBay can't have."""
    names = [name.strip() for name in (text or '').split(',') if name.strip()]
    if not names:
        raise ValueError('name at least one eBay seller')
    for name in names:
        if not SELLER.fullmatch(name):
            raise ValueError(f'{name!r} is not an eBay user ID (letters, digits, . _ -)')
    return list(dict.fromkeys(name.lower() for name in names))


def seller_filter(sellers):
    """The Browse API filter for these sellers: sellers:{a|b}."""
    return 'sellers:{' + '|'.join(sellers) + '}'


def kinds_in_plan(wardrobe_items):
    """The garment types with an enabled target in this plan, in the order of their first target."""
    kinds = []
    for item in wardrobe_items:
        kind = measure.garment_type_for(item)
        if item.get('enabled', True) and kind in TYPES and kind not in kinds:
            kinds.append(kind)
    return kinds


def is_kind(title, kind):
    """Does the title name this garment type, and not one of its look-alikes or women's or children's?"""
    text = (title or '').casefold()
    rules = TYPES[kind]
    return bool(re.search(rules['title'], text)) and not re.search(rules['not'], text) \
        and not re.search(NOT_MENS, text)


def _target_words(item):
    text = ' '.join([item.get('name', ''), *item.get('search_terms', []), item.get('notes', '')])
    return {word for word in shortlist._normalise(text).split() if len(word) > 2} - FILLER


def pick_target(title, kind, wardrobe_items, kinds_by_id=None):
    """The wardrobe ID a swept listing of this garment type belongs to, or None (see the module docstring).
    wardrobe_items in search order: the first of equals wins."""
    if not is_kind(title, kind):
        return None
    candidates = [item for item in wardrobe_items if item.get('enabled', True)
                  and measure.garment_type_for(item) == kind and search_prefilter.target_accepts(title, item)]
    if not candidates:
        return None
    if kind == 'coat':
        kinds_by_id = kinds_by_id or garment_route.kinds(wardrobe_items)
        named = garment_route.coat_target(title, kinds_by_id)
        if named in {item['id'] for item in candidates}:
            return named
    words = set(shortlist._normalise(title).split())
    best, best_score = None, 0
    for item in candidates:
        score = len(words & _target_words(item))
        if score > best_score:
            best, best_score = item, score
    if best is not None:
        return best['id']
    general = [item for item in candidates if not item.get('require_title_words')]
    return general[0]['id'] if general else None
