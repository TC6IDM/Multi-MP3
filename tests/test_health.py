"""Spotting a yt-dlp that's fallen behind a site."""

from datetime import date

from src import health


def test_version_age_from_the_release_date():
    assert health.version_age_days("2026.8.19", date(2026, 10, 10)) == 52
    assert health.version_age_days("2026.08.19.232156", date(2026, 8, 20)) == 1
    assert health.version_age_days("nonsense") is None


def test_no_alert_for_a_normal_run(tmp_path):
    for _ in range(3):
        health.record(tmp_path, "youtube", 38, ["Video unavailable"])
    assert health.assess(tmp_path, "2026.8.19") == []


def test_alert_when_failures_jump_well_above_usual(tmp_path):
    for _ in range(3):
        health.record(tmp_path, "youtube", 39, ["x"])
    health.record(tmp_path, "youtube", 20, ["ERROR: Unable to extract nsig function"] * 20)
    [alert] = health.assess(tmp_path, "2026.1.1")
    assert alert["provider"] == "youtube" and alert["failed"] == 20 and alert["total"] == 40
    assert "usually 2%" in alert["message"]
    assert "no longer understanding the site" in alert["message"]
    assert "updating it usually fixes this" in alert["message"]
    assert "System" not in alert["message"]      # the command line has no System tab


def test_small_runs_say_nothing(tmp_path):
    health.record(tmp_path, "soundcloud", 1, ["boom", "boom"])
    assert health.assess(tmp_path, "2026.8.19") == []


def test_spotify_is_judged_on_spotdls_own_yt_dlp(tmp_path):
    health.record(tmp_path, "spotify", 5, ["AudioProviderError: YT-DLP download error"] * 5)
    [alert] = health.assess(tmp_path, ytdlp="2026.10.1", spotdl_ytdlp="2025.12.8")
    assert "2025.12.8" in alert["message"]


def test_one_failed_song_on_a_first_run_is_no_advice(tmp_path):
    health.record(tmp_path, "youtube", 4, ["Unable to extract x"])
    assert health.assess(tmp_path, "2026.8.19") == []
    # A small run that is much worse than the ones before it still counts
    for _ in range(3):
        health.record(tmp_path, "soundcloud", 40, [])
    health.record(tmp_path, "soundcloud", 3, ["Unable to extract x"] * 3)
    assert [a["provider"] for a in health.assess(tmp_path, "2026.8.19")] == ["soundcloud"]


def test_the_update_is_only_advised_when_it_could_be_yt_dlp(tmp_path):
    health.record(tmp_path, "youtube", 10, ["ffmpeg exited with code 1"] * 10)
    today = date.today()
    [alert] = health.assess(tmp_path, f"{today.year}.{today.month}.{today.day}")
    assert "may not help" in alert["message"] and "fixes this" not in alert["message"]


def test_a_damaged_history_doesnt_end_the_run(tmp_path, caplog):
    path = health._path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text('{"youtube": 3, "soundcloud": [1, null]}', encoding="utf-8")
    assert health.assess(tmp_path, "2026.8.19") == []
    health.record(tmp_path, "youtube", 5, ["Unable to extract x"] * 15)
    assert len(health.assess(tmp_path, "2026.8.19")) == 1
    path.unlink()
    path.mkdir()                                            # can't be written at all
    health.record(tmp_path, "youtube", 5, [])
    assert "how many songs failed" in caplog.text
