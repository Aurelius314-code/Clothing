import json
import sqlite3
import unittest
from unittest.mock import patch, Mock
from pathlib import Path
from tempfile import TemporaryDirectory

import fit
import shortlist
import heritage_knitwear
import watcher

class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.targets = {'knitwear': {'pit_to_pit': (59, 62), 'length': (67, 71)}}
        self.unknown = fit.Verdict(fit.GREY, [], {})

    def rank(self, readings, official=None):
        return shortlist.discovery_rank('knitwear', readings, self.targets, official or self.unknown)

    def test_seller_fit_ranks_above_unknown_without_changing_verdict(self):
        readings = [('pit_to_pit', 61, 'high', 'seller_unverified'),
                    ('length', 69, 'medium', 'seller_unverified')]
        self.assertEqual(self.rank(readings), 1)
        self.assertEqual(fit.judge_listing('knitwear', readings, self.targets).colour, fit.GREY)
        self.assertLess(self.rank(readings), self.rank([]))

    def test_too_small_seller_width_ranked_below_unknown(self):
        self.assertGreater(self.rank([('pit_to_pit', 57, 'high', 'seller_unverified')]), self.rank([]))

    def test_uncertain_photo_does_not_penalise(self):
        self.assertEqual(self.rank([('pit_to_pit', 45, 'low', 'provisional')]), self.rank([]))
        self.assertEqual(self.rank([('pit_to_pit', 45, 'high', 'provisional')]), self.rank([]))

    def test_verified_red_stays_last(self):
        self.assertEqual(self.rank([], fit.Verdict(fit.RED, [], {})), 7)

    def test_title_hints(self):
        self.assertEqual(shortlist.heritage_hint('William Lockie Geelong jumper'), 2)
        self.assertEqual(shortlist.heritage_hint('Lyle and Scott wool jumper'), 0)
        self.assertEqual(shortlist.heritage_hint('Lyle and Scott wool jumper made in Scotland'), 1)
        self.assertEqual(shortlist.heritage_hint('William Lockie style jumper'), 0)
        self.assertEqual(shortlist.heritage_hint('William Lockie camelhair cardigan'), 2)
        self.assertEqual(shortlist.heritage_hint('William Lockie camel hair jumper'), 2)
        self.assertIn('William Lockie camelhair', heritage_knitwear.TARGET['search_terms'])
        self.assertIn('William Lockie camel hair', heritage_knitwear.TARGET['search_terms'])
        self.assertEqual(shortlist.heritage_hint('cashmere feel jumper'), 0)
        self.assertEqual(shortlist.heritage_hint('unbranded jumper'), 0)

    def test_installer_preserves_existing_and_is_idempotent(self):
        with TemporaryDirectory() as d:
            path = Path(d) / 'wardrobe.json'
            original = {'title': 'local', 'items': [{'id': 'W019', 'owned_quantity': 2}]}
            path.write_text(json.dumps(original), encoding='utf-8')
            self.assertTrue(heritage_knitwear.install(path))
            after = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(after['items'][0], original['items'][0])
            self.assertEqual(after['title'], original['title'])
            self.assertFalse(heritage_knitwear.install(path))
            self.assertEqual(json.loads(path.with_name('wardrobe.json.before-heritage.bak').read_text()), original)

    def test_bulk_ranks(self):
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        conn.executescript("""CREATE TABLE listings(item_id,title);
        CREATE TABLE listing_measurements(item_id,name,value_cm,confidence,verification_status);
        CREATE TABLE fit_targets(garment_type,name,min_cm,max_cm);
        INSERT INTO listings VALUES ('a','William Lockie Geelong jumper'), ('b','Unknown');
        INSERT INTO fit_targets VALUES ('knitwear','pit_to_pit',59,62), ('knitwear','length',67,71);
        INSERT INTO listing_measurements VALUES ('a','pit_to_pit',61,'high','seller_unverified'),
        ('a','length',69,'high','seller_unverified');""")
        self.assertLess(shortlist.all_ranks(conn, {'a':'knitwear','b':'knitwear'}, {})['a'],
                        shortlist.all_ranks(conn, {'a':'knitwear','b':'knitwear'}, {})['b'])

    def test_targeted_analysis_does_not_spend_budget_on_other_targets(self):
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        conn.executescript("""CREATE TABLE listings(item_id,title,image_url,first_seen);
        CREATE TABLE matches(item_id,wardrobe_id);
        CREATE TABLE listing_analysis(item_id,status,attempts,materials_read,listing_text);
        CREATE TABLE listing_reviews(item_id,status);
        CREATE TABLE listing_photos(item_id,position,url);
        CREATE TABLE fit_targets(garment_type,name,min_cm,max_cm);
        CREATE TABLE listing_measurements(item_id,name,value_cm,confidence,verification_status);
        CREATE TABLE listing_triage(item_id,status,listing_text);
        INSERT INTO listings VALUES ('j','Jacket','https://example.org/j.jpg','2026-01-04'),
        ('u','Unknown jumper','https://example.org/u.jpg','2026-01-03'),
        ('k','William Lockie Geelong jumper','https://example.org/k.jpg','2026-01-02'),
        ('p','Purchased','https://example.org/p.jpg','2026-01-05');
        INSERT INTO matches VALUES ('j','W005'),('u','HK001'),('k','HK001'),('p','HK001');
        INSERT INTO listing_reviews VALUES ('p','purchased');""")
        items = [{'id':'W005','category':'Tailoring','name':'Jacket'},
                 {'id':'HK001','category':'Knitwear','name':'Knitwear'}]
        with patch.object(watcher, 'catalog', return_value=items):
            self.assertEqual([j[0] for j in watcher.pending_analysis(conn, 1, {'HK001'})], ['k'])
            self.assertEqual([j[0] for j in watcher.pending_analysis(conn, 10, {'HK001'})], ['k','u'])
            self.assertEqual([j[0] for j in watcher.pending_analysis(conn, 10)], ['j','u','k'])
            self.assertEqual(watcher.pending_analysis(conn, 0), [])
            self.assertEqual(watcher.pending_analysis(conn, 10, set()), [])

    def test_newly_listed_api_sort_is_optional(self):
        response = Mock()
        response.json.return_value = {'itemSummaries': []}
        with patch.object(watcher.requests, 'get', return_value=response) as get:
            list(watcher.fetch('William Lockie', 'token', 20, sort='newlyListed'))
            self.assertEqual(get.call_args.kwargs['params']['sort'], 'newlyListed')
            list(watcher.fetch('William Lockie', 'token', 20))
            self.assertNotIn('sort', get.call_args.kwargs['params'])
