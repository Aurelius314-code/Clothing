"""Local visual UI. Run: python -m streamlit run app.py"""
import hashlib
import json
import os
import sqlite3
import re
import tempfile
from pathlib import Path
from collections import Counter
from urllib.parse import urlparse

import pandas as pd
import requests
import streamlit as st

import body
import fit
import material
import measure
import search_prefilter
import shortlist
import style
import ship_from
import group_priority
import listing_inspector
import luxury
import luxury_view
import marketplaces
import owned_import
import plan_view
import db_backup
import watcher
import tradera
import triage
from watcher import (DB, CATALOG, MAX_ATTEMPTS, REVIEW_STATUSES, connect, fingerprint, garment_types, has_flag,
                     listing_key, listing_photos, resolve_ebay_url, save_checked_measurements, set_flag,
                     store_photos, utc_now, token, _ebay_headers, ingest)

st.set_page_config(page_title='Vintage Wardrobe Watcher', page_icon='🧥', layout='wide')

PAGE_SIZE = 50
STATUS_LABELS = {'saved': '⭐ Lagret', 'rejected': 'Avvist', 'purchased': 'Kjøpt', 'unreviewed': 'Ikke vurdert'}
FIT_LABELS = {'good': 'God', 'needs_review': 'Må vurderes', 'poor': 'Problem / bør erstattes'}
DELIVERY_FILTERS = {'all': 'Alle', 'NO': 'Sendes til Norge', 'SE': 'Til Sverige-adressen'}
CONFIDENCE_LABELS = {'high': 'sikker', 'medium': 'litt usikker', 'low': '⚠️ usikker'}

# Prefilled once per database. The two trousers have no wardrobe target yet: none of the
# trouser entries in wardrobe.json describes them, so assign them in the garment register.
SEED_GARMENTS = [
    ('W001', 'British Warm overcoat', 'Dunn & Co', '', 'good', 'Crombie cloth; owned; check fit and condition', ''),
    (None, 'High-waisted pleated chinos', 'Polo Ralph Lauren', 'W38 L30', 'poor', 'Waist too tight when sitting; needs unbuttoning when driving; not a satisfactory fit', ''),
    (None, 'Second high-waisted pleated trousers', '', '', 'needs_review', 'Waist fit not yet measured or confirmed; category is provisional', '')]


def seed_garments(conn):
    """Prefill the garment register once. Deleting garments afterwards never brings these back."""
    if has_flag(conn, 'garments_seeded'):
        return
    if conn.execute('SELECT COUNT(*) FROM owned_garments').fetchone()[0] == 0:
        conn.executemany('INSERT INTO owned_garments(wardrobe_id,name,brand,size,fit,notes,image_url,created_at) VALUES(?,?,?,?,?,?,?,?)',
                         [(*garment, utc_now()) for garment in SEED_GARMENTS])
    set_flag(conn, 'garments_seeded')
    conn.commit()


def read_catalog():
    return json.loads(CATALOG.read_text(encoding='utf-8'))


def write_catalog(data):
    """Write to a temporary file first, so a crash mid-write can never leave wardrobe.json half-written."""
    fd, tmp = tempfile.mkstemp(dir=CATALOG.parent, prefix='.wardrobe-', suffix='.json')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CATALOG)
    except BaseException:
        os.unlink(tmp)
        raise


def fetch_ebay_listing(value):
    """(item number, full Browse API listing) for an eBay link or item number. One API call; only on a button press."""
    from dotenv import load_dotenv
    load_dotenv(CATALOG.parent / '.env')
    return listing_inspector.inspect(value, token(), _ebay_headers, resolve_short=resolve_ebay_url)


def safe_url(url):
    p = urlparse(url.strip())
    return p.scheme in ('https', 'http') and bool(p.netloc) and not p.username and not p.password


def md(text):
    """Escape text from eBay or DeepSeek so Streamlit shows it as written, not as markdown."""
    return re.sub(r'([\\`*_{}\[\]()#+!|<>~])', r'\\\1', str(text or ''))


def item_key_for(url):
    """Database key for a listing link: the eBay or Tradera item number, else a stable code made from the link."""
    url = url.strip()
    return (listing_key(url) or (marketplaces.listing_key(url) if marketplaces.identify(url) else None)
            or 'manual:' + hashlib.sha256(url.encode('utf-8')).hexdigest()[:24])


def manual_add(conn, title, url, seller, price, currency, image, wid, notes):
    """Save a listing entered by hand. `url` should already be resolved if it was a share link."""
    url = url.strip()
    key = item_key_for(url)
    old = conn.execute('SELECT price,currency,seller,image_url FROM listings WHERE item_id=?', (key,)).fetchone()
    # Blank optional fields keep what is already stored, e.g. the seller from an earlier API search.
    seller = seller.strip() or (old[2] if old else '')
    image = image.strip() or (old[3] if old else '')
    t = utc_now()
    conn.execute('''INSERT INTO listings(item_id,title,url,image_url,seller,price,currency,first_seen,last_seen,fingerprint)
      VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(item_id) DO UPDATE SET title=excluded.title,
      image_url=excluded.image_url,seller=excluded.seller,price=excluded.price,currency=excluded.currency,
      last_seen=excluded.last_seen,fingerprint=excluded.fingerprint''',
      (key, title, url, image, seller, price, currency, t, t, fingerprint(title, seller)))
    if wid:
        conn.execute('INSERT OR IGNORE INTO matches(item_id,wardrobe_id) VALUES(?,?)', (key, wid))
    if image and not listing_photos(conn, key):
        store_photos(conn, key, [measure.full_size_photo(image)])
    notes = notes.strip()
    if notes:
        existing = conn.execute('SELECT notes FROM listing_reviews WHERE item_id=?', (key,)).fetchone()
        existing = (existing[0] or '').strip() if existing else ''
        if notes not in existing:
            # A new note is added under the earlier ones, with the date, instead of replacing them.
            notes = f'{existing}\n{t[:10]}: {notes}' if existing else notes
            conn.execute('''INSERT INTO listing_reviews(item_id,status,notes) VALUES(?,'unreviewed',?)
              ON CONFLICT(item_id) DO UPDATE SET notes=excluded.notes''', (key, notes))
    if old is None or tuple(old[:2]) != (price, currency):
        conn.execute('INSERT OR IGNORE INTO price_history(item_id,observed_at,price,currency) VALUES(?,?,?,?)', (key, t, price, currency))
    conn.commit()
    return old is None


def money(value, currency):
    return f'{value:.2f} {currency}' if value is not None else '?'


def price_text(price, currency, options, current_bid=None, bid_count=None):
    """The price line: a buy-now price, an auction's bid (opening bid when nobody has bid yet), or both."""
    options = set((options or '').split(','))
    if 'AUCTION' not in options:
        return money(price, currency)
    buy_now = 'FIXED_PRICE' in options and price is not None and current_bid is not None and price != current_bid
    bid = current_bid if current_bid is not None else (None if 'FIXED_PRICE' in options else price)
    if bid is None:
        return f'{money(price, currency)} kjøp nå (også auksjon)'
    if bid_count == 0:
        bid_text = f'startbud {money(bid, currency)}, ingen bud ennå'
    elif bid_count:
        bid_text = f'gjeldende bud {money(bid, currency)} ({bid_count} bud)'
    else:
        bid_text = f'gjeldende bud {money(bid, currency)}'
    return f'{money(price, currency)} kjøp nå · auksjon: {bid_text}' if buy_now else f'Auksjon: {bid_text}'

# Restore before opening the database on the next Streamlit rerun.
if st.session_state.get('pending_db_restore'):
    selected = st.session_state.pop('pending_db_restore')
    try:
        db_backup.restore_backup(DB, selected)
        st.session_state['db_restore_notice'] = (True, f'Databasen er gjenopprettet fra {Path(selected).name}.')
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        hint = (' Lukk watcher.py og andre vinduer som bruker databasen, og prøv igjen.'
                if isinstance(exc, PermissionError) else '')
        st.session_state['db_restore_notice'] = (False, f'Gjenopprettingen mislyktes, databasen er uendret: {exc}.{hint}')

notice = st.session_state.pop('db_restore_notice', None)
if notice:
    (st.success if notice[0] else st.error)(notice[1])

with connect() as conn:
    if watcher.backup_error:
        st.warning(f'Den automatiske sikkerhetskopien feilet i dag: {watcher.backup_error}. Programmet virker som før, '
                   'men ta en kopi av wardrobe.sqlite3 selv før du gjør store endringer.')
    seed_garments(conn)
    catalog = read_catalog()
    items = catalog['items']
    names = {i['id']: i['name'] for i in items}

    def target_label(wid):
        if wid == luxury.TARGET:
            return luxury.TARGET_LABEL
        return 'Ikke tilordnet' if wid is None else names.get(wid, f'{wid} (finnes ikke i wardrobe.json)')

    def target_options(current=None):
        options = [None, *names]
        return options if current in options else [*options, current]

    types = garment_types(conn, items)
    types_by_target = {i['id']: measure.garment_type_for(i) for i in items}
    verdicts = fit.all_verdicts(conn, types)
    fabrics = material.all_statuses(conn)
    conditions = watcher.all_conditions(conn)
    tab_home, tab_wardrobe, tab_targets, tab_listings, tab_add, tab_fit, tab_search, tab_groups, tab_inspect, tab_europe, tab_dream = st.tabs(
        ['🏠 Oversikt', '🧥 Garderobe', '📐 Mine mål', '🔎 Annonser', '➕ Legg til annonse', '📏 Passform og historikk', '⚙️ Søkefiltre', '🏷️ Gruppeprioritet', '🔗 Inspiser eBay', '🌍 Europeiske markeder', '✨ Drømmesøk'])

    with tab_home:
        st.title('Vintage Wardrobe Watcher')
        st.caption('Din lokale vintage-garderobe. Ingen eBay-tilgang kreves for å bruke disse sidene.')
        total = sum(int(i['target_quantity']) for i in items)
        owned = sum(int(i['owned_quantity']) for i in items)
        listed = conn.execute('SELECT COUNT(*) FROM listings').fetchone()[0]
        saved = conn.execute("SELECT COUNT(*) FROM listing_reviews WHERE status='saved'").fetchone()[0]
        a, b, c, d, e = st.columns(5)
        a.metric('Planlagte enheter', total); b.metric('Registrert eid', owned); c.metric('Arkiverte annonser', listed); d.metric('Lagrede annonser', saved)
        e.metric('Annonser som passer', sum(v.colour == fit.GREEN for v in verdicts.values()))
        st.progress(min(owned / total, 1) if total else 0)
        if catalog.get('principles'):
            with st.expander('Retningslinjer for garderoben'):
                st.markdown('\n'.join(f'- {p}' for p in catalog['principles']))
        st.subheader('Neste prioriterte plagg')
        pending = sorted((i for i in items if i['enabled'] and i['owned_quantity'] < i['target_quantity']), key=lambda x: (x['priority'], x['category']))
        for i in pending[:12]:
            with st.container(border=True):
                st.markdown(f"**{i['name']}** · {i['category']} · prioritet {i['priority']}")
                st.caption(i.get('notes', ''))

    with tab_wardrobe:
        st.header('Garderobeplan')
        st.caption('Planen er delt i hovedkategorier, i rekkefølgen fra 🏷️ Gruppeprioritet. Åpne en kategori for å se '
                   'plaggene, og endre antall, prioritet og søk rett i tabellen. Endringene lagres i wardrobe.json.')
        plan_saved = st.session_state.pop('plan_saved', None)
        if plan_saved:
            st.success('Lagret: ' + ', '.join(plan_saved))
        for category, group in plan_view.grouped(items, group_priority.load()):
            with st.expander(plan_view.summary(category, group)):
                editor_key = f'plan_{category}'
                original = plan_view.rows(group)
                edited = st.data_editor(
                    pd.DataFrame(original), key=editor_key, hide_index=True, width='stretch', num_rows='fixed',
                    disabled=['ID', 'Plagg', 'Notater'],
                    column_order=['Plagg', 'Eid', 'Ønsket', 'Prioritet', 'Aktivt søk', 'Notater'],
                    column_config={
                        'Plagg': st.column_config.TextColumn('Plagg', width='medium'),
                        'Eid': st.column_config.NumberColumn('Eid', min_value=0, max_value=100, step=1),
                        'Ønsket': st.column_config.NumberColumn('Ønsket', min_value=0, max_value=100, step=1),
                        'Prioritet': st.column_config.NumberColumn('Prioritet', help='1 er høyest', min_value=1, max_value=10, step=1),
                        'Aktivt søk': st.column_config.CheckboxColumn('Aktivt søk', help='Søkes etter når du eier færre enn ønsket'),
                        'Notater': st.column_config.TextColumn('Notater', width='large'),
                    })
                edited_rows = edited.astype(object).where(edited.notna(), None).to_dict('records')
                pending = sum(row != before for row, before in zip(edited_rows, original))
                if pending and st.button(f'Lagre {pending} endring{"er" if pending > 1 else ""}', key=f'save_{category}', type='primary'):
                    changed = plan_view.apply_edits(items, edited_rows)
                    write_catalog(catalog)
                    st.session_state.pop(editor_key, None)
                    st.session_state['plan_saved'] = changed
                    st.rerun()
        st.divider()
        st.subheader('Mine faktiske plagg')
        done = st.session_state.pop('import_done', None)
        if done:
            st.success(done)
        with st.expander('📥 Registrer fra annonsen du kjøpte', expanded=bool(st.session_state.get('import_drafts'))):
            st.caption('Lim inn eBay- eller Tradera-lenker eller eBay-varenumre, én per linje. Annonser som allerede ligger i '
                       'databasen hentes derfra uten API-kall. Andre eBay-annonser hentes fra eBays API når du trykker «Hent», '
                       'men eBay slutter ofte å vise solgte annonser der. Lim da inn teksten fra annonsesiden i stedet. '
                       'Målene fra annonsen havner i notatet som annonsens mål, ikke som mål du har tatt av plagget.')
            import_links = st.text_area('Lenker eller varenumre', key='import_links', height=90)
            import_text = st.text_area('… eller teksten fra annonsesiden, med tittelen øverst', key='import_text', height=110)
            import_text_url = st.text_input('Lenken til den innlimte annonsen (valgfritt, hindrer at den registreres to ganger)',
                                            key='import_text_url')
            if st.button('Hent', key='import_fetch'):
                drafts, problems = [], []
                for value in owned_import.lines(import_links):
                    try:
                        if not owned_import.item_number(value) and not tradera.item_key(value):
                            value = resolve_ebay_url(value)  # follows ebay.us/… share links, leaves others alone
                        stored = owned_import.stored_key(conn, value)
                        if stored:
                            drafts.append(owned_import.draft_from_listing(conn, stored))
                        elif tradera.item_key(value):
                            problems.append(f'{value}: Tradera-annonsen ligger ikke i databasen. Lim inn teksten fra annonsesiden.')
                        else:
                            number, listing = fetch_ebay_listing(value)
                            drafts.append(owned_import.draft_from_item(listing, number))
                    except requests.HTTPError as exc:
                        code = exc.response.status_code if exc.response is not None else '?'
                        problems.append(f'{value}: ' + ('eBay viser ikke annonsen i API-et lenger (solgt eller avsluttet). '
                                                        'Lim inn teksten fra annonsesiden.' if code == 404 else f'eBay svarte {code}.'))
                    except (ValueError, LookupError, RuntimeError, requests.RequestException) as exc:
                        problems.append(f'{value}: {exc}')
                if import_text.strip():
                    try:
                        drafts.append(owned_import.draft_from_text(import_text, import_text_url.strip()))
                    except ValueError as exc:
                        problems.append(str(exc))
                st.session_state['import_drafts'] = drafts
                st.session_state['import_problems'] = problems
                st.rerun()
            for problem in st.session_state.get('import_problems', []):
                st.warning(problem)
            drafts = st.session_state.get('import_drafts', [])
            for n, draft in enumerate(drafts):
                form_key = draft.get('key') or f'text{n}'
                with st.container(border=True):
                    if owned_import.already_registered(conn, draft.get('key')):
                        st.info(f"Allerede registrert fra denne annonsen: {md(draft['title'])}")
                        continue
                    pic, fields = st.columns([1, 3])
                    if draft['image_url'] and safe_url(draft['image_url']):
                        pic.image(draft['image_url'], width=150)
                    pic.caption(owned_import.SOURCE_LABELS.get(draft['source'], draft['source']))
                    suggested = owned_import.suggest_target(draft['title'], items, draft['matched'])
                    kind = types_by_target.get(suggested)
                    options = target_options()
                    with fields.form(f'import_form_{form_key}'):
                        name = st.text_input('Navn på plagget', value=draft['title'][:120], key=f'in_{form_key}')
                        wid = st.selectbox('Tilhører garderobemål', options, format_func=target_label, key=f'iw_{form_key}',
                                           index=options.index(suggested) if suggested in options else 0)
                        x, y = st.columns(2)
                        brand = x.text_input('Merke', value=draft['brand'], key=f'ib_{form_key}')
                        size = y.text_input('Størrelse', value=draft['size'], key=f'is_{form_key}')
                        rating = st.selectbox('Passform', list(FIT_LABELS), format_func=FIT_LABELS.get, key=f'if_{form_key}')
                        notes = st.text_area('Notater om passform, tilstand og mål', value=owned_import.notes_for(draft, kind),
                                             height=110, key=f'it_{form_key}')
                        bump = st.checkbox('Tell det med under «Antall eid» i garderobeplanen', value=True, key=f'ic_{form_key}')
                        if st.form_submit_button('Registrer plagget'):
                            _, created = owned_import.register(conn, draft, wid, name, brand, size, rating, notes, draft['image_url'])
                            message = f'Registrert: {name}.' if created else 'Den annonsen var allerede registrert.'
                            if created and bump and wid:
                                count = owned_import.bump_owned(catalog, wid)
                                if count is not None:
                                    write_catalog(catalog)
                                    message += f' «Antall eid» for {target_label(wid)} er nå {count}.'
                            st.session_state['import_drafts'] = [d for i, d in enumerate(drafts) if i != n]
                            st.session_state['import_done'] = message
                            st.rerun()
        with st.form('add_garment'):
            name = st.text_input('Navn på plagget')
            wid = st.selectbox('Tilhører garderobemål', target_options(), format_func=target_label)
            x, y = st.columns(2)
            brand = x.text_input('Merke'); size = y.text_input('Størrelse')
            rating = st.selectbox('Passform', list(FIT_LABELS), format_func=FIT_LABELS.get)
            notes = st.text_area('Notater om passform, tilstand og mål')
            image = st.text_input('Bilde-URL (valgfritt)')
            if st.form_submit_button('Registrer plagg'):
                if not name.strip(): st.error('Oppgi navn')
                elif image and not safe_url(image): st.error('Ugyldig bilde-URL')
                else:
                    conn.execute('INSERT INTO owned_garments(wardrobe_id,name,brand,size,fit,notes,image_url,created_at) VALUES(?,?,?,?,?,?,?,?)', (wid, name, brand, size, rating, notes, image, utc_now()))
                    conn.commit(); st.success('Plagg registrert. Antall eid i garderobeplanen oppdateres separat.'); st.rerun()
        garments = conn.execute('SELECT garment_id,wardrobe_id,name,brand,size,fit,notes,image_url FROM owned_garments ORDER BY garment_id DESC').fetchall()
        for gid, gwid, n, br, sz, rating, note, img in garments:
            with st.container(border=True):
                st.markdown(f'**{n}** · {br} · {sz} · {FIT_LABELS.get(rating, rating)}')
                st.caption(note)
                if img and safe_url(img): st.image(img, width=180)
                options = target_options(gwid)
                left, right = st.columns([3, 1], vertical_alignment='bottom')
                new_wid = left.selectbox('Garderobemål', options, index=options.index(gwid), format_func=target_label, key=f'gw{gid}')
                if right.button('Lagre garderobemål', key=f'gws{gid}', disabled=new_wid == gwid):
                    conn.execute('UPDATE owned_garments SET wardrobe_id=? WHERE garment_id=?', (new_wid, gid)); conn.commit(); st.rerun()
                if st.button('Slett denne registreringen', key='delg' + str(gid)):
                    conn.execute('DELETE FROM owned_garment_sources WHERE garment_id=?', (gid,)); conn.execute('DELETE FROM owned_garments WHERE garment_id=?', (gid,)); conn.commit(); st.rerun()

    with tab_targets:
        st.header('Mine mål')
        st.caption('Områdene her avgjør trafikklyset på annonsene. De er fylt ut fra kroppsmålene nederst på siden, pluss '
                   'bevegelsesvidde for hver type plagg, og følger med når du endrer kroppsmålene. Skriver du et annet tall '
                   '(flate mål i cm), gjelder det i stedet for standarden. Tøm begge feltene hvis målet ikke skal vurderes.')
        if st.session_state.pop('targets_saved', None):
            st.success('Målene er lagret, og trafikklysene er oppdatert.')
        kind = st.selectbox('Type plagg', list(measure.TYPE_LABELS), format_func=measure.TYPE_LABELS.get, key='target_kind')
        current = fit.load_targets(conn).get(kind, {})
        defaults = body.garment_ranges(conn).get(kind, {})
        with st.form(f'targets_{kind}'):
            entered = {}
            for name in measure.MEASUREMENTS[kind]:
                label = measure.LABELS[name] + (' (flatt)' if name in measure.WIDTHS else '')
                must = ' Må være kjent for grønt lys.' if name in fit.KEY[kind] else ''
                info, low_col, high_col = st.columns([3, 1, 1])
                info.markdown(f'**{label}**')
                info.caption(f'{measure.help_for(kind, name)}. {fit.rule_hint(kind, name)}.{must}')
                if name in defaults:
                    standard = f'{defaults[name][0]:g}–{defaults[name][1]:g} cm'
                    info.caption(f'Fra kroppsmålene: {standard}' if current.get(name) == defaults[name]
                                 else f'Eget område. Kroppsmålene gir {standard}')
                # The fields start empty (value=None) and are filled from the saved targets, because a
                # field that starts with a number can't be emptied again in the browser.
                for key, saved in zip((f't_{kind}_{name}_lo', f't_{kind}_{name}_hi'), current.get(name, (None, None))):
                    if key not in st.session_state:
                        st.session_state[key] = saved
                entered[name] = (
                    low_col.number_input('Fra (cm)', min_value=0.0, max_value=measure.MAX_INPUT_CM, value=None, step=0.5, format='%.1f', key=f't_{kind}_{name}_lo'),
                    high_col.number_input('Til (cm)', min_value=0.0, max_value=measure.MAX_INPUT_CM, value=None, step=0.5, format='%.1f', key=f't_{kind}_{name}_hi'))
            if st.form_submit_button('Lagre mine mål'):
                wrong = [measure.LABELS[n] for n, (lo, hi) in entered.items() if lo is not None and hi is not None and lo > hi]
                if wrong:
                    st.error('«Fra» er større enn «Til» for: ' + ', '.join(wrong))
                else:
                    fit.save_targets(conn, kind, entered)
                    st.session_state['targets_saved'] = True
                    st.rerun()
        counts = Counter(v.colour for item_id, v in verdicts.items() if types.get(item_id) == kind)
        if counts:
            st.caption(f'{measure.TYPE_LABELS[kind]} i arkivet nå: ' + ' · '.join(f'{fit.LABELS[c]} {counts[c]}' for c in fit.COLOURS if counts[c]))

        st.divider()
        st.subheader('Kroppsmål fra skredderen')
        st.caption('Mål av kroppen din, ikke av et plagg. De lagres bare i den lokale databasen, aldri i repoet, og er '
                   'grunnlaget for områdene over: appen legger til bevegelsesvidde for hver type plagg. Omkrets er '
                   'hele veien rundt. La et felt stå tomt hvis målet mangler.')
        if st.session_state.pop('body_saved', None):
            st.success('Kroppsmålene er lagret lokalt.')
        saved_body = body.load(conn)
        with st.form('body_measurements'):
            meta_left, meta_right = st.columns(2)
            body_source = meta_left.text_input('Målt av', value='Skredder', key='body_source')
            body_date = meta_right.date_input('Dato', value=None, format='DD.MM.YYYY', key='body_date')
            entered_body = {}
            # Loop names are prefixed with body_ so they can't overwrite variables used further down the page.
            for body_group, body_items in body.GROUPS:
                st.markdown(f'**{body_group}**')
                body_cols = st.columns(3)
                for body_i, (body_name, body_label, body_kind) in enumerate(body_items):
                    body_key = f'body_{body_name}'
                    # Filled from the database the first time, like the ranges above, so an empty field means unknown.
                    if body_key not in st.session_state:
                        st.session_state[body_key] = (saved_body.get(body_name) or {}).get('value_cm')
                    body_suffix = ' (omkrets)' if body_kind == body.CIRCUMFERENCE else ''
                    entered_body[body_name] = body_cols[body_i % 3].number_input(
                        f'{body_label}{body_suffix}, cm', min_value=0.0, max_value=body.MAX_CM, value=None, step=0.5,
                        format='%.1f', key=body_key)
            if st.form_submit_button('Lagre kroppsmål'):
                try:
                    body.save(conn, entered_body, body_source, body_date)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.session_state['body_saved'] = True
                    # The range fields above keep their old numbers otherwise, and saving them would store those.
                    for key in [k for k in st.session_state if str(k).startswith('t_')]:
                        del st.session_state[key]
                    st.rerun()
        if saved_body:
            st.caption('«Flatt, uten vidde» er halve omkretsen: et plagg må være bredere enn dette flatt, '
                       'og områdene over legger til vidden.')
            st.dataframe([{'Mål': body.LABELS[n], 'cm': saved_body[n]['value_cm'],
                           'Flatt, uten vidde': body.flat_equivalent(n, saved_body[n]['value_cm']),
                           'Målt av': saved_body[n]['source'], 'Dato': saved_body[n]['measured_on']}
                          for n in body.ORDER if n in saved_body], hide_index=True, width='stretch')

    with tab_listings:
        st.header('Annonsearkiv')
        st.caption('Gamle annonser beholdes, også når de ikke lenger er aktive på eBay eller Tradera.')
        bought = st.session_state.pop('bought_saved', None)
        if bought:
            st.success(bought[1])
        top_left, top_mid, top_right, top_delivery = st.columns([1, 2, 1, 1])
        filter_status = top_left.selectbox('Vurdering', ['candidates', 'Alle', *REVIEW_STATUSES],
                                           format_func=lambda s: 'Ikke kjøpt / avvist' if s == 'candidates' else STATUS_LABELS.get(s, s))
        colours = top_mid.multiselect('Trafikklys', list(fit.COLOURS), default=[fit.GREEN, fit.YELLOW, fit.GREY],
                                      format_func=fit.LABELS.get, key='listing_colours')
        order = top_right.selectbox('Sortering', ['best', 'newest'], key='listing_order',
                                    format_func={'newest': 'Nyeste først', 'best': 'Beste kandidater først'}.get)
        delivery_filter = top_delivery.selectbox('Levering', ['all', 'NO', 'SE'], key='listing_delivery',
                                                 format_func=DELIVERY_FILTERS.get)
        shown_fabrics = st.multiselect('Stoff (ytterstoffet, lest fra lappen og teksten)', list(material.STATUSES),
                                       default=list(material.DEFAULT_SHOWN), format_func=material.LABELS.get,
                                       key='listing_fabrics')
        matched = {}
        for item_id, wid in conn.execute('SELECT item_id, wardrobe_id FROM matches'):
            matched.setdefault(item_id, []).append(wid)
        in_use = {wid for wids in matched.values() for wid in wids}
        target_choices = [wid for wid in names if wid in in_use] + sorted(in_use - set(names)) + [None]
        target_col, origin_col = st.columns([3, 1])
        shown_targets = target_col.multiselect('Garderobemål (tomt = alle)', target_choices, default=[],
                                               format_func=target_label, key='listing_targets',
                                               placeholder='Alle garderobemål')
        origin = origin_col.selectbox('Sendes fra', list(ship_from.FILTERS), format_func=ship_from.FILTERS.get,
                                      key='listing_origin')
        conditions, args = [], []
        if filter_status == 'candidates':
            conditions.append("COALESCE(r.status,'unreviewed') IN ('unreviewed','saved')")
        elif filter_status != 'Alle':
            conditions.append("COALESCE(r.status,'unreviewed')=?"); args.append(filter_status)
        if delivery_filter == 'SE':
            conditions.append("l.delivery_country='SE'")
        elif delivery_filter == 'NO':
            conditions.append("COALESCE(l.delivery_country,'') != 'SE'")
        origin_condition, origin_args = ship_from.sql_condition(origin)
        if origin_condition:
            conditions.append(origin_condition); args.extend(origin_args)
        where = ('WHERE ' + ' AND '.join(conditions)) if conditions else ''
        candidates = [i for (i,) in conn.execute(
            f'SELECT l.item_id FROM listings l LEFT JOIN listing_reviews r ON l.item_id=r.item_id {where} ORDER BY l.first_seen DESC', args)]
        if shown_targets:
            wanted_targets = set(shown_targets)
            candidates = [i for i in candidates if wanted_targets & set(matched.get(i) or [None])]
        unknown = fit.Verdict(fit.GREY, [], {})
        no_fabric = (material.UNKNOWN, '', [])
        by_light = [i for i in candidates if verdicts.get(i, unknown).colour in colours]
        selected = [i for i in by_light if fabrics.get(i, no_fabric)[0] in shown_fabrics]
        hidden = len(candidates) - len(by_light)
        hidden_fabric = len(by_light) - len(selected)
        loud = style.matcher()
        preferred = style.matcher(kind='preferred')
        if order == 'best':
            ranks = shortlist.all_ranks(conn, types, verdicts, selected)
            titles = dict(conn.execute('SELECT item_id, title FROM listings'))
            loud_ids = {item_id for item_id, title in titles.items() if loud(title)}
            texts = dict(conn.execute('SELECT item_id, listing_text FROM listing_triage'))
            texts.update(conn.execute("SELECT item_id, listing_text FROM listing_analysis WHERE COALESCE(listing_text,'') != ''"))
            liked_ids = {i for i in selected if preferred((titles.get(i) or '') + '\n' + (texts.get(i) or ''))}
            # Stable: newest first within a rank. A loud pattern in the title moves a listing after the plain ones
            # with the same rank, a preferred cloth before them; nothing is hidden.
            selected.sort(key=lambda i: (ranks.get(i, (5, 0))[0], i in loud_ids, i not in liked_ids, ranks.get(i, (5, 0))[1:]))
            st.caption('Rangering inkluderer lovende selgermål og merke-/fiberord. Trafikklyset er fortsatt kun basert på manuelt kontrollerte mål; sjekk alltid om annonsen er aktiv.')
        total = len(selected)
        pages = max(1, -(-total // PAGE_SIZE))
        # One remembered page per filter. The widget's label and limits never change, so Streamlit keeps
        # the page when the count changes (for example after rejecting a listing); it only moves back
        # when the page no longer exists.
        page_key = (f'listing_page_{filter_status}_{"-".join(sorted(colours))}_{order}_{delivery_filter}'
                    f'_{"-".join(sorted(shown_fabrics))}_{"-".join(sorted(str(t) for t in shown_targets))}_{origin}')
        if st.session_state.get(page_key, 1) > pages:
            st.session_state[page_key] = pages
        page = min(int(st.number_input('Side', min_value=1, step=1, key=page_key)), pages) if pages > 1 else 1
        hidden_text = (f' · {hidden} skjult av trafikklys-filteret' if hidden else '') + \
                      (f' · {hidden_fabric} skjult av stoff-filteret' if hidden_fabric else '')
        if origin != ship_from.ALL:
            no_country = conn.execute('SELECT COUNT(*) FROM listings WHERE item_country IS NULL').fetchone()[0]
            if no_country:
                hidden_text += (f' · {no_country} uten kjent land er ikke med (landet hentes neste gang et søk '
                                'finner dem)')
        st.caption((f'Side {page} av {pages} · ' if pages > 1 else '') + f'{total} annonser{hidden_text}')
        page_ids = selected[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]
        rows = []
        if page_ids:
            by_id = {row[0]: row for row in conn.execute(f'''SELECT l.item_id,l.title,l.url,l.image_url,l.seller,l.price,l.currency,
              l.shipping_cost,l.shipping_currency,l.buying_options,l.first_seen,l.last_seen,
              COALESCE(r.status,'unreviewed'),COALESCE(r.notes,l.notes,''),
              (SELECT COUNT(*) FROM listings x WHERE x.fingerprint=l.fingerprint),l.current_bid,l.bid_count,
              l.delivery_country,l.shipping_checked_at,l.item_country
              FROM listings l LEFT JOIN listing_reviews r ON l.item_id=r.item_id
              WHERE l.item_id IN ({','.join('?' * len(page_ids))})''', page_ids)}
            rows = [by_id[i] for i in page_ids]
        targets = fit.load_targets(conn)
        ids = [row[0] for row in rows]
        marks = ','.join('?' * len(ids))
        readings, analyses, photos, text_checks = {}, {}, {}, {}
        if ids:
            for r in conn.execute(f'''SELECT item_id,name,value_cm,raw_value,raw_unit,flat,source,confidence,note,verification_status
                    FROM listing_measurements WHERE item_id IN ({marks})''', ids):
                readings.setdefault(r[0], []).append(r[1:])
            analyses = {r[0]: r[1:] for r in conn.execute(
                f'SELECT item_id,status,attempts,error,listing_text FROM listing_analysis WHERE item_id IN ({marks})', ids)}
            text_checks = {r[0]: r[1:] for r in conn.execute(
                f'SELECT item_id,status,listing_text FROM listing_triage WHERE item_id IN ({marks})', ids)}
            for item_id, photo_url in conn.execute(
                    f'SELECT item_id,url FROM listing_photos WHERE item_id IN ({marks}) ORDER BY item_id,position', ids):
                photos.setdefault(item_id, []).append(photo_url)
        for (iid, title, url, img, seller, price, currency, ship, ship_currency, options,
             first, last, status, notes, similar, current_bid, bid_count, delivery, shipping_checked, country) in rows:
            with st.container(border=True):
                left, right = st.columns([1, 4])
                with left:
                    if img and safe_url(img): st.image(img, width='stretch')
                with right:
                    st.markdown(f'**{md(title)}**')
                    pattern = loud(title)
                    if pattern:
                        st.caption(f'🎨 Mønster i tittelen («{md(pattern)}»): flyttet ned i køen, ikke skjult')
                    verdict = verdicts.get(iid, unknown)
                    reasons = '; '.join(verdict.reasons)
                    st.markdown(f'{fit.LABELS[verdict.colour]}' + (f' – {reasons}' if reasons else ''))
                    fabric_status, fabric_text, fabric_sources = fabrics.get(iid, no_fabric)
                    fabric_from = ', '.join(s.replace('photo', 'bilde').replace('text', 'teksten') for s in fabric_sources)
                    st.markdown(f'Stoff: {material.LABELS[fabric_status]}' + (f' – {md(fabric_text)}' if fabric_text else '')
                                + (f' ({fabric_from})' if fabric_from else ''))
                    if iid in conditions:
                        st.markdown(f'Tilstand: {md(measure.condition_text(*conditions[iid]))}')
                    shown_price = price_text(price, currency, options, current_bid, bid_count)
                    to_sweden = delivery == 'SE'
                    if ship is not None:
                        shown_price += f" + frakt{' i Sverige' if to_sweden else ''} {money(ship, ship_currency)}"
                    elif to_sweden and shipping_checked:
                        shown_price += ' + frakt: ikke oppgitt (kanskje bare henting)'
                    elif to_sweden:
                        shown_price += ' + frakt i Sverige (se annonsen)'
                    elif iid.startswith(tradera.KEY_PREFIX):
                        shown_price += ' + frakt til Norge (se annonsen)'
                    if to_sweden:
                        shown_price = '📦 **Til Sverige-adressen** · ' + shown_price
                    st.markdown(f'{shown_price} · {md(seller) or "Ukjent selger"} · {STATUS_LABELS.get(status, status)}')
                    if url and safe_url(url): st.link_button('Åpne annonse', url)
                    source_name = 'Tradera' if iid.startswith(tradera.KEY_PREFIX) else 'eBay' if iid.startswith('v1|') else 'Lagt inn manuelt'
                    belongs_to = ', '.join(target_label(wid) for wid in matched.get(iid) or [None])
                    sent_from = f'Sendes fra {ship_from.name(country)}' + ('' if not country or country in ship_from.EUROPE
                                                                             else ' ✈️')
                    st.caption(f'{source_name} · {sent_from} · {belongs_to} · Først sett: {first} · Sist sett: {last}')
                    if similar > 1: st.warning(f'{similar} annonser med samme selger og normalisert tittel – mulig relisting, ikke bekreftet.')
                    found = sorted(readings.get(iid, []), key=lambda r: measure.ORDER.index(r[0]))
                    analysis = analyses.get(iid)
                    if found:
                        lines = []
                        wanted = targets.get(types.get(iid), {})
                        for name, value_cm, raw_value, raw_unit, flat, source, confidence, note, verification_status in found:
                            label = measure.LABELS.get(name, name) + (' (flatt)' if name in measure.WIDTHS else '')
                            raw = f'{raw_value:g} {raw_unit}' + (', målt rundt' if name in measure.WIDTHS and not flat else '')
                            where_from = source.replace('photo', 'bilde').replace('text', 'teksten').replace('manual', 'lagt inn av deg')
                            dot = fit.DOTS[verdict.per_reading[name][0]] + ' ' if name in verdict.per_reading else ''
                            status_text = {'provisional': 'AI-estimat – ikke verifisert', 'seller_unverified': 'Oppgitt av selger – ikke verifisert', 'legacy_unverified': 'Eldre måling – ikke verifisert', 'human_verified': 'Manuelt verifisert'}.get(verification_status, 'Ikke verifisert')
                            line = f'- {dot}{label}: **{value_cm:.1f} cm** ({raw}) · {where_from} · {status_text} · {CONFIDENCE_LABELS.get(confidence, confidence)}'
                            if name in wanted:
                                low, high = wanted[name]
                                line += ' · mål ' + (f'{low:g}–{high:g}' if low is not None and high is not None
                                                     else f'minst {low:g}' if low is not None else f'høyst {high:g}') + ' cm'
                            lines.append(line + (f' – {md(note)}' if note else ''))
                        st.markdown('**Mål fra annonsen (AI-mål er ikke verifiserte passformmål)**\n' + '\n'.join(lines))
                        st.caption('Bare mål du har kontrollert gir trafikklys. Sjekk dem under «Kontroller mål».')
                    elif analysis and analysis[0] == 'ok':
                        st.caption('Mål fra annonsen: ingen mål vist i bildene eller teksten.')
                    elif not analysis and iid not in text_checks:
                        st.caption('Ikke tekstsjekket eller analysert ennå.')
                    elif analysis and analysis[0] == 'error':
                        retry = 'prøves igjen ved neste analyse' if analysis[1] < MAX_ATTEMPTS else f'gitt opp etter {MAX_ATTEMPTS} forsøk'
                        st.caption(f'Måling feilet: {md(analysis[2])} ({retry})')
                    shown = photos.get(iid) or ([measure.full_size_photo(img)] if img and safe_url(img) else [])
                    if shown and st.toggle(f'Vis bilder ({len(shown)})', key='ph' + iid):
                        st.image(shown, width=240, caption=[f'Bilde {n}' for n in range(1, len(shown) + 1)])
                    if not analysis and iid in text_checks and types.get(iid):
                        state = triage.GONE if text_checks[iid][0] == triage.GONE else triage.verdict(
                            types[iid], [(r[0], r[1], r[6], r[8]) for r in found], targets)[0]
                        st.caption(triage.LABELS[state])
                    seller_text = (analysis[3] if analysis else '') or (text_checks[iid][1] if iid in text_checks else '')
                    cloth = preferred(title + '\n' + (seller_text or ''))
                    if cloth:
                        st.caption(f'🧵 Foretrukket stoff nevnt av selgeren («{md(cloth)}»): flyttet opp i køen')
                    if seller_text and st.toggle('Vis selgerens beskrivelse', key='tx' + iid):
                        st.text(seller_text)
                    kind = types.get(iid)
                    if kind in measure.MEASUREMENTS:
                        saved = st.session_state.get('checked_saved')
                        if saved and saved[0] == iid:
                            st.session_state.pop('checked_saved')
                            st.success(f'{saved[1]} mål oppdatert. Trafikklyset bruker nå de kontrollerte målene.' if saved[1] else 'Ingen endringer.')
                        checked_count = sum(r[8] == 'human_verified' for r in found)
                        with st.expander('✔️ Kontroller mål' + (f' ({checked_count} av {len(found)} kontrollert)' if found else '')):
                            st.caption('Sjekk hvert mål mot bildet eller teksten i annonsen, i cm med bredder flatt. Kryss av for '
                                       'mål som stemmer, rett tall som er feil, tøm feltet for å fjerne et feil mål, eller fyll inn '
                                       'mål analysen ikke fant. Rettede og nye mål lagres som kontrollert.')
                            by_name = {r[0]: r for r in found}
                            with st.form('check' + iid):
                                entries = {}
                                for name in measure.MEASUREMENTS[kind]:
                                    row = by_name.get(name)
                                    label = measure.LABELS[name] + (' (flatt)' if name in measure.WIDTHS else '')
                                    value_col, check_col = st.columns([3, 1], vertical_alignment='bottom')
                                    value = value_col.number_input(label, min_value=0.0, max_value=measure.MAX_INPUT_CM, value=float(row[1]) if row else None,
                                                                   step=0.5, format='%.1f', key=f'cv_{iid}_{name}')
                                    checked = check_col.checkbox('Kontrollert', value=bool(row and row[8] == 'human_verified'),
                                                                 key=f'cc_{iid}_{name}', disabled=row is None)
                                    entries[name] = (value, checked)
                                if st.form_submit_button('Lagre kontroll'):
                                    st.session_state['checked_saved'] = (iid, save_checked_measurements(conn, iid, kind, entries))
                                    st.rerun()
                    with st.form('review' + iid):
                        choice = st.selectbox('Vurdering', REVIEW_STATUSES, index=REVIEW_STATUSES.index(status) if status in REVIEW_STATUSES else 0,
                                              format_func=STATUS_LABELS.get, key='rs' + iid)
                        comment = st.text_area('Begrunnelse / notater', value=notes, key='rn' + iid, height=80)
                        if st.form_submit_button('Lagre vurdering'):
                            conn.execute('''INSERT INTO listing_reviews(item_id,status,notes) VALUES(?,?,?) ON CONFLICT(item_id)
                              DO UPDATE SET status=excluded.status,notes=excluded.notes''', (iid, choice, comment))
                            conn.commit(); st.rerun()
                    bought_box = None
                    if owned_import.already_registered(conn, iid):
                        st.caption('🧥 Registrert under «Mine faktiske plagg».')
                    else:
                        bought_box = st.popover('🧥 Jeg kjøpte denne')
                        bought_box.caption('Merker annonsen som kjøpt, legger plagget inn under «Mine faktiske plagg» med '
                                           'annonsens mål i notatet og øker «Antall eid» i garderobeplanen med én. Passformen '
                                           'settes til «Må vurderes» til plagget er kommet.')
                    if bought_box is not None and bought_box.button('Ja, registrer plagget', key='bought' + iid):
                        draft = owned_import.draft_from_listing(conn, iid)
                        wid = owned_import.suggest_target(draft['title'], items, draft['matched'])
                        _, created = owned_import.register(conn, draft, wid, draft['title'][:120], draft['brand'], draft['size'],
                                                           'needs_review', owned_import.notes_for(draft, types_by_target.get(wid)),
                                                           draft['image_url'])
                        message = 'Registrert under «Mine faktiske plagg» og merket som kjøpt.'
                        if created and wid and owned_import.bump_owned(catalog, wid) is not None:
                            write_catalog(catalog)
                            message += f' «Antall eid» for {target_label(wid)} er økt med én.'
                        st.session_state['bought_saved'] = (iid, message)
                        st.rerun()
        if not rows: st.info('Ingen annonser i dette utvalget ennå.')

    with tab_add:
        st.header('Manuell annonseimport')
        st.caption('Samme eBay- eller Tradera-annonse oppdaterer den eksisterende registreringen, også om lenken har andre '
                   'sporingsparametere eller er en delelenke fra eBay-appen (ebay.us/…, ebay.io/…). Bildene og målene hentes '
                   'ved neste analyse. Tradera-priser er i SEK.')
        with st.form('manual'):
            title = st.text_input('Annonsetittel *')
            url = st.text_input('Annonse-URL *')
            x, y, z = st.columns(3)
            seller = x.text_input('Selger (valgfritt)')
            price = y.number_input('Pris (uten frakt)', min_value=0.0, step=5.0)
            currency = z.selectbox('Valuta', ['GBP', 'USD', 'EUR', 'NOK', 'SEK', 'DKK'])
            image = st.text_input('Bilde-URL (valgfritt)')
            wid = st.selectbox('Match garderobemål', list(names), format_func=lambda x: names[x])
            notes = st.text_area('Notater')
            if st.form_submit_button('Lagre annonse'):
                if not title.strip() or not safe_url(url): st.error('Oppgi tittel og gyldig http(s)-URL.')
                elif image and not safe_url(image): st.error('Ugyldig bilde-URL.')
                else:
                    try:
                        url = resolve_ebay_url(url.strip())
                    except requests.RequestException:
                        st.warning('Klarte ikke å følge delelenken, så annonsen lagres med lenken slik den er. '
                                   'Den kan da dukke opp to ganger hvis søket finner den senere.')
                    fresh = manual_add(conn, title.strip(), url, seller, float(price), currency, image, wid, notes)
                    st.success('Ny annonse registrert.' if fresh else 'Eksisterende annonse oppdatert.')

    with tab_fit:
        st.header('Passform og prishistorikk')
        st.subheader('Passformreferanser')
        problems = conn.execute("SELECT name,brand,size,fit,notes FROM owned_garments WHERE fit IN ('poor','needs_review') ORDER BY fit DESC, name").fetchall()
        for n, br, sz, rating, note in problems:
            st.info(f"**{n}**{' · ' + br if br else ''}{' · ' + sz if sz else ''} – {FIT_LABELS.get(rating, rating)}" + (f'\n\n{note}' if note else ''))
        if not problems:
            st.caption('Ingen registrerte plagg er markert med passformproblemer.')
        st.caption('Bruk faktiske mål, ikke bare etikettstørrelse.')
        st.subheader('Prishistorikk')
        histories = conn.execute('''SELECT p.item_id,l.title,p.observed_at,p.price,p.currency FROM price_history p
          LEFT JOIN listings l ON p.item_id=l.item_id ORDER BY p.observed_at DESC LIMIT 300''').fetchall()
        if histories:
            st.dataframe([{'Annonse': r[1], 'Dato': r[2], 'Pris': r[3], 'Valuta': r[4]} for r in histories], hide_index=True, width='stretch')
        else: st.caption('Ingen prisobservasjoner ennå.')
        st.subheader('Sikkerhetskopier av databasen')
        st.caption('Automatisk SQLite-kopi ved første oppstart hver dag. Beholder 14 daglige, 8 ukentlige og 6 månedlige versjoner. Kopiene ligger i backups/ på samme disk.')
        if st.button('Lag sikkerhetskopi nå', key='backup_now'):
            try:
                created = db_backup.create_backup(DB, force=True)
                db_backup.prune_backups(DB)
                st.success(f'Verifisert kopi opprettet: {created.name}')
            except (OSError, RuntimeError, sqlite3.Error) as exc:
                st.error(f'Kunne ikke lage sikkerhetskopi: {exc}')
        backups = db_backup.list_backups(DB)
        if backups:
            chosen = st.selectbox('Velg sikkerhetskopi', backups, format_func=lambda p: p.name, key='backup_choice')
            st.download_button('Last ned valgt databasekopi', chosen.read_bytes(), file_name=chosen.name,
                               mime='application/vnd.sqlite3')
            st.warning('Gjenoppretting erstatter den aktive databasen. En sikkerhetskopi av nåværende database opprettes først.')
            confirm = st.checkbox('Jeg forstår at nåværende database blir erstattet', key='restore_confirm')
            if st.button('Gjenopprett valgt kopi', disabled=not confirm, key='restore_backup'):
                st.session_state['pending_db_restore'] = str(chosen)
                st.rerun()
        else:
            st.caption('Ingen sikkerhetskopier ennå.')
        st.download_button('Last ned garderobeplan (JSON)', CATALOG.read_bytes(), file_name='wardrobe_backup.json', mime='application/json')
        st.caption('Oppbevar gjerne en ekstra kopi på en annen disk eller i OneDrive. JSON-planen lagres separat fra SQLite.')

    with tab_search:
        st.header('eBay-søkefiltre')
        st.caption('Filtrene brukes neste gang watcher.py søker på eBay. Ingen DeepSeek-kall gjøres her. '
                   'Ukjente størrelser og manglende prisinformasjon beholdes.')
        settings = search_prefilter.load_config()
        kinds = [('knitwear', 'Gensere og strikk'), ('trousers', 'Bukser'),
                 ('jacket', 'Jakker og blazere'), ('coat', 'Frakker'),
                 ('waistcoat', 'Vester'), ('shirt', 'Skjorter')]
        with st.form('search_filters_form'):
            enabled = st.checkbox('Aktiver søkefiltre', value=bool(settings.get('enabled', False)))
            st.caption('eBay bruker prisgrensen i valgt valuta, ikke NOK-konvertering. '
                       'Frakt og importavgifter inngår ikke i prisgrensen.')
            edited = {}
            for kind, label in kinds:
                current = settings.get('garment_types', {}).get(kind, {})
                with st.expander(label, expanded=(kind == 'knitwear')):
                    currency = st.selectbox('Valuta', ['GBP', 'USD', 'EUR', 'NOK'],
                                            index=['GBP', 'USD', 'EUR', 'NOK'].index(
                                                current.get('price_currency', 'GBP')
                                                if current.get('price_currency', 'GBP') in ['GBP', 'USD', 'EUR', 'NOK']
                                                else 'GBP'), key='filter_currency_' + kind)
                    price_enabled = st.checkbox('Bruk maksimalpris', value=current.get('max_item_price') is not None,
                                                key='filter_price_on_' + kind)
                    price = st.number_input('Maksimal annonsepris', min_value=1.0,
                                            value=float(current.get('max_item_price') or 150.0),
                                            step=10.0, key='filter_price_' + kind)
                    excluded = st.text_input('Utelukk titler med (kommadelt)',
                                              value=', '.join(current.get('exclude_title_terms', [])),
                                              key='filter_exclude_' + kind)
                    edited[kind] = {
                        'max_item_price': price if price_enabled else None,
                        'price_currency': currency,
                        'exclude_title_terms': [w.strip() for w in excluded.split(',') if w.strip()]
                    }
            if st.form_submit_button('Lagre søkefiltre'):
                settings['enabled'] = enabled
                settings['garment_types'] = {**settings.get('garment_types', {}), **edited}
                search_prefilter.save_config(settings)
                st.success('Søkefiltre lagret. De gjelder fra neste eBay-søk.')
        st.caption('For å se antall annonser funnet og forkastet, kjør watcher.py i terminalen. '
                   'Søkestatistikk lagres foreløpig ikke mellom kjøringer.')
        st.subheader('Stoff som flyttes opp')
        st.caption('Annonser der tittelen eller selgerens tekst nevner et av disse ordene, kommer først blant like gode: '
                   'i køen til bildeanalysen og under Annonser. At selgeren skriver «melton» er ikke bevis på stoffet.')
        with st.form('preferred_form'):
            liked_words = st.text_area('Ord (kommadelt)', value=', '.join(style.load(kind='preferred')), height=80,
                                       key='preferred_words')
            save_col, reset_col = st.columns(2)
            if save_col.form_submit_button('Lagre stofford'):
                style.save(preferred=liked_words.split(','))
                st.success('Lagret.')
            if reset_col.form_submit_button('Tilbakestill stoffordene'):
                style.save(preferred=style.DEFAULT_PREFERRED)
                st.success('Standardlisten er lagret.')
        st.subheader('Mønstre som flyttes ned')
        st.caption('Annonser med et av disse ordene i tittelen kommer etter de ensfargede: sist i køen til bildeanalysen, '
                   'og etter ensfargede med samme rangering under Annonser. De skjules aldri. Bare tittelen leses, så et '
                   'mønstret plagg med en nøytral tittel slipper gjennom. Listen lagres lokalt (style_preferences.json).')
        with st.form('style_form'):
            loud_words = st.text_area('Ord (kommadelt)', value=', '.join(style.load()), height=120, key='loud_words')
            save_col, reset_col = st.columns(2)
            if save_col.form_submit_button('Lagre mønsterord'):
                style.save([w for w in loud_words.split(',')])
                st.success('Lagret. Gjelder fra neste analyse og med en gang under Annonser.')
            if reset_col.form_submit_button('Tilbakestill til standardlisten'):
                style.save(style.DEFAULT_LOUD)
                st.success('Standardlisten er lagret.')

    with tab_groups:
        st.header('Prioriter plagggrupper')
        st.caption('1 er høyeste prioritet. Søk kjører grupper i prioritert rekkefølge.')
        priorities = group_priority.load()
        categories = sorted({item['category'] for item in items},
                            key=lambda name: (priorities.get(name, 5), name))
        with st.form('group_priority_form'):
            selected = {}
            for category in categories:
                remaining = sum(bool(item['enabled'] and item['owned_quantity'] < item['target_quantity'])
                                for item in items if item['category'] == category)
                left, right = st.columns([3, 1])
                left.write(f'{category} · {remaining} gjenstående')
                selected[category] = right.selectbox('Prioritet: ' + category, list(range(1, 11)),
                    index=max(1, min(10, priorities.get(category, 5))) - 1,
                    key='priority_' + category)
            if st.form_submit_button('Lagre gruppeprioriteter'):
                group_priority.save(selected)
                st.success('Lagret. Gjelder neste eBay-søk.')
        st.caption('Enkeltplaggenes prioritet avgjør rekkefølgen innen gruppen.')

    with tab_inspect:
        st.header('Inspiser én eBay-annonse')
        st.caption('Bruker eBays offisielle Browse API. Ingen DeepSeek-kostnad ved oppslag.')
        inspect_url = st.text_input('eBay-lenke eller varenummer', key='inspect_url',
                                    placeholder='https://www.ebay.com/itm/800191207354')
        if st.button('Hent annonse fra eBay', key='inspect_fetch'):
            try:
                from dotenv import load_dotenv
                load_dotenv(CATALOG.parent / '.env')
                number, result = listing_inspector.inspect(
                    inspect_url, token(), _ebay_headers, resolve_short=resolve_ebay_url)
                st.session_state['inspected_ebay'] = result
                st.session_state['inspected_ebay_number'] = number
            except (ValueError, RuntimeError, requests.RequestException) as exc:
                st.session_state.pop('inspected_ebay', None)
                st.error(f'Kunne ikke hente annonsen: {exc}. Avsluttede annonser kan være utilgjengelige i API-et.')
        if 'inspected_ebay' in st.session_state:
            listing = st.session_state['inspected_ebay']
            details = listing_inspector.summary(listing)
            st.subheader(details['title'] or 'Ukjent annonsetittel')
            st.caption(f"eBay-varenummer: {st.session_state['inspected_ebay_number']}")
            if details['url']:
                st.link_button('Åpne på eBay', details['url'])
            st.write('Tilstand:', details['condition'] or 'Ikke oppgitt')
            price_info = details['price']
            st.write('Pris:', f"{price_info.get('value', '?')} {price_info.get('currency', '')}")
            photos = measure.photos_from_item(listing)
            if photos:
                st.image(photos[:12], width=180)
            st.subheader('Selgeropplysninger')
            for aspect in details['aspects']:
                st.write(f"{aspect.get('name', '')}: {', '.join(str(v) for v in aspect.get('value', []))}")
            if details['description']:
                st.text_area('Beskrivelse fra eBay (råtekst/HTML)', details['description'],
                             height=220, disabled=True)
            else:
                st.warning('eBay returnerte ingen beskrivelse. Mål kan fortsatt stå på bildene.')
            st.info('Passform: Ikke verifisert. Selgeropplysninger og bilder må kontrolleres '
                    'mot faktiske plaggmål før grønt/rødt signal kan gis.')
            target = st.selectbox('Tilknytt garderobemål', list(names),
                                  format_func=lambda wid: names[wid], key='inspect_target')
            st.subheader('DeepSeek-måleanalyse')
            st.caption('Analyserer bare denne annonsen. Sender selgertekst og tilgjengelige bilder '
                       'til DeepSeek; dette kan medføre API-kostnader.')
            if st.button('Analyser denne annonsen med DeepSeek', key='inspect_deepseek'):
                from dotenv import load_dotenv
                from watcher import save_analysis
                load_dotenv(CATALOG.parent / '.env')
                api_key = measure.api_key()
                if not api_key:
                    st.error('DEEPSEEK_API_KEY mangler i .env.')
                else:
                    item = dict(listing)
                    item.setdefault('itemId', f"v1|{st.session_state['inspected_ebay_number']}|0")
                    if not item.get('itemWebUrl'):
                        item['itemWebUrl'] = 'https://www.ebay.com/itm/' + st.session_state['inspected_ebay_number']
                    item_id = item['itemId']
                    ingest(conn, item, target)
                    conn.commit()
                    kind = measure.garment_type_for(next(x for x in catalog['items'] if x['id'] == target))
                    if kind not in measure.MEASUREMENTS:
                        st.warning('Denne plagggruppen har ingen støttet måleprofil. Velg riktig garderobemål.')
                    else:
                        model = measure.model_name()
                        source_photos = measure.photos_from_item(item)
                        source_text = measure.listing_text(item)
                        with st.spinner(f'Analyserer {len(source_photos)} bilder med {model} ...'):
                            try:
                                readings, raw = measure.read_measurements(
                                    source_photos, kind, item.get('title', ''), source_text, api_key, model)
                                save_analysis(conn, item_id, source_photos, readings, raw, model=model, text=source_text)
                                conn.commit()
                                st.session_state['inspect_last_analysis'] = item_id
                                st.success(f'Analyse ferdig: {len(readings)} mål funnet. Resultatet er lagret.')
                            except (measure.AnalysisError, measure.AuthError, requests.RequestException) as exc:
                                save_analysis(conn, item_id, source_photos, error=str(exc), model=model)
                                conn.commit()
                                st.error(f'Analysen mislyktes: {exc}')
            current_id = listing.get('itemId') or f"v1|{st.session_state['inspected_ebay_number']}|0"
            if st.session_state.get('inspect_last_analysis') == current_id:
                rows = conn.execute(
                    'SELECT name,value_cm,source,confidence,verification_status,note '
                    'FROM listing_measurements WHERE item_id=? ORDER BY name', (current_id,)).fetchall()
                if rows:
                    st.dataframe([{'Mål': n, 'cm': cm, 'Kilde': src, 'Sikkerhet': confidence,
                                   'Verifisering': verification, 'Kommentar': note}
                                  for n, cm, src, confidence, verification, note in rows],
                                 use_container_width=True)
                    st.warning('Målingene er ikke menneskelig verifisert. Ingen automatisk grønn/rød '
                               'passformkonklusjon gis før verifisering.')
                else:
                    st.info('DeepSeek fant ingen mål som kunne trekkes ut.')
            st.subheader('Arkiver annonse')
            if st.button('Lagre annonse og bilder lokalt', key='inspect_save'):
                item = dict(listing)
                item.setdefault('itemId', f"v1|{st.session_state['inspected_ebay_number']}|0")
                if not item.get('itemWebUrl'):
                    item['itemWebUrl'] = 'https://www.ebay.com/itm/' + st.session_state['inspected_ebay_number']
                ingest(conn, item, target)
                conn.execute('CREATE TABLE IF NOT EXISTS listing_source_snapshots '
                             '(item_id TEXT PRIMARY KEY, description TEXT, aspects_json TEXT, saved_at TEXT)')
                conn.execute('INSERT INTO listing_source_snapshots(item_id,description,aspects_json,saved_at) '
                             'VALUES(?,?,?,?) ON CONFLICT(item_id) DO UPDATE SET '
                             'description=excluded.description, aspects_json=excluded.aspects_json, '
                             'saved_at=excluded.saved_at',
                             (item['itemId'], details['description'],
                              json.dumps(details['aspects'], ensure_ascii=False), utc_now()))
                conn.commit()
                st.success('Annonse, selgerbeskrivelse og bildelenker er arkivert i SQLite.')

    with tab_europe:
        st.header('Europeiske vintage-markedsplasser')
        st.caption('Tradera, Sellpy, Vestiaire Collective, Grailed, Vinted og Kleinanzeigen. '
                   'Manuell import fungerer nå; automatisk uthenting krever separat, autorisert integrasjon. '
                   'Tradera søkes også automatisk med watcher.py, og en Tradera-annonse lagres bare én gang '
                   'uansett hvor den kommer fra.')
        with st.form('european_import'):
            eu_url = st.text_input('Annonse-URL', placeholder='https://www.tradera.com/item/343837/753582030/...')
            eu_title = st.text_input('Annonsetittel')
            eu_description = st.text_area('Selgerbeskrivelse og oppgitte mål')
            eu_photos = st.text_area('Direkte bilde-URL-er (én https-lenke per linje)')
            eu_price = st.number_input('Pris', min_value=0.0, value=0.0, step=10.0)
            eu_currency = st.selectbox('Valuta', ['SEK', 'EUR', 'GBP', 'NOK', 'DKK'])
            eu_target = st.selectbox('Garderobemål', list(names),
                                     format_func=lambda wid: names[wid], key='europe_target')
            eu_analyze = st.checkbox('Analyser bilder og beskrivelse med DeepSeek etter import')
            submitted = st.form_submit_button('Importer annonse')
        if submitted:
            market = marketplaces.identify(eu_url)
            urls = [u.strip() for u in eu_photos.splitlines() if u.strip()]
            if not market:
                st.error('Ukjent markedsplass eller ugyldig URL.')
            elif not eu_title.strip():
                st.error('Oppgi annonsetittel.')
            elif any(not u.startswith('https://') or not safe_url(u) for u in urls):
                st.error('Bilde-URL-ene må være gyldige https-lenker.')
            else:
                key = item_key_for(eu_url)
                manual_add(conn, eu_title.strip(), eu_url.strip(), '', float(eu_price),
                           eu_currency, urls[0] if urls else '', eu_target, '')
                if urls:
                    store_photos(conn, key, urls[:24])
                conn.execute('CREATE TABLE IF NOT EXISTS listing_source_snapshots '
                             '(item_id TEXT PRIMARY KEY, description TEXT, aspects_json TEXT, saved_at TEXT)')
                conn.execute('INSERT INTO listing_source_snapshots(item_id,description,aspects_json,saved_at) '
                             'VALUES(?,?,?,?) ON CONFLICT(item_id) DO UPDATE SET '
                             'description=excluded.description,saved_at=excluded.saved_at',
                             (key, eu_description, '{}', utc_now()))
                conn.commit()
                st.success(f'{market}: annonse importert og lagret med {len(urls[:24])} bildelenker.')
                if eu_analyze:
                    from dotenv import load_dotenv
                    from watcher import save_analysis
                    load_dotenv(CATALOG.parent / '.env')
                    kind = measure.garment_type_for(next(x for x in items if x['id'] == eu_target))
                    if kind not in measure.MEASUREMENTS:
                        st.warning('Valgt garderobemål har ingen støttet måleprofil.')
                    elif not measure.api_key():
                        st.warning('DEEPSEEK_API_KEY mangler i .env; importen er likevel lagret.')
                    else:
                        with st.spinner('DeepSeek analyserer denne annonsen ...'):
                            try:
                                model = measure.model_name()
                                readings, raw = measure.read_measurements(
                                    urls[:24], kind, eu_title, eu_description, measure.api_key(), model)
                                save_analysis(conn, key, urls[:24], readings, raw, model=model, text=eu_description)
                                conn.commit()
                                st.success(f'Fant {len(readings)} mål. Lagret som ikke-verifiserte målinger.')
                                if readings:
                                    st.dataframe([{'Mål': x['name'], 'cm': x['value_cm'],
                                                   'Kilde': x['source'], 'Sikkerhet': x['confidence']}
                                                  for x in readings], use_container_width=True)
                            except (measure.AnalysisError, measure.AuthError, requests.RequestException) as exc:
                                save_analysis(conn, key, urls[:24], error=str(exc), model=measure.model_name())
                                conn.commit()
                                st.error(f'DeepSeek-analysen mislyktes: {exc}')

    with tab_dream:
        luxury_view.render(price_text, md, safe_url)
