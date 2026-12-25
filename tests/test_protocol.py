"""Check the parser against bytes captured from the real meter."""

import pytest

from custom_components.huepar_ldm import protocol as p


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Each checked against the meter's screen
        ("f1 04 01 00 07 03 01 31 50 02 16 60 01 09", p.Result(1, 1.368)),
        ("f1 04 01 00 07 01 01 31 50 03 2b 54 01 11", p.Result(1, 2.077)),
        ("f1 04 01 00 07 01 03 21 50 03 10 60 00 f4", p.Result(3, None, (2.008,))),
        (
            "f1 04 01 00 11 01 03 21 50 03 10 60 21 50 00 f3 5c 31 50 01 e8 aa 04 d2",
            p.Result(3, 1.25098, (2.008, 0.623)),
        ),
        (
            "f1 04 01 00 16 01 04 21 50 02 cd 30 21 50 03 ce 9c 21 50 02 12 14"
            " 31 50 09 7c 31 05 3e",
            p.Result(4, 6.21617, (1.836, 2.495, 1.357)),
        ),
        (
            "f1 04 01 00 14 01 07 11 01 75 21 50 03 d7 98 21 50 03 0e 6c"
            " 31 50 02 54 0c 04 5c",
            p.Result(7, 1.52588, (2.518, 2.003), 37.3),
        ),
        (
            "f1 04 01 00 14 01 10 10 02 3d 21 50 03 2a f0 21 50 03 af 5c"
            " 30 50 03 50 e9 05 42",
            p.Result(0x10, -2.17321, (2.076, 2.415), -57.3),
        ),
        (
            "f1 03 01 00 07 02 01 31 50 05 c3 00 01 57",
            p.Stored(p.Result(1, 3.776)),
        ),
        ("f1 04 02 00 05 01 50 03 15 74 00 e8", p.Continuous(2.021)),
        ("f1 02 02 00 04 3c 03 02 01 00 4a", p.Status(60, 3, 2, 1)),
        ("f1 02 02 00 04 64 02 01 01 00 70", p.Status(100, 2, 1, 1)),
        ("f1 02 01 00 04 10 f1 10 38 01 50", p.Tilt(24.1, 5.6)),
        ("f1 02 01 00 04 00 03 10 00 00 1a", p.Tilt(-0.3, 0.0)),
        ("f1 04 00 01 05", p.Returned()),
        ("f1 05 01 15 1b", p.MeterError(15)),
        ("f1 05 01 16 1c", p.MeterError(16)),
        (b'{"bv":"V1.2.2","fv":"1.0.11","i":"s120"}\0'.hex(), p.Firmware("1.0.11")),
        # Valid but not used: MAC reply, unit change event, continuous stopped
        ("f1 03 00 0c 61 61 62 62 63 63 64 64 65 65 66 66 04 b9", None),
        ("f1 01 03 01 05", None),
        ("f1 04 03 00 07", None),
        # Bad checksums, truncated, empty
        ("f1 04 01 00 07 03 01 31 50 02 16 61 01 09", None),
        ("f1 05 01 15 1c", None),
        ("f1 04 01 00 07 03 01", None),
        ("", None),
        (b'{"bv":"V1'.hex(), None),
        # Unknown number format, unknown tag
        ("f1 04 01 00 07 03 01 31 40 02 16 60 00 f9", None),
        ("f1 04 01 00 07 03 01 41 50 02 16 60 01 19", None),
    ],
)
def test_parse(raw, expected):
    assert p.parse(bytes.fromhex(raw)) == expected


def test_commands():
    """All of these were accepted by the real meter."""
    assert p.PRESS_MEASURE.hex() == "f104010106"
    assert p.GET_VERSION.hex() == "f1030306"
    assert p.GET_STATUS.hex() == "f102020105"
    assert p.START_TILT.hex() == "f102030106"
    assert p.STOP_TILT.hex() == "f102030005"
    assert p.set_mode(0x10).hex() == "f101011012"
    assert p.set_reference(2).hex() == "f101020205"
    assert p.set_unit(1).hex() == "f101030105"
