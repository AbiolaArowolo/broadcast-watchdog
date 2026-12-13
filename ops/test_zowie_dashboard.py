# File:         test_zowie_dashboard.py
# Purpose:      Tests of how the Encoders card on the dashboard DRAWS the ZowieBox row (the unpublished design notes): it is one more row after the four encoders, its word says what the box is DOING
#               (Decoding, Encoding, Encoder ready ...), it has the three folds Device and input, Activity and Services, every service is listed with a plain on / idle / off word, a stream it
#               decodes comes IN (no target), and NOTHING in the row is ever amber or red: his rule (2026-12-10) is that it is not critical broadcast equipment, so it only shows what is happening.
# Inputs:       The real card the ZowieBox feed makes from the masked real replies (ops/zowie_status_fixtures); Node for the page script. Nothing leaves this machine.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/dashboard.py, encoder_dashboard.py, zowie_feed.py; ops/test_encoder_dashboard.py (the Node drawing helpers), ops/test_zowie_wiring.py (the fixture link).
"""Run: python ops/test_zowie_dashboard.py"""
import copy
import json
import sys
import unittest
from pathlib import Path

OPS = Path(__file__).resolve().parent
sys.path.insert(0, str(OPS))
sys.path.insert(0, str(OPS.parent / "core-listener"))
import test_encoder_dashboard as ted  # noqa: E402
import test_zowie_wiring as tzw  # noqa: E402
from app import zowie_feed as z  # noqa: E402

ALARM_CLASS_PARTS = ("enc-warning", "enc-critical", "enc-lv-warning", "enc-lv-critical", "enc-st-warning", "enc-st-critical", "enc-st-not_connected", "enc-st-silent", "enc-bad", "vz-warning")


def zowie_card(mutate=None) -> dict:
    feed = z.Feed(z.Settings("watchdog", tzw.LOGIN_WORD), tzw.FixtureLink(), ip="127.0.0.1")
    feed.poll_once()
    card = feed.card()
    if mutate:
        mutate(card)
    return card


def block_with(card: dict) -> dict:
    block = ted.snapshot()
    block["encoders"] = [*block["encoders"], card]
    return block


def draw_rows(card: dict):
    """The drawn body as a tree: for every row its summary texts, and for the last row its folds. Run in Node against the fake page."""
    return ted.eval_card([ted.draw(block_with(card)),
                          "document.getElementById('enc-body').children.map(function (item) { return item.children[0].children.map(function (c) { return c.textContent; }); })",
                          "document.getElementById('enc-body').children[document.getElementById('enc-body').children.length - 1].children[1].children.map(function (fold) { return [fold.className, fold.children[0].children[0].textContent, fold.children[0].children[1].textContent]; })",
                          "document.getElementById('enc-body').children[document.getElementById('enc-body').children.length - 1].className",
                          "document.getElementById('enc-panel').className",
                          "document.getElementById('enc-headline').textContent"])


def all_class_names(card: dict):
    return ted.eval_card([ted.draw(block_with(card)),
                          "__find(document.getElementById('enc-body').children[document.getElementById('enc-body').children.length - 1], function () { return true; }).map(function (n) { return n.className; })"])[1]


def class_tokens(card: dict) -> set:
    """Every whole class name used anywhere in the row (so 'enc-bad' is not found inside 'enc-badge')."""
    return {token for name in all_class_names(card) for token in str(name).split()}


def all_text(card: dict) -> str:
    return " | ".join(ted.eval_card([ted.draw(block_with(card)),
                                     "__find(document.getElementById('enc-body').children[document.getElementById('enc-body').children.length - 1], function () { return true; }).map(function (n) { return n._text; }).filter(Boolean)"])[1])


class RowTests(unittest.TestCase):
    def test_it_is_a_fifth_row_whose_word_says_what_the_box_is_doing(self):
        out = draw_rows(zowie_card())
        rows = out[1]
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[4][1], "ZowieBox SDI")
        self.assertEqual(rows[4][2], "DECODING")
        self.assertIn("SRT stream in", rows[4][3])
        self.assertIn("Running (no audio)", rows[4][3])             # the box's own word for its stream, always on the row

    def test_the_cards_own_summary_and_colour_are_not_touched_by_the_row(self):
        out = draw_rows(zowie_card())
        self.assertEqual(out[4], ted.eval_card([ted.draw(ted.snapshot()), "document.getElementById('enc-panel').className"])[1])
        self.assertEqual(out[5], "4 of 4 online, 5 of 8 pushes connected")

    def test_the_row_has_three_folds_and_the_real_encoders_still_have_two(self):
        out = draw_rows(zowie_card())
        self.assertEqual([[f[0].split(" ")[1], f[1]] for f in out[2]], [["enc-fold-dev", "Device and input"], ["enc-fold-stat", "Activity"], ["enc-fold-svc", "Services"]])
        self.assertTrue(out[3].startswith("enc-item enc-ok"))        # the row is the calm "ok" look, never amber or red
        two = ted.eval_card([ted.draw(block_with(zowie_card())),
                             "document.getElementById('enc-body').children.slice(0, 4).map(function (item) { return item.children[1].children.length; })"])[1]
        self.assertEqual(two, [2, 2, 2, 2])

    def test_the_services_fold_line_counts_on_idle_and_off(self):
        card = zowie_card()
        counts = {name: sum(1 for row in card["services"] if row["state"] == name) for name in ("on", "idle", "off", "unknown")}
        line = draw_rows(card)[2][2][2]
        self.assertEqual(line, f"{counts['on']} on, {counts['idle']} idle, {counts['off']} off" + (f", {counts['unknown']} not read" if counts["unknown"] else ""))


class AlwaysVisibleTests(unittest.TestCase):
    """His rule (2026-12-10): the row is always on the card, even with no ZowieBox login. These are the two rows a node makes when there is nothing read."""

    def test_the_no_login_and_the_waiting_rows_are_drawn_as_a_fifth_row_with_their_word_and_their_reason(self):
        for state, word, reason in (("no_login", "NO LOGIN", "No login is set up"), ("waiting", "WAITING", "Waiting for the first reading")):
            with self.subTest(state):
                out = draw_rows(z.placeholder_card(state))
                rows = out[1]
                self.assertEqual(len(rows), 5)
                self.assertEqual((rows[4][1], rows[4][2]), ("ZowieBox SDI", word))
                self.assertIn(reason, rows[4][3])

    def test_they_never_look_like_an_alarm_and_never_move_the_cards_own_colour_or_words(self):
        plain = ted.eval_card([ted.draw(ted.snapshot()), "document.getElementById('enc-panel').className"])[1]
        for state in ("no_login", "waiting"):
            with self.subTest(state):
                card = z.placeholder_card(state)
                out = draw_rows(card)
                self.assertEqual(out[4], plain)
                self.assertEqual(out[5], "4 of 4 online, 5 of 8 pushes connected")
                self.assertTrue(out[3].startswith("enc-item"))
                self.assertNotIn("enc-warning", out[3])
                self.assertNotIn("enc-critical", out[3])
                alarm = [token for token in class_tokens(card) if any(token == part for part in ALARM_CLASS_PARTS)]
                self.assertEqual(alarm, [])

    def test_a_card_with_only_this_row_still_draws_and_its_panel_stays_calm(self):
        block = ted.snapshot()
        block = {**block, "level": "nodata", "summary": "Information only", "encoders": [z.placeholder_card("no_login")]}
        out = ted.eval_card([ted.draw(block), "document.getElementById('enc-body').children.length", "document.getElementById('enc-panel').hidden",
                             "document.getElementById('enc-headline').textContent"])
        self.assertEqual((out[1], out[2], out[3]), (1, False, "Information only"))


class ServicesTests(unittest.TestCase):
    def test_every_service_is_drawn_with_a_plain_chip_word_and_its_facts(self):
        card = zowie_card()
        text = all_text(card)
        for row in card["services"]:
            self.assertIn(row["name"], text)
        for word in ("On", "Idle", "Off"):
            self.assertIn(word, text)
        for fact in ("Firmware", "2.0.0.57", "Servers", "RTMP", "RTSP", "NDI", "Decoder (stream play)", "Video encoder", "Push to servers", "Camera control (PTZ)", "Storage and recording"):
            self.assertIn(fact, text)

    def test_the_chips_use_only_the_calm_words(self):
        chips = [name for name in all_class_names(zowie_card()) if "enc-chip" in str(name).split()]
        self.assertTrue(chips)
        for name in chips:
            states = [token[len("enc-st-"):] for token in str(name).split() if token.startswith("enc-st-")]
            self.assertEqual(len(states), 1, name)
            self.assertIn(states[0], ("on", "idle", "off", "unknown", "online", "offline"), name)

    def test_a_decoded_stream_comes_in_with_the_boxs_word_and_no_target(self):
        text = all_text(zowie_card())
        self.assertIn("Streams", text)
        self.assertIn("Receiving 1.98 Mbit/s", text)
        self.assertNotIn("of target", text)
        self.assertNotIn("not reported of", text)


class NeverAnAlarmTests(unittest.TestCase):
    def assert_calm(self, card):
        tokens = class_tokens(card)
        for part in ALARM_CLASS_PARTS:
            self.assertNotIn(part, tokens, part)

    def test_control_the_same_check_does_fire_for_an_ordinary_encoder_that_is_in_trouble(self):
        # A check that has never been seen to fail proves nothing: take the informational flag away and let the card be unwell, and the very same detector must find the alarm look.
        def unwell(card):
            card.pop("informational")
            card.update(level="critical", state="no_answer", word="NO ANSWER", problems=["did not answer"])
        tokens = class_tokens(zowie_card(unwell))
        self.assertTrue(tokens & {"enc-critical", "enc-lv-critical"}, sorted(tokens)[:12])

    def test_a_normal_reading_has_no_alarm_class_anywhere_in_the_row(self):
        self.assert_calm(zowie_card())

    def test_heat_lost_mains_and_a_bad_stream_are_plain_muted_lines_never_amber_or_red(self):
        def loud(card):
            card["notes"] = ["CPU at 99%", "Temperature 99.0 C", "Mains power lost, running on battery", "SRT stream in: Stream stopped"]
        card = zowie_card(loud)
        self.assert_calm(card)
        text = all_text(card)
        for note in card["notes"]:
            self.assertIn(note, text)

    def test_a_box_that_does_not_answer_or_refuses_the_login_is_quiet_not_red_or_amber(self):
        for state, word in (("no_answer", "NO ANSWER"), ("login_refused", "LOGIN REFUSED"), ("waiting", "WAITING"), ("unknown", "UNKNOWN")):
            with self.subTest(state=state):
                def change(card, state=state, word=word):
                    card.update(state=state, word=word, level="nodata", stale=True, age_s=90)
                card = zowie_card(change)
                self.assert_calm(card)
                self.assertEqual(draw_rows(card)[3][:len("enc-item enc-nodata")], "enc-item enc-nodata")

    def test_text_from_the_box_is_only_ever_text_never_an_element(self):
        def hostile(card):
            card["notes"] = ["<img src=x onerror=alert(1)>"]
            card["services"][0]["name"] = "<script>alert(1)</script>"
            card["services"][0]["items"] = [["<b>k</b>", "<i>v</i>"]]
        card = zowie_card(hostile)
        made = ted.eval_card([ted.draw(block_with(card)), "__made.filter(function (t) { return t === 'img' || t === 'script'; }).length"])[1]
        self.assertEqual(made, 0)                                                          # no element was ever made from what the box said
        text = all_text(card)
        for literal in ("<img src=x onerror=alert(1)>", "<script>alert(1)</script>", "<b>k</b>", "<i>v</i>"):
            self.assertIn(literal, text)                                                   # it is on the page, as the letters it is


class AbsentWhenOffTests(unittest.TestCase):
    def test_with_no_row_the_card_is_exactly_the_four_encoders(self):
        out = ted.eval_card([ted.draw(ted.snapshot()), "document.getElementById('enc-body').children.length"])
        self.assertEqual(out[1], 4)

    def test_a_block_with_only_the_zowiebox_draws_one_row_and_no_error(self):
        card = zowie_card()
        block = {"configured": True, "level": "nodata", "summary": "Information only", "updated_at": None, "poll_s": 5, "encoders": [card]}
        out = ted.eval_card([ted.draw(block), "document.getElementById('enc-body').children.length", "document.getElementById('enc-panel').className"])
        self.assertEqual((out[1], out[2]), (1, "vz vz-nodata enc"))

    def test_the_cards_json_is_strict_and_free_of_secrets(self):
        text = json.dumps(zowie_card(), allow_nan=False)
        for needle in (tzw.LOGIN_WORD, tzw.SESSION, "192.168.7.165", "passphrase", "license", "uuid"):
            self.assertNotIn(needle, text, needle)


if __name__ == "__main__":
    unittest.main(verbosity=2)
