"""A stored scarf over 200 cm must not stop the page: Streamlit raises when a value is above max_value."""
import re
from pathlib import Path

import measure
import text_measure

APP = (Path(__file__).parent.parent / 'app.py').read_text(encoding='utf-8')


def test_measurement_fields_hold_every_length_the_readers_can_store():
    longest = max(high for bounds in [*measure.PLAUSIBLE_CM.values(), *text_measure.TYPE_BOUNDS_CM.values()]
                  for _, high in bounds.values())
    assert measure.MAX_INPUT_CM >= longest
    assert APP.count('max_value=measure.MAX_INPUT_CM') == 3
    assert not re.search(r'max_value=200(?:\.0)?\b', APP)
