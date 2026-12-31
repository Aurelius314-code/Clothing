"""Offline tests for trouser measurements in the free text check. Synthetic texts and ranges only."""
import json

import pytest

import text_measure
import triage
import watcher

TARGETS = {'trousers': {'waist': (45.0, 46.0), 'front_rise': (29.0, 31.0), 'inseam': (76.0, 84.0)}}


def read(text, kind='trousers'):
    return {name: value[0] for name, value in text_measure.parse_detailed(text, kind).items()}


@pytest.mark.parametrize('text, expected', [
    ('Waist: 18 in\nFront rise: 12 in\nBack rise: 16 in\nInseam: 31 in',
     {'waist': 45.7, 'front_rise': 30.5, 'back_rise': 40.6, 'inseam': 78.7}),
    ('Waist (laid flat): 45.5 cm | Rise 30 cm | Inside leg: 80 cm | Hem width 22 cm',
     {'waist': 45.5, 'front_rise': 30.0, 'inseam': 80.0, 'leg_opening': 22.0}),
    ('36 inch waist, 31 inch inseam, 12 inch rise', {'waist': 45.7, 'inseam': 78.7, 'front_rise': 30.5}),
    ('Waist measures 18", inside leg length 30 1/2", thigh 12"', {'waist': 45.7, 'inseam': 77.5, 'thigh': 30.5}),
    ('Midja: 46 cm\nGrenhöjd: 30 cm\nInnerbenslängd: 80 cm\nStuss 54 cm', {'waist': 46.0, 'front_rise': 30.0, 'inseam': 80.0, 'seat': 54.0}),
    ('Bundweite 92 cm, Leibhöhe 30 cm, Innenbeinlänge 80 cm', {'waist': 46.0, 'front_rise': 30.0, 'inseam': 80.0}),
    ('Tour de taille : 92 cm\nEntrejambe : 80 cm', {'waist': 46.0, 'inseam': 80.0}),
    ('Vita 46 cm\nInterno gamba 80 cm\nCavallo 30 cm', {'waist': 46.0, 'inseam': 80.0}),
    ('Tag size 38. Waist: 18 in', {'waist': 45.7}),
    ('Waist: 36" (18" flat)', {'waist': 45.7}), ('Waist: 36in / 91cm (18in flat)', {'waist': 45.7}),
    ('Waist (Flat Lay): 36 in', {'waist': 45.7}), ('36" Waist Across', {'waist': 45.7}),
    ('Largeur à la taille (ceinture à plat) : 46 cm', {'waist': 46.0}), ('Taille (waist) : 40 cm', {'waist': 40.0}),
    ('taille 46 cm, cuisse 34 cm', {'waist': 46.0, 'thigh': 34.0}),
    ('Waist circumference : ca. 92 cm\nHorse from the waist : ca. 29 cm\nTotal length from waist : ca. 106 cm', {'waist': 46.0}),
    ('15" back rise     31" inseam     36" waist', {'back_rise': 38.1, 'inseam': 78.7, 'waist': 45.7}),
    ('15" back rise     31" inseam     42" waist to hem', {'back_rise': 38.1, 'inseam': 78.7}),
    ('Waist 18" rise 12" inseam 31"', {'waist': 45.7, 'front_rise': 30.5, 'inseam': 78.7}),
    ('Die Bundweite-74cm(einfache)', {'waist': 74.0}),
    ('Bundweite einfach: ca. 64 cm', {'waist': 64.0}),
    ('Bund einfach gemessen: 47 cm', {'waist': 47.0}),
    ('Bundweite beträgt ca 92 cm', {'waist': 46.0}),
    ('Midjebredd (enkel): ca 45–46 cm', {'waist': 45.5}),
    ('Midja (rakt över) ca 46 cm, grenhöjd inkl. linning ca 30 cm', {'waist': 46.0, 'front_rise': 30.0}),
    ('Largeur taille a plat 66 cm', {'waist': 66.0}),
    ('Waist\xa0 46 cm\nRise: 12½"', {'waist': 46.0, 'front_rise': 31.8}),
    ('High waist: 12 in rise', {'front_rise': 30.5}),
])
def test_reads_named_trouser_measurements(text, expected):
    assert read(text) == expected


@pytest.mark.parametrize('text', [
    'Waist 36, inseam 31',                       # no unit
    'Waist: 64 cm',                              # could be flat or round
    'Waist size: 36 in', 'Size 36 in waist', 'Tagged 36 in waist',  # the label
    'Item specifics:\nWaist Size: 36 in\nInside Leg: 32 in\nSize: 36',
    'Hem to waist 104 cm', 'Altezza vita 30 cm', 'Waist 18 in\nlater: waist 20 in',
    '2 in waist seam allowance',
    'Model measurements: height 187cm; chest 95cm; hips 91cm; waist 77cm', 'Model is 5ft 6 tall, waist 28"',
    "J'en ai 2 autres en taille 58 cm",
    'Item specifics:\nWaist Size: 24”\n\nDescription:\n24” waist', 'Hips: 31” (15.5” flat)',
    'Inside Leg  27",29", 31", 33"',
    '24" waist / xxs-xs', 'Item specifics:\nWaist Size: 24 in\n\nDescription:\n24" waist', 'Waist: 22", hips 31"',
])
def test_labels_and_ambiguous_numbers_are_not_read(text):
    assert read(text) == {}


def test_item_specifics_keep_the_rise_and_the_description_is_read():
    assert read('Item specifics:\nInside Leg: 34 in\nFront Rise: 12 in\n\nDescription:\nInseam 31 in') == \
        {'front_rise': 30.5, 'inseam': 78.7}


def test_other_garments_and_shorts():
    assert read('Waist: 18 in\nRise: 12 in', 'jacket') == {}
    assert read('Waist: 18 in\nInseam: 8 in', 'shorts') == {'waist': 45.7, 'inseam': 20.3}


def judge(text):
    readings = triage.readings_from_text(text, 'trousers')
    rows = [(r['name'], r['value_cm'], r['confidence'], 'seller_unverified') for r in readings]
    return triage.verdict('trousers', rows, TARGETS)[0], triage.hard_miss('trousers', readings, TARGETS)


@pytest.mark.parametrize('text, verdict, rejected', [
    ('Waist 18 in, rise 12 in, inseam 31 in', triage.YES, False),
    ('Waist 18 in', triage.MAYBE, False),
    ('Waist 15 in flat, rise 12 in', triage.NO, True),
    ('Waist 30 in, rise 12 in', triage.NO, False),                         # may be the label size
    ('Waist 16 in with 3 in to let out', triage.NO, False),
    ('Waist 18 in, rise 10 in', triage.MAYBE, False),                      # may be measured to the end of the fly
    ('Waist 18 in, rise 8 in', triage.NO, False),
    ('Waist 18 in, inseam 25 in, thigh 9 in', triage.NO, False),           # only the waist sets trousers aside
])
def test_verdict_and_what_may_be_set_aside(text, verdict, rejected):
    got, miss = judge(text)
    assert got == verdict and bool(miss) == rejected


def test_stored_texts_are_read_again_without_an_analysis_or_rejection(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    plan = tmp_path / 'wardrobe.json'
    plan.write_text(json.dumps({'items': [{'id': 'T', 'category': 'Trousers', 'name': 'Flannel trousers'}]}), encoding='utf-8')
    monkeypatch.setattr(watcher, 'CATALOG', plan)
    conn = watcher.connect()
    conn.execute("INSERT INTO listings(item_id,title,first_seen,last_seen) VALUES('v1|1|0','Flannel trousers','2026','2026')")
    conn.execute("INSERT INTO matches(item_id,wardrobe_id) VALUES('v1|1|0','T')")
    watcher._save_triage(conn, 'v1|1|0', 'ok', [], 'Waist 15 in, rise 12 in')
    conn.execute("""INSERT INTO listing_measurements(item_id,name,value_cm,raw_value,raw_unit,flat,source,confidence,verification_status)
        VALUES('v1|1|0','waist',45,45,'cm',1,'manual','high','human_verified')""")
    assert watcher.restore_text_readings(conn) == 1
    assert dict(conn.execute('SELECT name,value_cm FROM listing_measurements')) == {'waist': 45.0, 'front_rise': 30.5}
    assert conn.execute("SELECT COUNT(*) FROM listing_reviews WHERE status='rejected'").fetchone()[0] == 0
    conn.close()
