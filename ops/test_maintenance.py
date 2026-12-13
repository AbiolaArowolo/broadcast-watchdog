# File:         test_maintenance.py
# Purpose:      Tests of maintenance mode for one playout (the unpublished design notes, his request of 2026-11-22): the pure rules (a switch is idempotent, the later change wins between the two
#               nodes, what the status says), and how main.py uses them: only the super user can switch (an admin gets 403, a staff cookie and a stranger 401), a playout in maintenance raises NO critical
#               event, e-mail or staff failure even when its heartbeat is gone, ending maintenance lets a still-faulty playout alarm at once, the two nodes end up agreeing, and nothing outside the six
#               playouts can be switched.
# Inputs:       The real code (a throwaway database, made-up requests, a fake other node). Nothing leaves this machine.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/maintenance.py and main.py (loaded the way ops/test_admin_wiring.py loads them).
"""Run: python ops/test_maintenance.py"""
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

OPS = Path(__file__).resolve().parent
sys.path.insert(0, str(OPS))
import test_admin_wiring as taw  # noqa: E402
import test_control_wiring as tcw  # noqa: E402
import test_staff_wiring as tsw  # noqa: E402

listener, run, KEY = tcw.listener, tcw.run, tcw.KEY
maintenance = __import__("importlib").import_module("app.maintenance")
T0 = datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc)
IDS = ("SITE-A", "SITE-B", "MAIN-USA", "MAIN-Caribbean", "BACKUP-USA", "BACKUP-Caribbean")


class PureRuleTests(unittest.TestCase):
    def test_a_switch_records_who_and_when_and_returns_the_event(self):
        records, event = maintenance.change({}, "MAIN-USA", True, "the owner", T0)
        self.assertEqual(records["MAIN-USA"], {"on": True, "since": T0.isoformat(), "by": "the owner", "changed": T0.isoformat()})
        self.assertEqual(event["type"], "maintenance_on")
        self.assertTrue(maintenance.is_on(records, "MAIN-USA"))

    def test_switching_to_the_state_it_is_already_in_changes_and_logs_nothing(self):
        on, _ = maintenance.change({}, "MAIN-USA", True, "the owner", T0)
        again, event = maintenance.change(on, "MAIN-USA", True, "someone else", T0 + timedelta(minutes=5))
        self.assertIsNone(event)
        self.assertEqual(again, on)                                   # the original time and name stay
        none, event = maintenance.change({}, "MAIN-USA", False, "the owner", T0)
        self.assertIsNone(event)
        self.assertFalse(maintenance.is_on(none, "MAIN-USA"))

    def test_switching_off_says_how_long_it_lasted(self):
        on, _ = maintenance.change({}, "SITE-B", True, "the owner", T0)
        off, event = maintenance.change(on, "SITE-B", False, "the owner", T0 + timedelta(minutes=95))
        self.assertEqual((event["type"], event["minutes"]), ("maintenance_off", 95))
        self.assertFalse(maintenance.is_on(off, "SITE-B"))
        self.assertEqual(off["SITE-B"]["since"], on["SITE-B"]["since"])

    def test_nothing_is_changed_in_place(self):
        before = {"SITE-A": {"on": False, "since": None, "by": "x", "changed": T0.isoformat()}}
        snapshot = json.dumps(before)
        maintenance.change(before, "SITE-A", True, "the owner", T0 + timedelta(hours=1))
        self.assertEqual(json.dumps(before), snapshot)

    def test_an_e_mail_address_is_never_kept_as_a_name_and_a_plain_name_is(self):
        for text in ("a@b.com", "Owner <owner@example.com>", "x@y"):
            self.assertEqual(maintenance.clean_name(text), "super user", text)
        self.assertEqual(maintenance.clean_name("the owner"), "the owner")

    def test_the_status_text_does_not_say_who(self):
        record = {"on": True, "since": T0.isoformat(), "by": "owner@example.com", "changed": T0.isoformat()}
        detail = maintenance.status(record, "MAIN - USA")["detail"]
        self.assertNotIn("@", detail)
        self.assertNotIn("switched on by", detail)
        self.assertEqual(maintenance.public_view({"MAIN-USA": record}, ["MAIN-USA"])["MAIN-USA"]["by"], "super user")
        self.assertEqual(maintenance.panel_rows({"MAIN-USA": record}, [{"endpoint_id": "MAIN-USA", "display_name": "MAIN - USA"}])[0]["by"], "super user")

    def test_a_stored_events_by_is_made_safe_and_anything_else_is_left_alone(self):
        safe = json.loads(maintenance.scrub_event_detail(json.dumps({"by": "owner@example.com", "minutes": 5})))
        self.assertEqual(safe, {"by": "super user", "minutes": 5})
        for untouched in ("not json at all", json.dumps({"no_by": 1}), json.dumps(["by", "a@b.c"]), None, 5):
            self.assertEqual(maintenance.scrub_event_detail(untouched), untouched)

    def test_the_time_must_be_aware(self):
        with self.assertRaises(ValueError):
            maintenance.change({}, "MAIN-USA", True, "the owner", datetime(2026, 11, 22, 12, 0))

    def test_the_name_is_plain_text_of_limited_length(self):
        self.assertEqual(maintenance.clean_name("  Ada\x07ola \n Obi  "), "Ada ola Obi")
        self.assertEqual(len(maintenance.clean_name("x" * 500)), 60)
        for odd in (None, 12, "", "   ", b"bytes"):
            self.assertEqual(maintenance.clean_name(odd), "super user")

    def test_the_status_is_its_own_level_that_is_not_critical_and_sends_nothing(self):
        records, _ = maintenance.change({}, "MAIN-USA", True, "the owner", T0)
        status = maintenance.status(records["MAIN-USA"], "MAIN - USA")
        self.assertEqual((status["level"], status["label"], status["email_eligible"]), ("maintenance", "Maintenance", False))
        self.assertNotEqual(status["level"], "critical")
        self.assertIn("2026-11-22 12:00 UTC", status["detail"])
        self.assertNotIn("the owner", status["detail"])                                  # when it began, not who (2026-11-23)

    def test_the_later_change_wins_between_two_nodes_and_a_tie_keeps_the_own_record(self):
        mine, _ = maintenance.change({}, "MAIN-USA", True, "the owner", T0)
        theirs, _ = maintenance.change(mine, "MAIN-USA", False, "the owner", T0 + timedelta(minutes=10))
        merged, adopted = maintenance.merge(mine, theirs, IDS)
        self.assertFalse(maintenance.is_on(merged, "MAIN-USA"))
        self.assertEqual(adopted, ["MAIN-USA"])
        older, _ = maintenance.merge(theirs, mine, IDS)
        self.assertFalse(maintenance.is_on(older, "MAIN-USA"))        # an older record never undoes a newer one
        same, adopted = maintenance.merge(mine, mine, IDS)
        self.assertEqual((same, adopted), (mine, []))

    def test_a_malformed_or_foreign_record_from_the_other_node_is_ignored(self):
        good, _ = maintenance.change({}, "MAIN-USA", True, "the owner", T0)
        for theirs in (None, [], "text", {"NOT-A-PLAYOUT": good["MAIN-USA"]}, {"MAIN-USA": {"on": "yes", "changed": T0.isoformat(), "since": T0.isoformat()}},
                       {"MAIN-USA": {"on": True, "changed": "soon", "since": T0.isoformat()}}, {"MAIN-USA": {"on": True, "changed": T0.isoformat(), "since": None}},
                       {"MAIN-USA": {"on": True, "changed": "2026-11-22T12:00:00", "since": T0.isoformat()}}):
            merged, adopted = maintenance.merge({}, theirs, IDS)
            self.assertEqual((merged, adopted), ({}, []), theirs)

    def test_the_public_view_lists_only_playouts_in_maintenance(self):
        records, _ = maintenance.change({}, "MAIN-USA", True, "the owner", T0)
        records, _ = maintenance.change(records, "SITE-B", True, "the owner", T0)
        records, _ = maintenance.change(records, "SITE-B", False, "the owner", T0 + timedelta(minutes=1))
        self.assertEqual(list(maintenance.public_view(records, IDS)), ["MAIN-USA"])


def _endpoint_rows(self_):
    now = datetime.now(timezone.utc)
    with listener.db() as conn:
        sources = listener._sources_snapshot(conn)
        events = listener._recent_events_snapshot(conn, 50, None)
    return {item["endpoint_id"]: item for item in listener._endpoint_snapshots(sources, events, now, {})}


class WiringTests(taw.AdminBase):
    def setUp(self):
        super().setUp()
        listener.MAINTENANCE.clear()

    def tearDown(self):
        listener.MAINTENANCE.clear()
        super().tearDown()

    def machine_lost_its_heartbeat(self, source_id="MAIN"):
        """A machine whose heartbeat stopped (state heartbeat_lost): its playouts are critical AND e-mailed, the way a real outage is."""
        old = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        with listener.db() as conn:
            conn.execute("INSERT OR REPLACE INTO sources (source_id, last_seen_utc, last_payload_json, state, state_changed_utc, expected_interval_seconds) VALUES (?, ?, ?, ?, ?, ?)",
                         (source_id, old, json.dumps({"timestamp": old}), "heartbeat_lost", old, 10))

    def post(self, payload, cookie=None, **kwargs):
        return run(listener.maintenance_panel_change(tsw.jreq(payload, cookie=cookie, door=tsw.MAIN_DOOR, **kwargs)))

    def get(self, cookie=None):
        return run(listener.maintenance_panel(tsw.greq(cookie=cookie, door=tsw.MAIN_DOOR)))

    def on(self, endpoint_id="MAIN-USA"):
        return self.post({"endpoint_id": endpoint_id, "on": True, "confirm": True}, cookie=self.super_cookie())

    # ---- who may
    def test_the_super_user_switches_a_playout_on_and_off(self):
        reply = self.on()
        self.assertEqual(reply.status_code, 200, reply.content)
        body = reply.content
        self.assertTrue(body["changed"])
        self.assertTrue(next(row for row in body["rows"] if row["endpoint_id"] == "MAIN-USA")["on"])
        reply = self.post({"endpoint_id": "MAIN-USA", "on": False}, cookie=self.super_cookie())
        self.assertEqual(reply.status_code, 200)
        self.assertFalse(listener.MAINTENANCE["MAIN-USA"]["on"])

    def test_an_admin_is_refused_with_403_and_nothing_changes(self):
        self.make_admin()
        reply = self.post({"endpoint_id": "MAIN-USA", "on": True, "confirm": True}, cookie=self.admin_cookie())
        self.assertEqual(reply.status_code, 403)
        self.assertEqual(listener.MAINTENANCE, {})
        self.assertEqual(self.get(cookie=self.admin_cookie()).status_code, 403)

    def test_a_staff_cookie_and_a_stranger_get_401(self):
        self.add("grace")
        staff_cookie = self.staff_cookie("grace")
        for cookie in (staff_cookie, None):
            self.assertEqual(self.post({"endpoint_id": "MAIN-USA", "on": True, "confirm": True}, cookie=cookie).status_code, 401)
            self.assertEqual(self.get(cookie=cookie).status_code, 401)
        self.assertEqual(listener.MAINTENANCE, {})

    def test_a_cross_site_press_is_refused(self):
        reply = self.post({"endpoint_id": "MAIN-USA", "on": True, "confirm": True}, cookie=self.super_cookie(), same_site=False)
        self.assertEqual(reply.status_code, 403)
        self.assertEqual(listener.MAINTENANCE, {})

    def test_it_asks_for_what_it_needs_and_refuses_the_rest(self):
        cookie = self.super_cookie()
        for payload, word in (({"endpoint_id": "MAIN-USA", "on": True}, "confirm"), ({"endpoint_id": "NOT-A-PLAYOUT", "on": True, "confirm": True}, "unknown"),
                              ({"endpoint_id": "MAIN-USA", "on": "yes", "confirm": True}, "true or false"), ({"endpoint_id": "MAIN-USA", "on": True, "confirm": True, "by": "someone"}, "only"),
                              ({"on": True, "confirm": True}, "unknown"), ({"endpoint_id": ["MAIN-USA"], "on": True, "confirm": True}, "unknown")):
            reply = self.post(payload, cookie=cookie)
            self.assertEqual(reply.status_code, 400, payload)
            self.assertIn(word, reply.content["error"])
        self.assertEqual(listener.MAINTENANCE, {})

    def test_the_name_in_the_record_comes_from_the_server_never_from_the_request(self):
        self.on()
        self.assertEqual(listener.MAINTENANCE["MAIN-USA"]["by"], maintenance.DEFAULT_NAME)

    def test_the_super_users_address_never_reaches_the_record_the_public_status_the_events_or_the_panel(self):
        address = "owner.person@example.com"
        saved = listener.SUPER_USER
        listener.SUPER_USER = address                                                   # the real sign-in name IS an e-mail address (2026-11-23: it showed on the public dashboard)
        try:
            reply = self.on()
            self.assertEqual(listener.MAINTENANCE["MAIN-USA"]["by"], "super user")
            for label, text in (("the endpoint the public frames carry", json.dumps(self._critical_without_heartbeat())), ("the answer to the press", json.dumps(reply.content)),
                                ("the panel rows", json.dumps(self.get(cookie=self.super_cookie()).content))):
                self.assertNotIn("@", text, label)
                self.assertNotIn(address, text, label)
            with listener.db() as conn:
                events = listener._recent_events_snapshot(conn, 50, None)
                stored = [dict(row) for row in conn.execute("SELECT detail FROM events WHERE event_type = 'maintenance_on'").fetchall()]
            self.assertTrue(stored)
            self.assertNotIn("@", json.dumps(events))
            self.assertNotIn("@", json.dumps(stored))                                   # not even written to the database any more
        finally:
            listener.SUPER_USER = saved

    def test_the_route_itself_never_records_the_sign_in_name_even_when_it_is_not_an_address(self):
        saved = listener.SUPER_USER
        listener.SUPER_USER = "Boss"                                                    # not an address, so only the route's own choice of name can keep it out of the record
        try:
            self.on()
            self.assertEqual(listener.MAINTENANCE["MAIN-USA"]["by"], "super user")
        finally:
            listener.SUPER_USER = saved

    def test_an_address_already_stored_before_the_fix_is_never_shown(self):
        now = datetime.now(timezone.utc)
        listener.MAINTENANCE["MAIN-USA"] = {"on": True, "since": now.isoformat(), "by": "old.record@example.com", "changed": now.isoformat()}
        old_detail = json.dumps({"endpoint": "MAIN - USA", "by": "old.record@example.com", "since": now.isoformat()})
        other_detail = json.dumps({"by": "colleague@example.com", "note": "not a maintenance event"})      # it has a "by" too: it must come back exactly as stored
        with listener.db() as conn:
            listener._insert_event_locked(conn, now.isoformat(), "MAIN", "maintenance_on", old_detail, "info")
            listener._insert_event_locked(conn, now.isoformat(), "MAIN", "status_note", other_detail, "info")
        row = self._critical_without_heartbeat()
        self.assertNotIn("@", json.dumps(row))
        with listener.db() as conn:
            listener._insert_event_locked(conn, now.isoformat(), "SITE-B", "maintenance_off", old_detail, "info")      # the LATEST event of this machine is the old maintenance one
            sources = listener._sources_snapshot(conn)
            latest = listener._latest_event(conn, "SITE-B")
        site_b = next(item for item in sources if item["source_id"] == "SITE-B")
        self.assertEqual(site_b["latest_event"]["event_type"], "maintenance_off")      # the control: it really is carried
        self.assertNotIn("@", json.dumps(site_b))                                      # each machine's latest_event is public too (the live status still showed the address through it)
        self.assertNotIn("@", json.dumps(latest))
        main_machine = next(item for item in sources if item["source_id"] == "MAIN")
        self.assertEqual(main_machine["latest_event"]["detail"], other_detail)          # the machine whose latest event is NOT a maintenance one is left exactly as it was
        with listener.db() as conn:
            events = {item["event_type"]: item["detail"] for item in listener._recent_events_snapshot(conn, 50, None)}
        self.assertNotIn("@", events["maintenance_on"])
        self.assertEqual(json.loads(events["maintenance_on"])["by"], "super user")
        self.assertEqual(events["status_note"], other_detail)                           # only maintenance events are rewritten: everything else is left exactly as it was

    # ---- the request limit ("too many control requests; retry later" on End maintenance, his screenshot of 2026-11-23)
    def test_a_super_user_holding_the_page_open_is_never_told_too_many_requests(self):
        listener._control_rate = listener.VisitorRate(30)
        listener._control_session_rate = listener.VisitorRate(600)
        cookie = self.super_cookie()
        codes = [self.get(cookie=cookie).status_code for _ in range(120)]              # the control page asks about 40 times a minute: far more than the 30 a guesser is allowed
        self.assertEqual(set(codes), {200}, sorted(set(codes)))
        self.assertEqual(self.post({"endpoint_id": "MAIN-USA", "on": False}, cookie=cookie).status_code, 200)       # and the End press itself goes through

    def test_the_other_nodes_key_is_not_counted_as_a_guess_either(self):
        listener._control_rate = listener.VisitorRate(30)
        listener._control_session_rate = listener.VisitorRate(600)
        codes = [run(listener.maintenance_panel(tsw.greq(key=tcw.KEY, door=tsw.MAIN_DOOR))).status_code for _ in range(60)]
        self.assertEqual(set(codes), {200})

    def test_an_admin_is_not_counted_with_guessers_and_still_gets_403_not_429(self):
        listener._control_rate = listener.VisitorRate(30)
        listener._control_session_rate = listener.VisitorRate(600)
        self.make_admin()
        cookie = self.admin_cookie()
        codes = [self.get(cookie=cookie).status_code for _ in range(80)]
        self.assertEqual(set(codes), {403})

    def test_a_guesser_is_still_stopped_at_thirty_and_cannot_lock_the_super_user_out(self):
        listener._control_rate = listener.VisitorRate(30)
        listener._control_session_rate = listener.VisitorRate(600)
        guesses = [run(listener.maintenance_panel(tsw.greq(key="guess", door=tsw.MAIN_DOOR))).status_code for _ in range(32)]
        self.assertEqual(guesses[:30], [401] * 30)
        self.assertEqual(guesses[30:], [429, 429])
        self.assertEqual(self.get(cookie=self.super_cookie()).status_code, 200)       # same address, valid session: served (a guesser behind the same address cannot shut the owner out)

    def test_a_runaway_loop_even_with_a_valid_session_is_still_stopped(self):
        listener._control_rate = listener.VisitorRate(30)
        listener._control_session_rate = listener.VisitorRate(5)
        cookie = self.super_cookie()
        codes = [self.get(cookie=cookie).status_code for _ in range(7)]
        self.assertEqual(codes, [200] * 5 + [429, 429])

    def test_the_real_caps_are_thirty_for_guessers_and_a_bounded_number_for_a_verified_session(self):
        source = (Path(__file__).resolve().parent.parent / "core-listener" / "app" / "main.py").read_text(encoding="utf-8")
        self.assertIn("_control_rate = VisitorRate(30) ", source)
        cap = int(__import__("re").search(r"_control_session_rate = VisitorRate\((\d+)\)", source).group(1))
        self.assertTrue(100 <= cap <= 2000, cap)                                      # enough for the control page's polling, still a wall against a loop that never stops

    # ---- what it does to alarms
    def _critical_without_heartbeat(self):
        rows = _endpoint_rows(self)
        return rows["MAIN-USA"]

    def test_a_playout_with_no_heartbeat_is_critical_and_in_maintenance_it_is_not(self):
        self.assertEqual(self._critical_without_heartbeat()["status_level"], "critical")      # no heartbeat has ever arrived: critical
        self.on()
        row = self._critical_without_heartbeat()
        self.assertEqual((row["status_level"], row["status_label"], row["email_eligible"]), ("maintenance", "Maintenance", False))
        self.assertEqual(set(row["maintenance"]), {"since"})                      # when it began, never who
        self.assertEqual(_endpoint_rows(self)["MAIN-Caribbean"]["status_level"], "critical")    # the other playout on the same machine is NOT quiet: one playout at a time
        self.assertIsNone(_endpoint_rows(self)["MAIN-Caribbean"]["maintenance"])

    def test_no_critical_event_email_or_failure_is_raised_for_a_playout_in_maintenance(self):
        self.machine_lost_its_heartbeat()
        self.on("MAIN-USA")
        rows = list(_endpoint_rows(self).values())
        now_iso = datetime.now(timezone.utc).isoformat()
        with listener.db() as conn:
            emails = listener._sync_endpoint_alerts_locked(conn, rows, now_iso, {})
            events = [dict(row) for row in conn.execute("SELECT event_type, detail FROM events WHERE event_type = 'endpoint_critical'").fetchall()]
        mailed = [endpoint["endpoint_id"] for endpoint in emails]
        self.assertNotIn("MAIN-USA", mailed)
        self.assertIn("MAIN-Caribbean", mailed)                              # the control: a playout NOT in maintenance still alarms
        self.assertFalse(any("MAIN - USA" in event["detail"] for event in events))

    def test_ending_maintenance_lets_a_still_faulty_playout_alarm_at_once(self):
        self.machine_lost_its_heartbeat()
        self.on("MAIN-USA")
        with listener.db() as conn:
            listener._sync_endpoint_alerts_locked(conn, list(_endpoint_rows(self).values()), datetime.now(timezone.utc).isoformat(), {})
        self.post({"endpoint_id": "MAIN-USA", "on": False}, cookie=self.super_cookie())
        rows = list(_endpoint_rows(self).values())
        with listener.db() as conn:
            stored = listener._stored_alerts(conn)
            emails = listener._sync_endpoint_alerts_locked(conn, rows, datetime.now(timezone.utc).isoformat(), stored)
        self.assertIn("MAIN-USA", [endpoint["endpoint_id"] for endpoint in emails])

    def test_switching_logs_an_info_event_that_never_drives_a_status(self):
        self.on("SITE-B")
        self.post({"endpoint_id": "SITE-B", "on": False}, cookie=self.super_cookie())
        with listener.db() as conn:
            rows = [dict(row) for row in conn.execute("SELECT event_type, severity, source_id, detail FROM events WHERE event_type LIKE 'maintenance_%' ORDER BY id").fetchall()]
        self.assertEqual([row["event_type"] for row in rows], ["maintenance_on", "maintenance_off"])
        self.assertTrue(all(row["severity"] == "info" and row["source_id"] == "SITE-B" for row in rows))
        for kind in ("maintenance_on", "maintenance_off"):
            self.assertIn(kind, listener.INTERNAL_STATUS_EVENT_TYPES)
        self.assertEqual(len([r for r in rows if r["event_type"] == "maintenance_on"]), 1)
        self.on("SITE-B")
        self.on("SITE-B")
        with listener.db() as conn:
            count = conn.execute("SELECT COUNT(*) FROM events WHERE event_type = 'maintenance_on'").fetchone()[0]
        self.assertEqual(count, 2)                                          # one for the first switch, one for the second switch on; the repeat press logged nothing

    # ---- it survives a restart and reaches the other node
    def test_it_is_stored_and_survives_a_restart_of_the_listener(self):
        self.on("SITE-A")
        listener.MAINTENANCE.clear()
        run(listener._maintenance_load())
        self.assertTrue(listener.MAINTENANCE["SITE-A"]["on"])
        self.assertEqual(_endpoint_rows(self)["SITE-A"]["status_level"], "maintenance")

    def test_the_switch_is_relayed_to_the_other_node_and_the_answer_says_whether_it_arrived(self):
        sent = []
        listener._peer_base = lambda: "https://other.example"
        listener._peer_request = lambda method, path, payload=None, timeout=10: (sent.append((method, path, payload)) or (200, {"ok": True}))
        body = self.on().content
        self.assertEqual(body["peer"], "updated")
        self.assertEqual(sent[0][:2], ("POST", "/control/maintenance"))
        self.assertTrue(sent[0][2]["records"]["MAIN-USA"]["on"])
        listener._peer_request = lambda *args, **kwargs: (None, {})
        self.assertEqual(self.post({"endpoint_id": "SITE-B", "on": True, "confirm": True}, cookie=self.super_cookie()).content["peer"], "not_reached")

    def test_the_other_nodes_records_are_taken_only_through_the_control_key_door(self):
        record, _ = maintenance.change({}, "BACKUP-USA", True, "the owner", T0)
        stranger = run(listener.maintenance_peer_ingest(tsw.jreq({"records": record}, door=tsw.MAIN_DOOR)))
        self.assertIn(stranger.status_code, (401, 404))
        self.assertEqual(listener.MAINTENANCE, {})
        cookie_only = run(listener.maintenance_peer_ingest(tsw.jreq({"records": record}, cookie=self.super_cookie(), door=tsw.MAIN_DOOR)))
        self.assertEqual(cookie_only.status_code, 401)                     # a session is not enough: only the other node's key
        ok = run(listener.maintenance_peer_ingest(tsw.jreq({"records": record}, key=KEY, door=tsw.MAIN_DOOR)))
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertTrue(listener.MAINTENANCE["BACKUP-USA"]["on"])
        self.assertEqual(_endpoint_rows(self)["BACKUP-USA"]["status_level"], "maintenance")

    def test_the_other_node_cannot_switch_something_that_is_not_one_of_the_six_playouts(self):
        record, _ = maintenance.change({}, "BACKUP-USA", True, "the owner", T0)
        run(listener.maintenance_peer_ingest(tsw.jreq({"records": {"EVIL": record["BACKUP-USA"]}}, key=KEY, door=tsw.MAIN_DOOR)))
        self.assertEqual(listener.MAINTENANCE, {})

    def test_the_peer_door_gives_this_nodes_records_to_the_key_and_only_the_key(self):
        self.on("SITE-B")
        self.assertEqual(run(listener.maintenance_peer_records(tsw.greq(cookie=self.super_cookie(), door=tsw.MAIN_DOOR))).status_code, 401)
        ok = run(listener.maintenance_peer_records(tsw.greq(key=KEY, door=tsw.MAIN_DOOR)))
        self.assertTrue(ok.content["records"]["SITE-B"]["on"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
