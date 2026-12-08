"""Readings that only make sense with another unit (or all the way round) are flagged, never corrected."""
import json
from unittest.mock import Mock, patch

import pytest

import measure


def reading(name, value_cm, confidence='high', note=''):
    return {'name': name, 'value_cm': value_cm, 'confidence': confidence, 'note': note}


def test_every_measurement_has_bounds():
    for kind, names in measure.MEASUREMENTS.items():
        assert set(names) == set(measure.PLAUSIBLE_CM[kind]), kind


@pytest.mark.parametrize('kind,name,value_cm', [
    ('knitwear', 'pit_to_pit', 144.8),  # "pit to pit 57" (cm) read as inches
    ('knitwear', 'pit_to_pit', 22.0),   # "22" (inches) read as cm
    ('jacket', 'pit_to_pit', 110.0),    # all the way round, stored as flat
    ('trousers', 'inseam', 193.0),      # "inseam 76" (cm) read as inches
    ('shirt', 'collar', 15.5),          # collar size in inches read as cm
])
def test_unit_mix_ups_are_flagged(kind, name, value_cm):
    found = [reading(name, value_cm, note='seller text')]
    assert measure.flag_implausible(found, kind) == 1
    assert found[0]['confidence'] == 'low'
    assert found[0]['value_cm'] == value_cm  # the number is kept as read; a person decides
    assert found[0]['note'].startswith('seller text; usannsynlig verdi')


@pytest.mark.parametrize('kind,name,value_cm', [
    ('knitwear', 'pit_to_pit', 57.2), ('knitwear', 'length', 69.0), ('coat', 'back_length', 118.0),
    ('trousers', 'waist', 56.0), ('trousers', 'front_rise', 33.0), ('shirt', 'collar', 41.0),
])
def test_ordinary_readings_are_untouched(kind, name, value_cm):
    found = [reading(name, value_cm)]
    assert measure.flag_implausible(found, kind) == 0
    assert found[0] == reading(name, value_cm)


def test_read_measurements_flags_a_measurement_without_unit():
    reply = {'measurements': [
        {'name': 'pit_to_pit', 'value': 57, 'unit': 'in', 'flat': True, 'source': 'text', 'confidence': 'medium', 'note': ''},
        {'name': 'length', 'value': 27, 'unit': 'in', 'flat': True, 'source': 'text', 'confidence': 'high', 'note': ''}],
        'materials': []}
    response = Mock(status_code=200)
    response.json.return_value = {'choices': [{'message': {'content': json.dumps(reply)}}]}
    with patch.object(measure.requests, 'post', return_value=response):
        readings, _ = measure.read_measurements([], 'knitwear', 'Jumper', 'Pit to pit 57, length 27 in', 'key', strict=False)
    by_name = {r['name']: r for r in readings}
    assert by_name['pit_to_pit']['confidence'] == 'low' and by_name['pit_to_pit']['value_cm'] == 144.8
    assert by_name['length']['confidence'] == 'high' and by_name['length']['value_cm'] == 68.6
