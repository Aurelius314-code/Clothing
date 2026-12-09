"""Offline tests for registering a bought garment from its listing (owned_import.py). Synthetic listings only:
no keys, network or real database."""
import pytest

import owned_import
import watcher

ITEMS = [
    {'id': 'K1', 'category': 'Knitwear', 'name': 'Plain chunky shawl-collar cardigan', 'priority': 1,
     'target_quantity': 1, 'owned_quantity': 0, 'search_terms': ['vintage shawl collar cardigan'], 'enabled': True},
    {'id': 'K2', 'category': 'Knitwear', 'name': 'Fine heritage knitwear (jumpers and cardigans)', 'priority': 1,
     'target_quantity': 3, 'owned_quantity': 0, 'search_terms': ['Pringle cardigan', 'lambswool cardigan'], 'enabled': True},
    {'id': 'K3', 'category': 'Knitwear', 'name': 'Shetland crewnecks', 'priority': 2,
     'target_quantity': 3, 'owned_quantity': 0, 'search_terms': ['Shetland crewneck jumper'], 'enabled': True},
    {'id': 'J1', 'category': 'Tailoring', 'name': 'Corduroy or moleskin sport coat', 'priority': 1,
     'target_quantity': 1, 'owned_quantity': 0, 'search_terms': ['vintage corduroy sport coat'], 'enabled': True},
    {'id': 'C1', 'category': 'Outerwear', 'name': 'Waxed cotton jacket', 'priority': 1,
     'target_quantity': 1, 'owned_quantity': 0, 'search_terms': ['wax jacket'], 'enabled': True},
    {'id': 'OFF', 'category': 'Knitwear', 'name': 'Disabled cardigan target', 'priority': 0,
     'target_quantity': 1, 'owned_quantity': 0, 'search_terms': ['cardigan'], 'enabled': False},
]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    with watcher.connect() as c:
        yield c


def store_listing(conn, key='v1|111222333444|0', title='Vintage Pringle lambswool cardigan green L', matched=('K2',)):
    conn.execute('''INSERT INTO listings(item_id,title,url,image_url,seller,price,currency,first_seen,last_seen)
        VALUES(?,?,?,?,?,?,?,?,?)''', (key, title, 'https://www.ebay.co.uk/itm/111222333444',
                                       'https://i.ebayimg.com/images/g/abc/s-l225.jpg', 'seller', 20.0, 'GBP', 't', 't'))
    for wid in matched:
        conn.execute('INSERT INTO matches(item_id,wardrobe_id) VALUES(?,?)', (key, wid))
    conn.commit()
    return key


# --- reading the seller's measurements ----------------------------------------------------

def test_reads_inches_and_cm_with_explicit_units():
    found = owned_import.parse_measurements(
        'Measurements: Pit to pit: 24 in (61 cm)\nLength: 27"\nSleeve length: 22.8 in\nShoulders 50 cm')
    assert found['pit_to_pit'][0] == 61.0
    assert found['length'][0] == 68.6
    assert found['sleeve'][0] == 57.9  # "sleeve length" is a sleeve, not a body length
    assert found['shoulders'][0] == 50.0
    assert set(found) == {'pit_to_pit', 'length', 'sleeve', 'shoulders'}


def test_fractions_and_decimal_commas():
    found = owned_import.parse_measurements('Armpit to armpit 24 1/2" · Length 71,5 cm')
    assert found['pit_to_pit'][0] == 62.2
    assert found['length'][0] == 71.5


def test_no_unit_no_measurement():
    assert owned_import.parse_measurements('Pit to pit 24, length 27') == {}


def test_tag_size_is_not_a_measurement():
    # "chest size 46 inches" is the size on the tag: 117 cm is not a flat width, so it is not read.
    assert 'pit_to_pit' not in owned_import.parse_measurements('With a chest size of 46 inches and a regular fit')
    # A bare "chest" that is a plausible flat width is read.
    assert owned_import.parse_measurements('Chest: 24" (48" doubled)')['pit_to_pit'][0] == 61.0


def test_explicit_pit_to_pit_wins_over_bare_chest():
    found = owned_import.parse_measurements('Pit to pit: 23 in. Chest 46 in all round. Chest: 22 in')
    assert found['pit_to_pit'][0] == 58.4


def test_conflicting_values_are_left_out():
    found = owned_import.parse_measurements('Pit to pit 23 in ... later: pit to pit 25 in. Length 30 in')
    assert 'pit_to_pit' not in found and found['length'][0] == 76.2


def test_number_first_and_one_line_at_a_time():
    found = owned_import.parse_measurements('When laid out flat measures\n23 inches across the chest\n24 inches in length')
    assert found == {'pit_to_pit': (58.4, '23 inches across the chest'), 'length': (61.0, '24 inches in length')}
    # A name at the end of one line never takes the number on the next line.
    assert 'pit_to_pit' not in owned_import.parse_measurements('Pit to pit\n17.5 inches inside sleeve')


def test_a_number_before_a_name_with_its_own_number_belongs_to_the_previous_name():
    found = owned_import.parse_measurements('Shoulder to shoulder: 15" Pit to pit: 20"')
    assert found['pit_to_pit'][0] == 50.8 and found['shoulders'][0] == 38.1
    assert owned_import.parse_measurements('L: 24" Chest: 36"') == {}  # 36 in all round is no flat width


def test_seller_phrasings():
    found = owned_import.parse_measurements('pit to pit is 64 cm length is 70 cm\n****chest (pit-pit) 18"')
    assert found['length'][0] == 70.0
    assert 'pit_to_pit' not in found  # 64 cm and 45.7 cm disagree: left for you to check
    found = owned_import.parse_measurements('20“ across chest\n17-3/4“ across shoulders\nBröstvidd: ca 54 cm')
    assert found['shoulders'][0] == 45.1 and 'pit_to_pit' not in found


def test_only_the_shoulder_seam_sleeve_is_read():
    text = 'Underarm to end of sleeve: 16”\n17” sleeve inseam\nShoulder to end of cuff: 24”\nArmpit to cuff: 18 in'
    assert owned_import.parse_measurements(text) == {'sleeve': (61.0, 'Shoulder to end of cuff: 24”')}
    # An armpit-to-armpit width earlier in the same line doesn't make a sleeve an underarm sleeve.
    assert owned_import.parse_measurements('Armpit to armpit: 24 in, sleeve: 25 in')['sleeve'][0] == 63.5
    # Shoulder seam to sleeve end is a sleeve, not a shoulder width.
    found = owned_import.parse_measurements('18" shoulder to shoulder\n26" shoulder seam to sleeve end')
    assert found == {'shoulders': (45.7, '18" shoulder to shoulder'), 'sleeve': (66.0, '26" shoulder seam to sleeve end')}
    # A dress-shirt sleeve from the centre back is out of range for a jacket or a jumper.
    assert 'sleeve' not in owned_import.parse_measurements('32 inches sleeves')


def test_swedish_and_norwegian_names():
    found = owned_import.parse_measurements('Bröstvidd: 56 cm\nAxelbredd 46 cm\nÄrmlängd: 64 cm\nLängd: 74 cm\nBrystvidde 57 cm')
    assert found == {'pit_to_pit': (56.0, 'Bröstvidd: 56 cm'), 'shoulders': (46.0, 'Axelbredd 46 cm'),
                     'sleeve': (64.0, 'Ärmlängd: 64 cm'), 'length': (74.0, 'Längd: 74 cm')}


def test_length_key_follows_the_garment_type():
    assert owned_import.measurement_key('length', 'knitwear') == 'length'
    assert owned_import.measurement_key('length', 'jacket') == 'back_length'
    assert owned_import.measurement_key('sleeve', 'jacket') == 'sleeve'


# --- choosing the wardrobe target ---------------------------------------------------------

def test_found_listing_keeps_its_search_target():
    # Found for two targets: the higher priority wins, whatever the title says.
    assert owned_import.suggest_target('Some cardigan', ITEMS, matched=['K3', 'J1']) == 'J1'
    # A target no longer in the plan is ignored and the title decides.
    assert owned_import.suggest_target('Pringle lambswool cardigan', ITEMS, matched=['GONE']) == 'K2'


def test_title_picks_type_then_best_matching_target():
    assert owned_import.suggest_target('Pringle of Scotland lambswool cardigan', ITEMS) == 'K2'
    assert owned_import.suggest_target('Chunky shawl collar cardigan cream', ITEMS) == 'K1'
    assert owned_import.suggest_target('Corduroy blazer 46R brown', ITEMS) == 'J1'
    assert owned_import.suggest_target('Barbour wax jacket olive', ITEMS) == 'C1'  # a wax jacket is a coat
    assert owned_import.suggest_target('Leather belt', ITEMS) is None
    assert owned_import.suggest_target('Plain cardigan', [i for i in ITEMS if i['id'] == 'OFF']) is None


# --- drafts from the three sources ----------------------------------------------------------

def test_draft_from_api_item():
    item = {'title': 'Vintage Dunn & Co cardigan', 'itemWebUrl': 'https://www.ebay.co.uk/itm/555666777888',
            'image': {'imageUrl': 'https://i.ebayimg.com/images/g/xyz/s-l500.jpg'},
            'localizedAspects': [{'name': 'Brand', 'value': 'Dunn & Co'}, {'name': 'Size', 'value': 'L'},
                                 {'name': 'Material', 'value': 'Wool'}, {'name': 'Colour', 'value': 'Grey'}],
            'description': '<p>Pit to pit: 24 in</p><p>Length: 27 in</p>'}
    draft = owned_import.draft_from_item(item, '555666777888')
    assert draft['key'] == 'v1|555666777888|0' and draft['source'] == owned_import.EBAY_API
    assert (draft['brand'], draft['size'], draft['material'], draft['colour']) == ('Dunn & Co', 'L', 'Wool', 'Grey')
    assert draft['measurements']['pit_to_pit'][0] == 61.0 and draft['measurements']['length'][0] == 68.6
    assert draft['image_url'].endswith('s-l1600.jpg')


def test_draft_from_pasted_text():
    text = ('Vintage Pringle Of Scotland Lambswool Cardigan Green\nBrand: Pringle of Scotland\nSize: L\n'
            'Measurements: pit to pit 24.5", length 28"')
    draft = owned_import.draft_from_text(text, 'https://www.ebay.co.uk/itm/Pringle/123123123123?hash=x')
    assert draft['title'] == 'Vintage Pringle Of Scotland Lambswool Cardigan Green'
    assert draft['key'] == 'v1|123123123123|0' and draft['brand'] == 'Pringle of Scotland'
    assert draft['measurements']['pit_to_pit'][0] == 62.2
    with pytest.raises(ValueError):
        owned_import.draft_from_text('Brand: X\nSize: L')


def test_draft_from_database_uses_stored_readings_not_photo_guesses(conn):
    key = store_listing(conn)
    conn.execute("""INSERT INTO listing_measurements(item_id,name,value_cm,raw_value,raw_unit,flat,source,confidence,
        verification_status) VALUES(?,?,?,?,?,?,?,?,?)""", (key, 'pit_to_pit', 62.2, 24.5, 'in', 1, 'text', 'high', 'seller_unverified'))
    conn.execute("""INSERT INTO listing_measurements(item_id,name,value_cm,raw_value,raw_unit,flat,source,confidence,
        verification_status) VALUES(?,?,?,?,?,?,?,?,?)""", (key, 'length', 80.0, None, None, 1, 'photo 2', 'low', 'provisional'))
    draft = owned_import.draft_from_listing(conn, key)
    assert draft['source'] == owned_import.DATABASE and draft['matched'] == ['K2']
    assert draft['measurements'] == {'pit_to_pit': (62.2, 'seller_unverified')}
    assert draft['brand'].startswith('Pringle')  # a hint from the brand names in brands.json
    assert owned_import.stored_key(conn, 'https://www.ebay.com/itm/111222333444?_trkparms=x') == key
    assert owned_import.stored_key(conn, '111222333444') == key
    assert owned_import.stored_key(conn, '999999999999') is None


def test_notes_say_the_numbers_are_the_listings():
    draft = {'url': 'https://www.ebay.co.uk/itm/1', 'measurements': {'length': (68.6, '27 in'), 'pit_to_pit': (61.0, '24 in')},
             'material': '100% Lambswool', 'colour': 'Green'}
    notes = owned_import.notes_for(draft, 'knitwear')
    assert 'ikke målt på plagget' in notes
    assert notes.index('Brystvidde') < notes.index('Lengde')
    assert 'Brystvidde flatt 61 cm (selger: 24 in)' in notes and 'Lengde 68,6 cm' in notes
    assert 'Materiale: 100% Lambswool · Farge: Green' in notes
    assert 'Rygglengde' in owned_import.notes_for(draft, 'jacket')


# --- registering --------------------------------------------------------------------------

def test_register_once_and_mark_purchased(conn):
    key = store_listing(conn)
    conn.execute("INSERT INTO listing_reviews(item_id,status,notes) VALUES(?, 'saved', 'my own note')", (key,))
    draft = owned_import.draft_from_listing(conn, key)
    gid, created = owned_import.register(conn, draft, 'K2', 'Green Pringle cardigan', 'Pringle', 'L', 'good', 'notes')
    assert created
    assert conn.execute('SELECT wardrobe_id,name,brand,fit FROM owned_garments WHERE garment_id=?', (gid,)).fetchone() == \
        ('K2', 'Green Pringle cardigan', 'Pringle', 'good')
    assert conn.execute('SELECT status,notes FROM listing_reviews WHERE item_id=?', (key,)).fetchone() == ('purchased', 'my own note')
    again, created = owned_import.register(conn, draft, 'K2', 'Dupe', '', '', 'good', '')
    assert (again, created) == (gid, False)
    assert conn.execute('SELECT COUNT(*) FROM owned_garments').fetchone()[0] == 1
    # The seller's numbers are never stored as checked measurements of the listing or the garment.
    assert conn.execute("SELECT COUNT(*) FROM listing_measurements WHERE verification_status='human_verified'").fetchone()[0] == 0


def test_deleted_garment_can_be_registered_again(conn):
    key = store_listing(conn)
    draft = owned_import.draft_from_listing(conn, key)
    gid, _ = owned_import.register(conn, draft, 'K2', 'Cardigan', '', '', 'good', '')
    conn.execute('DELETE FROM owned_garments WHERE garment_id=?', (gid,))  # as the app did before this feature
    assert owned_import.already_registered(conn, key) is None
    new_gid, created = owned_import.register(conn, draft, 'K2', 'Cardigan', '', '', 'good', '')
    assert created and new_gid != gid


def test_pasted_listing_not_in_database_is_registered_without_a_review_row(conn):
    draft = owned_import.draft_from_text('Vintage Dunn & Co cardigan\nPit to pit: 24 in', '')
    gid, created = owned_import.register(conn, draft, None, '', '', '', 'needs_review', '')
    assert created and draft['key'] is None
    assert conn.execute('SELECT name FROM owned_garments WHERE garment_id=?', (gid,)).fetchone()[0] == 'Vintage Dunn & Co cardigan'
    assert conn.execute('SELECT COUNT(*) FROM listing_reviews').fetchone()[0] == 0
    assert conn.execute('SELECT COUNT(*) FROM owned_garment_sources').fetchone()[0] == 0


def test_schema_is_additive_and_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    with watcher.connect() as c:
        c.execute("INSERT INTO owned_garments(name,created_at) VALUES('Old coat','t')"); c.commit()
    with watcher.connect() as c:
        assert c.execute('SELECT name FROM owned_garments').fetchall() == [('Old coat',)]
        assert c.execute('SELECT COUNT(*) FROM owned_garment_sources').fetchone()[0] == 0


def test_bump_owned():
    catalog = {'items': [dict(i) for i in ITEMS]}
    assert owned_import.bump_owned(catalog, 'K2') == 1
    assert owned_import.bump_owned(catalog, 'K2') == 2
    assert owned_import.bump_owned(catalog, 'NOPE') is None
    assert [i['owned_quantity'] for i in catalog['items'] if i['id'] == 'K1'] == [0]


def test_clean_url():
    assert owned_import.clean_url('https://www.ebay.co.uk/itm/111222333444?_skw=x&hash=y#z') == 'https://www.ebay.co.uk/itm/111222333444'
    assert owned_import.clean_url('https://example.com/a?b=c') == 'https://example.com/a?b=c'


def test_lines():
    assert owned_import.lines(' a \n\nb\na\n') == ['a', 'b']
