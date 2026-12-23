"""Unit tests for the /sheets window and its 📅 More dates button.

Run:  python3 test_more.py

Covers where a report stops (whole days, and a stated last date), what happens when
the list outgrows one Discord message, and the button press itself with a stub
interaction. NOT a substitute for a live smoke test.
"""
import asyncio
import os
import tempfile
from datetime import datetime, timedelta, timezone

import discord

# bot.py calls bot.run() at import time; neuter it so we can import the module.
discord.Client.run = lambda self, *a, **k: None
os.environ.setdefault("DISCORD_TOKEN", "test-token")

import bot as botmod
import block_store as bs
import club_time
import instructors
import practice_store as ps

FAILS = []


def check(name, got, want):
    if got != want:
        FAILS.append(f"{name}\n   got:  {got!r}\n   want: {want!r}")


NOW = datetime(2026, 9, 15, 14, 0)          # a Tuesday, 2pm
ANN = type("U", (), {"id": 101, "display_name": "Ann Lee"})()
fetched = []
SESSIONS: list = []


def slot(days, hour=20, title="Open Ice"):
    start = (NOW + timedelta(days=days)).replace(hour=hour)
    return {"start": start, "end": start + timedelta(hours=2), "type": "Practice",
            "title": title, "sheets_used": 0}


async def fake_fetch(weeks):
    fetched.append(weeks)
    end = botmod.fetch_end(weeks)
    return [s for s in SESSIONS if s["start"] < end]


async def fail_fetch(weeks):
    raise botmod.SheetsError("calendar is down")


real_fetch = botmod.fetch_sessions
real_events = botmod.fetch_events_in_range
tmp = tempfile.TemporaryDirectory()
botmod.now_club = lambda: NOW
botmod.PRACTICE_STORE_PATH = os.path.join(tmp.name, "practice.json")
botmod.BLOCK_STORE_PATH = os.path.join(tmp.name, "blocks.json")


def reset(sessions, fetch=fake_fetch):
    SESSIONS[:] = sessions
    fetched.clear()
    botmod._sessions_cache.clear()
    botmod._practice_state = ps.empty_state()
    botmod._block_state = bs.empty_state()
    botmod.fetch_sessions = fetch


def report(weeks):
    async def go():     # discord.ui.View wants a running loop
        return await botmod.build_sheets_payload(weeks, ANN)
    embed, view = asyncio.run(go())
    ids = [c.item.custom_id if hasattr(c, "item") else c.custom_id for c in view.children]
    return embed.description, ids


def joins(ids):
    return [i.split(":")[2] for i in ids if i.startswith("sheet:join:")]


def key(s):
    return s["start"].strftime("%Y%m%dT%H%M")


# ── 1. Where the report stops ────────────────────────────────────────────────
check("window/runs to the end of the last day", botmod.report_end(1), datetime(2026, 9, 23))
same_day_next_week, day_after = slot(7), slot(8)
reset([slot(0), same_day_next_week, day_after])
text, ids = report(1)
check("window/an evening slot on the last day is in", key(same_day_next_week) in joins(ids), True)
check("window/the day after isn't", key(day_after) in joins(ids), False)
check("window/the last date is stated", "through **Tue Sep 22**" in text, True)
check("window/…with what to do about it", "**More dates**" in text, True)
text, ids = report(2)
check("window/another week brings the next date in", key(day_after) in joins(ids), True)
check("window/…and restates the last date", "through **Tue Sep 29**" in text, True)

# A list cached before midnight still covers the extra date a report gains after it.
reset([slot(8)])
report(1)
botmod.now_club = lambda: NOW + timedelta(hours=11)
text, ids = report(1)
check("window/cached list reaches the new last date", joins(ids), [key(slot(8))])
check("window/…without a refetch", fetched, [1])
botmod.now_club = lambda: NOW

# ── 2. The empty report ──────────────────────────────────────────────────────
reset([])
text, ids = report(1)
check("empty/still offers every control", ids,
      ["sheet:more:1", "sheet:unlist:1", "sheet:block:1"])
check("empty/says how far it looked", "through **Tue Sep 22**" in text, True)

# ── 3. Outgrowing one message ────────────────────────────────────────────────
many = [slot(d, h) for d in range(28) for h in (9, 20)][1:]    # 14 or so a week
reset(many)
seen, prev = set(), []
for w in range(1, 5):
    text, ids = report(w)
    got = joins(ids)
    window = [key(s) for s in many if s["start"] < botmod.report_end(w)]
    check(f"long/{w}: ends on the newest slot", got[-1:], window[-1:])
    check(f"long/{w}: one unbroken run", got, window[-len(got):])
    check(f"long/{w}: within Discord's caps", len(ids) <= 25 and len(text) <= 4096, True)
    dropped = len(window) - len(got)
    check(f"long/{w}: says how many it dropped",
          f"{dropped} earlier slot" in text, dropped > 0)
    seen |= set(got)
    prev = got
check("long/pressing through showed every slot", seen, {key(s) for s in many})
check("long/typing weeks:4 opens on the soonest ice",
      asyncio.run(botmod.opening_weeks(4, ANN)), 1)
reset([slot(d) for d in range(0, 28, 3)])
check("long/…but a list that fits opens as asked",
      asyncio.run(botmod.opening_weeks(4, ANN)), 4)

# Long titles run out of characters before buttons.
reset([slot(d, title="x" * 400) for d in range(14)])
text, ids = report(2)
check("long/the character cap holds", len(text) <= 4096, True)
check("long/…and still ends on the newest", joins(ids)[-1:], [key(slot(13))])

# One week too big for a message keeps the soonest slots and admits to the rest.
reset([slot(d, h) for d in range(1, 7) for h in (8, 11, 14, 17, 20)])
text, ids = report(1)
check("long/one week keeps the soonest", joins(ids)[:1], [key(slot(1, 8))])
check("long/…and counts what's missing", "10 more slots" in text, True)

# ── 4. The button ────────────────────────────────────────────────────────────
last = botmod.MAX_REPORT_WEEKS
reset([slot(1)])
text, ids = report(last)
check("button/gone at the furthest window", f"sheet:more:{last}" in ids, False)
check("button/…and the text stops offering it", "More dates" in text, False)
check("button/registered to survive a restart",
      "        MoreDatesButton,\n" in open("bot.py", encoding="utf-8").read(), True)


class Message:
    """Just enough message for View.from_message: one live button."""
    def __init__(self):
        btn = discord.components.Button({"type": 2, "style": 1, "label": "x",
                                         "custom_id": "sheet:more:1"})
        row = discord.components.ActionRow({"type": 1, "components": []})
        row.children = [btn]
        self.components = [row]


class Press:
    def __init__(self):
        self.user, self.message = ANN, Message()
        self.acks, self.edits, self.sent = [], [], []
        outer = self

        class Response:
            async def edit_message(self, **k):
                outer.acks.append([c.disabled for c in k["view"].children])

        class Followup:
            async def send(self, text, **k):
                outer.sent.append((text, k.get("ephemeral")))
        self.response, self.followup = Response(), Followup()

    async def edit_original_response(self, **k):
        self.edits.append(k)


def press(custom_id):
    async def go():
        m = botmod.MoreDatesButton.__discord_ui_compiled_template__.fullmatch(custom_id)
        if m is None:
            FAILS.append(f"press/template doesn't match {custom_id}")
            return None
        it = Press()
        await (await botmod.MoreDatesButton.from_custom_id(it, None, m)).callback(it)
        return it
    return asyncio.run(go())


reset([slot(1), slot(10)])
it = press("sheet:more:1")
if it is not None:
    check("press/greys the report out at once", it.acks, [[True]])
    check("press/edits in place, once", len(it.edits), 1)
    check("press/…with the next week in it",
          "Sep 25" in it.edits[0]["embed"].description if it.edits else None, True)
    check("press/fetches the longer window", fetched, [2])

reset([], fetch=fail_fetch)
it = press("sheet:more:1")
if it is not None:
    check("press/a failed fetch says so privately", it.sent, [("calendar is down", True)])
    check("press/…and gives the live buttons back",
          [[c.disabled for c in e["view"].children] for e in it.edits], [[False]])

# ── 5. Practice blocks past the first calendar page ──────────────────────────
calls, starts = [], []


async def fake_events(start, end, category=None):
    calls.append(category)
    starts.append(start)
    return [{"start_date": (NOW + timedelta(days=d)).isoformat()} for d in (1, 8, 9)]

botmod.fetch_events_in_range = fake_events
got = asyncio.run(botmod.fetch_practices_within(1))
check("fetch/practices go through the paged reader", calls, [botmod.PRACTICE_SLUG])
check("fetch/…trimmed to the window plus its spare day", len(got), 2)
check("fetch/asks from today's midnight, not from now", starts, [datetime(2026, 9, 15)])

# A week with no practice blocks still lists whatever other ice there is.
async def no_practices(weeks):
    return []


async def one_league(practices, start, end, gf):
    return [slot(1)]


class NoGF:
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False


saved = botmod.fetch_practices_within, botmod.collect_sessions, botmod.GFClient
botmod.fetch_practices_within, botmod.collect_sessions, botmod.GFClient = (
    no_practices, one_league, NoGF)
check("fetch/no practice blocks doesn't mean no ice",
      len(asyncio.run(real_fetch(1))), 1)
botmod.fetch_practices_within, botmod.collect_sessions, botmod.GFClient = saved
botmod.fetch_events_in_range, botmod.fetch_sessions = real_events, real_fetch

# ── 6. The club clock ────────────────────────────────────────────────────────


class Frozen(datetime):
    at = None

    @classmethod
    def now(cls, tz=None):
        return cls.at.astimezone(tz)


club_time.datetime = Frozen
for name, utc, want in (
        ("summer is UTC-5", datetime(2026, 7, 1, 17), datetime(2026, 7, 1, 12)),
        ("winter is UTC-6", datetime(2026, 12, 22, 18), datetime(2026, 12, 22, 12)),
        ("a winter evening is still today", datetime(2026, 12, 23, 5, 30),
         datetime(2026, 12, 22, 23, 30)),
        ("before the fall change", datetime(2026, 11, 1, 6), datetime(2026, 11, 1, 1)),
        ("after the fall change", datetime(2026, 11, 1, 8), datetime(2026, 11, 1, 2))):
    Frozen.at = utc.replace(tzinfo=timezone.utc)
    check(f"clock/{name}", club_time.now(), want)
    check(f"clock/{name}: today", club_time.today(), want.date())


# The scheduled instructor post keeps its wall-clock time all year.
def fires(utc):
    ran = []

    async def check_():
        ran.append(1)
    Frozen.at = utc.replace(tzinfo=timezone.utc)
    cog = type("Cog", (), {"_last_fired": None, "check": staticmethod(check_)})()
    asyncio.run(instructors.Instructors.check_loop.coro(cog))
    return bool(ran)


instructors.CHECK_TIMES = "08:00"
check("schedule/8:00 in summer", fires(datetime(2026, 7, 1, 13)), True)
check("schedule/8:00 in winter", fires(datetime(2026, 12, 22, 14)), True)
check("schedule/…not 7:00", fires(datetime(2026, 12, 22, 13)), False)
club_time.datetime = datetime
# Both change days, in the middle of a window: the bounds stay on midnight.
for change in (datetime(2026, 11, 1), datetime(2027, 3, 14)):
    check(f"clock/a window across {change:%b %-d} ends on midnight",
          botmod.report_end(1, change - timedelta(days=3, hours=-20)),
          change + timedelta(days=5))

if FAILS:
    print(f"❌  {len(FAILS)} failure(s):\n")
    print("\n".join(f" - {f}" for f in FAILS))
    raise SystemExit(1)
print("✅  all more-dates checks passed")
