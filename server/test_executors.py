"""Protocol fixtures exercise the executor entry point without pairing or driving a phone."""
import json
import shlex
import subprocess
import sys
import unittest
from unittest.mock import patch

import executors as ex


PLACE = ex.PLACES["서울역"]
WEB = {"kind": "web_place", "place": PLACE.name}
PHONE = {"kind": "android_place", "place": PLACE.name}
TARGET = "AB" * 16
MAP_ACTIVITY = ex.MAPS + "/" + ex.ACTIVITY


def station_sheet():
    xml = f"""<?xml version="1.0"?><hierarchy>
      <node resource-id="{ex.MAPS}:id/custom_slider_container">
        <node resource-id="{ex.MAPS}:id/content_container">
          <node class="android.widget.LinearLayout">
            <node class="android.widget.LinearLayout">
              <node class="android.widget.TextView" text="서울역"/>
            </node>
            <node class="android.widget.LinearLayout"><node class="android.widget.FrameLayout">
              <node resource-id="{ex.MAPS}:id/transit_station_share_icon"
                    class="android.widget.Button" clickable="true" enabled="true"/>
            </node></node>
          </node>
        </node>
      </node>
      <node resource-id="{ex.MAPS}:id/mod_search_omnibox_layout">
        <node resource-id="{ex.MAPS}:id/search_omnibox_one_google_account_disc">
          <node resource-id="{ex.MAPS}:id/selected_account_disc" class="android.widget.FrameLayout"
                clickable="true" content-desc="테스트 계정으로 로그인함. 계정 및 설정"/>
        </node>
      </node>
    </hierarchy>"""
    return xml.replace("<node ", f'<node package="{ex.MAPS}" ')


class Browser:
    def __init__(self):
        self.calls = []
        self.authentication = "token"
        self.status = {"profile": "openclaw", "driver": "openclaw", "transport": "cdp",
                       "attachOnly": False, "cdpUrl": "http://127.0.0.1:18800"}
        self.tab = {"targetId": TARGET}
        self.navigation = {"ok": True, "targetId": TARGET, "url": PLACE.url, "result": True}
        self.loaded = {"ok": True, "targetId": TARGET, "url": PLACE.url}
        self.proof = self.navigation.copy()

    def __call__(self, argv):
        self.calls.append(argv)
        if argv == ["openclaw", "config", "get", "gateway.auth.mode", "--json"]:
            return json.dumps(self.authentication)
        assert argv[:7] == ["openclaw", "browser", "--browser-profile", "openclaw", "--port", "18789", "--json"]
        key = argv[7]
        if key == "evaluate":
            if "location.replace(" in argv[-1]:
                return json.dumps(self.navigation)
            if "window.close()" in argv[-1]:
                return json.dumps({"ok": True})
            return json.dumps(self.proof)
        return json.dumps({"status": self.status, "open": self.tab, "wait": self.loaded}[key])


class Phone:
    def __init__(self):
        self.calls = []
        self.listing = "List of devices attached\nserial-01 device usb:1-3 product:p transport_id:2\n"
        self.serial = "serial-01"
        self.trust = '  User "Owner" (id=0, flags=0x13) (current): trustState=UNTRUSTED, deviceLocked=0'
        self.home = "example.launcher/.Home"
        self.focus = self.home
        self.secondary = ""
        self.display_info = ""
        self.after_launch = MAP_ACTIVITY
        self.after_dump = MAP_ACTIVITY
        self.map_handler = MAP_ACTIVITY
        self.focus_after_resolve = None
        self.xml = ('<?xml version="1.0"?><hierarchy><node package="' + ex.MAPS +
                    '" resource-id="' + ex.MAPS + ':id/place_page_title" '
                    'class="android.widget.TextView" text="서울역" password="false"/></hierarchy>')
        self.launch = "Status: ok\nComplete\n"
        self.mark_reply = "Broadcast completed: result=1\n"

    def __call__(self, argv):
        self.calls.append(argv)
        assert argv[:5] == ["adb", "-H", "127.0.0.1", "-P", "5037"]
        if argv[5:] == ["devices", "-l"]:
            return self.listing
        assert argv[5:7] == ["-t", "2"]
        args = argv[7:]
        if args == ["get-serialno"]:
            return self.serial
        if args == ["shell", "am", "get-current-user"]:
            return "0"
        if args == ["shell", "dumpsys", "trust"]:
            return self.trust
        if args == ["shell", "dumpsys", "window", "displays"]:
            return self.secondary + "  Display: mDisplayId=0 (organized)\n  mCurrentFocus=Window{ab899 u0 " + self.focus + "}\n"
        if args == ["shell", "dumpsys", "display"]:
            return self.display_info
        if args[:4] == ["shell", "cmd", "package", "resolve-activity"]:
            if "android.intent.action.VIEW" in args:
                if self.focus_after_resolve is not None:
                    self.focus = self.focus_after_resolve
                return self.map_handler
            return self.home
        if args[:3] == ["shell", "am", "broadcast"]:
            return self.mark_reply
        if args[:4] == ["shell", "am", "start", "-W"]:
            self.focus = self.after_launch
            return self.launch
        if args == ["shell", "-tt", "uiautomator", "dump", "/dev/tty"]:
            self.focus = self.after_dump
            return self.xml
        raise AssertionError("unexpected device command")


class ExecutorTests(unittest.TestCase):
    def setUp(self):
        self.enter_context(patch.dict(ex.os.environ, {"POBI_ANDROID_SERIAL": "serial-01",
                                                     "POBI_OPENCLAW_PORT": "18789",
                                                     "POBI_IOS_AX_PROBE": "0"}))
        self.enter_context(patch.object(ex.time, "sleep"))
        self.local = self.enter_context(patch.object(ex, "_cdp_confirms_tab", return_value=True))

    def enter_context(self, ctx):
        value = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        return value

    def run_web(self, browser, **kwargs):
        with patch.object(ex, "_run", browser):
            return ex.execute(WEB, **kwargs)

    def run_android(self, phone, **kwargs):
        with patch.object(ex, "_run", phone):
            return ex.execute(PHONE, **kwargs)

    def test_web_requires_confirmed_local_tab_and_final_verified_result(self):
        browser = Browser()
        self.assertEqual(self.run_web(browser), ex.web_result(PLACE))
        self.local.assert_called_once_with(18800, TARGET)
        self.assertEqual(browser.calls[2][7:], ["open", "about:blank"])
        self.assertIn("location.replace(", browser.calls[3][-1])
        self.assertIn("document.querySelector('h1')", browser.calls[5][-1])
        self.assertIn("window.close()", browser.calls[-1][-1])
        self.assertTrue(all(a[8:10] == ["--target-id", TARGET] for a in browser.calls[3:]))

    def test_redirect_wrong_entity_changed_tab_and_non_boolean_proof(self):
        for key, value in (("url", PLACE.url + "?private=secret"), ("targetId", "CD" * 16),
                           ("result", False), ("result", "true"), ("ok", False)):
            with self.subTest(key=key, value=value):
                b = Browser()
                b.proof[key] = value
                expected = ex.WEB_TAB_CHANGED if key == "url" else ex.WEB_UNKNOWN
                self.assertEqual(self.run_web(b), expected)
                self.assertFalse(any("close" in a for a in b.calls))
        b = Browser()
        b.navigation["result"] = False
        self.assertEqual(self.run_web(b), ex.WEB_TAB_CHANGED)
        self.assertNotIn("wait", [a[7] for a in b.calls[1:]])
        self.assertFalse(any("document.querySelector('h1')" in a[-1] for a in b.calls))
        b = Browser()
        b.navigation["url"] = "https://other.invalid/"
        self.assertEqual(self.run_web(b), ex.WEB_TAB_CHANGED)
        self.assertNotIn("wait", [a[7] for a in b.calls[1:]])
        b = Browser()
        b.loaded["targetId"] = "CD" * 16
        self.assertEqual(self.run_web(b), ex.WEB_UNKNOWN)
        self.assertFalse(any("document.querySelector('h1')" in a[-1] for a in b.calls))
        self.assertTrue(ex.is_public_outcome("web_place", PLACE.name, *ex.WEB_TAB_CHANGED))

    def test_remote_unmanaged_and_unbound_tabs_never_navigate(self):
        for key, value in (("driver", "existing-session"), ("cdpUrl", "http://somehost:18800"),
                           ("attachOnly", True), ("profile", "user")):
            b = Browser()
            b.status[key] = value
            self.assertEqual(self.run_web(b), ex.BROWSER_WAIT)
            self.assertEqual(len(b.calls), 2)
        b = Browser()
        b.authentication = "none"
        self.assertEqual(self.run_web(b), ex.BROWSER_WAIT)
        self.assertEqual(len(b.calls), 1)
        b = Browser()
        self.local.return_value = False
        self.assertEqual(self.run_web(b), ex.WEB_TAB_CHANGED)
        self.assertEqual([a[7] for a in b.calls[1:]], ["status", "open"])

    def test_browser_never_closes_an_ambiguous_tab(self):
        b = Browser()
        b.tab["targetId"] = "abc"
        self.assertEqual(self.run_web(b), ex.BROWSER_WAIT)
        self.assertEqual([a[7] for a in b.calls[1:]], ["status", "open"])

    def test_lease_loss_prevents_navigation_and_still_closes_own_tab(self):
        b = Browser()
        self.assertEqual(self.run_web(b, is_current=lambda: not any("open" in a for a in b.calls)), ex.STALE)
        self.assertEqual([a[7] for a in b.calls[1:]], ["status", "open", "evaluate"])
        self.assertIn("window.close()", b.calls[-1][-1])

    def test_bounded_subprocess_output(self):
        with patch.object(ex, "LIMIT", 12):
            self.assertEqual(ex._run([sys.executable, "-c", "print(12345)"]), "12345\n")
            with self.assertRaisesRegex(ValueError, "output limit"):
                ex._run([sys.executable, "-c", "print('x' * 200000)"])

    def test_short_android_activity_and_full_name_identify_same_launcher(self):
        p = Phone()
        p.focus = "example.launcher/example.launcher.Home"
        self.assertEqual(self.run_android(p), ex.android_result(PLACE))

    def test_physical_screen_with_scrcpy_projection(self):
        mirror = "  Display: mDisplayId=10\n  mCurrentFocus=null\n"
        info = ('  mBaseDisplayInfo=DisplayInfo{"scrcpy", displayId 10, displayGroupId 0, FLAG_PRIVATE, '
                'type VIRTUAL, uniqueId "virtual:com.android.shell,2000,scrcpy,4", owner com.android.shell (uid 2000)}')
        p = Phone()
        p.secondary, p.display_info = mirror, info
        self.assertEqual(self.run_android(p), ex.android_result(PLACE))
        launch = next(args for args in p.calls if "start" in args)
        self.assertEqual(launch[launch.index("--display") + 1], "0")
        for other, descriptor in (
            (mirror, ""), (mirror, info.replace("displayId 10,", "displayId 11,")),
            (mirror, info.replace("type VIRTUAL", "type EXTERNAL")),
            (mirror, info.replace("owner com.android.shell (uid 2000)", "owner example.other (uid 10010)")),
            (mirror, info.replace(",2000,scrcpy,", ",10010,scrcpy,")),
            (mirror.replace("=null", "=Window{ab12 u0 example.other/.Main}"), info),
            (mirror + mirror.replace("=10", "=11"), info),
            (mirror.replace("=10", "=0"), info),
        ):
            with self.subTest(secondary=other, descriptor=descriptor):
                p = Phone()
                p.secondary, p.display_info = other, descriptor
                self.assertEqual(self.run_android(p), ex.ANDROID_BUSY)
                self.assertFalse(any("start" in cmd or "uiautomator" in cmd for cmd in p.calls))

    def test_android_success_requires_title_and_local_package_intent(self):
        p = Phone()
        self.assertEqual(self.run_android(p), ex.android_result(PLACE))
        launch = next(a for a in p.calls if "start" in a)
        self.assertEqual(launch[-4:-1], ["-p", ex.MAPS, "-d"])
        url = ("https://www.google.com/maps/search/?api=1&query=%EC%84%9C%EC%9A%B8%EC%97%AD"
               "&query_place_id=ChIJlU6-zWiifDURBCDQ_VkAI7s")
        self.assertEqual(launch[-1], shlex.quote(url))
        self.assertNotIn("input", [word for args in p.calls for word in args])
        self.assertEqual(sum("uiautomator" in a for a in p.calls), 1)

    def test_other_places_keep_name_and_coordinates_when_no_verified_place_id(self):
        for name in ("부산역", "광화문"):
            p = Phone()
            p.xml = p.xml.replace("서울역", name)
            with self.subTest(name=name), patch.object(ex, "_run", p):
                place = ex.PLACES[name]
                self.assertEqual(ex.execute(dict(PHONE, place=name)), ex.android_result(place))
                launch = next(a for a in p.calls if "start" in a)
                uri, = shlex.split(launch[-1])
                self.assertEqual(uri, f"geo:{place.latitude},{place.longitude}?q=" + ex.quote(name))

    def test_android_requires_the_requested_maps_handler_before_opening_a_link(self):
        for response in ("No activity found", "", "other.example/.Maps", "invalid response"):
            with self.subTest(response=response):
                phone = Phone()
                phone.map_handler = response
                state, result, detail = self.run_android(phone)
                self.assertEqual(("needs_user", ""), (state, result))
                self.assertIn("지도 링크를 열 수", detail)
                self.assertTrue(ex.is_public_outcome("android_place", "서울역", state, result, detail))
                self.assertFalse(any("start" in args or "uiautomator" in args for args in phone.calls))
        phone = Phone()
        phone.map_handler = "priority=0\n" + ex.MAPS + "/.MapsLinkHandler"
        self.assertEqual(self.run_android(phone), ex.android_result(PLACE))
        resolve, launch = [args for args in phone.calls if "android.intent.action.VIEW" in args]
        self.assertEqual(resolve[resolve.index("-a"):], launch[launch.index("-a"):])

    def test_foreground_change_during_map_resolution_stops_the_launch(self):
        phone = Phone()
        phone.focus_after_resolve = "com.android.settings/.Settings"
        self.assertEqual(self.run_android(phone), ex.ANDROID_BUSY)
        self.assertFalse(any("start" in args or "uiautomator" in args for args in phone.calls))

    def test_link_command_errors_distinguish_unavailable_maps_from_lost_usb(self):
        for stage in ("resolve-activity", "start"):
            for disconnect in (False, True):
                with self.subTest(stage=stage, disconnect=disconnect):
                    phone = Phone()

                    def adapter(args):
                        if stage in args and "android.intent.action.VIEW" in args:
                            if disconnect:
                                phone.listing = ""
                            raise subprocess.CalledProcessError(1, "adb")
                        return phone(args)

                    expected = ex.DEVICE_WAIT if disconnect else ex.MAP_LINK_UNAVAILABLE
                    self.assertEqual(self.run_android(adapter), expected)
                    self.assertFalse(any("uiautomator" in args for args in phone.calls))
        phone = Phone()
        phone.launch = "Status: timeout"
        self.assertEqual(self.run_android(phone), ex.MAP_LINK_UNAVAILABLE)
        self.assertFalse(any("uiautomator" in args for args in phone.calls))

    def test_wrong_device_multiple_device_and_revoked_transport(self):
        for listing in ("", "serial-01 unauthorized transport_id:2", "serial-01 device transport_id:2",
                        "serial-01 device transport_id:2\nsecond device transport_id:4"):
            p = Phone()
            p.listing = listing
            self.assertEqual(self.run_android(p), ex.DEVICE_WAIT)
            self.assertEqual(len(p.calls), 1)
        p = Phone()
        p.serial = "replaced"
        self.assertEqual(self.run_android(p), ex.DEVICE_WAIT)
        self.assertFalse(any("start" in a for a in p.calls))

    def test_locked_or_busy_phone_does_not_start_search(self):
        for attribute, value in (("trust", "unknown"), ("trust", Phone().trust.replace("Locked=0", "Locked=1")),
                                 ("focus", "private.example/.Wallet")):
            p = Phone()
            setattr(p, attribute, value)
            self.assertEqual(self.run_android(p), ex.ANDROID_BUSY)
            self.assertFalse(any("start" in a or "uiautomator" in a for a in p.calls))

    def test_home_marker_is_scoped_to_exact_foreground_usb_app_and_next_task_version(self):
        task = dict(PHONE, id="44bd8a1d-1134-47aa-804e-10e87750cd24", version=8)
        for package in ex.POBI_PACKAGES:
            p = Phone()
            p.focus = package + "/dev.pobi.pobi_mobile.MainActivity"
            with patch.object(ex, "_run", p):
                self.assertEqual(ex.execute(task), ex.ANDROID_HANDOFF)
                broadcasts = [a[7:] for a in p.calls if "broadcast" in a]
                self.assertEqual(broadcasts, [["shell", "am", "broadcast", "--user", "0",
                    "--receiver-registered-only", "-a", ex.HANDOFF_ACTION, "-p", package,
                    "--es", "task", task["id"], "--ei", "version", "9"]])
                self.assertFalse(any("start" in a or "uiautomator" in a for a in p.calls))
                p.mark_reply = "Broadcast completed: result=0"
                self.assertEqual(ex.execute(task), ex.ANDROID_BUSY)
        for focus, locked, identifier in (("elsewhere/.Main", False, task["id"]),
                (p.focus, True, task["id"]), (p.focus, False, "malformed"),
                (package + "/other.Activity", False, task["id"])):
            p = Phone()
            p.focus = focus
            if locked:
                p.trust = p.trust.replace("Locked=0", "Locked=1")
            with patch.object(ex, "_run", p):
                self.assertEqual(ex.execute(dict(task, id=identifier)), ex.ANDROID_BUSY)
            self.assertFalse(any("broadcast" in a or "start" in a or "uiautomator" in a for a in p.calls))

    def test_foreground_changes_before_or_during_proof(self):
        p = Phone()
        p.after_launch = "private.example/.Account"
        expected = ("needs_user", "", "Google 지도가 계속 앞에 열려 있는지 확인할 수 없어 멈췄습니다. 지정한 안드로이드에서 기본 홈 화면 또는 Google 지도를 열고 이어 주세요.")
        self.assertEqual(self.run_android(p), expected)
        self.assertFalse(any("uiautomator" in a for a in p.calls))
        for title in ("서울역", "다른 장소"):
            with self.subTest(title=title):
                p = Phone()
                p.xml = p.xml.replace("서울역", title)
                p.after_dump = "private.example/.Account"
                self.assertEqual(self.run_android(p), expected)
                self.assertEqual(sum("uiautomator" in a for a in p.calls), 1)
        self.assertTrue(ex.is_public_outcome("android_place", "서울역", *expected))

    def test_system_permission_window_stops_at_foreground_metadata(self):
        for package in ("com.android.permissioncontroller", "com.google.android.permissioncontroller"):
            prompt = package + "/com.android.permissioncontroller.permission.ui.GrantPermissionsActivity"
            for before_open in (True, False):
                with self.subTest(package=package, before_open=before_open):
                    phone = Phone()
                    if before_open:
                        phone.focus = prompt
                    else:
                        phone.after_launch = prompt
                    self.assertEqual(self.run_android(phone), ex.MAP_PRIVATE)
                    self.assertEqual(sum("start" in cmd for cmd in phone.calls), int(not before_open))
                    self.assertFalse(any("uiautomator" in cmd or "input" in cmd for cmd in phone.calls))

    def test_search_box_wrong_title_and_hidden_title_never_complete(self):
        for before, after in (("place_page_title", "search_box"), ("서울역", "부산역"),
                              ("text=", 'visible-to-user="false" text=')):
            p = Phone()
            p.xml = p.xml.replace(before, after)
            self.assertEqual(self.run_android(p), ex.MAP_UNKNOWN)
        p = Phone()
        p.xml = "<broken/>"  # Unsupported Maps layouts always require a human.
        self.assertEqual(self.run_android(p), ex.MAP_UNKNOWN)

    def test_seoul_search_list_with_matching_heading_is_not_a_place_card(self):
        p = Phone()
        p.xml = f'''<?xml version="1.0"?><hierarchy>
          <node package="{ex.MAPS}" class="android.widget.EditText"
                resource-id="{ex.MAPS}:id/search_omnibox_text_box" content-desc="서울역"/>
          <node package="{ex.MAPS}" class="android.widget.TextView" text="서울역"/>
          <node package="{ex.MAPS}" class="androidx.recyclerview.widget.RecyclerView"
                resource-id="{ex.MAPS}:id/search_list_layout"/>
        </hierarchy>'''
        self.assertEqual(self.run_android(p), ex.MAP_UNKNOWN)

    def test_station_sheet_with_account_status_completes_without_exposing_description(self):
        p = Phone()
        p.xml = station_sheet()
        self.assertEqual(self.run_android(p), ex.android_result(PLACE))

    def test_station_proof_requires_single_visible_header_title_next_to_share(self):
        original = station_sheet().replace("계정으로 로그인함.", "")
        for before, after in (("서울역", "부산역"), ("transit_station_share_icon", "other_share"),
                              ("custom_slider_container", "search_list_layout"),
                              ('text="서울역"', 'visible-to-user="false" text="서울역"'),
                              ('text="서울역"/>', f'text="서울역"/><node package="{ex.MAPS}" class="android.widget.TextView" text="다른 역"/>'),
                              ('id/content_container"', 'id/content_container" visible-to-user="false"')):
            with self.subTest(after=after):
                p = Phone()
                p.xml = original.replace(before, after)
                self.assertEqual(self.run_android(p), ex.MAP_UNKNOWN)

    def test_account_status_does_not_exempt_auth_prompts_or_unknown_layouts(self):
        for before, after in (("계정으로 로그인함.", "로그인하세요."), ("계정으로 로그인함.", "계정으로 로그인함. 비밀번호 입력"),
                              ("계정으로 로그인함.", "계정으로 로그인함. 다시 로그인"),
                              ("search_omnibox_one_google_account_disc", "account_picker"),
                              ("transit_station_share_icon", "other_share"),
                              ("</hierarchy>", f'<node package="{ex.MAPS}" resource-id="{ex.MAPS}:id/dialog_container"/></hierarchy>'),
                              ("</hierarchy>", f'<node package="{ex.MAPS}" text="권한 허용"/></hierarchy>'),
                              ("</hierarchy>", '<node package="foreign" text="allow"/></hierarchy>')):
            with self.subTest(after=after):
                p = Phone()
                p.xml = station_sheet().replace(before, after)
                self.assertEqual(self.run_android(p), ex.MAP_PRIVATE)
                self.assertIn("uiautomator", p.calls[-1])

    def test_android_auth_and_overlay_abort_at_first_sample_even_with_matching_map_title(self):
        controls = [
            f'<node package="{ex.MAPS}" class="android.widget.EditText" password="true" text="private-fixture"/>',
            f'<node package="{ex.MAPS}" resource-id="{ex.MAPS}:id/sign_in_button" text="Continue"/>',
            f'<node package="{ex.MAPS}" class="android.widget.Button" text="Ｇｏｏｇｌｅ 계정으로 로그인"/>',
            f'<node package="{ex.MAPS}" class="android.widget.Button" content-desc="Sign in with Google"/>',
            '<node package="com.android.permissioncontroller" text="Allow precise location"/>',
            '<node package="private.example" text="private-fixture"/>',
        ]
        for control in controls:
            with self.subTest(control=control):
                p = Phone()
                p.xml = p.xml.replace("</hierarchy>", control + "</hierarchy>")
                result = self.run_android(p)
                self.assertEqual(result[0:2], ("needs_user", ""))
                self.assertNotIn("private-fixture", str(result))
                self.assertTrue(ex.is_public_outcome("android_place", PLACE.name, *result))
                first = next(i for i, a in enumerate(p.calls) if "uiautomator" in a)
                self.assertEqual(p.calls[first + 1:], [])
                ex.time.sleep.assert_not_called()

    def test_only_known_loading_view_can_trigger_a_second_map_sample(self):
        p = Phone()
        loaded = p.xml
        p.xml = p.xml.replace("android.widget.TextView", "android.widget.ProgressBar")
        def loading_then_card(argv):
            output = p(argv)
            if "uiautomator" in argv:
                p.xml = loaded
            return output

        self.assertEqual(self.run_android(loading_then_card), ex.android_result(PLACE))
        self.assertEqual(sum("uiautomator" in argv for argv in p.calls), 2)
        p = Phone()
        p.xml = p.xml.replace("서울역", "다른 장소")
        self.assertEqual(self.run_android(p), ex.MAP_UNKNOWN)
        self.assertEqual(sum("uiautomator" in argv for argv in p.calls), 1)

    def test_missing_android_configuration_and_manual_iphone_never_issue_input(self):
        with patch.object(ex, "_run", side_effect=AssertionError("unexpected I/O")):
            with patch.dict(ex.os.environ, {"POBI_ANDROID_SERIAL": ""}):
                self.assertEqual(ex.execute(PHONE), ex.DEVICE_WAIT)
            self.assertEqual(ex.execute({"kind": "ios_place", "place": PLACE.name}), ex.ios_handoff(PLACE))
            self.assertEqual(ex.execute(dict(PHONE, place="arbitrary content")), ex.INVALID)
            self.assertEqual(ex.execute(dict(PHONE, kind="shell")), ex.INVALID)
            self.assertEqual(ex.execute(PHONE, is_current=lambda: False), ex.STALE)

    def test_opt_in_ios_diagnostics_report_finite_reasons_without_phone_identity(self):
        task = {"kind": "ios_place", "place": "서울역"}
        with patch.dict(ex.os.environ, {"POBI_IOS_AX_PROBE": "1"}):
            with patch.object(ex, "_run", return_value="setup"):
                state, result, detail = ex.execute(task)
                self.assertEqual((state, result), ("needs_user", ""))
                self.assertIn("미러링 최초 설정", detail)
                self.assertIn("지정한 iPhone에 요청이 표시되면", detail)
            with patch.object(ex, "_run", return_value="connection_failed"):
                state, result, detail = ex.execute(task)
                self.assertEqual((state, result), ("needs_user", ""))
                self.assertIn("다시 시도", detail)
                self.assertIn("미러링 대상으로 선택한 iPhone", detail)
            for code in ex.IOS_AX_REASONS:
                with self.subTest(code=code), patch.object(ex, "_run", return_value=code) as runner:
                    outcome = ex.execute(task)
                    runner.assert_called_once_with([str(ex.IOS_AX_HELPER), "--probe"])
                    self.assertEqual(outcome, ex.ios_observation(PLACE, code))
                    self.assertTrue(ex.is_public_outcome("ios_place", "서울역", *outcome))
                    self.assertFalse(ex.is_public_outcome("ios_place", "부산역", *outcome))
                    self.assertEqual(outcome[:2], ("needs_user", ""))
            with patch.object(ex, "_run", return_value="private-user-content"):
                self.assertEqual(ex.execute(task), ex.ios_observation(PLACE, "unavailable"))
            with patch.object(ex, "_run", side_effect=FileNotFoundError):
                self.assertEqual(ex.execute(task), ex.ios_observation(PLACE, "unavailable"))
            with patch.object(ex, "_run", return_value="unbound") as runner:
                self.assertEqual(ex.execute(task, is_current=lambda: not runner.called), ex.STALE)

    def test_cli_runtime_failures_never_expose_raw_detail(self):
        private = "private.fixture.invalid/secret"
        for error in (OSError(private), ValueError(private), subprocess.TimeoutExpired(private, 18)):
            with patch.object(ex, "_run", side_effect=error):
                self.assertEqual(ex.execute(WEB), ex.BROWSER_WAIT)
                self.assertEqual(ex.execute(PHONE), ex.DEVICE_WAIT)

    def test_only_exact_summary_for_its_kind_and_place_can_enter_ledger(self):
        for kind, result in (("web_place", ex.web_result(PLACE)), ("android_place", ex.android_result(PLACE)),
                             ("ios_place", ex.ios_handoff(PLACE))):
            self.assertTrue(ex.is_public_outcome(kind, PLACE.name, *result))
            self.assertFalse(ex.is_public_outcome(kind, "부산역", *result))
            self.assertFalse(ex.is_public_outcome(kind, PLACE.name, *result[:2], "sensitive raw text"))
            self.assertFalse(ex.is_public_outcome(kind, PLACE.name, result[0], "unexpected result", result[2]))
        self.assertTrue(ex.is_public_outcome("android_place", PLACE.name, ex.DEVICE_WAIT[0], None, ex.DEVICE_WAIT[2]))


if __name__ == "__main__":
    unittest.main()
