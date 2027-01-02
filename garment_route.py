"""Coats and outer jackets found by a blazer or sport coat search: which wardrobe target they belong to.

Searches such as "vintage wool sport coat" or "kavaj manchester" also bring back trench coats, duffle
coats, parkas and field jackets. Those don't belong under a jacket target. One with a coat target of its
own in the plan is moved there; the rest are not a blazer at all and are left out.
"""
import re

import measure

# (words in the title, the wardrobe target it belongs to). The first match wins.
COATS = (
    # The opt-in pea coat target (peacoat.py) comes first: "pea coat overcoat" is a pea coat. Without PC001 in
    # the plan this line is skipped, so everything is routed as before (pea coats are left out as outerwear).
    # German, French and Italian words are for the other European eBay sites (ebay_sites.json).
    (r'\bpea ?coat|\bpea jacket|\breefer|\bcaban(?:jacke|jacka)?\b|sjömansjacka|colani|marinejacke', 'PC001'),
    # The opt-in ulster coat target (ulster.py): only when the title also says coat, so an "Ulster" tweed jacket
    # stays a jacket. Without UL001 in the plan this line is skipped and ulster coats stay overcoats (W001).
    (r'ulstermantel|ulsterrock|\bulster\b.*\b(?:coat|overcoat|topcoat|greatcoat|mantel|manteau|cappotto|rock)\b',
     'UL001'),
    (r'duffle|duffel|montgomery(?! ward)', 'W002'),  # Italian montgomery; Montgomery Ward is a US shop
    (r'trench|raincoat|rain coat|mackintosh|balmacaan|regnrock|regnkappa|regenmantel|imperm[eé]able|impermeabile',
     'W004'),
    (r'overcoat|over coat|top ?coat|covert coat|british warm|crombie|chesterfield|great ?coat|'
     r'överrock|ullrock|herrrock|långrock|vinterrock|kashmirrock|'
     r'\bmantel\b|wollmantel|herrenmantel|wintermantel|manteau|pardessus|cappotto|paletot', 'W001'),
    (r'wax(?:ed)? jacket|vaxjacka|vaxad jacka|bedale|beaufort|wachsjacke|veste cir[ée]e|giacca cerata', 'W003'),
)
OPT_IN = {'PC001', 'UL001', 'RL001', 'BN001', 'SP001', 'SS001', 'SB001', 'SH001',
          'SJ001', 'IV001'}  # targets added by an opt-in installer (peacoat.py, ulster.py,
# ralph_lauren.py, winter_accessories.py, summer.py, inverallan.py), not in the repository's wardrobe.json; a coat target here is only routed to when it is in the plan
# Outerwear with no target of its own. "jacka" and "kappa" are Swedish for jacket and coat; a blazer
# is "kavaj". \b keeps KappAhl (a Swedish shop that also sells blazers) out.
OUTERWEAR = (r'parka|pea ?coat|pea jacket|caban|bomber|field jacket|fältjacka|utility|workwear|chore jacket|'
             r'anorak|gilet|puffer|down jacket|dunjacka|car coat|kappa\b|jacka\b|cardigan|'
             r'\bjacke\b|blouson|steppjacke|daunenjacke|giubbotto|giubbino|giaccone|piumino|doudoune')
# Words that say it is a tailored jacket after all. They outweigh OUTERWEAR, not COATS: a title that
# says trench or duffle is a coat whatever else it says.
TAILORED = (r'blazer|sports? ?coat|sports? jacket|suit jacket|kavaj|kostym|tuxedo|dinner jacket|smoking|'
            r'sakko|jackett|anzug|veston|veste de costume|costume|giacca da abito|doppiopetto|completo')

REJECT_NOTE = 'Ikke en blazer eller sportsjakke (yttertøy), sortert ut automatisk'


def kinds(items):
    """wardrobe ID -> garment type ('jacket', 'coat', ...) for the plan in wardrobe.json."""
    return {item['id']: measure.garment_type_for(item) for item in items if item.get('enabled', True)}


def coat_target(title, kinds_by_id, exclude=None):
    """The coat target in the plan whose words the title has ("overcoat" -> W001), other than `exclude`.
    None when there is none. Used when a coat search brings back another kind of coat."""
    text = (title or '').casefold()
    for words, target in COATS:
        if target != exclude and kinds_by_id.get(target) == 'coat' and re.search(words, text):
            return target
    return None


def route(title, wardrobe_id, kinds_by_id):
    """The wardrobe target a listing found for `wardrobe_id` belongs to: the same one, a coat target,
    or None when it is outerwear with no target. Only listings found for a jacket target are moved."""
    if kinds_by_id.get(wardrobe_id) != 'jacket':
        return wardrobe_id
    text = (title or '').casefold()
    for words, target in COATS:
        if target in OPT_IN and kinds_by_id.get(target) != 'coat':
            continue
        if re.search(words, text):
            return target if kinds_by_id.get(target) == 'coat' else None
    if re.search(OUTERWEAR, text) and not re.search(TAILORED, text):
        return None
    return wardrobe_id
