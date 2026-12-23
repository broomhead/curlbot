"""
Sub-request storage and domain logic — pure, no Discord / network deps so it's
unit-testable (mirrors practice_ice.py).

Two small lists, persisted to one JSON file:

  requests      — "I need a sub" posts: a game date/time, how many spots are
                  needed, and who has filled them. A request auto-expires once
                  its game time has passed (plus a grace window).
                  `game_ts` may be "" on records created while the UI briefly
                  allowed dateless requests; those are still rendered and age out
                  `undated_days` after posting. Nothing creates them any more.
  availability  — "I can sub" sign-ups: members offering to fill in. These age
                  out after a fixed number of days.

The store is deliberately generic: every request carries a `kind` field (default
"sub") so the same board machinery can later back pickup games, team-building,
etc. without a schema change.

Three more keys are a RECORD rather than board state, and nothing expires them
(see "History" near the bottom):

  history       — one row per person per game they subbed, written at the moment
                  a played request is pruned. The requests list forgets a game as
                  soon as it is over; this is the only memory of who covered it.
  played        — per league slot, the dates that slot had a draw. Lets a streak
                  tell "the league was off that week" from "you didn't sub".
  league_slots  — league id -> the slot (the site's league category) it belongs
                  to, so a new season's league counts toward the same totals as
                  the last one.

State shape:
  {
    "board": {"channel_id": int, "message_id": int} | null,
    "requests": [
      {
        "id": "a1b2c3d4",
        "kind": "sub",
        "requester_id": int,
        "requester_name": str,
        "game_ts": "2026-06-20T19:30:00",   # ISO, club-local naive; "" = date TBD
        "position": str,                       # e.g. "Lead", "Vice" (optional)
        "notes": str,                          # free text (optional)
        "spots_needed": int,
        "series_id": "9f8e7d6c",              # "" = standalone; shared by a run
        "filled": [{"user_id": int, "name": str, "ts": "..."}],   # user_id is a
                                               # "guest:<name>" str for a sub typed in by
                                               # name (see clean_guest_name)
        "created_ts": "..."
      }, ...
    ],
    "availability": [
      {"user_id": int, "name": str, "note": str, "created_ts": "..."}, ...
    ]
  }
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional

import club_time

# How long after game start a request lingers before it's pruned. Covers a
# typical draw so a still-running game's card doesn't vanish mid-game.
DEFAULT_GRACE_HOURS = 3
# How long an "I can sub" sign-up stays on the board before aging out.
DEFAULT_AVAIL_DAYS = 14
# How long a legacy request with NO game date lingers. A dated request expires off
# the back of its game; an undated one has nothing to expire against, so it would
# sit on the board forever without this. (The UI no longer creates these.)
DEFAULT_UNDATED_DAYS = 14


# ── Persistence ─────────────────────────────────────────────────────────────

def empty_state() -> dict:
    # `boards` maps a Discord guild id (str) -> that server's board pointer
    # {"channel_id", "message_id"}. Requests and availability are GLOBAL (shared by
    # every server the bot is in); each server just renders its own board of the
    # same shared data. See new_request for the per-request origin guild/channel.
    # `standing` holds go-to subs (see the Go-to subs section below): arrangements,
    # not sign-ups, so they live apart from `availability` and never expire.
    # `history`, `played` and `league_slots` are the sub records: see History below.
    return {"boards": {}, "requests": [], "availability": [], "standing": [],
            "history": [], "played": {}, "league_slots": {}}


def load(path: str) -> dict:
    if not os.path.exists(path):
        return empty_state()
    try:
        with open(path, "r", encoding="utf-8") as f:
            state = json.load(f)
    except (json.JSONDecodeError, OSError):
        return empty_state()
    # Tolerate older/partial files.
    state.setdefault("boards", {})
    # Migrate the old single-server pointer: we can't key the legacy board by guild
    # (it only stored a channel_id), so drop it. Each server posts a fresh board on
    # its next action; the stale legacy message, if any, is just left in place.
    state.pop("board", None)
    state.setdefault("requests", [])
    state.setdefault("availability", [])
    state.setdefault("standing", [])
    state.setdefault("history", [])       # stores written before records were kept
    state.setdefault("played", {})
    state.setdefault("league_slots", {})
    for r in state["requests"]:  # tolerate stores written before these fields existed
        r.setdefault("filled", [])
        r.setdefault("pending", [])
        r.setdefault("alert", {"channel_id": None, "message_id": None})
        r.setdefault("reminded", False)
        r.setdefault("series_id", "")     # "" = standalone (pre-series stores)
        r.setdefault("guild_id", None)    # server the request was posted from
        r.setdefault("channel_id", None)  # channel it was posted in (for alerts)
        r.setdefault("auto_declined", [])  # go-to subs who dropped THIS date
        r.setdefault("ack_nudged", False)  # unconfirmed-assignment chase has fired
        r.setdefault("team_prompted", False)  # asked to attach a team once teams existed
        r.setdefault("drift", "")         # what the league page now disagrees with (subs.request_drift)
    for g in state["standing"]:
        g.setdefault("drift", "")         # its team has gone from the league page (subs.standing_drift)
    return state


def save(path: str, state: dict) -> None:
    """Atomic write so a crash mid-save can't corrupt the store."""
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, path)


# ── Helpers ─────────────────────────────────────────────────────────────────

def _now_iso(now: datetime) -> str:
    return now.replace(microsecond=0).isoformat()


def find_request(state: dict, rid: str) -> Optional[dict]:
    return next((r for r in state["requests"] if r["id"] == rid), None)


def open_spots(req: dict) -> int:
    """Spots not yet filled. Pending (invited, unconfirmed) subs reserve a spot."""
    return max(0, int(req["spots_needed"]) - len(req.get("filled", [])) - len(req.get("pending", [])))


# ── Subs who aren't on Discord ──────────────────────────────────────────────
# Someone can be marked in by NAME when they have no Discord account: a spouse,
# a member from another club, a regular who never joined the server. Their id is
# a string built from the name, so every user_id comparison above and below works
# unchanged (a str never equals a Discord int) and the same typed name lands on
# the same id each time — which is what lets ➖ Remove find them and the sub
# records count them as one person. They are never DMed or @-mentioned: nothing
# that notifies reaches a filled sub, only requesters and super subs.
GUEST_PREFIX = "guest:"
GUEST_NAME_MAX = 40
# Characters that would turn a name into markdown, a mention, or a channel link
# on the board. Dropped rather than escaped, because select labels don't render
# markdown and would show the backslashes.
_GUEST_STRIP = set("`*_~|<>@#\\")


def clean_guest_name(raw: str) -> str:
    """A typed name, made safe to show: markup characters dropped, whitespace
    collapsed, capped at GUEST_NAME_MAX. "" when nothing usable is left (no
    letters at all), which the caller treats as a refusal."""
    kept = "".join(ch for ch in (raw or "") if ch not in _GUEST_STRIP and ch.isprintable())
    name = " ".join(kept.split())[:GUEST_NAME_MAX].strip()
    return name if any(ch.isalpha() for ch in name) else ""


def guest_id(name: str) -> str:
    """Stable id for a typed-in sub: case and spacing don't make a new person."""
    return GUEST_PREFIX + " ".join(name.split()).casefold()


def is_guest(user_id) -> bool:
    return isinstance(user_id, str) and user_id.startswith(GUEST_PREFIX)


def parse_user_id(raw: str):
    """Reverse of str(user_id) as packed into a select value: a Discord id comes
    back as an int, a typed-in sub's id as the string it was."""
    return int(raw) if raw.isdigit() else raw


def is_filled_by(req: dict, user_id: int) -> bool:
    return any(f["user_id"] == user_id for f in req.get("filled", []))


def is_pending_by(req: dict, user_id: int) -> bool:
    return any(p["user_id"] == user_id for p in req.get("pending", []))


def is_involved(req: dict, user_id: int) -> bool:
    return is_filled_by(req, user_id) or is_pending_by(req, user_id)


# ── Requests ────────────────────────────────────────────────────────────────

def new_request(
    state: dict,
    *,
    requester_id: int,
    requester_name: str,
    spots_needed: int,
    game_ts: str = "",
    league_id="",
    league: str = "",
    team: str = "",
    position: str = "",
    notes: str = "",
    kind: str = "sub",
    series_id: str = "",
    guild_id=None,
    channel_id=None,
    now: Optional[datetime] = None,
) -> dict:
    now = now or club_time.now()
    req = {
        "id": uuid.uuid4().hex[:8],
        "kind": kind,
        "requester_id": requester_id,
        "requester_name": requester_name,
        # Origin server + channel: alerts/reminders for this request go here, so a
        # request posted on one server pings in that server even though the
        # data is shared.
        "guild_id": int(guild_id) if guild_id is not None else None,
        "channel_id": int(channel_id) if channel_id is not None else None,
        "league_id": str(league_id) if league_id not in (None, "") else "",
        "league": league.strip(),
        "team": team.strip(),
        "game_ts": (game_ts or "").strip(),
        "position": position.strip(),
        "notes": notes.strip(),
        "spots_needed": max(1, int(spots_needed)),
        # A long-term arrangement ("Ben subs Tuesdays for 8 weeks") is stored as one
        # ordinary request PER NIGHT sharing a series_id — never as one multi-date
        # record. Every night then keeps its own status, claim button, lock, expiry
        # and roster, so dropping week 3 touches nothing else. The id exists only so
        # the run can be alerted once and claimed in one tap.
        "series_id": str(series_id or ""),
        "filled": [],
        "pending": [],
        # The live "sub needed" alert message we posted for this request (so we can
        # edit/replace/retire it), and whether the pre-game reminder has fired.
        "alert": {"channel_id": None, "message_id": None},
        "reminded": False,
        # A go-to sub who was auto-assigned to this date and dropped it. Recorded so
        # nothing puts them back on it: the arrangement stands for the OTHER dates,
        # but this one they have said no to.
        "auto_declined": [],
        "ack_nudged": False,
        "team_prompted": False,
        # The signature of a change on the league page this request no longer
        # matches ("" = none). It is a flag, not an expiry: what removes it is the
        # mismatch going away — the team re-picked, the request cancelled, or the
        # page changing back — re-checked every housekeeping pass.
        "drift": "",
        "created_ts": _now_iso(now),
    }
    state["requests"].append(req)
    return req


def toggle_spot(req: dict, user_id: int, name: str, now: Optional[datetime] = None) -> str:
    """
    Self-service take/leave. Returns one of:
      "removed" — caller was filling a spot and is now out
      "added"   — caller took an open spot
      "full"    — no open spots and caller wasn't already in
    """
    if is_filled_by(req, user_id):
        req["filled"] = [f for f in req["filled"] if f["user_id"] != user_id]
        return "removed"
    if open_spots(req) <= 0:
        return "full"
    req["filled"].append({"user_id": user_id, "name": name, "ts": _now_iso(now or club_time.now())})
    return "added"


def add_sub(req: dict, user_id: int, name: str, now: Optional[datetime] = None) -> str:
    """Requester adds a named person. Returns "added" | "already" | "full"."""
    if is_filled_by(req, user_id):
        return "already"
    if open_spots(req) <= 0:
        return "full"
    req["filled"].append({"user_id": user_id, "name": name, "ts": _now_iso(now or club_time.now())})
    return "added"


def remove_sub(req: dict, user_id: int) -> str:
    """Requester removes a named person (filled or pending). Returns "removed" | "absent"."""
    if is_filled_by(req, user_id):
        req["filled"] = [f for f in req["filled"] if f["user_id"] != user_id]
        return "removed"
    if is_pending_by(req, user_id):
        req["pending"] = [p for p in req["pending"] if p["user_id"] != user_id]
        return "removed"
    return "absent"


def covered(req: dict) -> int:
    """Spots already accounted for — filled plus invited-but-unconfirmed."""
    return len(req.get("filled", [])) + len(req.get("pending", []))


def set_spots(req: dict, spots: int) -> str:
    """Change how many subs a live request needs.

    The common case is a team that asked for one, found one, and then lost two more
    players: they need the SAME request to say 3, not a second request competing with
    it for the same night. Returns:
      "ok"        — spots_needed changed
      "unchanged" — already that many
      "too_low"   — fewer than the people already on it; nobody is silently bumped,
                    the caller removes a sub first.
    """
    n = int(spots)
    if n < 1:
        return "too_low"
    if n < covered(req):
        return "too_low"
    if n == int(req["spots_needed"]):
        return "unchanged"
    req["spots_needed"] = n
    return "ok"


def series_requests(state: dict, series_id: str) -> list[dict]:
    """Every live request in a run, soonest first. Empty series_id matches nothing —
    standalone requests all carry "" and are not a series."""
    sid = str(series_id or "")
    if not sid:
        return []
    return [r for r in requests_sorted(state) if str(r.get("series_id") or "") == sid]


def close_request(state: dict, rid: str) -> bool:
    before = len(state["requests"])
    state["requests"] = [r for r in state["requests"] if r["id"] != rid]
    return len(state["requests"]) < before


def requests_sorted(state: dict) -> list[dict]:
    """Open requests, soonest game first; undated (and unparseable) sink to the end."""
    def key(r):
        try:
            return (0, datetime.fromisoformat(r["game_ts"]))
        except (ValueError, KeyError):
            return (1, datetime.max)
    return sorted(state["requests"], key=key)


# ── Availability ────────────────────────────────────────────────────────────
# An availability entry is "I can sub in <league>, for these games". Keyed by
# (user_id, league_id) so one person can offer in several leagues. `games` is a
# list of ISO datetimes (the draws they can cover); empty = the whole league.

def find_availability(state: dict, user_id: int, league_id) -> Optional[dict]:
    league_id = str(league_id) if league_id not in (None, "") else ""
    return next(
        (a for a in state["availability"]
         if a["user_id"] == user_id and a.get("league_id", "") == league_id),
        None,
    )


def upsert_availability(
    state: dict,
    *,
    user_id: int,
    name: str,
    league_id="",
    league: str = "",
    games: Optional[list[str]] = None,
    note: str = "",
    now: Optional[datetime] = None,
) -> str:
    """Add or update this user's offer to sub in a league. Returns "added"|"updated"."""
    payload = {
        "user_id": user_id,
        "name": name,
        "league_id": str(league_id) if league_id not in (None, "") else "",
        "league": league.strip(),
        "games": list(games or []),
        "note": note.strip(),
        "created_ts": _now_iso(now or club_time.now()),
    }
    existing = find_availability(state, user_id, league_id)
    if existing:
        existing.update(payload)
        return "updated"
    state["availability"].append(payload)
    return "added"


def remove_availability(state: dict, user_id: int, league_id) -> bool:
    league_id = str(league_id) if league_id not in (None, "") else ""
    before = len(state["availability"])
    state["availability"] = [
        a for a in state["availability"]
        if not (a["user_id"] == user_id and a.get("league_id", "") == league_id)
    ]
    return len(state["availability"]) < before


def _norm_min(iso: str) -> str:
    """ISO timestamp normalized to the minute (for game equality), or the raw value."""
    try:
        return datetime.fromisoformat(iso).replace(second=0, microsecond=0).isoformat()
    except (ValueError, TypeError):
        return iso or ""


def remove_availability_game(state: dict, user_id: int, league_id, game_ts: str) -> bool:
    """Remove a single game from a user's availability for a league (e.g. they dropped
    a spot they'd offered). Deletes the whole entry if no specific games remain. No-op
    for "any game" entries (empty games list). Returns True if something changed."""
    a = find_availability(state, user_id, league_id)
    if not a:
        return False
    games = a.get("games") or []
    if not games:
        return False  # "any game" — nothing game-specific to drop
    target = _norm_min(game_ts)
    kept = [g for g in games if _norm_min(g) != target]
    if len(kept) == len(games):
        return False
    if kept:
        a["games"] = kept
    else:
        state["availability"] = [x for x in state["availability"] if x is not a]
    return True


def availability_for_user(state: dict, user_id: int) -> list[dict]:
    return [a for a in state["availability"] if a["user_id"] == user_id]


# ── Expiry ──────────────────────────────────────────────────────────────────

# ── Auto-assignment (a go-to sub landing on a spot) ─────────────────────────
# An auto-assigned sub is an ORDINARY filled entry carrying two extra keys, not a
# parallel structure: `auto` (the batch id the assignment was made under) and
# `confirmed`. Keeping it inside `filled` means every existing path — open_spots,
# covered, remove_sub, the board, expiry — already handles it, and taking the
# person off the spot cannot leave a stale assignment record behind.


def auto_entries(req: dict) -> list[dict]:
    """The auto-assigned people on this request (usually none or one)."""
    return [f for f in req.get("filled", []) if f.get("auto")]


def auto_entry(req: dict, user_id: int) -> Optional[dict]:
    return next((f for f in auto_entries(req) if f["user_id"] == user_id), None)


def unconfirmed_auto(req: dict) -> list[dict]:
    """Assigned but not yet acknowledged — what the T-minus chase is about."""
    return [f for f in auto_entries(req) if not f.get("confirmed")]


def assign_auto(req: dict, user_id: int, name: str, assign_id: str,
                now: Optional[datetime] = None) -> str:
    """Put a go-to sub on this request's open spot. Returns
    "assigned" | "already" | "requester" | "declined" | "full"."""
    if is_involved(req, user_id):
        return "already"
    if user_id == req.get("requester_id"):
        return "requester"          # you can't sub the game you're asking off
    if user_id in (req.get("auto_declined") or []):
        return "declined"           # they already said no to THIS date
    if open_spots(req) <= 0:
        return "full"
    req.setdefault("filled", []).append({
        "user_id": user_id,
        "name": name,
        "ts": _now_iso(now or club_time.now()),
        "auto": str(assign_id),
        "confirmed": False,
        # Assignment and TELLING them are separate steps. Nine dates posted one at a
        # time are nine assignments but must be one message, so the notice is queued
        # and this flag is what stops the same date being announced twice.
        "notified": False,
    })
    return "assigned"


def auto_requests(state: dict, user_id: int, *, only_unnotified: bool = False,
                  only_unconfirmed: bool = False) -> list[dict]:
    """Requests this person has been auto-assigned to, soonest first."""
    out = []
    for r in requests_sorted(state):
        entry = auto_entry(r, user_id)
        if entry is None:
            continue
        if only_unnotified and entry.get("notified"):
            continue
        if only_unconfirmed and entry.get("confirmed"):
            continue
        out.append(r)
    return out


def mark_notified(state: dict, user_id: int, reqs: list[dict]) -> int:
    """Record that these assignments have been announced to them."""
    n = 0
    for r in reqs:
        live = find_request(state, r["id"]) or r
        entry = auto_entry(live, user_id)
        if entry is not None and not entry.get("notified"):
            entry["notified"] = True
            n += 1
    return n


def confirm_auto(req: dict, user_id: int) -> str:
    """Returns "confirmed" | "already" | "absent"."""
    entry = auto_entry(req, user_id)
    if entry is None:
        return "absent"
    if entry.get("confirmed"):
        return "already"
    entry["confirmed"] = True
    return "confirmed"


def decline_auto(req: dict, user_id: int) -> str:
    """A go-to sub drops a date they were auto-assigned. Takes them off the spot AND
    remembers it, so nothing (a later re-post, a team being attached, a new go-to
    arrangement) can put them back on this same date. Returns "removed" | "absent"."""
    if auto_entry(req, user_id) is None:
        return "absent"
    req["filled"] = [f for f in req["filled"] if f["user_id"] != user_id]
    declined = req.setdefault("auto_declined", [])
    if user_id not in declined:
        declined.append(user_id)
    return "removed"


# ── Go-to subs (standing arrangements) ──────────────────────────────────────
# "Will is our go-to sub for Team 4 in the Thursday Fall league." Bound to a
# LEAGUE + TEAM, deliberately never to a weekday: whoever sets it up picks both
# from the same pickers everyone else uses, so the bot never has to work out what
# "next Thursday league" means. Binding to a league also dates the arrangement for
# free — a Fall-league entry cannot touch a Summer game, and it stops mattering
# once that league's last draw has played.
#
# These do NOT live in `availability` and are NOT touched by expire(): availability
# is a sign-up that goes stale, an arrangement is not. Removing one is explicit.


def _team_key(team: str) -> str:
    return (team or "").strip().casefold()


def find_standing(state: dict, user_id: int, league_id, team: str) -> Optional[dict]:
    lid = str(league_id or "")
    tk = _team_key(team)
    return next((g for g in state.get("standing", [])
                 if g["user_id"] == user_id
                 and str(g.get("league_id") or "") == lid
                 and _team_key(g.get("team", "")) == tk), None)


def standing_sorted(state: dict) -> list[dict]:
    return sorted(state.get("standing", []),
                  key=lambda g: (int(g.get("priority", 1)), g.get("created_ts", "")))


def standing_for(state: dict, league_id, team: str) -> list[dict]:
    """Super subs who cover this request, first up first.

    An arrangement is scoped to a LEAGUE, and optionally narrowed to one team:
      team ""  — the whole league. Whoever needs a sub first gets them (they can only
                 be in one place, so the same draw's second asker falls through to the
                 room — see busy_at).
      team "X" — that team only.
    A team's own super sub is offered before the league's, then priority order within
    each: the specific arrangement is the more deliberate one."""
    lid = str(league_id or "")
    tk = _team_key(team)
    here = [g for g in standing_sorted(state) if str(g.get("league_id") or "") == lid]
    specific = [g for g in here if tk and _team_key(g.get("team", "")) == tk]
    league_wide = [g for g in here if not _team_key(g.get("team", ""))]
    return specific + league_wide


def standing_for_user(state: dict, user_id: int) -> list[dict]:
    return [g for g in standing_sorted(state) if g["user_id"] == user_id]


def standing_conflict(state: dict, user_id: int, league_id, team: str) -> Optional[dict]:
    """A different arrangement in the same league this person already holds.

    One person, ONE arrangement per league: the whole league, or one team, never
    several. Holding several teams in a league is how someone ends up on two sheets at
    the same time when two of them need a sub for the same draw — and "I cover this
    whole league" now has its own honest expression instead."""
    lid = str(league_id or "")
    tk = _team_key(team)
    return next((g for g in standing_sorted(state)
                 if g["user_id"] == user_id
                 and str(g.get("league_id") or "") == lid
                 and _team_key(g.get("team", "")) != tk), None)


def busy_at(state: dict, user_id: int, game_ts: str,
            *, exclude_rid: str = "") -> Optional[dict]:
    """Another request starting at the same minute that this person is already on.

    Nobody plays two games at once, so this is the backstop against auto-assignment
    booking someone twice — across teams, and across leagues that share a slot.
    A time-TBC request (parked at 23:59) clashes with another TBC on the same day:
    when the start times aren't known, assuming they don't collide is the riskier
    guess."""
    when = _norm_min(game_ts)
    if not when:
        return None
    for r in state.get("requests", []):
        if r["id"] == exclude_rid:
            continue
        if _norm_min(r.get("game_ts", "")) != when:
            continue
        if is_involved(r, user_id):
            return r
    return None


def add_standing(state: dict, *, user_id: int, name: str, league_id, league: str,
                 team: str, created_by=None, now: Optional[datetime] = None) -> str:
    """Make someone a super sub for a league, optionally narrowed to one team.
    Returns "added" | "already" | "other_team".

    An empty `team` means the whole league (see standing_for). Priority is order of
    arrangement: the first person added is the one who gets auto-assigned, the rest are
    the queue behind them. One person may hold only ONE arrangement per league —
    whole-league or a single team, never several — see standing_conflict."""
    existing = find_standing(state, user_id, league_id, team)
    if existing is not None:
        return "already"
    if standing_conflict(state, user_id, league_id, team) is not None:
        return "other_team"
    rank = len(standing_for(state, league_id, team)) + 1
    state.setdefault("standing", []).append({
        "user_id": user_id,
        "name": name,
        "league_id": str(league_id) if league_id not in (None, "") else "",
        "league": (league or "").strip(),
        "team": (team or "").strip(),
        "priority": rank,
        "created_by": int(created_by) if created_by is not None else None,
        "created_ts": _now_iso(now or club_time.now()),
        "drift": "",
    })
    return "added"


def remove_standing(state: dict, user_id: int, league_id, team: str) -> bool:
    before = len(state.get("standing", []))
    state["standing"] = [g for g in state.get("standing", [])
                         if not (g["user_id"] == user_id
                                 and str(g.get("league_id") or "") == str(league_id or "")
                                 and _team_key(g.get("team", "")) == _team_key(team))]
    return len(state["standing"]) < before


def day_floor(now: datetime) -> datetime:
    """Midnight at the start of today. The board is today-and-forward, full stop —
    nothing dated before this may survive expiry or be rendered, whatever it is."""
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def board_cutoff(now: datetime, grace_hours: float = DEFAULT_GRACE_HOURS) -> datetime:
    """The oldest a dated item may be and still belong on the board.

    Two rules, whichever bites harder: a game drops `grace_hours` after it starts
    (so a draw underway is still visible to latecomers), and NOTHING from before
    today survives regardless. The day floor is what stops a late game from
    hanging around after midnight — with grace alone, an 11pm draw was still
    "within 3 hours" at 1am the next morning and stayed on the board."""
    return max(now - timedelta(hours=grace_hours), day_floor(now))


def expire(
    state: dict,
    now: datetime,
    grace_hours: int = DEFAULT_GRACE_HOURS,
    avail_days: int = DEFAULT_AVAIL_DAYS,
    undated_days: int = DEFAULT_UNDATED_DAYS,
    dead_leagues: Iterable | None = None,
) -> dict:
    """
    Drop played-out requests and stale availability sign-ups. Mutates `state`
    and returns the removed items: {"requests": [...], "availability": [...]}.
    A request dropped because its game has been PLAYED leaves a history row for
    each sub who was on it (see record_played); nothing else that is dropped here
    does, because nothing else was a game anyone played.
    A request with no game date ages out `undated_days` after it was posted; one
    whose timestamps can't be parsed at all is kept (never silently lost).

    `dead_leagues` is the ids of leagues whose season is over. An UNDATED entry —
    a "date TBD" request, an "available any time" offer — has no game to expire
    against, so it otherwise lives out `undated_days`/`avail_days` from when it
    was posted, and that outlives the season it was posted for: an offer made in
    a league's last week sat on the board a fortnight after the league finished.
    These ids end those entries when the season ends. Dated entries are left to
    expire on their own dates, which they already do.

    An id absent from `dead_leagues` is NOT a finished league — only ids we
    positively read as over belong in it. A league we couldn't fetch must never
    look dead, or one site outage clears the board.
    """
    cutoff = board_cutoff(now, grace_hours)
    undated_cutoff = now - timedelta(days=undated_days)
    dead = {str(x) for x in (dead_leagues or ())}
    kept_reqs, dropped_reqs = [], []
    for r in state["requests"]:
        if not (r.get("game_ts") or "").strip():
            # "Someone needs a sub, date TBD" — no game to expire against, so age
            # it out from when it was posted or it sits on the board forever.
            if str(r.get("league_id") or "") in dead:
                dropped_reqs.append(r)      # the season it was posted for is over
                continue
            try:
                created = datetime.fromisoformat(r["created_ts"])
            except (ValueError, KeyError, TypeError):
                kept_reqs.append(r)
                continue
            (dropped_reqs if created < undated_cutoff else kept_reqs).append(r)
            continue
        try:
            game = datetime.fromisoformat(r["game_ts"])
        except (ValueError, KeyError):
            kept_reqs.append(r)
            continue
        if game < cutoff:
            # Played. This is the last moment the request exists, so who was on
            # it is written down HERE, in the same pass that forgets it, not
            # left to a caller to remember.
            record_played(state, r)
            dropped_reqs.append(r)
        else:
            kept_reqs.append(r)
    state["requests"] = kept_reqs

    # Availability: prune the entry's games ONE AT A TIME, then drop the entry once
    # none are left. Expiring only on the LAST game (what this used to do) left every
    # earlier game in the list live: someone free for both Aug 16 and Aug 23 kept
    # putting Aug 16 on the board all the way through the 23rd, because the entry as
    # a whole hadn't expired yet. Each game now stands or falls on its own date.
    # Whole-league offers ("any time") carry no date, so they still age out by
    # created date.
    acutoff = now - timedelta(days=avail_days)
    kept_av, dropped_av, dropped_games = [], [], []
    for a in state["availability"]:
        games = a.get("games") or []
        if games:
            live, stale, unparsed = [], [], []
            for g in games:
                try:
                    dt = datetime.fromisoformat(g)
                except (ValueError, TypeError):
                    unparsed.append(g)   # keep — never silently lose a sign-up
                    continue
                (live if dt >= cutoff else stale).append(g)
            if stale:
                dropped_games.append({"user_id": a.get("user_id"), "name": a.get("name", ""),
                                      "league_id": a.get("league_id", ""), "games": stale})
                a["games"] = live + unparsed
            if not (live or unparsed):
                dropped_av.append(a)     # every game they offered has been played
            else:
                kept_av.append(a)
        else:
            if str(a.get("league_id") or "") in dead:
                dropped_av.append(a)        # the season they offered to sub in is over
                continue
            try:
                created = datetime.fromisoformat(a["created_ts"])
            except (ValueError, KeyError):
                kept_av.append(a)
                continue
            (dropped_av if created < acutoff else kept_av).append(a)
    state["availability"] = kept_av

    # `games` lists games pruned from entries that SURVIVED — callers must treat a
    # non-empty value as a change worth saving, or the prune is lost on restart.
    return {"requests": dropped_reqs, "availability": dropped_av, "games": dropped_games}


# ── History: who actually subbed ────────────────────────────────────────────
# The board is today-forward and forgets a game the moment it is over, so none of
# the above can say who has subbed the most. These three keys can.
#
# What removes them: nothing, on purpose. They are the record, the same way
# practice attendance is. One short row per sub per game and one date per slot
# per week is a few kilobytes a season. The one exception is `league_slots`,
# which is a lookup rather than a record and is trimmed to the leagues something
# still refers to (see note_leagues).
#
# A SLOT is the site's league category ("thurs", "friday-tgif"): the thing that
# stays the same when Thursday Fall ends and Thursday Winter starts under a new
# league id. Totals and streaks are kept per slot, never per league, so a new
# season carries on from the last one instead of starting everyone at zero.
#
# Two separate measures come out of this, and neither is derived from the other:
#   totals   — games subbed, a plain count (sub_totals / top_subs)
#   streaks  — consecutive weeks subbed (streaks)

# How many games in a slot before someone can be called its top sub. Below this
# the first person to sub after the records start would hold the title at one.
DEFAULT_TOP_MIN = 3


def request_slot(state: dict, req: dict) -> str:
    """The slot this request's league belongs to, or "" when we have never been
    told (a league seen only while the site was unreadable)."""
    meta = state.get("league_slots", {}).get(str(req.get("league_id") or "")) or {}
    return meta.get("slot", "")


def record_played(state: dict, req: dict) -> int:
    """Write one history row per sub on a request whose game has been played.
    Returns how many rows were added.

    Only `filled` counts: a pending invite never said yes. An auto-assigned super
    sub who never tapped confirm DOES count. They were the name on the spot at
    game time, and people who simply turn up without tapping are far more common
    than no-shows nobody took off the board.

    Safe to call twice for the same request (rows are keyed on request + person),
    though expire() only ever sees a request once."""
    if req.get("kind", "sub") != "sub":
        return 0
    ts = (req.get("game_ts") or "").strip()
    try:
        datetime.fromisoformat(ts)
    except (ValueError, TypeError):
        return 0                     # no real date, so no week to count it in
    lid = str(req.get("league_id") or "")
    meta = state.get("league_slots", {}).get(lid) or {}
    rows = state.setdefault("history", [])
    seen = {(h.get("rid"), h.get("user_id")) for h in rows}
    added = 0
    for f in req.get("filled", []):
        if (req.get("id"), f.get("user_id")) in seen:
            continue
        rows.append({
            "rid": req.get("id"),
            "user_id": f.get("user_id"),
            "name": f.get("name", ""),
            "game_ts": ts,
            "league_id": lid,
            "league": req.get("league", ""),
            "team": req.get("team", ""),
            "slot": meta.get("slot", ""),
            "slot_name": meta.get("name", ""),
        })
        added += 1
    return added


def note_leagues(state: dict, slots: dict, played: Optional[dict] = None) -> bool:
    """Take in what the league list currently says. Returns True if anything
    changed (the caller saves).

    `slots`   {league id: {"slot": str, "name": str}} for every league in the list
    `played`  {slot: [ISO dates]} of draws that have already happened

    Four small jobs, all idempotent:
      * remember each league's slot, so a request for it can be filed correctly
        when its game is played, even if the league has left the list by then;
      * fill in the slot on any history row written before we knew it;
      * add the played dates to each slot's calendar;
      * forget league ids that are neither in the list nor referred to by
        anything live.

    An EMPTY `slots` is a list we could not read, not a club with no leagues, so
    nothing is forgotten on the strength of it."""
    changed = False
    known = state.setdefault("league_slots", {})
    for lid, meta in (slots or {}).items():
        lid = str(lid)
        slot = (meta.get("slot") or "").strip()
        if not slot:
            continue
        entry = {"slot": slot, "name": (meta.get("name") or "").strip()}
        if known.get(lid) != entry:
            known[lid] = entry
            changed = True

    for h in state.setdefault("history", []):
        if h.get("slot"):
            continue
        meta = known.get(str(h.get("league_id") or ""))
        if meta:
            h["slot"], h["slot_name"] = meta["slot"], meta["name"]
            changed = True

    calendar = state.setdefault("played", {})
    for slot, dates in (played or {}).items():
        if not slot:
            continue
        have = set(calendar.get(slot, []))
        new = {d for d in dates if _as_date(d) is not None} - have
        if new:
            calendar[slot] = sorted(have | new)
            changed = True

    if slots:
        live = {str(x.get("league_id") or "")
                for key in ("requests", "availability", "standing")
                for x in state.get(key, [])}
        keep = {str(k) for k in slots} | live
        for lid in [k for k in known if k not in keep]:
            del known[lid]
            changed = True
    return changed


def _as_date(text) -> Optional[date]:
    try:
        return datetime.fromisoformat(str(text)).date()
    except (ValueError, TypeError):
        return None


def _week(d: date) -> date:
    """The Monday of d's week. Weeks are Monday to Sunday, as practice streaks
    count them, so a Sunday league sits at the END of its week."""
    return d - timedelta(days=d.weekday())


def _rows(state: dict, slot: Optional[str]) -> list[dict]:
    """History rows for one slot, or every row when slot is None (all leagues)."""
    rows = state.get("history", [])
    return rows if slot is None else [h for h in rows if h.get("slot") == slot]


def _latest_names(state: dict) -> dict:
    """{user id: the name on their most recent row}. People rename themselves;
    the board should call them what they are called now."""
    names: dict = {}
    for h in sorted(state.get("history", []), key=lambda h: h.get("game_ts", "")):
        if h.get("name"):
            names[h.get("user_id")] = h["name"]
    return names


def slots_with_history(state: dict) -> list[str]:
    """Every slot someone has subbed in, in week order (Sunday first, then by
    start time), so the records read the way the league pickers do."""
    last: dict = {}
    for h in state.get("history", []):
        slot = h.get("slot")
        if slot and h.get("game_ts", "") >= last.get(slot, ""):
            last[slot] = h.get("game_ts", "")

    def key(slot):
        try:
            dt = datetime.fromisoformat(last[slot])
        except (ValueError, TypeError):
            return (7, 0, slot)
        return ((dt.weekday() + 1) % 7, dt.hour * 60 + dt.minute, slot)

    return sorted(last, key=key)


def slot_name(state: dict, slot: str) -> str:
    """What to call a slot: the league name on its most recent game, which is how
    the current season spells it. Falls back to the raw slot."""
    best_ts, name = "", ""
    for h in state.get("history", []):
        if h.get("slot") == slot and h.get("slot_name") and h.get("game_ts", "") >= best_ts:
            best_ts, name = h.get("game_ts", ""), h["slot_name"]
    return name or slot


def sub_totals(state: dict, slot: Optional[str] = None) -> list[dict]:
    """Games subbed, most first: [{user_id, name, games}]. A plain count of
    history rows. It owes nothing to streaks: ten games scattered over two years
    and ten in a row are the same ten."""
    counts: dict = {}
    for h in _rows(state, slot):
        counts[h.get("user_id")] = counts.get(h.get("user_id"), 0) + 1
    names = _latest_names(state)
    out = [{"user_id": uid, "name": names.get(uid, ""), "games": n}
           for uid, n in counts.items()]
    out.sort(key=lambda r: (-r["games"], (r["name"] or "").casefold()))
    return out


def top_subs(state: dict, min_games: int = DEFAULT_TOP_MIN) -> dict:
    """{slot: frozenset of user ids} for whoever has subbed the most games in each
    slot, all time. A tie shares it. A slot whose leader has fewer than `min_games`
    has no top sub yet and is left out."""
    out = {}
    for slot in slots_with_history(state):
        totals = sub_totals(state, slot)
        if not totals or totals[0]["games"] < max(1, int(min_games)):
            continue
        best = totals[0]["games"]
        out[slot] = frozenset(r["user_id"] for r in totals if r["games"] == best)
    return out


def played_weeks(state: dict, today: date, slot: Optional[str] = None) -> list[date]:
    """The weeks (as Mondays) this slot played, oldest first; every slot's when
    slot is None.

    A draw only counts once its DAY is over. Requests for a game are pruned at
    some point on the day it is played, so until midnight the calendar and the
    history can disagree about tonight; from the next day they cannot. Any week
    someone subbed in is a played week by definition, calendar or no calendar."""
    calendar = state.get("played", {})
    dates: list = []
    for s, ds in calendar.items():
        if slot is None or s == slot:
            dates.extend(ds)
    weeks = {_week(d) for d in map(_as_date, dates) if d is not None and d < today}
    weeks |= {_week(d) for d in (_as_date(h.get("game_ts")) for h in _rows(state, slot))
              if d is not None}
    return sorted(weeks)


def streaks(state: dict, now: datetime, slot: Optional[str] = None) -> list[dict]:
    """Everyone's streak in a slot (or across all leagues when slot is None):
    [{user_id, name, current, best}], unsorted.

    A streak is a run of consecutive PLAYED weeks in which the person subbed at
    least once. A week the slot had no draw is not in the list at all, so a break
    between seasons or a dark week neither adds to a run nor ends it. A week it
    did play and they did not sub ends it. Two games in one week are one week.

      best     the longest run anywhere in their history. Records stand.
      current  the run still going: the one that reaches the latest played week.
               Zero once a played week has gone by without them."""
    weeks = played_weeks(state, now.date(), slot)
    mine: dict = {}
    for h in _rows(state, slot):
        d = _as_date(h.get("game_ts"))
        if d is not None:
            mine.setdefault(h.get("user_id"), set()).add(_week(d))
    names = _latest_names(state)
    out = []
    for uid, subbed in mine.items():
        best = run = 0
        for w in weeks:
            run = run + 1 if w in subbed else 0
            best = max(best, run)
        out.append({"user_id": uid, "name": names.get(uid, ""), "current": run, "best": best})
    return out


def streak_board(state: dict, now: datetime, key: str, slot: Optional[str] = None,
                 *, at_least: int = 2) -> list[dict]:
    """streaks() as a leaderboard on `key` ("current" or "best"), longest first.
    One week is not a streak, so the default floor is two."""
    rows = [r for r in streaks(state, now, slot) if r[key] >= at_least]
    rows.sort(key=lambda r: (-r[key], (r["name"] or "").casefold()))
    return rows
