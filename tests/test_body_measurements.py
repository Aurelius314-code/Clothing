"""Offline tests for tailor body measurements (body.py). All values are synthetic."""
import datetime
import sqlite3

import pytest

import body
import fit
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


def test_body_measurements_never_change_the_traffic_light(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    with watcher.connect() as conn:
        body.save(conn, {name: 50.0 for name in body.ORDER}, 'Skredder')
        assert fit.load_targets(conn) == {}  # no garment range is derived from body measurements
        assert fit.judge_listing('jacket', [('pit_to_pit', 60.0, 'high', 'human_verified')], {}).colour == fit.GREY


def test_every_measurement_has_a_label_and_a_kind():
    assert len(body.ORDER) == len(set(body.ORDER))
    assert set(body.KINDS.values()) <= {body.CIRCUMFERENCE, body.LENGTH}
    assert set(body.LABELS) == set(body.KINDS)
