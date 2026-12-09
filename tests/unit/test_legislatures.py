from datetime import date

from src.domain.shared.legislatures import legislature_end


def test_a_dissolved_legislature_ends_on_the_dissolution_day():
    assert legislature_end(16) == date(2024, 6, 9)


def test_the_current_legislature_has_no_end():
    assert legislature_end(17) is None
