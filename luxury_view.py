"""The ✨ Drømmesøk tab: listings by cloth producer as a picture wall. The logic is in luxury.py."""
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import requests
import streamlit as st

import body
import luxury
import search_prefilter
import ship_from
import title_size
import watcher

PER_PAGE = 24
COLUMNS = 4
FRESH_DAYS = 30
ORDERS = {'price': 'Dyreste først', 'level': 'Gjeveste produsent først', 'newest': 'Nyeste først'}


@st.cache_data(show_spinner='Leter etter fine stoffer i databasen ...', max_entries=2)
def _names(db, signature, config_changed):
    """Cached until listings are added or the producer list changes: reading every title takes seconds."""
    with closing(sqlite3.connect(db)) as conn:
        return luxury.names(conn, luxury.load())


def _listings(conn, config):
    found = _names(str(watcher.DB), luxury.signature(conn), luxury.CONFIG.stat().st_mtime_ns)
    return luxury.find(conn, config, found)


def _photo(url):
    """A card-sized version of an eBay thumbnail; the full-size photos are too heavy for a wall of them."""
    return url.replace('s-l225.', 's-l500.') if 'i.ebayimg.com' in url else url


def _search_ebay(conn, config, producers, kind):
    from dotenv import load_dotenv
    load_dotenv(watcher.ROOT / '.env')
    if not watcher.ebay_configured():
        return 'warning', 'eBay-nøklene mangler i .env, så bare databasen vises.'
    try:
        with st.spinner(f'Spør eBay om {len(producers)} produsenter ...'):
            counts = luxury.search(conn, watcher.token(), config, producers, kind)
    except (RuntimeError, requests.RequestException) as exc:
        return 'error', f'Fikk ikke kontakt med eBay: {exc}'
    text = (f"{counts['new']} nye og {counts['seen']} kjente annonser er lagret. {counts['left_out']} ble utelatt "
            "(nevner ikke produsenten, dameklær eller avvist før).")
    if counts['stopped']:
        return 'warning', text + ' eBay-kvoten er brukt opp for i dag, så resten må vente.'
    if counts['errors']:
        return 'warning', text + ' Feilet: ' + '; '.join(counts['errors'])
    return 'success', text


def _card(conn, config, listing, price_text, md, safe_url):
    with st.container(border=True):
        if listing['image_url'] and safe_url(listing['image_url']):
            st.image(_photo(listing['image_url']), width='stretch')
        title = md(listing['title'])
        st.markdown(f"**[{title}]({listing['url']})**" if listing['url'] and safe_url(listing['url']) else f'**{title}**')
        st.markdown(md(price_text(listing['price'], listing['currency'], listing['buying_options'],
                                  listing['current_bid'], listing['bid_count'])))
        names = [config.by_id[p].name + (' (i teksten)' if where == luxury.TEXT else '')
                 for p, where in listing['producers'].items()]
        st.caption('🧵 ' + md(', '.join(names)))
        st.caption(f"{ship_from.name(listing['country'])} · sist sett {listing['last_seen'][:10]}")
        if listing['status'] == 'rejected':
            st.caption('📏 Neppe din størrelse')
        if listing['status'] == 'saved':
            st.caption('⭐ Lagret')
        elif st.button('⭐ Lagre', key=f"dream_save_{listing['item_id']}"):
            luxury.save(conn, listing['item_id'])
            st.rerun(scope='fragment')


@st.fragment
def render(price_text, md, safe_url):
    """A fragment: a click here reruns only this tab, not the whole app. Reruns can come on another thread than the
    app's own connection was opened on, so the tab opens its own."""
    with closing(sqlite3.connect(watcher.DB)) as conn:
        _render(conn, price_text, md, safe_url)


def _render(conn, price_text, md, safe_url):
    st.header('Drømmesøk')
    st.caption('Vindusshopping etter hvem som har laget stoffet. Funnene kommer fra databasen din, og du kan hente flere '
               'fra eBay. At selgeren nevner en produsent, beviser ikke at stoffet er ekte: se etter lappen på bildene.')
    config = luxury.load()
    notice = st.session_state.pop('dream_notice', None)
    if notice:
        getattr(st, notice[0])(notice[1])

    group_col, producer_col = st.columns([1, 3])
    group = group_col.selectbox('Type', ['all', *config.groups], key='dream_group',
                                format_func=lambda g: 'Alle' if g == 'all' else config.groups[g])
    offered = [p.id for p in sorted(config.producers, key=lambda p: (p.level, p.name)) if group in ('all', p.group)]
    chosen = producer_col.multiselect(
        'Produsent (tomt = alle)', offered, key='dream_producers', placeholder='Alle produsenter',
        format_func=lambda p: f'{config.by_id[p].name} · {config.levels[str(config.by_id[p].level)]}')
    kind_col, order_col = st.columns([3, 1])
    kinds = kind_col.multiselect('Plagg (tomt = alle)', list(luxury.KINDS), key='dream_kinds', placeholder='Alle plagg',
                                 format_func=lambda k: luxury.KINDS[k][0])
    order = order_col.selectbox('Sortering', list(ORDERS), key='dream_order', format_func=ORDERS.get)
    fresh_col, title_col, size_col = st.columns(3)
    fresh = fresh_col.toggle(f'Bare sett siste {FRESH_DAYS} dager', value=True, key='dream_fresh')
    title_only = title_col.toggle('Bare når tittelen nevner produsenten', key='dream_title_only')
    my_size = size_col.toggle('Skjul tydelig feil størrelse', key='dream_my_size')

    for producer_id in chosen:
        producer = config.by_id[producer_id]
        st.markdown(f'**{producer.name}** ({ship_from.name(producer.country)}): {producer.note}')

    if chosen:
        kind = kinds[0] if len(kinds) == 1 and luxury.KINDS[kinds[0]][2] else None
        calls = 'ett oppslag' if len(chosen) == 1 else f'{len(chosen)} oppslag'
        if st.button(f'🔎 Hent flere fra eBay ({calls})', key='dream_search'):
            st.session_state['dream_notice'] = _search_ebay(conn, config, chosen, kind)
            st.rerun(scope='fragment')
    else:
        st.caption('Velg én eller flere produsenter for å hente nye annonser fra eBay.')

    since = (datetime.now(timezone.utc) - timedelta(days=FRESH_DAYS)).isoformat() if fresh else ''
    body_values = body.load(conn) if my_size else None
    if my_size and not body_values:
        st.info('Legg inn kroppsmålene under 📐 Mine mål for å skjule feil størrelser.')
    wrong_size = title_size.rejecter(body_values, search_prefilter.load_config()) if body_values else None
    shown = luxury.select(_listings(conn, config), config, set(chosen) or set(offered), set(kinds), order, since, title_only,
                          wrong_size)
    if not shown:
        st.info('Ingen treff med disse valgene.')
        return
    pages = -(-len(shown) // PER_PAGE)
    if st.session_state.get('dream_page', 1) > pages:
        st.session_state['dream_page'] = pages
    page = min(int(st.number_input('Side', min_value=1, step=1, key='dream_page')), pages) if pages > 1 else 1
    st.caption(f"{len(shown)} annonse{'r' if len(shown) != 1 else ''}" + (f' · side {page} av {pages}' if pages > 1 else '')
               + ' · prisrekkefølgen bruker grove valutakurser')
    on_page = shown[(page - 1) * PER_PAGE:page * PER_PAGE]
    for start in range(0, len(on_page), COLUMNS):
        for column, listing in zip(st.columns(COLUMNS), on_page[start:start + COLUMNS]):
            with column:
                _card(conn, config, listing, price_text, md, safe_url)
