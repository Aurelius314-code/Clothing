"""Offline tests for tailor body measurements (body.py). All values are synthetic."""
import datetime
import sqlite3

import pytest

import body
import fit
import triage
import watcher


def test_connect_adds_the_table_without_touching_existing_data(tmp_path, monkeypatch):
    path = tmp_path / 'old.sqlite3'
    old = sqlite3.connect(path)  # a database from before body measurements existed
    old.execute('CREATE TABLE fit_targets (garment_type TEXT NOT NULL, name TEXT NOT NULL, min_cm REAL, '
                'max_cm REAL, PRIMARY KEY(garment_type, name))')
    old.execute("INSERT INTO fit_targets VALUES ('trousers', 'waist', 50.0, 51.0)")
    old.commit()
    old.close()
    monkeypatch.setattr(watcher, 'DB', path)
    with watcher.connect() as conn:
        assert conn.execute("SELECT name FROM sqlite_master WHERE name='body_measurements'").fetchone()
        assert fit.load_targets(conn) == {'trousers': {'waist': (50.0, 51.0)}}
        body.save(conn, {'chest': 100.0}, 'Skredder', datetime.date(2030, 1, 2))
    with watcher.connect() as conn:  # a second start keeps what was saved
        assert body.load(conn)['chest'] == {'value_cm': 100.0, 'source': 'Skredder', 'measured_on': '2030-01-02',
                                            'notes': ''}


def test_save_load_remove_and_unknown_stays_unknown():
    conn = sqlite3.connect(':memory:')
    changed = body.save(conn, {'chest': 100.04, 'inseam': 80, 'thigh': None, 'not_a_measurement': 5},
                        'Skredder', '2030-01-02')
    assert changed == 2
    saved = body.load(conn)
    assert set(saved) == {'chest', 'inseam'}  # an empty field is not stored as 0
    assert saved['chest']['value_cm'] == 100.0
    assert body.save(conn, {'inseam': None}) == 1
    assert set(body.load(conn)) == {'chest'}
    assert body.save(conn, {'inseam': None}) == 0  # removing what isn't there changes nothing


def test_only_changed_values_take_the_new_source_and_date():
    conn = sqlite3.connect(':memory:')
    body.save(conn, {'chest': 100.0, 'waist': 90.0}, 'Skredder', '2030-01-02')
    changed = body.save(conn, {'chest': 100.0, 'waist': 91.5}, 'Selv', datetime.date(2030, 3, 4))
    assert changed == 1
    saved = body.load(conn)
    assert (saved['chest']['source'], saved['chest']['measured_on']) == ('Skredder', '2030-01-02')
    assert (saved['waist']['value_cm'], saved['waist']['source'], saved['waist']['measured_on']) == \
        (91.5, 'Selv', '2030-03-04')


def test_invalid_value_writes_nothing():
    conn = sqlite3.connect(':memory:')
    body.save(conn, {'chest': 100.0}, 'Skredder')
    for bad in (0, -1, body.MAX_CM + 1):
        with pytest.raises(ValueError):
            body.save(conn, {'waist': 90.0, 'chest': bad})
    assert body.load(conn) == {'chest': {'value_cm': 100.0, 'source': 'Skredder', 'measured_on': '', 'notes': ''}}


def test_flat_equivalent_is_half_a_circumference_and_none_for_lengths():
    assert body.flat_equivalent('chest', 101.0) == 50.5
    assert body.flat_equivalent('trouser_waist', 90.0) == 45.0
    assert body.flat_equivalent('inseam', 80.0) is None
    assert body.flat_equivalent('shoulder_width', 45.0) is None
    assert body.flat_equivalent('chest', None) is None


def _database(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    return watcher.connect()


def test_body_measurements_are_the_default_ranges_for_every_garment(tmp_path, monkeypatch):
    with _database(tmp_path, monkeypatch) as conn:
        assert fit.load_targets(conn) == {}  # nothing is guessed without body measurements
        body.save(conn, {'chest': 100.0, 'shoulder_width': 45.0, 'arm_length': 60.0, 'neck': 38.0}, 'Skredder')
        targets = fit.load_targets(conn)
        assert targets['jacket'] == {'pit_to_pit': (54.5, 56.5), 'shoulders': (44.0, 46.0), 'sleeve': (59.0, 61.0)}
        assert targets['coat'] == {'pit_to_pit': (57.5, 59.5), 'shoulders': (45.0, 49.0), 'sleeve': (60.0, 63.0)}
        assert targets['shirt']['collar'] == (39.0, 40.0)
        assert 'length' not in targets['knitwear'] and 'trousers' not in targets  # those body values are unknown
        assert fit.judge_listing('coat', [('shoulders', 40.0, 'high', 'human_verified')], targets).colour == fit.RED


def test_every_derived_measurement_can_be_judged():
    for kind, rules in body.EASE.items():
        for name, (key, _, low, high) in rules.items():
            assert name in fit.RULES[kind] and key in body.LABELS and low <= high


def test_own_range_wins_and_a_default_follows_the_body(tmp_path, monkeypatch):
    with _database(tmp_path, monkeypatch) as conn:
        body.save(conn, {'chest': 100.0, 'neck': 38.0, 'arm_length': 60.0})
        # The form saves every field: one changed, one left at the default, one emptied.
        fit.save_targets(conn, 'shirt', {'pit_to_pit': (55.0, 58.0), 'collar': (39.0, 40.0), 'sleeve': (None, None),
                                         'back_length': (None, None)})
        assert fit.load_targets(conn)['shirt'] == {'pit_to_pit': (55.0, 58.0), 'collar': (39.0, 40.0)}
        body.save(conn, {'chest': 110.0, 'neck': 40.0})
        assert fit.load_targets(conn)['shirt'] == {'pit_to_pit': (55.0, 58.0), 'collar': (41.0, 42.0)}
        fit.save_targets(conn, 'shirt', {'pit_to_pit': (57.5, 59.5), 'sleeve': (60.0, 63.0)})  # back to the defaults
        assert conn.execute('SELECT COUNT(*) FROM fit_targets').fetchone()[0] == 0


def test_a_shirt_can_pass_without_a_stated_collar_but_not_with_a_wrong_one():
    targets = {'shirt': {'collar': (39.0, 40.0), 'pit_to_pit': (54.0, 56.0)}}
    chest = ('pit_to_pit', 55.0, 'high', 'human_verified')
    assert fit.judge_listing('shirt', [chest], targets).colour == fit.GREEN
    assert fit.judge_listing('shirt', [chest, ('collar', 45.0, 'high', 'human_verified')], targets).colour == fit.RED


def test_short_and_centre_back_sleeves_are_not_judged_as_long_sleeves():
    targets = {'shirt': {'sleeve': (60.0, 63.0), 'pit_to_pit': (54.0, 56.0)}, 'jacket': {'sleeve': (60.0, 63.0)}}
    for value in (25.0, 86.0):
        assert fit.judge_listing('shirt', [('sleeve', value, 'high', 'human_verified')], targets).colour == fit.GREY
        assert fit.judge_listing('jacket', [('sleeve', value, 'high', 'human_verified')], targets).colour == fit.RED
    assert fit.judge_listing('shirt', [('sleeve', 55.0, 'high', 'human_verified')], targets).colour == fit.RED
    reading = {'name': 'sleeve', 'value_cm': 55.0, 'confidence': 'high'}
    assert triage.hard_miss('shirt', [reading], targets) is None  # never set aside for good on a sleeve
    assert triage.hard_miss('jacket', [reading], targets) == 'sleeve 55 cm'

def test_every_measurement_has_a_label_and_a_kind():
    assert len(body.ORDER) == len(set(body.ORDER))
    assert set(body.KINDS.values()) <= {body.CIRCUMFERENCE, body.LENGTH}
    assert set(body.LABELS) == set(body.KINDS)
