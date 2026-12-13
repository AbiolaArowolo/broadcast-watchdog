# File:         zixi_fixtures.py
# Purpose:      Realistic replies of the Zixi Broadcaster's JSON pages for the tests, in the exact shapes read from the device on 2026-11-18 (HAR captures and a read-only look from Core), with
#               the values rounded and everything that identifies a device or a customer replaced: the licence and host ids are made up, and each output's remote address is a documentation
#               address (203.0.113.x) so a test can prove it never reaches a card, a log or a mail. Also a fake link that answers those pages and can be told to fail in each way the real
#               device fails.
# Inputs:       None. Plain functions returning fresh dicts, so a test may edit its own copy.
# Outputs:      The replies, a FakeLink with the same four members as zixi_feed.ZixiLink (signed_in, login, forget, get_json).
# Dependencies: core-listener/app/zixi_feed.py (for ZixiError and the page list).
import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core-listener"))
zixi_feed = importlib.import_module("app.zixi_feed")

MAIN, BACKUP = "MAIN STREAM", "BACKUP STREAM"
LICENCE_ID = "dead-beef-9000-1111-2222"
REMOTE_HOSTS = ("203.0.113.10", "203.0.113.11")


def status_doc(in_kbps=10033, out_kbps=10041, inputs=2, outputs=2):
    return {"startup": True, "id": "made-up-id", "hostid": "", "zlm_hostid": "made-up-host-id", "active_lic": "yes", "start_time": "2026-Jan-19 19:42:58", "up_time": "7259:26:40",
            "inputs": inputs, "max_inputs": 20000, "outputs": outputs, "max_outputs": 20000, "remote_in_kbps": 0, "local_in_kbps": in_kbps, "remote_out_kbps": out_kbps, "local_out_kbps": 0,
            "http_out_kbps": 0, "kbytes_sent": 32590330730, "kbytes_received": 32599929085,
            "licensing": {"status": False, "version": "2.2", "zec": False, "licenses": [{"name": "license", "id": LICENCE_ID, "used": "", "limit": "Enabled", "exp": "permanent", "error": "", "info": LICENCE_ID}]},
            "machine": {"platform": "Linux 64bit", "installed_cpus": 1, "number_of_cores": 4, "logical_cpus": 4, "cpu_brand": "Cortex-A76", "cpu_vendor": "ARM", "vm": False,
                        "machine_model": "Raspberry Pi 5 Model B Rev 1.0", "machine_manufacturer": "", "ram_installed": 8450621440},
            "os": {"caption": "Debian GNU/Linux 12 (bookworm)", "build": "6.6.31+rpt-rpi-2712", "arch": "aarch64"}}


def history_doc(in_kbps=9944, out_kbps=9943, points=720, dip=None):
    """status.json?full=1: the light reply plus two lists of [milliseconds before now, kbit/s], oldest first. `dip` = (first point, how many) forces those points to 0 (a 15 s outage is 3)."""
    doc = status_doc()
    doc["input_bitrate_history"] = [[-(points - 1 - i) * 5003 - 336, in_kbps] for i in range(points)]
    doc["output_bitrate_history"] = [[-(points - 1 - i) * 5003 - 336, out_kbps] for i in range(points)]
    if dip:
        start, count = dip
        for i in range(start, start + count):
            doc["input_bitrate_history"][i][1] = 0
            doc["output_bitrate_history"][i][1] = 0
    return doc


def sys_load_doc(cpu=14.9, memory=30.5, disk_free=0.8285):
    return {"disk_space": disk_free, "disk_capacity": 125578829824, "disk_available": 104042479616, "cpu_load": cpu, "memory_use": memory, "cpu_limit": 90, "mem_limit": 90, "gpu_limit": 90,
            "disk_limit": 85, "up_time": 26134000, "now": {"year": 2026, "month": 11, "day": 18, "hour": 7, "min": 9, "sec": 37}}


def _input(label, port, kbps, status="Connected", error="None", alerts=0):
    return {"id": label, "oid": 1, "remote_id": "", "source": f"224.1.1.1:{port}", "remote_ip": "127.0.0.1", "status": status, "error": error, "extended_error": "", "error_code": 0, "clients": 1,
            "latency": 0, "rtt": "0/1", "bitrate": int(kbps * 1000), "device": "made-up", "app": "made-up", "build": 46249, "maxbitrate": 8000000, "stream_alerts": alerts, "permanent": True,
            "up_time": "1559:39:38", "up_time_seconds": 5614778, "connections": 3, "disconnections": 2, "type_code": 1, "type": "UDP", "type_string": "UDP", "analyze": False, "tr101": []}


def streams_doc(main_kbps=5111.8, backup_kbps=5010.4, main_status="Connected", backup_status="Connected"):
    items = [_input(BACKUP, 5004, backup_kbps, backup_status), _input(MAIN, 5005, main_kbps, main_status)]
    return {"pages": 1, "page": 1, "count": len(items), "bx": "made-up-box", "now_utc": "2026-11-18T12:10:58.504480Z", "streams": items}


def _output(oid, name, stream, host, kbps, status="Connected", alerts=0):
    return {"id": oid, "oid": 1, "ip": host, "host": host, "status": status, "stream_id": stream, "requested_stream_id": stream, "type": "Push", "type_code": 20, "up_time_seconds": 1079797,
            "connections": 14, "disconnections": 13, "alerts": alerts, "name": name, "remote_id": "made-up-remote", "device": "made-up", "app": "made-up", "build": 45243, "brand": "zixi",
            "bitrate": int(kbps * 1000), "latency": 4000, "maxbitrate": 0, "port": "2088", "rtt": "5/1", "up_time": "299:56:37", "error_code": 0, "error_string": "None",
            "extended_error_string": "", "permanent": True}


def outputs_doc(main_kbps=4997.2, backup_kbps=5051.2, main_status="Connected", backup_status="Connected"):
    items = [_output("zixi_push.1729400233", "To_Zixi_Primary", MAIN, REMOTE_HOSTS[0], main_kbps, main_status),
             _output("zixi_push.1848719253", "To_Zixi_Backup", BACKUP, REMOTE_HOSTS[1], backup_kbps, backup_status)]
    return {"pages": 1, "page": 1, "count": len(items), "outputs": items}


def input_stats_doc(dropped=0, kbps=5010.4):
    return {"up_time": 5614781, "connected": True, "id": BACKUP, "remote_id": "", "net": {"out_of_order": 0, "dropped": dropped, "duplicates": 0, "total_packets": 2758304517, "packet_rate": 491,
            "rtt": 0, "jitter": 2, "bitrate": int(kbps * 1000), "burst_loss": 0, "loss_millipercent": 0, "ipg_max": 7180, "ipg_avg": 181}, "arq": {"lost": 0, "recovered": 0},
            "tr101_status": {"p1_ok": True, "p2_ok": True}}


def output_stats_doc(lost=923, recovered=949781, rtt=5, loss_millipercent=0):
    return {"permanent": True, "connected": True, "up_time": 1079896, "error_code": 0, "bytes_sent": 559026710598, "send_errors": 0, "stream": MAIN,
            "net": {"dropped": 950704, "duplicates": 0, "packets": 531904637, "packet_rate": 505, "jitter": 2, "bitrate": 4154261, "burst_loss": 0, "rtt": rtt, "loss_millipercent": loss_millipercent},
            "arq": {"lost": lost, "recovered": recovered, "congestion": 0, "resent": 2620576}, "fec": {"sent": 0, "received": 0, "recovered": 0}}


def udp_doc(rcvbuf=10126):
    return {"stats": ["Udp6IgnoredMulti\t55838", "UdpInErrors\t10126", "UdpNoPorts\t851834", f"UdpRcvbufErrors\t{rcvbuf}", "UdpSndbufErrors\t2381"]}


def network_doc():
    return {"local_ip": "made-up", "devices": [{"name": "eth0", "active": True, "speed_value": 1000, "full_duplex": True, "mtu": 1500}]}


class FakeLink:
    """Answers the pages from the docs above. `docs` may be edited per test; `fail` maps a path prefix to a ZixiError kind to raise; `login_error` makes the sign-in fail."""

    def __init__(self):
        self.docs = {"/status.json": status_doc(), "/status.json?full=1": history_doc(), "/sys_load.json": sys_load_doc(), zixi_feed.STREAMS_PATH: streams_doc(), zixi_feed.OUTPUTS_PATH: outputs_doc(),
                     "/network_data.json": network_doc(), "/query_udp_stats.json": udp_doc(), "input": input_stats_doc(), "output": output_stats_doc()}
        self.calls, self.logins, self.fail, self.login_error, self._in = [], 0, {}, None, False

    @property
    def signed_in(self):
        return self._in

    def forget(self):
        self._in = False

    def login(self, user, password):
        self.logins += 1
        self._in = False
        if self.login_error:
            raise zixi_feed.ZixiError(self.login_error)
        self._in = True

    def expire(self):
        """The device forgot the session: the next page says 'sign in again'."""
        self._expired = True

    def get_json(self, path):
        self.calls.append(path)
        endpoint = path.split("?")[0]
        if endpoint not in zixi_feed.READ_ENDPOINTS:
            raise zixi_feed.ZixiError("bad_reply", "not a read-only page")
        if getattr(self, "_expired", False):
            self._expired, self._in = False, False
            raise zixi_feed.ZixiError("session")
        for prefix, kind in self.fail.items():
            if path.startswith(prefix):
                raise zixi_feed.ZixiError(kind)
        if endpoint == "/input_stream_stats.json":
            return dict(self.docs["input"])
        if endpoint == "/output_stream_stats.json":
            return dict(self.docs["output"])
        return dict(self.docs[path])
