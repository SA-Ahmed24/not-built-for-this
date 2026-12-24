import pytest

from notbuilt import blend_test


def block(low):
    return {"blend_minus_version_2": {"range_95": [low, 9]}}


def chance(gap, said):
    return {"average_gap": gap, "above_20_said": said, "above_20_happened": 30}


@pytest.mark.parametrize(
    ("top_100", "hits", "within", "blend_chances", "expected"),
    [
        (0.1, -1.9, -0.4, chance(1.5, 32), True),  # every part just inside its margin
        (0.0, -1.9, -0.4, chance(1.5, 32), False),  # a range that touches zero is not a win
        (0.1, -2.1, -0.4, chance(1.5, 32), False),
        (0.1, -1.9, -0.6, chance(1.5, 32), False),
        (0.1, -1.9, -0.4, chance(1.6, 32), False),
        (0.1, -1.9, -0.4, chance(1.5, 27), False),  # off by 3 points, too low counts as well
    ],
)
def test_a_win_needs_every_part_of_the_rule(top_100, hits, within, blend_chances, expected):
    chances = {"hidden_streets": {"version_2": chance(1.0, 30), "blend": blend_chances}}
    assert blend_test.passes(block(top_100), block(hits), block(within), chances) == expected
