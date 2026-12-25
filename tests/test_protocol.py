"""Check the parser against bytes captured from the real meter."""

import pytest

from custom_components.huepar_ldm import protocol as p


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("f1 04 01 00 07 03 01 31 50 02 16 60 01 09", p.Reading(1.368)),
        ("f1 04 01 00 07 03 01 31 50 01 fb d0 02 5d", p.Reading(1.3)),
        ("f1 04 01 00 07 03 01 31 50 03 11 f0 01 95", p.Reading(2.012)),
        ("f1 04 01 00 07 01 01 31 50 03 2b 54 01 11", p.Reading(2.077)),
        ("f1 02 02 00 04 3c 03 02 01 00 4a", p.DisplayUnit(2)),
        ("f1 01 03 01 05", p.DisplayUnit(1)),
        (b'{"bv":"V1.2.2","fv":"1.0.11","i":"s120"}\0'.hex(), p.Firmware("1.0.11")),
        # MAC reply: valid, but not used
        ("f1 03 00 0c 61 61 62 62 63 63 64 64 65 65 66 66 04 b9", None),
        # bad checksum, bad event checksum, truncated, empty
        ("f1 04 01 00 07 03 01 31 50 02 16 61 01 09", None),
        ("f1 01 03 01 06", None),
        ("f1 04 01 00 07 03 01", None),
        ("", None),
        (b'{"bv":"V1'.hex(), None),
        # same packet with a different mode byte must not become a distance
        ("f1 04 01 00 07 03 03 31 50 02 16 60 01 0b", None),
    ],
)
def test_parse(raw, expected):
    assert p.parse(bytes.fromhex(raw)) == expected


def test_commands():
    assert p.PRESS_MEASURE.hex() == "f104010106"
    assert p.GET_VERSION.hex() == "f1030306"
    assert p.GET_BASE_INFO.hex() == "f102020105"
    assert p.set_unit(1).hex() == "f101030105"
