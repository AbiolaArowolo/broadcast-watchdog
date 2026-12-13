# File:         test_words.py
# Purpose:      Tests of the grammar rule behind the monitor's own sentences (core-listener/app/words.py and the dashboard's uiPlural): a count and its noun agree. The owner said on
#               2026-11-18 that the backup encoder "is pushing 1 stream and you said pushes, thats wrong english, look out for things like this". Each sentence that was found built from a
#               number is tested with a count of 1, and a guard stops the word he named from being added back without the rule.
# Inputs:       The real code (no network); Node for the page's own copy of the rule.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/words.py, encoder_feed.py, encoders.py, standby.py, dashboard.py; ops/encoder_fixtures.py, ops/test_staff_critical.py, ops/test_staff_pages.py.
"""Run: python ops/test_words.py"""
import importlib
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import encoder_fixtures as fx  # noqa: E402
import test_staff_critical as tsc  # noqa: E402
import test_staff_pages as tsp  # noqa: E402

words = importlib.import_module("app.words")
feed = importlib.import_module("app.encoder_feed")
standby = importlib.import_module("app.standby")
encoders = fx.encoders
APP = Path(__file__).resolve().parent.parent / "core-listener" / "app"
PAGE = tsc.DASH_PAGE

# (count, singular, irregular plural or "", the whole phrase)
CASES = (
    (1, "push", "", "1 push"), (0, "push", "", "0 pushes"), (2, "push", "", "2 pushes"), (8, "push", "", "8 pushes"),
    (1, "stream", "", "1 stream"), (2, "stream", "", "2 streams"), (1, "input", "", "1 input"), (4, "input", "", "4 inputs"),
    (1, "second", "", "1 second"), (0, "second", "", "0 seconds"), (1, "minute", "", "1 minute"), (5, "minute", "", "5 minutes"),
    (1, "post", "", "1 post"), (3, "post", "", "3 posts"), (1, "frame", "", "1 frame"), (172, "frame", "", "172 frames"),
    (1, "match", "", "1 match"), (2, "match", "", "2 matches"), (2, "box", "", "2 boxes"), (1, "entry", "", "1 entry"), (2, "entry", "", "2 entries"),
    (2, "day", "", "2 days"), (1, "day", "", "1 day"), (2, "person", "people", "2 people"),
)


class RuleTests(unittest.TestCase):
    def test_a_count_and_its_noun_agree_for_one_zero_and_many(self):
        for count, one, many, phrase in CASES:
            self.assertEqual(words.plural(count, one, many), phrase, (count, one))

    def test_the_noun_alone_follows_the_count_too(self):
        self.assertEqual([words.noun(n, "push") for n in (0, 1, 2)], ["pushes", "push", "pushes"])
        self.assertEqual(words.noun(1.5, "hour"), "hours")                                    # only exactly 1 is singular

    def test_the_page_gives_the_same_answer_as_the_server_for_every_case(self):
        code = tsp.function_body(PAGE, "uiNoun") + "\n" + tsp.function_body(PAGE, "uiPlural")
        calls = [f"uiPlural({count}, {one!r}, {many!r})" if many else f"uiPlural({count}, {one!r})" for count, one, many, _ in CASES]
        self.assertEqual(tsc.node_eval(code, calls), [phrase for *_, phrase in CASES])


class SentenceTests(unittest.TestCase):
    """Each sentence found built from a number, with a count of 1 and a count of more."""

    @staticmethod
    def streams(pushes):
        return [{"label": "main", "input": 1, "outputs": [{"kind": "rtmp", "label": "Castr", "where": "x", "state": "connected", "kbps": None} for _ in range(pushes)]}]

    def test_the_encoder_line_says_one_push_not_one_pushes(self):
        reading = {"cpu": None, "temp": None}
        self.assertEqual(feed._headline(reading, [], self.streams(1)), "1 of 1 push connected")
        self.assertEqual(feed._headline(reading, [], self.streams(2)), "2 of 2 pushes connected")

    def test_the_card_line_follows_the_total_number_of_pushes(self):
        def card(pushes):
            return {"state": "online", "level": "ok", "streams": self.streams(pushes)}
        self.assertEqual(feed._card_summary([card(1)])[0], "1 of 1 online, 1 of 1 push connected")
        self.assertEqual(feed._card_summary([card(1), card(1)])[0], "2 of 2 online, 2 of 2 pushes connected")

    def test_the_real_backup_encoder_says_one_push(self):
        class Link:
            def fetch(self, ip, user, password):
                return feed.FetchResult("ok", fx.status_xml(next(item.key for item in encoders.ENCODERS if item.ip == ip)))
        f = feed.Feed(encoders.ENCODERS, encoders.Settings("admin", "x"), Link(), monotonic=lambda: 100.0)
        f.poll_once()
        backup = next(card for card in f.snapshot()["encoders"] if card["key"] == "usa_backup")
        self.assertIn("1 of 1 push connected", backup["headline"])
        self.assertNotIn("pushes", backup["headline"])

    def test_the_restart_cooldown_says_one_second_not_one_seconds(self):
        clock = {"now": 1000.0}
        restarter = encoders.Restarter(fx.FakeLink(), encoders.Settings("admin", "x"), monotonic=lambda: clock["now"])
        self.assertEqual(restarter.restart("site_c").state, "done")
        clock["now"] += encoders.COOLDOWN_SECONDS - 0.5
        self.assertIn("Give it 1 second before", restarter.restart("site_c").message)
        clock["now"] -= encoders.COOLDOWN_SECONDS - 0.5 - 100
        self.assertIn("Give it 80 seconds before", restarter.restart("site_c").message)

    def test_the_standby_hint_says_one_post_was_refused_in_the_last_one_minute(self):
        now = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)
        config = standby.HealthConfig(expect_copies=("MAIN",), copy_max_age_seconds=300, probe_max_age_seconds=180, min_free_mb=200, refusals_warn=1, refusals_window_seconds=60,
                                      startup_grace_seconds=0)

        def hint(refused):
            inputs = standby.HealthInputs(now=now, started_at=now - timedelta(hours=1), last_probe_at=now - timedelta(seconds=10), db_ok=True, free_mb=5000.0, key_error="", keyed_sources=("MAIN",),
                                          copy_seen={"MAIN": now - timedelta(minutes=20)}, refusals_recent=refused, smtp_ok=True, probe_proven=True)
            return next(text for text in standby.assess_health(inputs, config) if "refused" in text)
        self.assertTrue(hint(1).startswith("1 post was refused in the last 1 minute:"))
        self.assertTrue(hint(2).startswith("2 posts were refused in the last 1 minute:"))

    def test_the_failures_report_line_says_one_day(self):
        source = (APP / "control_access.py").read_text(encoding="utf-8")
        self.assertNotRegex(source, r'data\.days \+ " days')                                  # it must switch between day and days
        self.assertIn('data.days === 1 ? " day" : " days"', source)

    def test_the_page_script_says_one_frame_one_stream_and_one_input(self):
        import test_encoder_dashboard as ted
        def edit(snap):
            card = snap["encoders"][1]
            card["streams"][0]["backlog_kb"], card["streams"][0]["backlog_frames"], card["hidden_streams"] = 4, 1, 1
            card["inputs"] = card["inputs"][:1]
            card["inputs"][0]["locked"] = True
        out = ted.eval_card([ted.draw(ted.snapshot(edit)), "__text(document.getElementById('enc-body').children[1])"])[1]
        self.assertIn("Send backlog 4 KB, 1 frame", out)
        self.assertNotIn("1 frames", out)
        self.assertIn("1 stream not in use", out)
        self.assertNotIn("1 streams", out)
        self.assertIn("1 of 1 input locked", out)
        self.assertNotIn("1 inputs", out)


class GuardTests(unittest.TestCase):
    def test_the_word_he_named_is_never_put_after_a_count_without_the_rule(self):
        # "pushes" after a number held in a variable ({total} pushes, + n + " pushes") is the slip he found. Use words.noun / words.plural (or uiNoun / uiPlural in a page script).
        for path in sorted(APP.glob("*.py")):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                code = line.split("#", 1)[0] if not line.lstrip().startswith(("//", "#")) else ""
                self.assertNotRegex(code, r'\}\s+pushes\b|\+\s*"\s*pushes\b', f"{path.name}:{number}: {line.strip()[:100]}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
