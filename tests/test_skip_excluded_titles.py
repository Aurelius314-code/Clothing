"""Title rules under Søkefiltre also keep stored listings out of the analysis budget."""
import watcher
import search_prefilter

KNIT_FILTERS = {'enabled': True, 'defaults': {},
                'garment_types': {'knitwear': {'exclude_title_terms': ['women', 'ladies'], 'max_item_price': 5,
                                               'price_currency': 'GBP'}}}


def _store(conn, rows):
    for item_id, title, day in rows:
        conn.execute("INSERT INTO listings(item_id,title,first_seen,last_seen,image_url) VALUES(?,?,?,?,"
                     "'https://i.ebayimg.com/images/g/x/s-l225.jpg')", (item_id, title, day, day))


def test_excluded_titles_are_skipped_not_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    monkeypatch.setattr(search_prefilter, 'load_config', lambda *a: KNIT_FILTERS)
    with watcher.connect() as conn:
        _store(conn, [('v1|1|0', "Braemar Women's cashmere jumper", '2026-12-03'),
                      ('v1|2|0', 'Braemar mens cashmere jumper XL', '2026-12-02'),
                      ('v1|3|0', 'LADIES Pringle cardigan', '2026-12-01'),
                      ('v1|4|0', 'Womens tweed jacket', '2026-11-30')])
        monkeypatch.setattr(watcher, 'garment_types', lambda conn: {'v1|1|0': 'knitwear', 'v1|2|0': 'knitwear',
                                                                    'v1|3|0': 'knitwear', 'v1|4|0': 'jacket'})
        # Knitwear title rules apply to knitwear only; the price limit is not applied to stored listings.
        assert [job[0] for job in watcher.pending_analysis(conn, 10)] == ['v1|2|0', 'v1|4|0']
        assert conn.execute('SELECT COUNT(*) FROM listing_reviews').fetchone() == (0,)


def test_disabled_filters_change_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    monkeypatch.setattr(search_prefilter, 'load_config', lambda *a: {**KNIT_FILTERS, 'enabled': False})
    with watcher.connect() as conn:
        _store(conn, [('v1|1|0', "Women's cashmere jumper", '2026-12-03'), ('v1|2|0', 'Mens jumper', '2026-12-02')])
        monkeypatch.setattr(watcher, 'garment_types', lambda conn: {'v1|1|0': 'knitwear', 'v1|2|0': 'knitwear'})
        assert [job[0] for job in watcher.pending_analysis(conn, 10)] == ['v1|1|0', 'v1|2|0']
