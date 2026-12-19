"""Offline tests for reading condition (holes, stains, wear) from the DeepSeek reply. Synthetic data only."""
import json

import measure
import watcher


def reply(condition=None, materials=()):
    data = {'measurements': [], 'materials': list(materials)}
    if condition is not None:
        data['condition'] = condition
    return json.dumps(data)


def test_prompt_asks_for_condition_in_the_same_request():
    intro, task = measure.build_prompt('jacket', 'Tweed jacket', 'Finns hål och fläckar')
    assert '"condition"' in task and 'moth holes' in task
    assert '"no holes"' in task and '"buttonhole"' in task          # negations are not damage
    assert 'Do not say whether a stain will wash' in task


def test_parse_condition_severity_aliases_and_order():
    overall, issues, reviewed = measure.parse_condition(reply({
        'overall': 'no_damage_seen',   # contradicted by the issues: becomes issues_seen
        'issues': [
            {'issue': 'stain', 'location': 'front hem', 'source': 'Photo 12', 'confidence': 'medium'},
            {'issue': 'moth holes', 'location': 'right shoulder', 'source': 'photo 6', 'confidence': 'high'},
            {'issue': 'button missing', 'location': 'left cuff', 'source': 'text', 'confidence': 'high'},
            {'issue': 'weird thing', 'source': 'photo 2'},
            {'issue': 'stain', 'location': 'front hem', 'source': 'photo 12', 'confidence': 'low'},  # weaker duplicate
            {'issue': ''}, 'not a dict'],
        'reviewed': 'elbows not shown'}))
    assert overall == 'issues_seen' and reviewed == 'elbows not shown'
    assert [(i['issue'], i['severity']) for i in issues] == [
        ('moth', 'structural'), ('missing_button', 'repairable'), ('stain', 'cosmetic'), ('other', 'unknown')]
    assert issues[0]['source'] == 'photo 6' and issues[2]['confidence'] == 'medium'
    assert issues[3]['confidence'] == 'low' and 'weird thing' in issues[3]['note']


def test_parse_condition_missing_or_broken():
    assert measure.parse_condition(reply()) is None                     # older replies: no condition section
    assert measure.parse_condition('not json') is None
    assert measure.parse_condition(reply('fine')) is None
    assert measure.parse_condition(reply({'overall': 'nonsense'})) == ('cannot_judge', [], '')
    assert measure.parse_condition(reply({'overall': 'no_damage_seen', 'issues': []}))[0] == 'no_damage_seen'


def test_condition_text_never_reassures_too_much():
    assert 'ikke bevis' in measure.condition_text('no_damage_seen', [], '')
    assert measure.condition_text(None, [], '') == 'ikke vurdert ennå'
    text = measure.condition_text('issues_seen', [
        {'issue': 'hole', 'severity': 'structural', 'location': 'skulder', 'source': 'photo 6', 'confidence': 'low', 'note': ''}])
    assert text.startswith('🔴') and 'hull skulder (bilde 6, usikkert)' in text and 'grovsjekk' in text


def test_condition_is_stored_and_kept_when_a_reply_has_none(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    with watcher.connect() as conn:
        conn.execute("INSERT INTO listings(item_id,title,first_seen,last_seen) VALUES('v1|1|0','Tweed','x','x')")
        watcher.save_analysis(conn, 'v1|1|0', [], [], reply({'overall': 'issues_seen', 'issues': [
            {'issue': 'hole', 'location': 'sleeve', 'source': 'photo 3', 'confidence': 'high'}]}))
        overall, issues, _ = watcher.all_conditions(conn)['v1|1|0']
        assert overall == 'issues_seen' and issues[0]['issue'] == 'hole'
        # A failed analysis and a reply without a condition section leave the reading alone.
        watcher.save_analysis(conn, 'v1|1|0', [], error='timeout')
        watcher.save_analysis(conn, 'v1|1|0', [], [], reply())
        assert watcher.all_conditions(conn)['v1|1|0'][1][0]['issue'] == 'hole'
        # A new reply with a condition section replaces it.
        watcher.save_analysis(conn, 'v1|1|0', [], [], reply({'overall': 'no_damage_seen', 'issues': []}))
        assert watcher.all_conditions(conn)['v1|1|0'] == ('no_damage_seen', [], '')


def test_migration_is_additive(tmp_path, monkeypatch):
    """An existing database keeps its rows; old analyses get condition_read 0 and are not re-queued for it."""
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    with watcher.connect() as conn:
        conn.execute("INSERT INTO listings(item_id,title,first_seen,last_seen) VALUES('v1|2|0','Blazer','x','x')")
        conn.execute("INSERT INTO listing_analysis(item_id,status,analyzed_at,materials_read,listing_text) VALUES('v1|2|0','ok','x',1,'Pit to pit 25 in')")
        conn.commit()
    with watcher.connect() as conn:  # opening again runs the migrations once more
        assert conn.execute("SELECT condition_read FROM listing_analysis WHERE item_id='v1|2|0'").fetchone() == (0,)
        assert 'v1|2|0' not in watcher.all_conditions(conn)
        monkeypatch.setattr(watcher, 'garment_types', lambda conn: {'v1|2|0': 'jacket'})
        assert watcher.pending_analysis(conn, 10) == []
