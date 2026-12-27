"""Set up a DJ-style performance rig in the open Live Set (crossfader decks plus effect returns).

Usage (Live running with the Ableton_Live_MCP control surface selected):

    python src/dj_rig.py --yes [--decks 2] [--no-effects]

Creates, in the *open* Live Set:

* ``DJ Deck A`` / ``DJ Deck B`` ... audio tracks, alternately assigned to crossfader
  sides A and B, each with an Auto Filter on it (the "filter sweep" control);
* ``DJ Echo`` and ``DJ Reverb`` return tracks (Echo / Reverb devices), so the sends
  on every deck act as throw effects;
* the Main crossfader centred.

It prints the ids of the performance parameters (filter cutoff, echo feedback,
sends, crossfader) so an agent or a controller mapping can drive them. Live's
macro-to-parameter mapping is not exposed by the Live Object Model, so this does
not create a mapped Macro; the parameters above are the performance surface instead.

Nothing is deleted. Every step reports pass/partial/fail with what Live returned,
because device and parameter names differ between Live versions.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from bridge import AbletonBridgeClient

CREATE_DECKS_CODE = """
count = {count}
created = []
for i in range(count):
    song.create_audio_track(len(song.tracks))
    track = song.tracks[len(song.tracks) - 1]
    track.name = "DJ Deck " + "ABCDEFGH"[i]
    track.mixer_device.crossfade_assign = 0 if i % 2 == 0 else 2
    created.append({{"index": len(song.tracks) - 1, "name": track.name, "crossfade_assign": int(track.mixer_device.crossfade_assign)}})
result = created
"""

CREATE_RETURNS_CODE = """
names = {names!r}
created = []
for name in names:
    song.create_return_track()
    track = song.return_tracks[len(song.return_tracks) - 1]
    track.name = name
    created.append({{"index": len(song.return_tracks) - 1, "name": name}})
result = created
"""

CENTER_CROSSFADER_CODE = """
crossfader = song.master_track.mixer_device.crossfader
crossfader.value = (crossfader.min + crossfader.max) / 2.0
result = {{"value": crossfader.value}}
"""

RETURN_EFFECTS = (("DJ Echo", "Echo"), ("DJ Reverb", "Reverb"))
FILTER_DEVICE = "Auto Filter"


def _step(name: str, status: str, detail: Any = None) -> dict[str, Any]:
    return {"name": name, "status": status, "detail": detail}


def _params(result: Any) -> list[dict[str, Any]]:
    if isinstance(result, dict) and isinstance(result.get("parameters"), list):
        return [p for p in result["parameters"] if isinstance(p, dict)]
    return []


def _find(params: list[dict[str, Any]], *needles: str) -> dict[str, Any] | None:
    """First parameter whose name contains any needle (case-insensitive)."""
    for needle in needles:
        for param in params:
            if needle.lower() in str(param.get("name", "")).lower():
                return param
    return None


def _controls(client: Any, path: str, label: str, wanted: dict[str, tuple[str, ...]]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key, needles in wanted.items():
        result = client.request("device_parameters", {"ref": {"path": path}, "query": needles[0], "limit": 20})
        match = _find(_params(result), *needles)
        found["%s %s" % (label, key)] = {"id": match.get("id"), "name": match.get("name")} if match else None
    return found


def build_rig(client: Any, decks: int = 2, effects: bool = True) -> tuple[int, dict[str, Any]]:
    if not 2 <= decks <= 8:
        raise ValueError("decks must be between 2 and 8")
    steps: list[dict[str, Any]] = []
    controls: dict[str, Any] = {}

    deck_info = client.request("exec", {"code": CREATE_DECKS_CODE.format(count=decks)})
    steps.append(_step("decks", "pass" if len(deck_info) == decks else "fail", deck_info))

    if effects:
        filter_problems = 0
        for item in deck_info:
            path = "live_set tracks %d" % item["index"]
            inserted = client.request("track_insert_device", {"ref": {"path": path}, "device_name": FILTER_DEVICE})
            if not inserted.get("inserted"):
                filter_problems += 1
                steps.append(_step("deck_filter_%s" % item["name"], "partial", {"reason": "%s was not inserted" % FILTER_DEVICE, "result": inserted}))
                continue
            controls.update(_controls(client, path + " devices 0", item["name"], {"filter freq": ("Frequency", "Freq"), "resonance": ("Resonance",)}))
        steps.append(_step("deck_filter", "pass" if not filter_problems and all(controls.values()) else "partial", {"decks_without_filter": filter_problems}))

        returns = client.request("exec", {"code": CREATE_RETURNS_CODE.format(names=[name for name, _ in RETURN_EFFECTS])})
        for (name, device), item in zip(RETURN_EFFECTS, returns):
            path = "live_set return_tracks %d" % item["index"]
            inserted = client.request("track_insert_device", {"ref": {"path": path}, "device_name": device})
            if not inserted.get("inserted"):
                steps.append(_step(name, "partial", {"reason": "%s was not inserted" % device, "result": inserted}))
                continue
            wanted = {"feedback": ("Feedback",), "dry/wet": ("Dry/Wet",)} if device == "Echo" else {"decay": ("Decay",), "dry/wet": ("Dry/Wet",)}
            controls.update(_controls(client, path + " devices 0", name, wanted))
            steps.append(_step(name, "pass", {"device": device}))

    crossfader = client.request("exec", {"code": CENTER_CROSSFADER_CODE})
    steps.append(_step("crossfader_center", "pass", crossfader))

    failed = [step["name"] for step in steps if step["status"] == "fail"]
    summary = {"ok": not failed, "failed": failed, "steps": steps, "controls": controls}
    return (0 if not failed else 1), summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create a DJ crossfader/effects rig in the open Live Set.")
    parser.add_argument("--yes", action="store_true", help="Confirm that adding DJ tracks, returns and devices to the open Live Set is OK.")
    parser.add_argument("--decks", type=int, default=2, help="Number of deck tracks (2-8), alternately assigned to crossfader A and B.")
    parser.add_argument("--no-effects", action="store_true", help="Only create decks and centre the crossfader.")
    args = parser.parse_args(argv)
    if not args.yes:
        print("This adds tracks, return tracks and devices to the open Live Set. Back it up if it matters, then re-run with --yes.", file=sys.stderr)
        return 2
    code, summary = build_rig(AbletonBridgeClient(), decks=args.decks, effects=not args.no_effects)
    print(json.dumps(summary, indent=2, default=str))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
