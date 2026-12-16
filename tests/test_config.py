import pytest

from feueron_mobile.config import Settings, parse_tauglichkeiten


def test_tauglichkeiten_are_id_and_label_pairs():
    assert parse_tauglichkeiten("") == ()
    assert parse_tauglichkeiten(" 53 : Unterweisung UVV Feuerwehren ;1035:Einweisungsfahrt;") == (
        ("53", "Unterweisung UVV Feuerwehren"), ("1035", "Einweisungsfahrt"))
    # labels may hold colons, commas and paragraph signs
    assert parse_tauglichkeiten("2182:Sonder- und Wegerechte (§§ 35, 38 StVO): Fahrer") == (
        ("2182", "Sonder- und Wegerechte (§§ 35, 38 StVO): Fahrer"),)


@pytest.mark.parametrize("raw", ["UVV", "x53:UVV", "53:", ":UVV", "53:UVV;53:Noch mal",
                                 "1234567890:Zu lang", "53:" + "x" * 101, "53:a\tb",
                                 "53:   ", "1035:UVV;53: \u00a0"])  # blank labels too
def test_wrong_tauglichkeiten_stop_the_start(raw):
    with pytest.raises(ValueError, match="FM_TAUGLICHKEITEN"):
        parse_tauglichkeiten(raw)


def test_tauglichkeiten_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("FM_TAUGLICHKEITEN", "48:Unterweisung Atemschutz")
    assert Settings.from_env().tauglichkeiten == (("48", "Unterweisung Atemschutz"),)
