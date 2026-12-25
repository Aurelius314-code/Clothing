"""Seller wordings the free text reader missed: 'Collar seam to hem' for back length, and a narrow range."""
import text_measure


def test_collar_seam_to_hem_and_centre_back_are_back_length():
    found = text_measure.parse_detailed('Pit to pit: 24"\nCollar seam to hem: 31.5"\nSleeve: 25"')
    assert found['length'][0] == 80.0 and found['pit_to_pit'][0] == 61.0
    assert text_measure.measurement_key('length', 'jacket') == 'back_length'
    assert text_measure.parse_detailed('Centre back length 31 in')['length'][0] == 78.7
    assert text_measure.parse_detailed('Neck to hem: 76 cm')['length'][0] == 76.0


def test_a_narrow_range_is_read_as_its_middle_and_a_wide_one_is_not():
    found = text_measure.parse_detailed('Chest: approx 58 - 59 cm\nLength: 70 cm\nSleeve: 65 cm')
    assert found['pit_to_pit'][0] == 58.5 and found['length'][0] == 70.0 and found['sleeve'][0] == 65.0
    assert text_measure.parse_detailed('Pit to pit 23–24 in')['pit_to_pit'][0] == 59.7
    assert text_measure.parse_detailed('Chest 50 - 60 cm pit to pit') == {}          # 10 cm apart: ambiguous
    assert text_measure.parse_detailed('Pit to pit 22 - 25 in') == {}                 # 3 in apart: ambiguous
    assert text_measure.parse_detailed('Pit to pit 24-1/2"')['pit_to_pit'][0] == 62.2  # a fraction is not a range
