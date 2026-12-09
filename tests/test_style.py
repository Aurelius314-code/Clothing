"""Offline tests for moving loud patterns down (style.py and its use in the analysis queue). Synthetic data only."""
import pytest

import style
import triage
import watcher
from tests.test_triage import ITEMS, TARGETS, add, conn, seller  # noqa: F401 - the shared database fixture


@pytest.fixture(autouse=True)
def defaults(tmp_path, monkeypatch):
    monkeypatch.setattr(style, 'PREFERENCES', tmp_path / 'style_preferences.json')  # never your own saved list


@pytest.mark.parametrize('title, word', [
    ('Brook Taverner Brown Green Blue Amber Check Tweed Jacket 46R', 'check'),
    ('Vintage Glen Plaid sport coat', 'plaid'),
    ('Harris Tweed, 54, kavaj, brun, överruta, 100% ull', 'överruta'),
    ('Fair Isle yoke jumper XL', 'fair isle'),
    ('Rutig ullkavaj 52', 'rutig'),
])
def test_loud_titles(title, word):
    assert style.matcher()(title) == word


@pytest.mark.parametrize('title', [
    'Navy wool double breasted blazer 46R', 'Harris Tweed brown herringbone jacket', 'Pinstripe charcoal suit jacket',
    'Checkpoint Charlie souvenir? No: plain navy jumper',  # whole words only: "checkpoint" is not "check"
    'Polo Ralph Lauren mörkblå manchesterkavaj XL',
])
def test_plain_titles(title):
    assert style.matcher()(title) == ''


def test_own_list_is_saved_locally_and_used(tmp_path):
    path = tmp_path / 'style_preferences.json'
    assert style.load(path) == style.DEFAULT_LOUD  # no file yet: the defaults
    style.save(['stripe', ' ', 'neon'], path)
    assert style.load(path) == ['stripe', 'neon']
    assert style.matcher(style.load(path))('Neon stripe jumper') in ('stripe', 'neon')
    assert style.matcher(style.load(path))('Check jacket') == ''
    path.write_text('not json', encoding='utf-8')
    assert style.load(path) == style.DEFAULT_LOUD  # a broken file never turns the sorting off


def test_loud_listings_come_after_every_plain_one_but_are_not_left_out(conn):  # noqa: F811
    add(conn, 'v1|1|0', 'Tartan jumper', 'K', '2026-12-05', seller(('pit_to_pit', 60), ('length', 70)))  # loud yes
    add(conn, 'v1|2|0', 'Plain jumper', 'K', '2026-12-04')                                               # plain maybe
    add(conn, 'v1|3|0', 'Navy jumper', 'K', '2026-12-03', seller(('pit_to_pit', 61), ('length', 69)))    # plain yes
    add(conn, 'v1|4|0', 'Check jumper', 'K', '2026-12-02')                                               # loud maybe
    skipped = {}
    order = [job[0] for job in watcher.pending_analysis(conn, 10, skipped=skipped)]
    assert order == ['v1|3|0', 'v1|2|0', 'v1|1|0', 'v1|4|0']
    assert skipped['loud'] == 2
    assert conn.execute('SELECT COUNT(*) FROM listing_reviews').fetchone()[0] == 0


def test_a_text_check_no_still_comes_after_loud_listings(conn):  # noqa: F811
    add(conn, 'v1|1|0', 'Plain jumper', 'K', '2026-12-05', seller(('pit_to_pit', 50), ('length', 70)))  # plain no
    add(conn, 'v1|2|0', 'Check jumper', 'K', '2026-12-04')                                              # loud maybe
    assert [job[0] for job in watcher.pending_analysis(conn, 10, include_text_no=True)] == ['v1|2|0', 'v1|1|0']
    assert triage.verdict('knitwear', [('pit_to_pit', 50, 'high', 'seller_unverified')], TARGETS)[0] == triage.NO


def test_preferred_cloth_is_read_from_title_and_seller_text_and_moves_up(conn):  # noqa: F811
    add(conn, 'v1|1|0', 'Navy wool pea coat', 'K', '2026-12-05')
    add(conn, 'v1|2|0', 'Navy wool pea coat', 'K', '2026-12-04')
    add(conn, 'v1|3|0', 'Navy melton pea coat', 'K', '2026-12-03')
    conn.execute("INSERT INTO listing_triage(item_id,status,checked_at,listing_text) VALUES('v1|2|0','ok','t','Heavy 32 oz Kersey wool')")
    conn.commit()
    skipped = {}
    assert [j[0] for j in watcher.pending_analysis(conn, 10, skipped=skipped)] == ['v1|2|0', 'v1|3|0', 'v1|1|0']
    assert skipped['preferred'] == 2


def test_both_lists_are_saved_side_by_side(tmp_path):
    path = tmp_path / 'style_preferences.json'
    style.save(['tartan'], path)
    style.save(path=path, preferred=['loden'])
    assert style.load(path) == ['tartan'] and style.load(path, 'preferred') == ['loden']
    assert style.load(tmp_path / 'missing.json', 'preferred') == style.DEFAULT_PREFERRED
    assert style.matcher(['melton'], 'preferred')('Gloverall MELTON reefer') == 'melton'
