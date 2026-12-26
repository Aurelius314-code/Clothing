"""Offline tests: a DeepSeek analysis keeps the seller's text-check numbers it did not read itself, and readings an
earlier analysis replaced can be added back from the stored text. Synthetic database and plan."""
import json

import triage
import watcher

TITLE = 'Balldiri 100% cashmere scarf 201 x 71 cm'


def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    plan = tmp_path / 'wardrobe.json'
    plan.write_text(json.dumps({'items': [{'id': 'W028', 'category': 'Accessories', 'name': 'Cashmere scarf'}]}),
                    encoding='utf-8')
    monkeypatch.setattr(watcher, 'CATALOG', plan)
    conn = watcher.connect()
    conn.execute("INSERT INTO listings(item_id,title,first_seen,last_seen) VALUES('v1|1|0',?,'2026','2026')", (TITLE,))
    conn.execute("INSERT INTO matches(item_id,wardrobe_id) VALUES('v1|1|0','W028')")
    return conn


def lengths(conn):
    return conn.execute("SELECT value_cm, note FROM listing_measurements WHERE item_id='v1|1|0' AND name='length'").fetchall()


def test_analysis_keeps_a_text_check_length_it_did_not_read(tmp_path, monkeypatch):
    conn = setup(tmp_path, monkeypatch)
    watcher._save_triage(conn, 'v1|1|0', 'ok', triage.readings_from_text('Material: cashmere', 'scarf', TITLE), 'Material: cashmere')
    watcher.save_analysis(conn, 'v1|1|0', [], [], '{}')  # DeepSeek read no length
    assert [v for v, _ in lengths(conn)] == [201.0]
    photo = {'name': 'length', 'value_cm': 190.0, 'raw_value': 190, 'raw_unit': 'cm', 'flat': True,
             'source': 'photo 3', 'confidence': 'medium', 'note': 'tape'}
    watcher.save_analysis(conn, 'v1|1|0', [], [photo], '{}')  # a DeepSeek reading wins over the seller's number
    assert [v for v, _ in lengths(conn)] == [190.0]
    conn.close()


def test_restore_adds_back_lengths_an_old_analysis_replaced_and_nothing_else(tmp_path, monkeypatch):
    conn = setup(tmp_path, monkeypatch)
    watcher._save_triage(conn, 'v1|1|0', 'ok', [], 'Material: cashmere')
    watcher.save_analysis(conn, 'v1|1|0', [], [], '{}')
    assert lengths(conn) == []
    assert watcher.restore_text_readings(conn) == 1
    assert [v for v, _ in lengths(conn)] == [201.0]
    assert watcher.restore_text_readings(conn) == 0  # a second run adds nothing
    assert watcher.restore_text_readings(conn, {'W001'}) == 0  # scoped to other targets
    conn.close()
