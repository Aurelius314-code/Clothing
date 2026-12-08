import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import fit
import shortlist
import heritage_knitwear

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
        self.assertEqual(shortlist.heritage_hint('Lyle and Scott wool jumper'), 1)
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
