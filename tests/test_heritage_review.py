"""Review fixes for the heritage knitwear shortlist (PR #15)."""
import json
import os
import sqlite3
from unittest.mock import patch

import pytest

import fit
import heritage_knitwear
import shortlist
import watcher


def _db():
    conn = sqlite3.connect(':memory:')
    conn.executescript("""CREATE TABLE listings(item_id,title);
    CREATE TABLE listing_measurements(item_id,name,value_cm,confidence,verification_status);
    CREATE TABLE fit_targets(garment_type,name,min_cm,max_cm);
    INSERT INTO fit_targets VALUES ('knitwear','pit_to_pit',59,62), ('knitwear','length',67,71);
    INSERT INTO listings VALUES ('a','William Lockie Geelong jumper'), ('b','Unknown jumper'), ('c','Pringle cashmere'),
                                ('d','Jacket');
    INSERT INTO listing_measurements VALUES ('a','pit_to_pit',61,'high','seller_unverified'),
        ('a','length',69,'high','seller_unverified'), ('c','pit_to_pit',50,'high','seller_unverified');""")
    return conn


def test_ranking_only_the_listings_on_screen_gives_the_same_ranks():
    conn = _db()
    types = {'a': 'knitwear', 'b': 'knitwear', 'c': 'knitwear', 'd': 'jacket'}
    everything = shortlist.all_ranks(conn, types, {})
    assert shortlist.all_ranks(conn, types, {}, ['a', 'c']) == {k: everything[k] for k in ('a', 'c')}
    assert shortlist.all_ranks(conn, types, {}, []) == {}


def test_ranking_never_changes_the_verified_traffic_light():
    conn = _db()
    types = {'a': 'knitwear', 'c': 'knitwear'}
    green = fit.Verdict(fit.GREEN, [], {})
    verdicts = {'c': green}
    ranks = shortlist.all_ranks(conn, types, verdicts)
    assert verdicts == {'c': green}
    assert ranks['c'][0] == 0  # verified green stays first although the seller's width says too small


def test_fine_fibres_only_and_hawick_cashmere_company():
    assert shortlist.heritage_hint('pure new wool cardigan') == 0
    assert shortlist.heritage_hint('lambswool cardigan') == 1
    assert shortlist.heritage_hint('Hawico crew neck') == 1
    assert shortlist.heritage_hint('Hawick Cashmere Company crew neck') == 2  # brand, and the word cashmere
    assert shortlist.heritage_hint('Hawick cashmere crew neck') == 1  # fibre only: not proof of the brand


def test_edited_brands_file_is_used_without_restarting(tmp_path):
    path = tmp_path / 'brands.json'
    config = {'brands': {'x': {'names': ['Zebedee Knits'], 'categories': ['knitwear']}}}
    path.write_text(json.dumps(config), encoding='utf-8')
    with patch.object(shortlist, 'BRANDS_FILE', path):
        assert shortlist.heritage_hint('Zebedee Knits jumper') == 1
        config['brands']['x']['names'] = ['Other Name']
        path.write_text(json.dumps(config), encoding='utf-8')
        stamp = path.stat().st_mtime_ns + 1_000_000_000
        os.utime(path, ns=(stamp, stamp))
        assert shortlist.heritage_hint('Zebedee Knits jumper') == 0
        path.write_text('{broken', encoding='utf-8')
        os.utime(path, ns=(stamp + 10**9, stamp + 10**9))
        assert shortlist.heritage_hint('Zebedee Knits cashmere jumper') == 1  # a broken file only loses brand hints


def test_reinstall_after_removing_the_target_keeps_the_first_backup(tmp_path):
    path = tmp_path / 'wardrobe.json'
    path.write_text(json.dumps({'items': [{'id': 'W019', 'category': 'Knitwear'}]}), encoding='utf-8')
    first = path.read_bytes()
    assert heritage_knitwear.install(path)
    data = json.loads(path.read_text(encoding='utf-8'))
    data['items'] = [i for i in data['items'] if i['id'] != 'HK001']
    path.write_text(json.dumps(data), encoding='utf-8')
    second = path.read_bytes()
    assert heritage_knitwear.install(path)
    assert path.with_name('wardrobe.json.before-heritage.bak').read_bytes() == first
    assert path.with_name('wardrobe.json.before-heritage-2.bak').read_bytes() == second


def test_installer_refuses_an_id_used_by_another_category(tmp_path):
    path = tmp_path / 'wardrobe.json'
    path.write_text(json.dumps({'items': [{'id': 'HK001', 'category': 'Trousers'}]}), encoding='utf-8')
    before = path.read_bytes()
    with pytest.raises(ValueError):
        heritage_knitwear.install(path)
    assert path.read_bytes() == before
    assert not list(tmp_path.glob('*.bak'))


def test_unscoped_analysis_queue_does_not_read_the_catalogue_again(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    with watcher.connect() as conn:
        conn.execute("INSERT INTO listings(item_id,title,first_seen,last_seen,image_url) VALUES"
                     "('v1|1|0','Jumper','2026-11-01','2026-11-01','https://i.ebayimg.com/images/g/a/s-l225.jpg')")
        monkeypatch.setattr(watcher, 'garment_types', lambda conn: {'v1|1|0': 'knitwear'})
        monkeypatch.setattr(watcher, 'catalog', lambda: pytest.fail('catalog() read for an unscoped run'))
        assert [job[0] for job in watcher.pending_analysis(conn, 5)] == ['v1|1|0']
