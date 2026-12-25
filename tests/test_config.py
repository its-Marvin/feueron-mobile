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


def test_secure_cookies_are_only_turned_off_by_a_clear_no(monkeypatch):
    for raw, secure in (("", True), ("  ", True), ("true", True), ("ON", True), ("false", False), ("0", False)):
        monkeypatch.setenv("FM_COOKIE_SECURE", raw)
        assert Settings.from_env().cookie_secure is secure, raw
    for typo in ("ture", "ja", "nein", "2"):
        monkeypatch.setenv("FM_COOKIE_SECURE", typo)
        with pytest.raises(ValueError, match="FM_COOKIE_SECURE"):
            Settings.from_env()


def test_tauglichkeiten_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("FM_TAUGLICHKEITEN", "48:Unterweisung Atemschutz")
    assert Settings.from_env().tauglichkeiten == (("48", "Unterweisung Atemschutz"),)


def test_local_date_is_germanys():
    import datetime as dt

    from feueron_mobile import localtime
    utc = dt.UTC
    # 23:30 UTC in winter is 00:30 the next day in Germany, in summer 01:30
    assert localtime.today(dt.datetime(2026, 12, 15, 23, 30, tzinfo=utc)) == dt.date(2026, 12, 16)
    assert localtime.now(dt.datetime(2026, 7, 1, 23, 30, tzinfo=utc)) == dt.datetime(2026, 7, 2, 1, 30)


def test_local_time_without_zone_data_follows_the_eu_rule(monkeypatch):
    import datetime as dt

    from feueron_mobile import localtime
    monkeypatch.setattr(localtime, "_ZONE", None)
    utc = dt.UTC
    # 2026: summer time from 29 March 01:00 UTC to 25 October 01:00 UTC
    assert localtime.now(dt.datetime(2026, 3, 29, 0, 59, tzinfo=utc)).hour == 1
    assert localtime.now(dt.datetime(2026, 3, 29, 1, 0, tzinfo=utc)).hour == 3
    assert localtime.now(dt.datetime(2026, 10, 25, 0, 59, tzinfo=utc)).hour == 2
    assert localtime.now(dt.datetime(2026, 10, 25, 1, 0, tzinfo=utc)).hour == 2
    assert localtime.today(dt.datetime(2026, 12, 31, 23, 0, tzinfo=utc)) == dt.date(2027, 1, 1)


@pytest.mark.parametrize(("name", "raw", "message"), [
    ("FM_MAX_SESSIONS", "viele", "FM_MAX_SESSIONS: expected a whole number"),
    ("FM_MAX_SESSIONS_PER_USER", "0", "FM_MAX_SESSIONS_PER_USER: must be at least 1"),
    ("FM_LOGIN_WINDOW_SECONDS", "-5", "FM_LOGIN_WINDOW_SECONDS: must be at least 1"),
    ("FM_BROWSER_TIMEOUT_MS", "0", "FM_BROWSER_TIMEOUT_MS: must be at least 1"),
    ("FEUERON_BASE_URL", "http://feueron.de/feueron", "FEUERON_BASE_URL: must start with https://"),
])
def test_wrong_settings_stop_the_start_and_name_the_variable(monkeypatch, name, raw, message):
    from feueron_mobile.config import Settings
    monkeypatch.setenv(name, raw)
    with pytest.raises(ValueError, match=message):
        Settings.from_env()


def test_plain_http_only_to_this_machine():
    from feueron_mobile.config import Settings
    assert Settings(feueron_base_url="http://127.0.0.1:8080/feueron").feueron_base_url
    assert Settings(feueron_base_url="http://localhost/feueron").feueron_base_url


def test_the_length_of_a_fuehrungszeugnis_comes_from_the_environment(monkeypatch):
    assert Settings.from_env().fuehrungszeugnis_years == 3  # the default
    monkeypatch.setenv("FM_FUEHRUNGSZEUGNIS_JAHRE", " 5 ")
    assert Settings.from_env().fuehrungszeugnis_years == 5
    monkeypatch.setenv("FM_FUEHRUNGSZEUGNIS_JAHRE", "")
    assert Settings.from_env().fuehrungszeugnis_years == 3


@pytest.mark.parametrize(("raw", "message"), [("0", "must be at least 1"), ("51", "at most 50"),
                                              ("drei", "expected a whole number")])
def test_a_wrong_length_of_a_fuehrungszeugnis_stops_the_start(monkeypatch, raw, message):
    monkeypatch.setenv("FM_FUEHRUNGSZEUGNIS_JAHRE", raw)
    with pytest.raises(ValueError, match=f"FM_FUEHRUNGSZEUGNIS_JAHRE: {message}"):
        Settings.from_env()
