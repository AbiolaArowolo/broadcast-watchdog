# File:         test_encoder_panel.py
# Purpose:      Tests of the ENCODERS section of the control panel (core-listener/app/encoder_pages.py, placed by control_access.panel_page() directly under the AV matrix card): where it
#               sits, that it holds no login, no address and no markup from outside, and the section's own script run in Node against a fake page: hidden until the server answers, the
#               table, ask-first, cancel, confirm, the result, cooldowns, a refresh that never rebuilds the page under an open question, and Core not reached.
# Inputs:       None (canned server answers). Nothing leaves this machine.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/encoder_pages.py, control_access.py, ops/encoder_fixtures.py, ops/test_staff_critical.py (the Node runner only) and ops/test_staff_pages.py (function_body).
"""Run: python ops/test_encoder_panel.py

What is proven here, in plain words (the unpublished design notes): the section sits under the AV matrix and above Staff and is hidden until the server says there are encoders to show (a 404
leaves it hidden and silent); the page itself contains no login and no encoder address (the addresses arrive only in the super user's own answer); pressing Restart only ASKS, with the
encoder's own warning and the safe answer focused; nothing is sent until "Yes, restart"; Cancel, Escape and time all withdraw the question; the request names the encoder and says confirm
true and nothing else; the result is shown in plain words and a failure is never shown as good news; a restart just sent keeps its button off until the cooldown ends; and a refresh in the
background never rebuilds the section under a question that is open.
"""
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import encoder_fixtures as fx  # noqa: E402
import test_staff_critical as tsc  # noqa: E402
import test_staff_pages as tsp  # noqa: E402

encoders = fx.encoders
from app import control_access, encoder_pages, matrix_pages  # noqa: E402

PAGE = control_access.panel_page()
SOON = "2026-11-16T10:00:00+00:00"


def item(key, **over):
    base = next(entry for entry in encoders.ENCODERS if entry.key == key)
    data = {"key": base.key, "name": base.name, "ip": base.ip, "carries": base.carries, "warning": base.warning, "online": True, "cooldown_s": 0, "last": None}
    data.update(over)
    return data


def status(**over):
    data = {"configured": True, "busy": False, "core_reached": True, "checked_at": SOON, "encoders": [item(entry.key) for entry in encoders.ENCODERS]}
    data.update(over)
    return data


# A fake page: elements that remember what the script gave them, a server that answers when the test says, and a timer that fires when the test says.
HARNESS = r"""
var __els = {}, __api = [], __timers = [], __focused = null, __before = null, __realSetTimeout = setTimeout;
function __El(tag) { this.tag = tag; this.children = []; this.hidden = false; this.className = ""; this._text = ""; this.attrs = {}; this.disabled = false; this.listeners = {}; this.style = {}; this._id = ""; }
__El.prototype.appendChild = function (c) { this.children.push(c); return c; };
__El.prototype.setAttribute = function (n, v) { this.attrs[n] = String(v); };
__El.prototype.addEventListener = function (n, f) { this.listeners[n] = f; };
__El.prototype.focus = function () { __focused = this; };
Object.defineProperty(__El.prototype, "textContent", {get: function () { return this._text; }, set: function (v) { this._text = String(v); this.children = []; }});
Object.defineProperty(__El.prototype, "id", {get: function () { return this._id; }, set: function (v) { this._id = v; __els[v] = this; }});
var document = {getElementById: function (id) { return __els[id] || (__els[id] = new __El("#" + id)); }, createElement: function (tag) { return new __El(tag); }};
var setInterval = function () { return 1; };
setTimeout = function (fn, ms) { if (ms >= 10000) { __timers.push(fn); return __timers.length; } return __realSetTimeout(fn, ms); };
var clearTimeout = function (id) { if (id) { __timers[id - 1] = null; } };
function api(path, options) { return new Promise(function (resolve, reject) { __api.push({path: path, options: options, resolve: resolve, reject: reject}); }); }
function el(tag, text, className) { var node = document.createElement(tag); if (text !== undefined) { node.textContent = text; } if (className) { node.className = className; } return node; }
function $(id) { return document.getElementById(id); }
$("encoders").hidden = true;
function __reply(data, code) { var call = __api.shift(); call.resolve({status: code || 200, data: data}); return new Promise(function (done) { __realSetTimeout(function () { done(call.path); }, 5); }); }
function __fail() { var call = __api.shift(); call.reject(new Error("down")); return new Promise(function (done) { __realSetTimeout(function () { done(1); }, 5); }); }
function __text(n) { return [n._text].concat(n.children.map(__text)).join(" ").replace(/\s+/g, " ").trim(); }
function __find(node, test) { if (test(node)) { return node; } for (var i = 0; i < node.children.length; i++) { var hit = __find(node.children[i], test); if (hit) { return hit; } } return null; }
function __button(row, label) { return __find(row, function (n) { return n.tag === "button" && __text(n).indexOf(label) === 0; }); }
function __rows() { return $("enc-rows").children.map(function (tr) { return tr.className === "enc-confirm" ? {confirm: __text(tr)} : tr.children.map(__text); }); }
function __press(rowIndex, label) { var row = $("enc-rows").children[rowIndex]; __button(row, label).listeners.click(); return __rows().length; }
"""


def program():
    helpers = "\n".join(tsp.function_body(PAGE, name) for name in ("repClock", "repTimes"))
    return HARNESS + "\n" + helpers + "\n" + encoder_pages.CARD_SCRIPT


def run(calls):
    return tsc.node_eval(program(), calls)


def load(data=None, code=200):
    """The first call every test makes: the section's own first request is answered."""
    return f"__reply({json.dumps(data if data is not None else status())}, {code})"


class PlacementTests(unittest.TestCase):
    def test_the_section_sits_directly_under_the_matrix_and_above_staff(self):
        self.assertLess(PAGE.index('id="matrix"'), PAGE.index('id="encoders"'))
        self.assertLess(PAGE.index('id="encoders"'), PAGE.index('id="staff"'))
        # exactly adjacent: the matrix card's own text, then (only whitespace between) the encoders section
        self.assertRegex(PAGE, re.escape(matrix_pages.CARD_HTML.strip()) + r'\s*<details class="card fold-card" id="encoders"')

    def test_it_starts_hidden_and_its_text_is_placed_once(self):
        self.assertRegex(PAGE, r'<details class="card fold-card" id="encoders" open hidden>')
        for part in (encoder_pages.CARD_STYLE, encoder_pages.CARD_HTML, encoder_pages.CARD_SCRIPT):
            self.assertEqual(PAGE.count(part), 1)
        self.assertNotIn("__ENCODERS", PAGE)

    def test_the_page_holds_no_login_and_no_encoder_address(self):
        for needle in ("192.168.", "WATCHDOG_ENCODER", "password", "Authorization", "admin"):
            self.assertNotIn(needle, encoder_pages.CARD_HTML + encoder_pages.CARD_SCRIPT + encoder_pages.CARD_STYLE, needle)
        self.assertNotIn("192.168.7.16", PAGE)

    def test_it_turns_nothing_from_outside_into_markup(self):
        for word in tsp.FORBIDDEN_SCRIPT:
            self.assertNotIn(word, encoder_pages.CARD_SCRIPT, word)
        self.assertNotIn("innerHTML", encoder_pages.CARD_SCRIPT)

    def test_it_asks_only_its_own_endpoint_and_names_nothing_but_the_encoder_and_confirm(self):
        self.assertEqual(sorted(set(re.findall(r'"(/control/[a-z/]+)', encoder_pages.CARD_SCRIPT))), ["/control/panel/encoders"])
        self.assertIn("JSON.stringify({encoder: key, confirm: true})", encoder_pages.CARD_SCRIPT)

    def test_nothing_in_it_uses_characters_he_banned(self):
        text = encoder_pages.CARD_HTML + encoder_pages.CARD_SCRIPT + encoder_pages.CARD_STYLE
        self.assertNotIn(chr(0x2014), text)
        self.assertNotIn(chr(0xA7), text)
        self.assertFalse(any(ord(c) >= 0x1F300 for c in text))

    def test_the_table_and_the_buttons_are_labelled_for_a_screen_reader(self):
        self.assertIn('<th scope="col">Encoder</th>', encoder_pages.CARD_HTML)
        self.assertIn('role="status" aria-live="polite"', encoder_pages.CARD_HTML)
        self.assertIn('"Restart " + item.name', encoder_pages.CARD_SCRIPT)                   # a button named for its encoder
        self.assertIn('"Confirm the restart of " + item.name', encoder_pages.CARD_SCRIPT)


class RulesTests(unittest.TestCase):
    def test_the_words_for_a_status_a_cooldown_and_a_summary(self):
        out = run(['encStatusWord({online: true})', 'encStatusWord({online: false})', 'encCooldownText(0)', 'encCooldownText(-4)', 'encCooldownText(45)', 'encCooldownText(100)',
                   'encCooldownText(179.2)', 'encCooldownText(undefined)', 'encSummary([{online: true}, {online: true}])', 'encSummary([{online: true}, {online: false}, {online: false}])'])
        self.assertEqual(out, ["Online", "No answer", "", "", "again in 45s", "again in 1m 40s", "again in 3m 00s", "", "All 2 answering", "1 of 3 answering"])

    def test_the_last_restart_reads_in_both_zones_and_never_calls_an_unanswered_one_confirmed(self):
        out = run(['encLastText(null)', f'encLastText({{at: "{SOON}", result: "done"}})', f'encLastText({{at: "{SOON}", result: "unverified"}})'])
        self.assertEqual(out[0], "Not restarted from here")
        self.assertIn("New York", out[1])
        self.assertIn("WAT", out[1])
        self.assertNotIn("not confirmed", out[1])
        self.assertIn("not confirmed", out[2])

    def test_the_question_carries_the_encoders_own_warning_and_the_mail_promise(self):
        text = run([f"encConfirmText({json.dumps(item('site_c'))})"])[0]
        self.assertEqual(text, "Restart Site C encoder? " + encoders.ENCODERS[0].warning + " You will be mailed the result.")
        self.assertIn("Zixi Feed alarm", text)


class SectionTests(unittest.TestCase):
    def test_it_is_hidden_until_the_server_answers_and_a_404_leaves_it_hidden_and_silent(self):
        out = run(["$('encoders').hidden", load({"error": "not found"}, 404), "$('encoders').hidden", "$('enc-rows').children.length", "$('enc-line').textContent"])
        self.assertEqual((out[0], out[2], out[3], out[4]), (True, True, 0, ""))
        shown = run([load(), "$('encoders').hidden"])
        self.assertFalse(shown[1])

    def test_the_first_request_is_a_plain_read_of_its_own_endpoint(self):
        out = run(["__api.length", "__api[0].path", "__api[0].options"])
        self.assertEqual((out[0], out[1]), (1, "/control/panel/encoders"))
        self.assertEqual(out[2], {"method": "GET"})

    def test_the_table_lists_each_encoder_with_its_state_and_a_restart_button(self):
        data = status(encoders=[item("site_c"), item("usa_roku", online=False), item("caribbean_roku", last={"at": SOON, "operator": "o", "result": "done"}), item("usa_backup")])
        out = run([load(data), "__rows()", "$('enc-line').textContent"])
        rows = out[1]
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0][0], "Site C encoder " + encoders.ENCODERS[0].carries)
        self.assertEqual((rows[0][1], rows[0][2], rows[0][4]), ("192.168.7.166", "Online", "Restart"))
        self.assertEqual(rows[1][2], "No answer")
        self.assertIn("New York", rows[2][3])
        self.assertEqual(rows[3][3], "Not restarted from here")
        self.assertEqual(out[2], "3 of 4 answering")

    def test_pressing_restart_only_asks_and_sends_nothing(self):
        out = run([load(), "__press(0, 'Restart')", "__api.length", "__rows()[1]", "__focused.id", "__rows().length"])
        self.assertEqual(out[1], 5)                                                         # four encoders and one question row, directly under the pressed encoder
        self.assertEqual(out[2], 0)                                                         # nothing was sent
        self.assertIn("Restart Site C encoder?", out[3]["confirm"])
        self.assertIn("Yes, restart Cancel", out[3]["confirm"])
        self.assertEqual(out[4], "enc-no")                                                  # the safe answer has the focus

    def test_the_question_is_under_the_encoder_that_was_pressed_and_only_one_is_open(self):
        out = run([load(), "__press(2, 'Restart')", "__rows().map(function (r, i) { return r.confirm ? i : -1; }).filter(function (i) { return i >= 0; })",
                   "__press(0, 'Restart')", "__rows().map(function (r, i) { return r.confirm ? i : -1; }).filter(function (i) { return i >= 0; })"])
        self.assertEqual(out[2], [3])
        self.assertEqual(out[4], [1])

    def test_cancel_escape_and_time_each_withdraw_the_question_and_send_nothing(self):
        ask = "__press(1, 'Restart')"
        cancel = "(function () { __button($('enc-rows').children[2], 'Cancel').listeners.click(); return __rows().length; })()"
        escape = "(function () { var row = $('enc-rows').children[2]; __find(row, function (n) { return n.listeners && n.listeners.keydown; }).listeners.keydown({key: 'Escape'}); return __rows().length; })()"
        later = "(function () { __timers[__timers.length - 1](); return __rows().length; })()"
        for withdraw in (cancel, escape, later):
            out = run([load(), ask, withdraw, "__api.length"])
            self.assertEqual((out[2], out[3]), (4, 0), withdraw)

    def test_yes_sends_the_encoder_and_confirm_and_nothing_else(self):
        out = run([load(), "__press(3, 'Restart')", "(function () { __button($('enc-rows').children[4], 'Yes, restart').listeners.click(); return __api[0].path; })()",
                   "JSON.parse(__api[0].options.body)", "__api[0].options.method"])
        self.assertEqual(out[2], "/control/panel/encoders")
        self.assertEqual(out[3], {"encoder": "usa_backup", "confirm": True})
        self.assertEqual(out[4], "POST")

    def test_while_a_restart_is_being_sent_every_button_is_off_and_it_says_so(self):
        send = "(function () { __button($('enc-rows').children[1], 'Yes, restart').listeners.click(); return 1; })()"
        out = run([load(), "__press(0, 'Restart')", send, "$('enc-msg').textContent",
                   "$('enc-rows').children.map(function (tr) { return tr.children.map(function (c) { return __find(c, function (n) { return n.tag === 'button'; }); }); }).reduce(function (a, b) { return a.concat(b); }, []).filter(Boolean).every(function (b) { return b.disabled; })"])
        self.assertEqual(out[3], "Sending the restart ...")
        self.assertTrue(out[4])

    def test_a_done_answer_is_shown_as_good_news_and_the_table_is_refreshed_with_its_cooldown(self):
        after = status(encoders=[item("site_c", cooldown_s=180, last={"at": SOON, "operator": "o", "result": "done"}), item("usa_roku"), item("caribbean_roku"), item("usa_backup")])
        answer = {"ok": True, "state": "done", "message": "Site C encoder accepted the restart.", "status": after}
        out = run([load(), "__press(0, 'Restart')", "(function () { __button($('enc-rows').children[1], 'Yes, restart').listeners.click(); return 1; })()", f"__reply({json.dumps(answer)})",
                   "$('enc-msg').textContent", "$('enc-msg').className", "__rows().length", "__rows()[0][4]", "__api.length", "__api[0].path"])
        self.assertEqual(out[4], "Site C encoder accepted the restart.")
        self.assertEqual(out[5], "enc-ok")
        self.assertEqual(out[6], 4)                                                         # the question is gone
        self.assertEqual(out[7], "Restart again in 3m 00s")                                 # and the encoder just sent a restart has its button off with the time left
        self.assertEqual((out[8], out[9]), (1, "/control/panel/encoders?fresh=1"))          # a fresh reading follows, so the encoder going down and coming back is seen

    def test_a_cooldown_keeps_the_button_off(self):
        data = status(encoders=[item("site_c", cooldown_s=100), item("usa_roku"), item("caribbean_roku"), item("usa_backup")])
        out = run([load(data), "$('enc-rows').children[0].children[4].children[0].disabled", "$('enc-rows').children[1].children[4].children[0].disabled"])
        self.assertEqual((out[1], out[2]), (True, False))

    def test_a_refusal_busy_unverified_or_unreachable_is_never_shown_as_good_news(self):
        for state in ("busy", "refused", "unreachable", "failed", "unverified", "core_unreachable", "core_refused"):
            answer = {"ok": False, "state": state, "message": f"It said {state}."}
            out = run([load(), "__press(0, 'Restart')", "(function () { __button($('enc-rows').children[1], 'Yes, restart').listeners.click(); return 1; })()", f"__reply({json.dumps(answer)}, 409)",
                       "$('enc-msg').textContent", "$('enc-msg').className"])
            self.assertEqual((out[4], out[5]), (f"It said {state}.", "enc-bad"), state)

    def test_a_lost_connection_says_the_restart_may_or_may_not_have_been_sent(self):
        out = run([load(), "__press(0, 'Restart')", "(function () { __button($('enc-rows').children[1], 'Yes, restart').listeners.click(); return 1; })()", "__fail()", "$('enc-msg').textContent",
                   "$('enc-msg').className", "__rows().length"])
        self.assertIn("may or may not have been sent", out[4])
        self.assertEqual((out[5], out[6]), ("enc-bad", 4))

    def test_a_background_refresh_never_rebuilds_the_section_under_an_open_question(self):
        out = run([load(), "__press(0, 'Restart')", "(function () { __before = $('enc-no'); return 1; })()", "encLoad(false)", f"__reply({json.dumps(status(encoders=[item('site_c', online=False), item('usa_roku'), item('caribbean_roku'), item('usa_backup')]))})",
                   "$('enc-no') === __before", "__rows().length", "encData.encoders[0].online"])
        self.assertTrue(out[5])
        self.assertEqual(out[6], 5)
        self.assertFalse(out[7])                                                            # the newer reading is kept for when the question ends

    def test_a_refresh_with_no_question_open_does_redraw(self):
        out = run([load(), "encLoad(false)", f"__reply({json.dumps(status(encoders=[item('site_c', online=False), item('usa_roku'), item('caribbean_roku'), item('usa_backup')]))})", "__rows()[0][2]"])
        self.assertEqual(out[3], "No answer")

    def test_a_refresh_that_finds_nothing_changed_leaves_the_rows_alone_so_a_click_is_never_lost_to_a_rebuild(self):
        later = status(checked_at="2026-11-16T10:00:06+00:00")                              # only the time of the reading differs
        out = run([load(), "(function () { __before = $('enc-rows').children[0]; return 1; })()", "encLoad(false)", f"__reply({json.dumps(later)})",
                   "$('enc-rows').children[0] === __before", "$('enc-stamp').textContent"])
        self.assertTrue(out[4])                                                             # the very same row, not a rebuilt copy
        self.assertIn("5:00", out[5])                                                       # but the time of the reading did move (10:00:06 UTC is 5:00 AM in New York)
        changed = status(encoders=[item("site_c", online=False), item("usa_roku"), item("caribbean_roku"), item("usa_backup")])
        out = run([load(), "(function () { __before = $('enc-rows').children[0]; return 1; })()", "encLoad(false)", f"__reply({json.dumps(changed)})", "$('enc-rows').children[0] === __before",
                   "__rows()[0][2]"])
        self.assertFalse(out[4])                                                            # something changed: the rows are rebuilt
        self.assertEqual(out[5], "No answer")

    def test_the_refresh_button_asks_for_a_fresh_reading(self):
        out = run([load(), "$('enc-refresh').listeners.click()", "__api[0].path"])
        self.assertEqual(out[2], "/control/panel/encoders?fresh=1")

    def test_core_not_reached_is_said_plainly_with_no_buttons_to_press(self):
        out = run([load({"core_reached": False, "encoders": [], "error": "Core was not reached."}), "$('enc-line').textContent", "$('enc-rows').children.length", "$('encoders').hidden"])
        self.assertIn("Core was not reached", out[1])
        self.assertEqual((out[2], out[3]), (0, False))

    def test_a_server_that_is_busy_or_over_its_allowance_changes_nothing_on_the_page(self):
        out = run([load(), "encLoad(false)", "__reply({error: 'too many'}, 429)", "__rows().length", "$('encoders').hidden"])
        self.assertEqual((out[3], out[4]), (4, False))


if __name__ == "__main__":
    unittest.main(verbosity=1)
