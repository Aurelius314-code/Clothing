"""The offline pipeline benchmark: frozen fixture, no network, and the numbers it is meant to show."""
import json

import pipeline_benchmark as bench


def test_fixture_is_frozen_and_reproducible():
    assert json.loads(bench.FIXTURE.read_text(encoding='utf-8')) == json.loads(json.dumps(bench.make_fixture()))


def test_fixture_has_no_real_people_or_listings():
    fx = json.loads(bench.FIXTURE.read_text(encoding='utf-8'))
    assert all(item['seller']['username'].startswith('bench_seller_') for item in fx['items'].values())
    assert all('/BENCH' in item['image']['imageUrl'] for item in fx['items'].values())


def test_benchmark_runs_offline_and_spends_the_budget_on_the_target():
    search, catch_up = bench.run(scale=0, analyze_limit=6)
    for result in (search, catch_up):
        assert result['api_calls']['model'] == result['analysis']['analysed'] == 6
        assert result['api_calls']['detail'] == 6
        assert result['analysis']['purchased_or_rejected'] == 0
        assert result['measurements']['not_in_listing'] == 0  # nothing invented for size-only listings
    assert search['api_calls']['search'] == 3
    # Scoped analysis: the newer jacket listings do not use up a knitwear-only run.
    assert catch_up['analysis_scoped'] and catch_up['analysis']['in_scope'] == 6
    assert catch_up['api_calls']['search'] == 0
