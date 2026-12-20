"""Trouser measurements and qualifiers such as 'just under' in the free text reader. Synthetic text."""
import text_measure
import triage


def cm(text):
    return {k: v[0] for k, v in text_measure.parse_detailed(text).items()}


def test_just_under_reads_the_number_after_it_not_the_one_before():
    assert cm('Shoulder to Cuff 24.75” Pit to Cuff 16.25” Collar seam to hem just under 30”') == {'sleeve': 62.9, 'length': 76.2}
    found = cm('Shoulder to shoulder 18” Shoulder to Cuff just under 25” Pit to Cuff 17.25” Collar seam to hem 28.5”')
    assert found == {'shoulders': 45.7, 'sleeve': 63.5, 'length': 72.4}
    assert cm('Shoulder to Cuff roughly 25”') == {'sleeve': 63.5}


def test_trouser_measurements_one_per_line_and_on_one_line():
    lines = cm('Across the waist 19.25”\nRise 13”\nInside leg 32”\nWidth at hem 9.25”\nTotal length 44”')
    one = cm('Across the waist 19” Rise 13.5” Inside leg 30” Width at hem 11” Total length 43.5”')
    assert lines['waist'] == 48.9 and lines['front_rise'] == 33.0 and lines['inseam'] == 81.3 and lines['leg_opening'] == 23.5
    assert one['waist'] == 48.3 and one['inseam'] == 76.2
    assert cm('Back rise 16"') == {'back_rise': 40.6}
    assert cm('Waist circumference 112 cm') == {'waist': 56.0}


def test_ambiguous_trouser_wordings_are_not_read():
    assert cm('Waist 34 in') == {}                                   # the size on the tag
    assert 'waist' not in cm('Across the waist 16.5” - 17.25” stretch\nRise 10”')   # stretch range
    assert cm('Across the waist 19.5”-22”') == {}
    assert cm('Rise 16”') == {}                                      # too long for a front rise; front or back unknown
    assert cm('Inside leg 28” — 1” spare to lengthen') == {'inseam': 71.1}   # the 1 in is hem allowance, not a range


def test_trouser_readings_reach_the_text_check_and_total_length_is_not_inseam():
    readings = {r['name']: r['value_cm'] for r in triage.readings_from_text(
        'Across the waist 22”\nRise 13.5”\nInside leg 32”\nTotal length 44”', 'trousers')}
    assert readings == {'waist': 55.9, 'front_rise': 34.3, 'inseam': 81.3}
    jacket = {r['name'] for r in triage.readings_from_text('Pit to pit 25”\nCollar seam to hem 31”', 'jacket')}
    assert jacket == {'pit_to_pit', 'back_length'}


def test_label_after_number_does_not_steal_the_next_measurement():
    assert cm('Shoulders across 20"\nChest across 24"\nLength 31.5"\nSleeve from shoulder 25"') == {
        'shoulders': 50.8, 'pit_to_pit': 61.0, 'length': 80.0, 'sleeve': 63.5}
    assert cm('Rückenlänge/back length: ca. 76 cm  Brustweite/chest width: ca. 55 cm  '
              'Schulterbreite/shoulder width: ca. 47 cm  Ärmellänge/sleeve length: ca. 64 cm') == {
        'length': 76.0, 'pit_to_pit': 55.0, 'shoulders': 47.0, 'sleeve': 64.0}
    assert cm('24 in across the chest') == {'pit_to_pit': 61.0}


def test_more_seller_wordings():
    assert cm('25.5" underarm to underarm') == {'pit_to_pit': 64.8}
    assert cm('Brustweite einfach: 47 cm') == {'pit_to_pit': 47.0}
    assert cm('Gesamtlänge des Sakkos 70 cm') == {'length': 70.0}
    assert cm('Length from base of collar: 29.5"') == {'length': 74.9}
