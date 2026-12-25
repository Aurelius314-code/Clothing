"""Chest measurements given all the way round in the seller's text are halved, never read as a flat width.
Synthetic listing text only."""
import text_measure
import triage


def test_swedish_circumference_is_halved_and_marked_not_flat():
    found = text_measure.parse_detailed('Längd bak ca 78 cm | Bröstomfång ca 118 cm | Axel-till-axel ca 47 cm | '
                                        'Ytterärmslängd ca 64 cm | Innerärmslängd ca 42 cm')
    assert found['pit_to_pit'][0] == 59.0 and found['pit_to_pit'][1] == 118.0 and found['pit_to_pit'][4] is False
    assert found['shoulders'][0] == 47.0
    assert found['sleeve'][0] == 64.0        # the outer sleeve, not the inner one from the armpit
    assert found['length'][0] == 78.0


def test_a_too_large_bröstvidd_is_a_circumference_but_a_flat_one_stays_flat():
    assert text_measure.parse_detailed('Strl: 50 | Bröstvidd 126 cm | Längd 76 cm')['pit_to_pit'][:2] == (63.0, 126.0)
    assert text_measure.parse_detailed('Bröstvidd: 62 cm | Midja: 58 cm')['pit_to_pit'][0] == 62.0


def test_an_explicit_flat_width_wins_over_the_circumference():
    assert text_measure.parse_detailed('Bröstvidd: 60 cm | Bröstomfång 124 cm')['pit_to_pit'][0] == 60.0
    assert text_measure.parse_detailed('Chest circumference 124 cm, pit to pit 60 cm')['pit_to_pit'][0] == 60.0


def test_english_and_other_circumference_labels():
    assert text_measure.parse_detailed('Chest circumference: 48 in')['pit_to_pit'][0] == 61.0
    assert text_measure.parse_detailed('Tour de poitrine : 112 cm')['pit_to_pit'][0] == 56.0
    assert text_measure.parse_detailed('Bröstomfång 60 cm') == {}     # too small to be all the way round: not read


def test_labelled_bröstvidd_and_swedish_inches():
    assert text_measure.parse_detailed('Bröstvidd (armhåla till armhåla): 67 cm (134 cm i omkrets)')['pit_to_pit'][0] == 67.0
    assert text_measure.parse_detailed('Bröstvidd (från armhåla till armhåla): 25 tum')['pit_to_pit'][0] == 63.5


def test_the_text_check_stores_a_circumference_as_not_flat():
    readings = triage.readings_from_text('Bröstomfång ca 120 cm | Längd bak 80 cm', 'jacket')
    chest = next(r for r in readings if r['name'] == 'pit_to_pit')
    assert chest['value_cm'] == 60.0 and chest['raw_value'] == 120.0 and chest['flat'] is False
    assert any(r['name'] == 'back_length' and r['value_cm'] == 80.0 for r in readings)
