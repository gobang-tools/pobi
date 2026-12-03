"""Protocol fixtures for the physical-device-only iOS shop launcher."""
import hashlib
import json
import os
import plistlib
import subprocess
import unittest
from unittest.mock import patch

import executors
import ios_shop_usb as usb
import shopping


UDID = "00008101-000abcdef0000012"
OTHER_UDID = "00008102-000abcdef0000013"
IDENTIFIER = "65ccef1f-de0e-41eb-98ef-81a56d10bf44"
OTHER_ID = "65ccef1f-de0e-41eb-98ef-81a56d10bf45"
PIN = hashlib.sha256(UDID.lower().replace("-", "").encode()).hexdigest()
URL = "file:///private/var/containers/Bundle/Application/example/Shop%20Example.app/"
EXE = "file:///var/containers/Bundle/Application/example/Shop%20Example.app/Shop"
FAKE_CHILD = "DEVICECTL_CHILD_TEST_DO_NOT_FORWARD"


def usb_node(serial):
    return {"idVendor": 1452, "USB Product Name": "iPhone", "USB Serial Number": serial}


def device(identifier=IDENTIFIER, udid=UDID):
    return {"identifier": identifier, "hardwareProperties": {"udid": udid},
            "connectionProperties": {"transportType": "wired"}}


class Mac:
    def __init__(self, place="coupang"):
        self.place = place
        self.nodes = [{"IORegistryEntryChildren": [usb_node(OTHER_UDID), usb_node(UDID.upper().replace("-", ""))]}]
        self.listing = [device()]
        self.lock = {"deviceIdentifier": IDENTIFIER, "passcodeRequired": False, "unlockedSinceBoot": True}
        self.apps = {"deviceIdentifier": IDENTIFIER, "apps": [{"bundleIdentifier": usb.BUNDLES[place], "url": URL}]}
        self.launch = {"deviceIdentifier": IDENTIFIER,
                       "process": {"processIdentifier": 1234, "executable": EXE},
                       "launchOptions": {"activatedWhenStarted": True}}
        self.calls = []
        self.after = None
        self.fail = None

    def __call__(self, argv, *, env=None):
        self.calls.append(tuple(argv))
        if self.fail and self.fail in argv:
            raise subprocess.CalledProcessError(1, "private upstream detail")
        if self.after:
            self.after(argv)
        if argv == usb.IOREG:
            return plistlib.dumps(self.nodes).decode()
        assert argv[:2] == ["xcrun", "devicectl"] and argv[argv.index("--json-output") + 1] == "-"
        assert env is not None and FAKE_CHILD not in env
        if argv[2:4] == ["list", "devices"]:
            assert UDID in argv[argv.index("--filter") + 1] and OTHER_UDID not in argv
            result = {"devices": self.listing}
        else:
            assert argv[argv.index("--device") + 1] == IDENTIFIER
            if "lockState" in argv:
                result = self.lock
            elif "apps" in argv:
                assert "--include-default-apps" in argv and "--bundle-id" in argv and argv[-1] == usb.BUNDLES[self.place]
                result = self.apps
            elif "launch" in argv:
                assert "--activate" in argv and "--terminate-existing" not in argv
                assert argv[-1] == usb.BUNDLES[self.place] and "--environment-variables" not in argv
                result = self.launch
            else:
                raise AssertionError("unexpected devicectl command")
        return json.dumps({"info": {"outcome": "success"}, "result": result})


class IOSShopUSBTests(unittest.TestCase):
    def run_mac(self, mac, check=lambda: True, pin=PIN):
        with patch.dict(os.environ, {"POBI_IOS_USB_SHA256": pin, "POBI_IOS_AX_PROBE": "1",
                                     FAKE_CHILD: "hidden fixture value"}), patch.object(executors, "_run", mac):
            return executors.execute({"kind": "ios_shop", "place": mac.place}, is_current=check)

    def test_exact_installed_app_launch_confirmed_and_manual_handoff_on_both_shops(self):
        for place in usb.BUNDLES:
            with self.subTest(place=place):
                mac = Mac(place)
                outcome = self.run_mac(mac)
                self.assertEqual(outcome, shopping.ios_shop_handoff(place, "usb_opened"))
                self.assertTrue(shopping.is_shop_outcome("ios_shop", place, *outcome))
                self.assertFalse(executors.is_public_outcome("ios_shop", place, *outcome))
                self.assertFalse(shopping.is_shop_outcome("android_shop", place, *outcome))
                self.assertEqual(outcome[:2], ("needs_user", ""))
                self.assertEqual(sum("launch" in a for a in mac.calls), 1)
                launch = next(a for a in mac.calls if "launch" in a)
                if place == "coupang":
                    self.assertIn("--payload-url", launch)
                    self.assertEqual(launch[launch.index("--payload-url") + 1],
                                     "https://www.coupang.com/mlp/web/mlp-landing-page?landingId=3712"
                                     "&sourceType=gm_crm_goldbox&subSourceType=gm_crm_gwsrtcut")
                    self.assertIn("골드박스", outcome[2])
                else:
                    self.assertNotIn("--payload-url", launch)
                    self.assertNotIn("골드박스", outcome[2])
                self.assertEqual(sum("devices" in a for a in mac.calls), 3)
                self.assertNotIn(IDENTIFIER, str(outcome))
                self.assertNotIn(EXE, str(outcome))

    def test_ioreg_single_dictionary_registry_root_resolves_its_phone_child(self):
        mac = Mac("toss")
        mac.nodes = mac.nodes[0]
        self.assertEqual(self.run_mac(mac), shopping.ios_shop_handoff("toss", "usb_opened"))

    def test_invalid_pin_wrong_missing_duplicate_similar_nonapple_or_nonphone_never_launch(self):
        for pin in ("", "test", "x" * 64, PIN + "\n"):
            mac = Mac()
            self.assertEqual(self.run_mac(mac, pin=pin), shopping.ios_shop_handoff("coupang", "usb_pin"))
            self.assertFalse(mac.calls)
        for nodes in ([], [usb_node(OTHER_UDID)], [usb_node(UDID)] * 2,
                      [dict(usb_node(UDID), idVendor=5)], [dict(usb_node(UDID), **{"USB Product Name":"iPad"})]):
            with self.subTest(nodes=nodes):
                mac = Mac()
                mac.nodes = nodes
                self.assertEqual(self.run_mac(mac), shopping.ios_shop_handoff("coupang", "usb_missing"))
                self.assertEqual(mac.calls, [tuple(usb.IOREG)])

    def test_coredevice_stale_ambiguous_wifi_and_wrong_device(self):
        for listing in ([], [device()] * 2, [device("alias")], [device(udid=OTHER_UDID)],
                        [dict(device(), connectionProperties={"transportType": "localNetwork"})]):
            mac = Mac()
            mac.listing = listing
            self.assertEqual(self.run_mac(mac), shopping.ios_shop_handoff("coupang", "usb_binding"))
            self.assertFalse(any("--device" in a for a in mac.calls))

    def test_locked_or_unreadable_lock_and_incomplete_installation(self):
        for fields, status in (({"passcodeRequired":True}, "usb_locked"),
                               ({"unlockedSinceBoot":False}, "usb_locked"),
                               ({"deviceIdentifier":OTHER_ID}, "usb_lock_unknown"),
                               ({"passcodeRequired":0}, "usb_lock_unknown")):
            mac = Mac()
            mac.lock.update(fields)
            self.assertEqual(self.run_mac(mac), shopping.ios_shop_handoff("coupang", status))
            self.assertFalse(any("apps" in a for a in mac.calls))
        for apps in ([], [{}], [{"bundleIdentifier": usb.BUNDLES["toss"], "url": URL}],
                     [{"bundleIdentifier": usb.BUNDLES["coupang"], "url": "https://example.org/app"}],
                     [{"bundleIdentifier": usb.BUNDLES["coupang"], "url": URL}] * 2):
            mac = Mac()
            mac.apps["apps"] = apps
            self.assertEqual(self.run_mac(mac), shopping.ios_shop_handoff("coupang", "usb_app"))
            self.assertFalse(any("launch" in a for a in mac.calls))
        mac = Mac()
        mac.apps["deviceIdentifier"] = OTHER_ID
        self.assertEqual(self.run_mac(mac), shopping.ios_shop_handoff("coupang", "usb_app"))
        self.assertFalse(any("launch" in a for a in mac.calls))

    def test_disconnect_before_or_after_launch_discards_confirmation(self):
        for stage in ("apps", "launch"):
            mac = Mac()
            mac.after = lambda argv: mac.nodes.clear() if stage in argv else None
            self.assertEqual(self.run_mac(mac), shopping.ios_shop_handoff("coupang", "usb_missing"))
            self.assertEqual(sum("launch" in a for a in mac.calls), int(stage == "launch"))

    def test_changed_core_identifier_or_uncertain_reply_has_no_positive_result(self):
        mac = Mac()
        mac.after = lambda argv: mac.listing.__setitem__(0, device(OTHER_ID)) if "apps" in argv else None
        self.assertEqual(self.run_mac(mac), shopping.ios_shop_handoff("coupang", "usb_binding"))
        self.assertFalse(any("launch" in a for a in mac.calls))
        for fields in ({"deviceIdentifier": OTHER_ID}, {"process": {"processIdentifier": 0, "executable": EXE}},
                       {"launchOptions": {}}, {"launchOptions": None},
                       {"launchOptions": {"activatedWhenStarted": False}},
                       {"process": {"processIdentifier": True, "executable": EXE}},
                       {"process": {"processIdentifier": 2, "executable": EXE.replace("Shop%20Example", "Other")}},
                       {"process": {"processIdentifier": 2, "executable": EXE.replace("file:///", "file://example/")}},
                       {"process": {"processIdentifier": 2, "executable": EXE.replace("/Shop%20Example", "/../Shop%20Example")}}):
            mac = Mac()
            mac.launch.update(fields)
            self.assertEqual(self.run_mac(mac), shopping.ios_shop_handoff("coupang", "usb_launch"))

    def test_cancel_before_or_after_launch_and_cli_errors_are_private(self):
        for stage in ("apps", "launch"):
            mac = Mac()
            self.assertEqual(self.run_mac(mac, lambda: not any(stage in a for a in mac.calls)), executors.STALE)
            self.assertEqual(sum("launch" in a for a in mac.calls), int(stage == "launch"))
        for stage, expected in (("devices", "usb_binding"), ("lockState", "usb_lock_unknown"),
                                ("apps", "usb_app"), ("launch", "usb_launch")):
            mac = Mac()
            mac.fail = stage
            self.assertEqual(self.run_mac(mac), shopping.ios_shop_handoff("coupang", expected))
