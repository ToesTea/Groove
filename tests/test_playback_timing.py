"""Playback timing tests with explicit receipt times and an isolated SQLite DB."""

import pytest
from sqlalchemy import select

from agent.recognize import parse_match
from agent.shazam import parse_shazam
from backend.db import Play, Record, Session
from backend.library import public
from backend.playback import Playback
from backend.schema import Config, Event, RecordInput


@pytest.fixture
def flow(client, rec):
    p = Playback()
    p.config = Config(mic=True, recognize=True)
    with Session.begin() as db:
        fields, private = RecordInput(**rec).split()
        db.add(Record(public=fields, private=private))
    seq = 0

    def send(t, title=None, pos=None, state="playing", **metadata):
        nonlocal seq
        seq += 1
        with Session.begin() as db:
            p.process(
                db,
                Event(
                    boot="1" * 32,
                    seq=seq,
                    state=state,
                    status={},
                    match=dict(title=title, artist="Artist", position=pos, **metadata)
                    if title
                    else None,
                ),
                1000 + t,
            )
            return p.snapshot(db, 1000 + t)

    return p, send


def history():
    with Session() as db:
        return list(db.scalars(public().order_by(Play.started, Play.id)))


def tick(p, t):
    with Session.begin() as db:
        p.tick(db, 1000 + t)
        return p.snapshot(db, 1000 + t)


def test_drift_and_stale_offsets(flow):
    p, send = flow
    send(0, "One", 20)
    assert send(10, "One", 32)["position"] == 32
    assert send(20, "One", 32)["position"] == 42
    assert send(25, "One", 44)["position"] == 44
    assert send(30, "One", 36)["position"] == 49
    assert send(35, "One", None)["position"] == 54
    assert p.position(1036) == 55
    assert len(history()) == 1
    assert history()[0].seconds == 35


def test_missing_offsets_are_not_zero():
    assert parse_match(dict(title="One", artist="Artist"), 2)["position"] is None
    assert (
        parse_shazam(dict(track=dict(title="One", subtitle="Artist"), matches=[{}]), 12)["position"]
        is None
    )
    assert parse_match(dict(title="One", artist="Artist", timecode="00:00"), 2)["position"] == 2
    assert (
        parse_shazam(dict(track=dict(title="One", subtitle="Artist"), matches=[{"offset": 0}]), 12)[
            "position"
        ]
        == 12
    )
    for bad in (None, "invalid", "-1", "nan", "inf"):
        assert parse_match(dict(title="One", artist="Artist", timecode=bad), 2)["position"] is None
        assert (
            parse_shazam(
                dict(track=dict(title="One", subtitle="Artist"), matches=[{"offset": bad}]), 12
            )["position"]
            is None
        )


def test_unknown_offset_does_not_invent_side_timing(flow):
    p, send = flow
    d = send(0, "One")
    assert not d["position_known"] and d["duration"] == 100 and d["flip"] is None
    assert p.advice(1000)["remaining"] is None and p.advice(1000)["verify"]
    assert not send(5, "One")["position_known"]
    rev = p.revision
    d = send(10, "One", 50)
    assert d["position_known"] and d["position"] == 50 and d["flip"] == 250
    assert p.revision > rev and len(history()) == 1


def test_resume_preserves_listening_seconds_and_early_continuity(flow):
    p, send = flow
    send(0, "One", 10)
    send(5, state="idle")
    assert send(12, "One", 22)["position"] == 22
    send(17, state="idle")
    rows = history()
    assert len(rows) == 1
    assert rows[0].seconds == 10
    with Session() as db:
        assert p.snapshot(db, 1020)["last"]["ago"] == 3


def test_replay_and_dropout_different_track(flow):
    p, send = flow
    send(0, "One", 10)
    send(20)
    assert send(30, "One", 3)["position"] == 3
    assert len(history()) == 2
    send(35, state="idle")
    send(40, "Two", 5)
    assert [r.track["title"] for r in history()] == ["One", "One", "Two"]


def test_prediction_correction_does_not_duplicate_history(flow):
    p, send = flow
    d = send(0, "One", 95)
    assert (d["next"], d["flip"], d["index"], d["count"]) == ("Two", 205, 1, 2)
    assert [t["title"] for t in p.following()] == ["Two"]
    assert tick(p, 6)["estimated"]
    assert send(7, "One", 98)["title"] == "One"
    assert len(history()) == 1
    assert tick(p, 10)["title"] == "Two"
    assert send(11, "Two", 2)["estimated"] is False
    assert len(history()) == 2
    assert send(20, "Two", 198)["flip"] == 2
    assert tick(p, 23)["state"] == "flip"
    assert send(24, state="runout")["runout"]
    assert send(25, "Three", 298)["next"] == ""
    assert tick(p, 28)["state"] == "finished"
    assert p.following() == []
    assert len(history()) == 3


def test_stale_connection_and_no_speculation(flow):
    p, send = flow
    send(0, "One", 95)
    # The next event arrives before the ticker can observe the connection loss.
    d = send(40, state="recognizing")
    assert d["state"] == "recognizing"
    assert history()[0].seconds <= 5
    assert tick(p, 73)["state"] == "offline"
    assert len(history()) == 1
    assert send(75, "Three", 100)["position"] == 100
    assert tick(p, 108)["state"] == "offline"
    assert len(history()) == 2
    assert history()[-1].seconds <= 10


def test_late_heartbeat_cannot_predict_or_overcount(flow):
    p, send = flow
    send(0, "One", 85)
    with Session.begin() as db:
        duplicate = Event(boot="1" * 32, seq=1, state="playing", status={})
        assert not p.process(db, duplicate, 1020)
        assert p.last_seen == 1000
    assert tick(p, 20)["title"] == "One"
    assert tick(p, 33)["state"] == "offline"
    assert history()[0].seconds == 10
    with Session() as db:
        assert len(list(db.scalars(select(Play)))) == 1


def test_estimated_side_end_can_be_corrected_but_runout_is_final(flow):
    p, send = flow
    send(0, "Two", 195)
    assert tick(p, 6)["state"] == "flip"
    assert send(7, "Two", 198)["position"] == 198
    assert len(history()) == 1
    assert send(8, state="runout")["state"] == "flip"
    assert send(9, state="runout")["state"] == "flip"
    assert p.side_end == 1008
    send(10, "Two", 199)
    assert len(history()) == 2


def test_unknown_duration_and_fresh_confirmation(flow):
    p, send = flow
    send(0, "Unlisted", 30)
    for t in range(20, 401, 20):
        d = send(t, "Unlisted", 30 + t)
        assert tick(p, t + 1)["state"] == "playing"
        assert d["duration"] == 0 and d["flip"] is None
    assert len(history()) == 1
    assert p.advice(1400)["remaining"] is None


def test_late_offset_disproves_estimated_duration_without_new_play(flow):
    p, send = flow
    send(0, "Unlisted", 95, duration=100)
    assert tick(p, 6)["state"] == "recognizing"
    d = send(12, "Unlisted", 107)
    assert d["duration"] == 0 and d["position"] == 107
    assert len(history()) == 1


def test_recognition_is_visible_immediately_after_flip(flow):
    p, send = flow
    send(0, "Two", 195)
    assert tick(p, 6)["state"] == "flip"
    assert send(7, state="runout")["state"] == "flip"
    assert send(8, state="idle")["state"] == "flip"
    assert send(9, state="playing")["state"] == "flip"
    assert send(12, state="recognizing")["state"] == "recognizing"
    assert not p.advice(1012)["side_end"]
    assert send(14, "Three", 12)["state"] == "playing"
