# Curling Club Discord Bot

A Discord bot that helps a curling club coordinate ice time. It has four
features:

- **Practice ice (`/sheets`)** — reports how many sheets are free during upcoming
  practice ice, read live from the club's WordPress site (The Events Calendar,
  Gravity Forms registrations, and the public league pages).
- **Practice sign-ups** — an open pool to say "I want to practice this slot," with
  a shared, auto-updating board so members can rally when someone's going.
- **Subs board (`/subs`)** — "I need a sub" / "I can sub" coordination tied to real
  league teams and game dates (the team is optional — you can post before teams
  are set), with spot-filling, DM confirmations, and notifications.
- **Instructor board (`/instructors`)** — posts which upcoming Learn-to-Curls and
  events are short of instructors, read from a Google Sheet. Optional:
  unconfigured, it never loads and nothing else changes.

Everything is configured for a single site via environment variables — the
target domain, club name, and sheet count are not hardcoded. The number of sheets
is set with `NUM_SHEETS` (default 4), since facilities differ.

## Practice ice — what it shows

`/sheets [weeks]` lists practice-ice opportunities in time order, each as
**time · type · sheets free · date**. The reply is **private** (ephemeral — only
you see it), so checking it doesn't post in the channel. Practice ice comes from
four source types:

- **Practice blocks** — designated open-ice sessions on the calendar.
- **Learn-to-Curls** — sheet usage from registration headcount (`ceil(people / 8)`).
- **Private events** — sheet usage derived from the booking fee.
- **Leagues** — team count and draw schedule parsed from the public league pages.

...and one thing that only ever *removes* ice: **blocks** (below).

Free sheets during any session = `NUM_SHEETS` − sheets used by every overlapping
session, so concurrent bookings stack correctly. Sessions with no available data
are flagged rather than guessed. `NUM_SHEETS` (default 4) is configurable since
facilities differ.

`weeks` (1–4, default 1) is how far ahead the report starts out looking, through
the end of the last day. The report always names the last date it covers, and
**📅 More dates…** extends it another week per press, up to eight. One message holds
about 20 slots, so past that the earliest ones make room for the new week and the
report says how many it dropped; `/sheets` starts again from today.

**Practice sign-up pool.** Each opportunity has a sign-up button. Tap it to say
"I want to practice this slot"; tap again to drop off. There's no cap — it's an
open pool, so the report just shows free sheets and how many people have signed
up, and members sort out sheets themselves. Sign-ups are shared (everyone sees
the counts) even though each `/sheets` view is private; they age out a few hours
after the slot's start time.

Because people often show up when someone else is going, a shared **practice
board** is kept current in the channel: it's posted/pinned the first time someone
signs up (in whatever channel they used `/sheets`) and edited silently on every
join or leave. When someone *newly joins* a slot, the bot also posts a short
ping so others get notified and can join in.

**Taking a practice back.** Plans change after the sign-up, and usually after the
slot has already started — by which point the per-slot buttons no longer reach it
and the practice is counted toward the member's streak. The **🙅 Not coming**
button on every report opens a private list of their own practices from this week
and all of last week (back to that week's Sunday): pick a date, confirm, and it's
removed. Dropping a slot that hasn't happened yet republishes the board, so the
rest of the club sees the change; correcting one that's already past just fixes
the streak table quietly. A week only comes off a streak when it was that
member's last practice that week.

Weeks credited before the bot kept the dates behind a streak have no date to take
back. `load()` stands a keyless placeholder behind every such week, and the menu
offers it as the week itself ("Week of Sep 14 — date not recorded"), judged on the
week's Monday since there's no date to place inside it. Without this, a week
credited by an earlier build was stuck on a member's streak permanently — the
first thing that happened when this shipped.

### Blocking sheets (ice booked off the calendar)

Sometimes ice gets reserved outside every system the bot can see — someone
schedules a Learn-to-Curl by hand, or a group books sheets at the rink directly.
Money changes hands, but nothing lands on the club calendar or in Gravity Forms,
so `/sheets` keeps advertising ice that's already taken.

The **🚫 Block sheets** button on every `/sheets` report is the manual patch.
Pick the slot the ice is coming out of (or **Other date/time…** for ice that
isn't listed at all), choose how many sheets, and say what it's for. From then
on every report subtracts those sheets and shows a line naming who blocked them:

```
🟡  Sun Aug 23 · 1:30 PM · Practice · 1 sheet free
    Sunday Practice
    🚫 2 sheets blocked by Dana — Learn-to-Curl (1:30–3:00 PM)
```

Notes on how it behaves:

- **Anyone in the server can block or release.** There's no permission gate — at
  a club, whoever's at the rink is usually the one who knows. Every block and
  release is announced in the channel with the member's name, and the block
  carries that name on the report, so the accountability is social rather than
  technical.
- **Blocks apply immediately.** They're stored locally and folded into the
  arithmetic on each render, so they don't wait out the six-hour `/sheets` cache.
- **They expire on their own** once the ice is past (`BLOCK_GRACE_HOURS`), and can
  be released early from the same 🚫 menu — pick the block from "…or release a
  block", then confirm with **♻️ Release it**. The pick and the release are two
  taps because a release puts sheets back on everyone's report and announces it in
  the channel; a dropdown that did that on touch had no undo.
- **A block that takes a slot to zero pings anyone signed up to practice then**,
  since their plans just changed.
- A block never gets a row of its own; it only reduces the free count on the rows
  it overlaps. Its window shows on the note when it covers only part of a slot.

State lives in `BLOCK_STORE_PATH` (default `sheet_blocks.json`).

## Subs board

The subs board coordinates "I need a sub" / "I can sub" through buttons. Two
commands:

- **`/subs`** opens your **private** copy of the board (ephemeral — only you see
  it, nothing is posted to the channel). Use it to check what's open and act.
- **`/subsboard`** posts the **shared** board to the channel and pins it
  (restricted to members who can manage messages). Run it once per channel.

Both show the same board; every action (taking a spot, posting a request,
inviting a sub) updates the shared pinned board, and acting from your private
board refreshes it in place. The buttons:

- **➕ Need a sub** walks you through league → your team → which game → how many
  spots. Leagues, teams, and games are pulled live from the club's league pages
  (the same source as `/sheets`), so you pick from real data instead of typing
  it. **The date is never optional** — when you need a sub is the point of the
  request. **The team is required too, unless the league has no teams posted yet.**
  Chairs often don't draft until a day or two before the first draw and people line
  up week-1 subs before that, so a request for a league with an empty team list can
  still go up as "*<name>* needs a sub" — but the moment that league lists teams,
  "no team" disappears from the picker. A teamless record can't be matched against
  anything: the duplicate guard has nothing to compare, so the same spot posted twice
  reads as two different asks and two subs turn up. Requests posted before the teams
  went up are chased down by DM (see **Super subs** below).
  Leagues are shown by name and run dates ("Thursday League 8/6 – 8/27") rather
  than the admin's "Summer 2026 League 3", and are listed by night of the week
  (Sunday → Saturday) then by start date, so the leagues on one night sit
  together (finished seasons drop off the list). A league that hasn't started
  yet shows "from 9/6", read out of its title's "Begins …" tail.
  When a league's schedule isn't posted, the game picker projects its upcoming
  **league nights** — weekly, on its own night, from that same start date — so
  there's always a real date to attach a request to. A posted schedule always
  wins; projected nights are marked "not on the schedule yet". The start time
  for those comes from the league page's Details prose ("...from 7pm to 9:15pm"),
  since there are no draws to read it off. If the page states no time either, the
  option reads "Sun Sep 6 · time TBC" rather than guessing one: the date is what
  matters, and a neighbouring league's time would be wrong (Sunday morning is
  9am, Sunday night isn't).

  **Several dates at once.** Tick more than one date in the picker and each one is
  posted as its own request; the button reads **Post 4 dates**. A date that already
  has an open request is left alone rather than double-booked.
  **This is a bulk input convenience, not a standing arrangement.** Underneath it's
  just N ordinary requests sharing a tag: each date keeps its own status, roster,
  lock and expiry, so the moment someone can't make week 3, that date simply reopens
  as an ordinary sub opportunity and the others carry on untouched. There is
  deliberately no "cancel them all" — dates are dropped one at a time, on purpose.
  So the board lists **dates**, one one-tap button each. Bulk lives where the bulk
  decision is actually made: the posting form, the alert for a fresh post, and
  **Fill for someone**.

  **Need more subs than you asked for?** Run **Need a sub** again for the same
  league, team and night. Instead of refusing it as a duplicate, the flow switches
  to editing that request: pick the new **total** and press **Update spots**. The
  sub you already found keeps their place, the board and the alert update, and the
  room is re-pinged about the spots that just opened. Anyone can raise the count
  (the team lost the players, not the person who happened to post); only whoever
  posted it can lower it, and never below the people already on it.
- One **🙋 button per open night** appears below the verbs, matching the board text
  line for line. One tap takes the spot; the requester is notified of every change.
- **Nobody is tagged twice for the same burst.** An alert @-mentions the people who
  could cover it, and nine separate postings used to mean nine pings each. Within
  `SUBS_MENTION_WINDOW` (default 180s) each person is @-mentioned on the first alert
  only; on the rest they're named in plain text as "tagged a moment ago", so the alert
  still reads correctly and their phone stays quiet.
- **📋 Show all** appears whenever there are games the board isn't listing. The board
  shows only the next **`SUBS_BOARD_DAYS`** (default 14) days — a Discord embed can't
  scroll, and a 16-night league season would bury the games people can still act on.
  Everything past the horizon condenses to one line that says how many games there
  are, how far out they run, and **how many still need a sub**, so a far-off unfilled
  game can't go unnoticed. Show all sends the whole board privately, buttons and all —
  nothing is ever hidden, only moved out of the channel's way.
- The **🆘 Sub needed** alert that goes up when a request is posted (and again ~24h
  before an unfilled game) carries the buttons for that ask. One date: **I'll take
  it**. Several: **Take 4 dates** or **I'll take some…**, which opens a picker with
  every open date ticked. Either way it also carries **➕ Fill for someone**,
  pre-aimed at that posting — since posting no longer asks who's covering the dates,
  this is where "Ben's got Tuesdays" gets recorded, one tap from the ask.
- **🙋 I can sub** lets you pick a league and the upcoming games you can cover
  (or none, for "any game"), listing you on the board's available-subs section.
- **➕ Fill for someone** records that a member is covering a spot (they told you
  offline). Pick the game, then — for a multi-date posting — untick any dates they
  can't make, then the person, then press the green **Mark <name> in** button.
  Choosing a name does *nothing* on its own: every form in this cog ends on an
  explicit button, because a mis-tap here would put the wrong person on someone
  else's game with no undo short of ➖ Remove.
- **➖ Remove** is the one place things come off the board: take a sub off a game,
  cancel a request you opened, or clear your own availability. All three ask before
  they act — nothing in this cog is destroyed by touching a dropdown.
  Members with **Manage Server** can cancel *any* request there, so a spot whose
  owner can't clear it doesn't sit on the board until its date. Cancelling tells
  every sub on the request, and the owner too when someone else cancelled it.
- **When the league page changes under a request** — its team renamed or gone,
  its date dropped from the schedule, the team now on bye that week — the bot never
  deletes it. Every housekeeping pass compares what's posted with the league page;
  a mismatch flags the spot on the board (⚠️) and DMs the requester once, with
  buttons to re-pick the team or cancel, plus a heads-up to any sub already on it.
  A super sub whose team has vanished is told too, since auto-assignment silently
  stops matching. A moved start time on the same date is simply applied, and
  everyone on the request hears about it. A league page that couldn't be read, a
  standings table that didn't fully parse, or every team name changing at once is
  treated as no news.
- **🛠 Manage** (requester only) lets you add/remove a member directly, **invite
  an available sub** (they get a DM to confirm), or close a request early.

When inviting an available sub, they receive a DM with **Confirm / Can't**
buttons; the spot is held as **pending** (shown on the board) until they accept,
then it flips to filled. Either way the requester is notified.

Game pickers show **all upcoming games** for the chosen league. A request
**auto-expires** a few hours after its game starts (`SUBS_GRACE_HOURS`, default
3); a night whose start time is still TBC is treated as ending with that day, so
it survives the whole day it's needed. Availability tied to specific games
expires once those games pass — all checked every 15 minutes and on startup.
(Requests can no longer be posted without a date. Any made while that was briefly
allowed still show under a **Date TBD** heading and age out after
`SUBS_UNDATED_DAYS`.)

A game's timestamp is written **once**, when it's posted, so a date picked while
the start time was still unknown stays parked at "time TBC" — refreshing the
league cache feeds the *picker* and can't reach what's already on the board. The
same housekeeping pass **re-times** those entries once the league page states a
time: same date, real clock time, alert pages redrawn. Nobody is notified — it's
the club's own league night, and the people involved know when they play; only
the board was out of date.

An entry with **no date of its own** — an "available any time" offer, a Date TBD
request — has no game to expire against, so it also ends when its **league's
season** does, rather than waiting out its posting age. Without that, an offer
made in a league's last week stayed on the board a fortnight after the league had
finished. Only leagues positively read as over count: a league page the bot
couldn't fetch is never treated as finished.

Notifications try a DM first and fall back to an @-mention in the board channel
if the member has DMs closed.

State is kept in a small JSON file (`SUBS_STORE_PATH`, default `subs_store.json`)
and the buttons survive bot restarts. The board is generic by design (each
request has a `kind` field), so the same machinery can later back pickup games,
team-building, etc.

### Sub records (`/subs stats:True`)

The board is today-forward and forgets a game the moment it is over, so the bot
keeps a separate record: one row per person per game they subbed, written in the
same pass that prunes the played request. `/subs stats:True` posts it to the
channel (an embed of plain names, so nobody is pinged):

```
Thursday League
👑  4 games · Ann Adams
🥈  2 games · Bo Brooks
🥉  1 game · Cara Cole
🔥  2 wks running · Bo Brooks
📈  longest run 3 wks · Ann Adams
```

...one block per league slot, then the same three boards across all leagues.

- **Per slot, not per league.** A slot is the site's league category, which is
  what this season's Thursday league shares with last season's. A new league in
  the same category carries everyone's totals and streaks on.
- **Games and streaks are separate measures.** Games is a plain count of games
  subbed and never depends on a streak: ten scattered over two years and ten in a
  row are the same ten. A streak is consecutive weeks subbed.
- **A week the league is off doesn't break a streak.** The bot logs the dates
  each slot actually had a draw (from the league pages), and a streak runs over
  those weeks only. A week the slot played and you didn't sub ends it; a break
  between seasons doesn't. Two games in one week are one week.
- **What counts as a game:** being on a spot when a dated game is played. A
  pending invite, a cancelled request and an undated request that ages out do
  not. An auto-assigned super sub counts whether or not they tapped confirm.
- **👑 on the board.** Whoever has subbed the most games in a slot, all time,
  wears a crown next to their name whenever they are on a spot in that slot.
  Ties share it, and nobody has it below `SUBS_TOP_MIN` games (default 3).

Records start with the first game played after this is deployed; there is no
history before that to read. They live in the subs store alongside the board
state (`history`, `played`, `league_slots`) and, unlike the board, are never
expired.

### Super subs (auto-assignment)

**`/supersub`** shows who the club's super subs are and lets you set one up: pick the
league, what they cover, and the person. From then on, when a covered team posts a sub
request, the super sub is **put on the spot as the request is made** and the room is
never asked — no alert goes up at all for a date they cover.

**Two reaches.** *Any team — the whole league* is the usual one: they sign up for the
league and **the first team to need someone gets them**. Nobody plays two games at
once, so a second team asking for that same draw falls through to the room as an
ordinary request. *One team* narrows it to a single side, and that team's own super sub
is offered before the league's.

- An arrangement is bound to a **league and a team**, never to a weekday. Whoever
  sets it up picks both from the same pickers everyone else uses, so nothing has to
  guess what "the Thursday league" means — and binding it to a league dates it for
  free: a Fall-league arrangement can't touch a Summer game, and it stops mattering
  when that league's last draw plays out. Only leagues that have their teams posted
  can carry one.
- They're **told, not surprised**: the person gets a DM naming the team and the dates
  they've been put on, with **Confirm** and **I can't make some…** on it. Confirming
  doesn't change who's on the spot — they're already on it — it stops the chase.
  Dropping reopens exactly those dates, alerts the room, and is remembered per date,
  so nothing puts them back on that one. The arrangement itself stands.
- **One message per thing that happened.** Nine dates in one posting are one DM, not
  nine: news is held for `SUBS_NOTIFY_SETTLE` seconds (3) — just long enough for the
  action that triggered it to finish — and folded together, rebuilt from the board when
  it goes out. Nothing is delayed beyond that. (There is a `SUBS_NOTIFY_WINDOW` rate
  limit for flooding, **off by default**: at 180s it meant a super sub who had just
  been set up heard nothing about their first assignment for minutes.) Underneath they're still nine
  separate assignments, per the no-runs rule above; **Confirm** covers everything
  they're down for and names back exactly what it confirmed. A date assigned an hour
  later is genuinely new news and gets its own message.
  A message is **one message**, not several announcements stacked: making an
  arrangement often sweeps up dates that team already has open, so the arrangement and
  the dates are joined ("You're also down for…") rather than appended as a second ⭐
  paragraph about a different team.
- **A notice lost to a restart is retried, not forgotten.** Whether someone has been
  told lives in the store, so a bot restart inside the notify window doesn't swallow
  the message — it goes out on the next connect. (Without this an unannounced
  assignment sat silent and then turned up glued to an unrelated message hours later.)
- Until they confirm, the board shows them as **"(unconfirmed)"**, and if the game
  gets within `SUBS_ACK_HOURS` (default 48) with no answer, the bot says so once in
  the channel the request came from — one message per room naming every unconfirmed
  date in it, and no DM on top, because the @-mention is already the notification. This is the one case where the board can read as
  covered and not be, so it surfaces while there's still time to find someone else.
  The spot is never reopened by the chase — they're the sub until they say otherwise.
- A team can have **more than one** super sub. The first is the one who gets
  auto-assigned; the rest fill any extra spots, and are tagged ahead of everyone else
  on the alert if a date does reach the room. That's the whole of "priority".
- **One arrangement each per league** — the whole league, or one team, never several.
  Signing someone up for every team individually looks like the whole-league option but
  isn't: the two teams that both need someone for the same draw would each get them, on
  different sheets at the same time. A nine-team league is up to four of those a week.
  The picker says so and won't let you press the button; changing what someone covers
  means ending the first arrangement with **➖ Remove one**.
- **Never two games at once.** With a whole-league arrangement this comes up every time
  two of its teams need someone for the same draw — and it can also happen across two
  leagues sharing a time, or against a spot they took by hand. Auto-assignment checks
  and steps aside: the clashing date goes to the room like any other request, and
  everything else still goes to them. The alert for it **doesn't tag them either** —
  asking someone to cover a game they're already playing is worse than not asking. (A person can still choose to double-book
  themselves by tapping; this guard is only on the assignment nobody chose.)
- Setting one up mid-season sweeps up whatever that team already has open — and that
  arrangement notice and the dates it swept up arrive as **one** message. Ending an
  arrangement leaves the dates they're already on alone: someone is counting on those.

**Teams posted after the fact.** Once a league that had no teams gets them, anyone
with teamless requests still open on it gets a DM with a **Set my team** button:
pick the team, untick any dates that are a different one, press the button. Naming
the team closes the double-book hole, warns you if someone else already has a
request for that team on the same draw, and lets that team's super sub pick it up.

> Requires `discord.py >= 2.4` (persistent per-request buttons). For pinning,
> invite the bot with the **Manage Messages** permission; without it the board
> still works, just unpinned.

## Setup

1. Create a Discord application and bot (Developer Portal → New Application →
   Bot → copy the token). Under OAuth2 → URL Generator, select `bot` +
   `applications.commands` and the `Send Messages`, `Embed Links`, and
   `Manage Messages` permissions (the last is needed to pin the boards), then
   invite it.
2. Copy `.env.example` to `.env` and fill in the values (Discord token, site
   URL, club name, sheet count, Gravity Forms REST key/secret).
3. Run it. The bot syncs slash commands on startup (`/sheets`, `/subs`,
   `/subsboard`); set `DEV_GUILD_ID` to your server for instant command updates
   while testing (otherwise a global sync can take up to ~1h to appear).

### Docker (recommended)

```bash
docker compose up --build -d
```

### Plain Python

```bash
pip install -r requirements.txt
python bot.py
```

## Configuration

All configuration is via environment variables (see `.env.example`):

| Variable | Purpose |
|---|---|
| `DISCORD_TOKEN` | Discord bot token |
| `DEV_GUILD_ID` | Optional. Server ID for instant slash-command sync (dev). Unset = global sync (~1h). |
| `SITE_BASE_URL` | Target WordPress site, no trailing slash |
| `CLUB_NAME` | Name shown in the Discord embed |
| `NUM_SHEETS` | Number of sheets at the facility (default 4) |
| `PRACTICE_STORE_PATH` | Practice sign-up pool state file (default `practice_signups.json`) |
| `BLOCK_STORE_PATH` | Ad-hoc sheet-block state file (default `sheet_blocks.json`) |
| `BLOCK_GRACE_HOURS` | Hours after a block ends before it's swept (default 1) |
| `GF_CONSUMER_KEY` / `GF_CONSUMER_SECRET` | Gravity Forms REST API v2 credentials |
| `LEAGUE_CACHE_TTL` | League-page cache lifetime in seconds (default 21600 = 6h) |
| `CLUB_TIMEZONE` | Club time zone as an IANA name, e.g. `America/Chicago` (the default); daylight saving is handled |
| `SUBS_STORE_PATH` | Subs board state file (default `subs_store.json`) |
| `SUBS_GRACE_HOURS` | Hours after game start before a request expires (default 3) |
| `SUBS_UNDATED_DAYS` | Days a legacy request with no game date lasts before ageing out (default 14) |
| `SUBS_TOP_MIN` | Games subbed in a league slot before someone can wear its top-sub crown (default 3) |
| `PEOPLE_PER_SHEET` | Max people on one sheet of ice (default 8) |
| `INSTRUCTOR_CHANNEL_ID` | Channel the instructor board posts to. Unset = feature off |
| `SHEET_ID` | Google Sheet id for the instructor sheet |
| `CHECK_TIMES` | Club-local instructor-board checks (default `09:00,16:00`) |
| `URGENT_DAYS` | How close a short event has to be before it can turn red (default `14`) |
| `INSTRUCTORS_PER_SHEET` / `MIN_INSTRUCTORS_PER_SHEET` | Staffing target and floor (2 / 1) |
| `OK_INSTRUCTORS_PER_SHEET` | Average an event runs fine on; below it, and close, is red (default `1.5`) |

Sheet count is set via `NUM_SHEETS`. A few other site-specific constants live at
the top of `bot.py` — `PEOPLE_PER_SHEET`, `PRICE_PER_PERSON`,
the form IDs, and the practice category slug. Adjust to match your site.

## How data is sourced

- **Calendar & event details:** The Events Calendar REST API (`tribe/events/v1`).
- **LTC / private registrations:** Gravity Forms REST API v2. Credentials are
  passed as query parameters so they survive proxies that strip `Authorization`
  headers. LTC entries are matched by event date, summed across submissions.
- **Leagues:** league pages are fetched and parsed (standings → team count;
  schedule → upcoming draw day/time/sheets; Details prose → start time when no
  schedule is posted), then cached to `league_cache.json`.
  `refresh_leagues.py` force-refreshes the cache and is suitable for a cron job;
  `/curlbot refresh` does the same from Discord (see Caching).
- **Reserved facility ice:** the rink's public iCal feeds (`POND_ICS_URLS`,
  comma-separated). A rink may split its curling blocks across SEVERAL of the
  calendars its schedule page overlays, so this is a list, not a URL — one feed
  is rarely the whole picture.

### Watching the ice feeds

The feeds are the one source the club doesn't control, and they fail quietly:
the facility ends each weekly series at the season rollover (`UNTIL`) and
re-creates it — sometimes on a different calendar — so a day that still has ice
can vanish from `/sheets` with nothing logged and nothing broken.

`refresh_leagues.py` therefore also runs a coverage check: it expands every
configured feed over the recent past and the window ahead, and reports a weekday
that had reserved ice and now has none, a feed that won't load, and a
provisional "hold" being offered as free ice. Findings are posted to
`ALERT_CHANNEL_ID` (the bot needs View Channel + Send Messages there); unset,
they only print. A finding repeats at most every `ALERT_REPEAT_DAYS`, and one line is sent
when it clears — silence means healthy. `--no-alert` prints without messaging.

    python refresh_leagues.py --no-alert          # just show me the picture

## Caching

Every upstream source is cached, and refetched lazily on the first use after its
TTL (default 6h each):

| Source | Where it's kept | TTL setting |
|---|---|---|
| League pages | `league_cache.json` (survives restarts and deploys) | `LEAGUE_CACHE_TTL` |
| Calendar + Gravity Forms behind `/sheets` | memory | `SHEETS_CACHE_TTL` |
| Rink iCal feeds | memory | `POND_CACHE_TTL` |

A failed refetch keeps serving the last good copy. `refresh_leagues.py` refreshes
the league file nightly, but `/sheets` keeps its own copy of the league draws
until that copy expires.

**`/curlbot refresh`** (server managers only, hidden from everyone else by default)
refetches all three now, recomputes `/sheets`, and redraws the subs and practice
boards. It replies privately with one line per source, saying which ones
couldn't be reached and are still on their last copy. Use it after a schedule
change rather than restarting the bot. The instructor board isn't cached;
`/instructors` re-reads the sheet.

## Security & privacy

- **Secrets live only in `.env`** (the Discord token and Gravity Forms key/secret),
  which is gitignored. Nothing sensitive is committed; `.env.example` holds only
  placeholders. No club identity is baked into source — everything is env-driven.
- **Runtime data stays local and out of git:** `subs_store.json`,
  `practice_signups.json`, and `league_cache.json` (plus their `.tmp` siblings)
  are gitignored. These hold Discord display names and numeric IDs only.
- **Errors are never echoed raw to Discord.** Gravity Forms credentials ride in
  the request query string (to survive proxies that strip auth headers), so a
  failed request's default error would embed the URL — and the credentials.
  `gf_client` raises a sanitized error (status + path only) and commands log full
  detail server-side while showing a generic message. When adding new code, never
  interpolate a raw exception or request URL into a user-facing message.
- **Member-facing commands are private:** `/sheets` and `/subs` reply ephemerally
  (their `stats:True` and `show:True` flags post to the channel on purpose).
  The shared practice board and the subs board intentionally show display names so
  members can coordinate. DM confirm/decline actions are validated against the
  invited user's ID, so only the invitee can respond.

## Developer scripts

One-off exploration/diagnostic scripts (run via
`docker compose run --rm curlbot python <script>.py`):

- `discover_views.py` — list Gravity Forms and sample entries.
- `discover_leagues.py` — probe league data sources.
- `discover_league_pages.py` — validate league-page parsing.
- `discover_ltc.py` — diagnose an LTC's headcount and join key.

## Hosting

Any always-on machine works — a small VPS, a Raspberry Pi, or a free-tier cloud
service. Set the environment variables and run the bot.

## Instructor board

Optional. A coordinator keeps a Google Sheet of upcoming LTCs, private events and CPATH events with the
instructors signed up for each, then chases people by email when an event is
short. This posts the same ask into a Discord channel instead.

- **The sheet is the only source of truth.** No database, no state file, nothing
  to back up. Every check re-reads it.
- **The board in the channel is the state.** Each check renders the board and
  compares it against the last one the bot posted. Identical means nothing
  changed, so it stays quiet. Different means the sheet moved, so the old board
  is deleted and a fresh one posted at the bottom where people will see it.
- **No Google credentials.** The sheet is shared for link access, so the CSV
  export endpoint works unauthenticated. If sharing is ever revoked, Google
  returns a sign-in page with HTTP 200; the bot says so rather than parsing HTML
  as data.

### What it posts

One list in date order, with a traffic light per event. Consecutive events in
the same state share a heading and a code block (Discord has no markdown tables,
and a code block lets the columns line up); a change of state starts the next
one. Nothing is reordered, so reading down the board is reading down the
calendar:

**1 event in the next 14 days needs instructors.**

🟡  **Could use more, not urgent**
```
Date       Event    Time           Have/Need
---------  -------  -------------  ---------
Tue 8/25   Private  12:30-2:45 pm  6/8
   Ann Adams, Bo Brooks, Cara Cole,
   Dev Diaz, Eve Ellis, Finn Ford
```

🔴  **Needs instructors now**
```
Sat 8/29   Private  1:30-3:45 pm   1/6
   Ann Adams
```

🟡  **Could use more, not urgent**
```
Sat 9/19   LTC      2-4:15 pm      1/8
   Bo Brooks
Sat 10/17  LTC      2-4:15 pm      0/6
   nobody yet
```

**An event is red only when it is both properly short and close.** The lights
are the same red/amber/green the subs and practice boards use:

- 🔴 under the workable line (below) **and** inside `URGENT_DAYS` (default 14).
  This is the only state anyone gets chased over.
- 🟡 under target, but either workable as it stands (three instructors for two
  sheets runs fine) or still more than `URGENT_DAYS` out.
- 🟢 at target, or no target to measure against.

So an event two down on a full rink sits amber the day before, and an LTC two
months out with nobody on it sits amber too, and neither makes the board look
on fire. A board that shouts about everything teaches people to ignore it.

Every block is laid out to the same column widths and only the first carries
the header row, so the blocks read as one table with headings between the rows.
The lights sit on the headings rather than inside the code block, where an
emoji is not one monospace cell wide and would shove that row's columns out of
line. The embed's bar is the worst state on the board, and the headline counts
the red events only, so a week of near misses reads as "Nothing urgent".

A long name list is wrapped by the bot at whole names, every line indented, since
Discord would otherwise put the continuation flush left where it reads as
another row. A row plus its names runs 120 to 200 characters depending on how
full the roster is, so a busy stretch can reach Discord's 4096 character
description limit; events are dropped off the far end until it fits, with a note
saying how many. The near events are the ones anyone can still act on.

### How many instructors an event needs

From **sheets of ice**, using the same `ice.sheets_for_people()` that `/sheets`
uses, so the two can never disagree:

```
sheets   = ceil(attendees / PEOPLE_PER_SHEET), capped at NUM_SHEETS
target   = INSTRUCTORS_PER_SHEET per sheet                 (default 2)
workable = OK_INSTRUCTORS_PER_SHEET per sheet, rounded up  (default 1.5)
floor    = MIN_INSTRUCTORS_PER_SHEET per sheet             (default 1)
```

Two per sheet is the goal and what the Have/Need column counts toward. The
workable line is what decides the colour: an event at or above it runs fine and
is never red. At the default that allows one short on two or three sheets (3 of
4, 5 of 6) and two short on four (6 of 8), and nothing on a single sheet. The
floor is the hard minimum and is not used by the board.

An event with no attendee count gets no target at all: its row shows just how
many are signed up, rather than a shortfall invented from nothing. A name
written as `Jane Doe (if needed)` is tentative, listed with that qualifier and not counted
in the total, since counting a maybe would hide a real gap. Adding an
**`Instructors Needed`** column to the sheet overrides the computed target per
row, and the workable line scales with it; without one, everything works as-is.

### Setting it up

1. Turn on Developer Mode in Discord (Settings, Advanced), right click the
   channel you want the board in, Copy Channel ID, and put it in
   `INSTRUCTOR_CHANNEL_ID`.
2. Put the sheet's id in `SHEET_ID` and make sure the sheet is shared as
   "anyone with the link can view".

That's it. No extra tokens and no extra permissions: the bot posts and deletes
its own messages, which needs nothing beyond what it already has.

### Running it

Checks happen inside the bot process at `CHECK_TIMES` (default 09:00 and 16:00
club local). `/instructors` posts a fresh board immediately, replying privately
with what it did.

To see the board without touching Discord at all (handy while developing, and
it needs only `SHEET_ID`):

```bash
python refresh_instructors.py
```

> The board's text must stay a pure function of the sheet. A timestamp in it
> would make every check look like a change and post to the channel twice a day
> forever. There's a test for that, and for the no-em-dash house style.
