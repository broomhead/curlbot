"""Offline regression checks. Run with python test_club_clock.py."""
import os
import runpy
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import club_clock
import discord
import league_client
import subs

with patch.dict(os.environ, DISCORD_TOKEN="offline"), patch.object(discord.Client, "run"):
    import bot


def frozen(utc):
    clock = MagicMock()
    clock.now.side_effect = lambda zone: utc.astimezone(zone)
    return patch.object(club_clock, "datetime", clock)


class ClubClockTests(unittest.IsolatedAsyncioTestCase):
    def test_seasons(self):
        chicago = ZoneInfo("America/Chicago")
        for month, day, hour in [(12, 9, 19), (7, 8, 20)]:
            instant = datetime(2026, month, day, 1, 30, tzinfo=timezone.utc)
            with self.subTest(month=month), frozen(instant), patch.object(club_clock, "CLUB_ZONE", chicago):
                self.assertEqual(bot.now_club(), datetime(2026, month, day - 1, hour, 30))

    def test_configuration(self):
        for env, expected_zone in [
            ({}, "America/Chicago"),
            ({"TIMEZONE_OFFSET": "-5"}, "America/Chicago"),
            ({"CLUB_TIMEZONE": "America/Denver"}, "America/Denver"),
        ]:
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                config = runpy.run_module("club_clock")
                self.assertEqual(config["CLUB_ZONE"].key, expected_zone)

    def test_local_draw_day_and_sub_lock(self):
        chicago = ZoneInfo("America/Chicago")
        with frozen(datetime(2026, 12, 9, 5, 30, tzinfo=timezone.utc)), \
                patch.object(club_clock, "CLUB_ZONE", chicago), \
                patch.object(subs, "LOCK_MINUTES", 30):
            page = league_client.parse_league_html("<h6>December 8, 2026 11:45 pm Sheet A</h6>")
            self.assertEqual(page["next_draw"]["date"], "2026-12-08")
            self.assertTrue(subs.is_locked({"game_ts": "2026-12-09T00:00:00"}))
            self.assertFalse(subs.is_locked({"game_ts": "2026-12-09T00:01:00"}))

    async def test_sheets_winter_practice_boundary(self):
        practice = {"start_date": "2026-12-08 20:00:00", "end_date": "2026-12-08 20:30:00",
                    "title": "Practice"}
        response = MagicMock()
        response.__aenter__.return_value.json = AsyncMock(return_value={"events": [practice]})
        session = MagicMock()
        session.__aenter__.return_value = MagicMock()
        session.__aenter__.return_value.get.return_value = response
        interaction = MagicMock()
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()
        with (
            frozen(datetime(2026, 12, 9, 1, 30, tzinfo=timezone.utc)),
            patch.object(club_clock, "CLUB_ZONE", ZoneInfo("America/Chicago")),
            patch.object(bot.aiohttp, "ClientSession", return_value=session),
            patch.object(bot, "GFClient"), patch.object(bot, "POND_ICS_URLS", []),
            patch.object(bot, "fetch_events_in_range", AsyncMock(return_value=[])),
            patch.object(bot, "get_cached_leagues", AsyncMock(return_value=[])),
            patch.dict(bot._sessions_cache, clear=True),
            patch.object(bot, "_block_state", bot.bs.empty_state()),
            patch.object(bot, "_practice_state", bot.ps.empty_state()),
            patch.object(bot.ps, "save"),
        ):
            await bot.sheets_cmd.callback(interaction)
            params = session.__aenter__.return_value.get.call_args.kwargs["params"]
            self.assertEqual(params["start_date"], "2026-12-08 19:30:00")
            self.assertEqual(params["end_date"], "2026-12-15 19:30:00")
            self.assertIn("8:00", interaction.followup.send.call_args.kwargs["embed"].description)


if __name__ == "__main__":
    unittest.main()
