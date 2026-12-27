from __future__ import annotations

import pytest

import dj_rig


class ScriptedLive:
    def __init__(self, insert_ok: bool = True):
        self.calls: list[tuple[str, dict]] = []
        self.insert_ok = insert_ok

    def request(self, method, params):
        self.calls.append((method, params))
        code = params.get("code", "")
        if method == "exec" and "create_audio_track" in code:
            count = int(code.split("count = ", 1)[1].split("\n", 1)[0])
            return [{"index": i, "name": "DJ Deck " + "ABCDEFGH"[i], "crossfade_assign": 0 if i % 2 == 0 else 2} for i in range(count)]
        if method == "exec" and "create_return_track" in code:
            return [{"index": 0, "name": "DJ Echo"}, {"index": 1, "name": "DJ Reverb"}]
        if method == "exec" and "crossfader" in code:
            return {"value": 0.5}
        if method == "track_insert_device":
            return {"inserted": self.insert_ok, "device_name": params["device_name"]}
        if method == "device_parameters":
            return {"parameters": [{"id": 100 + len(self.calls), "name": "%s Control" % params["query"]}]}
        return {"ok": True}


def test_main_requires_explicit_confirmation(capsys):
    assert dj_rig.main([]) == 2
    assert "--yes" in capsys.readouterr().err


def test_builds_decks_returns_and_reports_controls():
    live = ScriptedLive()
    code, summary = dj_rig.build_rig(live, decks=4)

    assert code == 0 and summary["ok"]
    inserted = [p["device_name"] for m, p in live.calls if m == "track_insert_device"]
    assert inserted == ["Auto Filter"] * 4 + ["Echo", "Reverb"]
    assert "DJ Deck A filter freq" in summary["controls"]
    assert "DJ Echo feedback" in summary["controls"] and "DJ Reverb decay" in summary["controls"]
    assert all(summary["controls"].values())


def test_deck_assignment_alternates_a_and_b():
    live = ScriptedLive()
    dj_rig.build_rig(live, decks=3)
    code = next(p["code"] for m, p in live.calls if m == "exec" and "create_audio_track" in p.get("code", ""))
    assert "0 if i % 2 == 0 else 2" in code


def test_no_effects_only_creates_decks_and_centres_crossfader():
    live = ScriptedLive()
    code, summary = dj_rig.build_rig(live, decks=2, effects=False)
    assert code == 0
    assert not any(m == "track_insert_device" for m, _ in live.calls)
    assert [s["name"] for s in summary["steps"]] == ["decks", "crossfader_center"]


def test_missing_devices_are_partial_not_fatal():
    live = ScriptedLive(insert_ok=False)
    code, summary = dj_rig.build_rig(live, decks=2)
    statuses = {s["name"]: s["status"] for s in summary["steps"]}
    assert code == 0
    assert statuses["deck_filter"] == "partial"
    assert statuses["DJ Echo"] == "partial"


@pytest.mark.parametrize("decks", [1, 9])
def test_deck_count_is_bounded(decks):
    with pytest.raises(ValueError):
        dj_rig.build_rig(ScriptedLive(), decks=decks)
