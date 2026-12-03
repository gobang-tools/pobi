"""Run shopping jobs through the real dispatcher with simulated USB protocol replies."""
import base64
import hashlib
import json
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import executors as ex
import shopping as shop
from test_executors import Phone


ITEMS = [{"name": "국산 사과 1kg", "price": 8900}, {"name": "무향 세탁세제 3L", "price": 12400}]
APK_PATH = "/data/app/~~example==/dev.pobi.shoppingprobe-signed==/base.apk"
APK_BYTES = b"test signed probe artifact"


def probe_reply(payload):
    raw = json.dumps(payload, ensure_ascii=False).encode() if not isinstance(payload, bytes) else payload
    value = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    return "INSTRUMENTATION_RESULT: pobi_shop=" + value + "\nINSTRUMENTATION_CODE: -1\n"


class ShopPhone(Phone):
    def __init__(self, shop_code="coupang", *, search_query=None):
        super().__init__()
        self.search_query = search_query
        self.shop = shop_code
        self.package = shop.PACKAGES[shop_code]
        self.activity = self.package + "/.ShopHost"
        self.map_handler = self.activity
        self.after_launch = self.activity
        self.after_probe = self.activity
        self.after_hash = None
        self.probe_path = "package:" + APK_PATH
        self.checksum = hashlib.sha256(APK_BYTES).hexdigest() + "  " + APK_PATH + "\n"
        self.reply = probe_reply({"shop": shop_code, "items": ITEMS,
                                  **({"product_query": search_query} if search_query else {})})
        self.replies = []
        self.verify_status = "search_verified"
        self.submit_status = "search_submitted"
        self.instrument_error = False

    def __call__(self, argv):
        args = argv[7:]
        if args == ["shell", "pm", "path", "--user", "0", shop.PROBE_PACKAGE]:
            self.calls.append(argv)
            return self.probe_path
        if args[:2] == ["shell", "sha256sum"]:
            self.calls.append(argv)
            assert args[-1] == APK_PATH
            if self.after_hash:
                self.focus = self.after_hash
            return self.checksum
        if args[:3] == ["shell", "am", "instrument"]:
            self.calls.append(argv)
            assert args[:9] == ["shell", "am", "instrument", "--user", "0", "-w", "-e", "shop", self.shop]
            assert args[-1] == "dev.pobi.shoppingprobe/.ShopProbe"
            if self.search_query is not None:
                step = args[11]
                expected = base64.urlsafe_b64encode(self.search_query.encode()).decode().rstrip("=")
                assert args[9:-1] == ["-e", "search_step", step, "-e", "query64", expected]
                self.focus = self.after_probe
                if self.instrument_error:
                    raise subprocess.CalledProcessError(1, "adb")
                if self.replies:
                    return self.replies.pop(0)
                if step == "read":
                    return self.reply
                status = {"open": "search_form", "type": "search_typed",
                          "verify": self.verify_status, "submit": self.submit_status}[step]
                return f"INSTRUMENTATION_RESULT: pobi_shop_status={status}\nINSTRUMENTATION_CODE: -1"
            assert args[9:-1] in ([], ["-e", "enter_shop", "1"]) and (self.shop == "toss" or not args[9:-1])
            self.focus = self.after_probe
            if self.instrument_error:
                raise subprocess.CalledProcessError(1, "adb")
            return self.replies.pop(0) if self.replies else self.reply
        if "resolve-activity" in args and "android.intent.category.LAUNCHER" in args:
            self.calls.append(argv)
            return self.map_handler
        return super().__call__(argv)


class ShopExecutorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.apk = Path(self.tmp.name) / "probe.apk"
        self.apk.write_bytes(APK_BYTES)
        p = patch.object(shop, "PROBE_APK", self.apk)
        p.start()
        self.addCleanup(p.stop)
        p = patch.object(shop.time, "sleep")
        self.sleep = p.start()
        self.addCleanup(p.stop)
        p = patch.dict(ex.os.environ, {"POBI_ANDROID_SERIAL": "serial-01", "POBI_IOS_AX_PROBE": "0"})
        p.start()
        self.addCleanup(p.stop)

    def run_phone(self, phone, check=lambda: True, *, report_progress=None, **task):
        with patch.object(ex, "_run", phone):
            return ex.execute({"kind": "android_shop", "place": phone.shop, **task},
                              is_current=check, report_progress=report_progress)

    def test_coupang_opens_only_its_official_deal_link_checks_apk_and_reads_once(self):
        p = ShopPhone()
        p.reply = probe_reply({"shop": "coupang", "price_condition": "wow", "items": ITEMS})
        outcome = self.run_phone(p)
        self.assertEqual(outcome, shop._native_result("coupang", ITEMS, wow=True))
        self.assertIn("와우회원 표시가", outcome[1])
        self.assertTrue(shop.is_shop_outcome("android_shop", "coupang", *outcome))
        self.assertFalse(ex.is_public_outcome("android_shop", "coupang", *outcome))
        resolve, start = [cmd for cmd in p.calls if shop.GOLD_BOX in cmd]
        self.assertEqual(resolve[resolve.index("-a"):], start[start.index("-a"):])
        self.assertIn("--display", start)
        self.assertEqual(start[start.index("--display") + 1], "0")
        self.assertEqual(start[start.index("-p") + 1], shop.PACKAGES["coupang"])
        self.assertEqual(sum("instrument" in a for a in p.calls), 1)

    def test_linked_toss_may_leave_only_a_reverified_public_coupang_shelf(self):
        for linked, valid, succeed in [(True, True, True), (True, False, False), (False, True, False)]:
            with self.subTest(linked=linked, valid=valid):
                p = ShopPhone("toss")
                p.focus = shop.PACKAGES["coupang"] + "/.ShopHost"
                def phone(argv):
                    if "instrument" in argv and "coupang" in argv:
                        self.assertNotIn("enter_shop", argv)
                        return probe_reply({"shop": "coupang", "items": ITEMS}) if valid else ""
                    return p(argv)
                with patch.object(ex, "_run", phone):
                    task = {"kind": "android_shop", "place": "toss"}
                    if linked: task["comparison_previous_shop"] = "coupang"
                    state, _, _ = ex.execute(task, is_current=lambda: True)
                self.assertEqual(state, "succeeded" if succeed else "needs_user")
                self.assertEqual(any("start" in a for a in p.calls), succeed)

    def test_toss_launch_and_once_only_semantic_tab_action_then_bounded_reads(self):
        p = ShopPhone("toss")
        p.replies = [shop.WAITING_TAB, shop.WAITING_TAB]
        outcome = self.run_phone(p)
        self.assertEqual(outcome, shop._native_result("toss", ITEMS))
        launch = next(a for a in p.calls if "start" in a)
        self.assertIn("android.intent.category.LAUNCHER", launch)
        self.assertIn(shop.PACKAGES["toss"], launch)
        probes = [a for a in p.calls if "instrument" in a]
        self.assertEqual(["enter_shop" in a for a in probes], [True, False, False])
        self.assertFalse(any("uiautomator" in a or "input" in a for a in p.calls))
        p.calls.clear()
        self.assertEqual(self.run_phone(p), shop._native_result("toss", ITEMS))
        self.assertFalse(any("start" in a or "uiautomator" in a or "input" in a for a in p.calls))
        p.calls.clear()
        p.reply = shop.WAITING_TAB
        self.assertEqual(self.run_phone(p), shop._android_guidance("toss", shop.TOSS_TAB))
        self.assertEqual(sum("instrument" in a for a in p.calls), 5)

    def test_only_waiting_tab_status_allows_retry_and_preserves_cancellation_and_focus(self):
        p = ShopPhone("toss")
        p.reply = "INSTRUMENTATION_CODE: -1"
        self.assertEqual(self.run_phone(p), shop._android_guidance("toss", shop.NO_ROWS))
        self.assertEqual(sum("instrument" in a for a in p.calls), 1)
        for private in (True, False):
            p = ShopPhone("toss")
            p.reply = shop.WAITING_TAB
            if private:
                self.sleep.side_effect = lambda _: setattr(p, "focus", "other.app/.Private")
                self.assertEqual(self.run_phone(p), shop._android_guidance("toss", shop.FOCUS))
            else:
                live = [True]
                self.sleep.side_effect = lambda _: live.clear()
                self.assertEqual(self.run_phone(p, lambda: bool(live)), ex.STALE)
            self.assertEqual(sum("instrument" in a for a in p.calls), 1)

    def test_search_runs_bound_semantic_steps_and_accepts_only_its_query(self):
        query = "삼다수 1.5L"
        for place in ("coupang", "toss"):
            phone = ShopPhone(place, search_query=query)
            milestones = []
            def report(stage):
                steps_so_far = [cmd[cmd.index("search_step") + 1] for cmd in phone.calls if "instrument" in cmd]
                milestones.append((stage, steps_so_far[-1] if steps_so_far else None))

            outcome = self.run_phone(phone, product_query=query, report_progress=report)
            self.assertEqual(milestones, [("foreground", None), ("query_verified", "verify"), ("submitted", "submit")])
            steps = [cmd[cmd.index("search_step") + 1] for cmd in phone.calls if "instrument" in cmd]
            self.assertEqual(steps, ["open", "type", "verify", "submit", "read"])
            self.assertEqual(outcome[0], "succeeded")
            self.assertEqual(outcome[1].splitlines()[0], f"{shop.SHOP_NAMES[place]} 상품 검색 · 집 안드로이드 · 화면 표시가")
            self.assertTrue(shop.is_shop_outcome("android_shop", place, *outcome, product_query=query))
            self.assertFalse(shop.is_shop_outcome("android_shop", place, *outcome))
            self.assertFalse(shop.is_shop_outcome("android_shop", place, *outcome, product_query="다른 상품"))
            start = next(a for a in phone.calls if "start" in a)
            self.assertIn("android.intent.category.LAUNCHER", start)
            self.assertNotIn("-d", start)

    def test_unobserved_query_or_unaccepted_submit_does_not_advance(self):
        query = "무향 세제"
        for verify, submit, last, expected in (
                ("search_loading", "search_submitted", "verify", ["foreground"]),
                ("search_private", "search_submitted", "verify", ["foreground"]),
                ("search_verified", "search_private", "submit", ["foreground", "query_verified"])):
            with self.subTest(verify=verify, submit=submit):
                phone = ShopPhone(search_query=query)
                phone.verify_status = verify
                phone.submit_status = submit
                stages = []
                outcome = self.run_phone(phone, product_query=query, report_progress=stages.append)
                self.assertEqual(outcome[0], "needs_user")
                self.assertNotIn(query, outcome[2])
                self.assertEqual(stages, expected)
                calls = [cmd[cmd.index("search_step") + 1] for cmd in phone.calls if "instrument" in cmd]
                self.assertEqual(calls[-1], last)

    def test_progress_revocation_or_failure_prevents_next_action(self):
        query = "무향 세제"
        for mode in ("lost_lease", "rejected", "exception"):
            with self.subTest(mode=mode):
                phone = ShopPhone(search_query=query)
                current = True
                stages = []
                def report(stage):
                    nonlocal current
                    stages.append(stage)
                    if stage == "query_verified":
                        if mode == "lost_lease":
                            current = False
                        elif mode == "rejected":
                            return False
                        else:
                            raise RuntimeError("progress unavailable")

                outcome = self.run_phone(phone, lambda: current, product_query=query, report_progress=report)
                self.assertEqual(outcome, ex.STALE)
                self.assertEqual(stages, ["foreground", "query_verified"])
                self.assertFalse(any("submit" in cmd or "read" in cmd for cmd in phone.calls))

    def test_daily_shelf_and_unexpected_foreground_never_emit_search_milestones(self):
        stages = []
        self.assertEqual(self.run_phone(ShopPhone(), report_progress=stages.append)[0], "succeeded")
        phone = ShopPhone(search_query="무향 세제")
        phone.after_launch = "other.app/.Private"
        self.assertEqual(self.run_phone(phone, product_query=phone.search_query, report_progress=stages.append)[0],
                         "needs_user")
        self.assertEqual(stages, [])

    def test_search_does_not_read_shelf_or_continue_after_cancellation(self):
        query = "무향 세제"
        phone = ShopPhone(search_query=query)
        phone.focus = phone.activity
        outcome = self.run_phone(phone, lambda: not any("type" in cmd for cmd in phone.calls), product_query=query)
        self.assertEqual(outcome, ex.STALE)
        self.assertFalse(any("submit" in cmd for cmd in phone.calls))

        phone.reply = probe_reply({"shop": "coupang", "items": ITEMS})
        outcome = self.run_phone(phone, product_query=query)
        self.assertEqual(outcome[0], "needs_user")
        self.assertTrue(shop.is_shop_outcome("android_shop", "coupang", *outcome, product_query=query))
        self.assertNotIn("오늘 상품", outcome[2])

    def test_search_stops_at_retry_limit_before_typing_after_a_last_tab_transition(self):
        phone = ShopPhone("toss", search_query="세탁 세제")
        phone.focus = phone.activity
        for flag in ["search_loading"] * 3 + ["search_tab_opened"]:
            phone.replies.append(f"INSTRUMENTATION_RESULT: pobi_shop_status={flag}\nINSTRUMENTATION_CODE: -1")
        state, _, _ = self.run_phone(phone, product_query="세탁 세제")
        self.assertEqual(state, "needs_user")
        self.assertFalse(any("type" in cmd for cmd in phone.calls))

    def test_sensitive_or_invalid_queries_never_launch_a_search(self):
        for query in ("계좌번호", "010-1234-5678", "https://private.invalid", "두줄\n값", 12, [], "X" * 65):
            with self.subTest(query=query):
                phone = ShopPhone()
                self.assertEqual(self.run_phone(phone, product_query=query)[0], "failed")
                self.assertFalse(phone.calls)

    def test_switching_apps_after_search_requires_read_only_same_query_evidence(self):
        for evidence in ({"product_query": "무향 세제"}, {"product_query": "생수"}, {}):
            phone = ShopPhone("toss")
            phone.focus = shop.PACKAGES["coupang"] + "/.Search"
            inspected = []

            def device(argv, phone=phone, inspected=inspected, evidence=evidence):
                if "instrument" not in argv:
                    return phone(argv)
                if "coupang" in argv:
                    inspected.append(argv[argv.index("search_step") + 1] if "search_step" in argv else "")
                    return probe_reply({"shop": "coupang", "items": ITEMS, **evidence})
                return "INSTRUMENTATION_CODE: -1"
            with patch.object(ex, "_run", device):
                ex.execute({"kind": "android_shop", "place": "toss", "comparison_previous_shop": "coupang",
                            "product_query": "무향 세제"})
            self.assertEqual(inspected, ["read"])
            self.assertEqual(any("start" in cmd for cmd in phone.calls), evidence.get("product_query") == "무향 세제")

    def test_own_pobi_foreground_handoff_requires_receiver_and_bound_task(self):
        task = {"id": "44bd8a1d-1134-47aa-804e-10e87750cd24", "version": 9}
        for marked in (False, True):
            p = ShopPhone()
            p.focus = ex.POBI_PACKAGES[0] + "/dev.pobi.pobi_mobile.MainActivity"
            p.mark_reply = "Broadcast completed: result=" + str(int(marked))
            outcome = self.run_phone(p, **task)
            self.assertEqual(outcome, ex.ANDROID_HANDOFF if marked else shop._android_guidance("coupang", shop.OPEN))
            self.assertTrue(shop.is_shop_outcome("android_shop", "coupang", *outcome))
            cmd = next(cmd for cmd in p.calls if "broadcast" in cmd)
            self.assertEqual(cmd[cmd.index("version") + 1], "10")
            self.assertFalse(any("start" in a or "instrument" in a for a in p.calls))

    def test_verified_secondary_coupang_route_resolves_before_single_launch(self):
        p = ShopPhone()

        def unavailable_mobile(cmd):
            if "resolve-activity" in cmd and shop.GOLD_BOX in cmd:
                p.calls.append(cmd)
                return "No activity found"
            return p(cmd)

        with patch.object(ex, "_run", unavailable_mobile):
            outcome = ex.execute({"kind": "android_shop", "place": "coupang"})
        self.assertEqual(outcome, shop._native_result("coupang", ITEMS))
        starts = [cmd for cmd in p.calls if "start" in cmd]
        self.assertEqual(len(starts), 1)
        self.assertEqual(shlex.split(starts[0][-1]), [shop.GOLD_BOX_NAV])

    def test_locked_wrong_device_permission_busy_and_ambiguous_displays(self):
        for attr, value, expected in [
            ("listing", "", ex.DEVICE_WAIT),
            ("serial", "other", ex.DEVICE_WAIT),
            ("trust", "", shop._android_guidance("toss", shop.OPEN)),
            ("focus", "third.party/.Inbox", shop._android_guidance("toss", shop.OPEN)),
            ("focus", "com.android.permissioncontroller/.Activity", shop.PRIVATE),
            ("secondary", "  Display: mDisplayId=11\n  mCurrentFocus=null\n", shop._android_guidance("toss", shop.OPEN)),
        ]:
            with self.subTest(attr=attr, value=value):
                p = ShopPhone("toss")
                setattr(p, attr, value)
                self.assertEqual(self.run_phone(p), expected)
                self.assertFalse(any("instrument" in a or "start" in a for a in p.calls))

    def test_no_launcher_fallback_wrong_package_or_focus_change(self):
        for attr, value, reason in [
            ("map_handler", "No activity found", shop.MISSING),
            ("map_handler", "com.android.chrome/.Browser", shop.MISSING),
            ("launch", "Status: timeout", shop.MISSING),
            ("focus_after_resolve", "private.app/.Wallet", shop.FOCUS),
            ("after_launch", "com.android.chrome/.Browser", shop.FOCUS),
        ]:
            with self.subTest(attr=attr):
                p = ShopPhone()
                setattr(p, attr, value)
                self.assertEqual(self.run_phone(p), shop._android_guidance("coupang", reason))
                self.assertFalse(any("instrument" in a for a in p.calls))

    def test_probe_identity_missing_split_wrong_hash_path_or_stale_local_build(self):
        for attr, value in [
            ("probe_path", ""), ("probe_path", "package:/data/app/unrelated/base.apk"),
            ("probe_path", "package:/data/app/../base.apk"),
            ("probe_path", "package:" + APK_PATH + "\npackage:" + APK_PATH),
            ("checksum", "wrong"), ("checksum", hashlib.sha256(APK_BYTES).hexdigest() + "  /other.apk"),
        ]:
            with self.subTest(attr=attr, value=value):
                p = ShopPhone()
                p.focus = p.activity
                setattr(p, attr, value)
                self.assertEqual(self.run_phone(p), shop._android_guidance("coupang", shop.NO_PROBE))
                self.assertFalse(any("instrument" in a for a in p.calls))
        self.apk.unlink()
        p = ShopPhone()
        p.focus = p.activity
        self.assertEqual(self.run_phone(p), shop._android_guidance("coupang", shop.NO_PROBE))
        self.assertFalse(any("instrument" in a for a in p.calls))

    def test_focus_or_worker_lease_loss_before_or_after_probe_discards_proof(self):
        for attr in ("after_hash", "after_probe"):
            with self.subTest(attr=attr):
                p = ShopPhone("toss")
                p.focus = p.activity
                setattr(p, attr, p.package + "/.Other")
                self.assertEqual(self.run_phone(p), shop._android_guidance("toss", shop.FOCUS))
                self.assertEqual(sum("instrument" in a for a in p.calls), int(attr == "after_probe"))
        for stage in ("sha256sum", "instrument"):
            with self.subTest(stage=stage):
                p = ShopPhone("toss")
                p.focus = p.activity
                self.assertEqual(self.run_phone(p, lambda: not any(stage in a for a in p.calls)), ex.STALE)
                self.assertEqual(sum("instrument" in a for a in p.calls), int(stage == "instrument"))
        p = ShopPhone()
        self.assertEqual(self.run_phone(p, lambda: False), ex.STALE)
        self.assertFalse(p.calls)

    def test_empty_malformed_or_foreign_proof_never_enters_result_or_detail(self):
        payloads = [
            {"items": ITEMS, "shop": "toss"}, {"shop": "coupang", "items": []},
            {"shop": "coupang", "items": ITEMS, "text": "private sentinel"},
            {"shop": "coupang", "items": ITEMS, "price_condition": "member_coupon"},
            {"shop": "coupang", "items": [{"name": "국산 사과", "price": 20}, {"name": "국산 사과", "price": 22}]},
            b'{"shop":"coupang","shop":"coupang","items":[]}', b"bad UTF-8\xff",
        ]
        valid = probe_reply({"shop": "coupang", "items": ITEMS})
        replies = [probe_reply(payload) for payload in payloads] + [
            valid.replace("-1", "0"), valid + valid, "private sentinel" + valid,
            "INSTRUMENTATION_RESULT: pobi_shop=!!!!\nINSTRUMENTATION_CODE: -1",
            "x" * 4097,
        ]
        for reply in replies:
            with self.subTest(reply=reply[:40]):
                p = ShopPhone()
                p.focus = p.activity
                p.reply = reply
                self.assertEqual(self.run_phone(p), shop._android_guidance("coupang", shop.NO_ROWS))
        p = ShopPhone()
        p.focus = p.activity
        p.instrument_error = True
        self.assertEqual(self.run_phone(p), shop._android_guidance("coupang", shop.NO_PROBE))

    def test_ios_uses_only_existing_observation_probe_never_reads_shopping_results(self):
        task = {"kind": "ios_shop", "place": "toss"}
        with patch.object(ex, "_run", side_effect=AssertionError("unexpected I/O")):
            self.assertEqual(ex.execute(task), shop.ios_shop_handoff("toss"))
        with patch.dict(ex.os.environ, {"POBI_IOS_AX_PROBE": "1"}):
            for code in (*ex.IOS_AX_REASONS, "untrusted private detail"):
                with self.subTest(code=code), patch.object(ex, "_run", return_value=code) as run:
                    outcome = ex.execute(task)
                    self.assertEqual(outcome[0:2], ("needs_user", ""))
                    self.assertIn("보조 아이폰", outcome[2])
                    self.assertTrue(shop.is_shop_outcome("ios_shop", "toss", *outcome))
                    self.assertNotIn("지도", outcome[2])
                    self.assertNotIn("private detail", outcome[2])
                    run.assert_called_once_with([str(ex.IOS_AX_HELPER), "--probe"])
            with patch.object(ex, "_run", side_effect=OSError):
                self.assertEqual(ex.execute(task), shop.ios_shop_handoff("toss", "unavailable"))
        self.assertEqual(ex.execute(task, is_current=lambda: False), ex.STALE)

    def test_unknown_shop_never_uses_a_device(self):
        with patch.object(ex, "_run", side_effect=AssertionError("unexpected I/O")):
            for place in (None, {}, ["toss"], "toss://anything"):
                self.assertEqual(ex.execute({"kind":"android_shop", "place":place})[0], "failed")


class ShopFieldsTests(unittest.TestCase):
    def test_manual_confirmation_preserves_only_product_names_and_prices(self):
        text = shop.manual_shop_result("toss", ITEMS)
        self.assertEqual(text, "토스쇼핑 오늘 상품 · 사용자 확인 · 화면 표시가\n국산 사과 1kg · 8,900원\n무향 세탁세제 3L · 12,400원")
        for kind in shop.SHOP_KINDS:
            self.assertFalse(shop.is_shop_outcome(kind, "toss", "succeeded", text, shop.NATIVE_DETAIL))
        for value in (1, 999, 1000, shop.MAX_PRICE):
            outcome = shop._native_result("toss", [{"name": "샘플 상품", "price": value}])
            self.assertTrue(shop.is_shop_outcome("android_shop", "toss", *outcome))
        for name in ("Apple iPhone 17 Pro", "New Balance 러닝화", "Nature’s 제품"):
            self.assertIn(name, shop.manual_shop_result("coupang", [{"name": name, "price": 19000}]))

    def test_bounded_schema_private_text_price_conditions_and_duplicate_names(self):
        for items in (
            None, [], ITEMS * 2, {}, [{}], [{"name": "샘플", "price": 2, "note": "extra"}],
            [{"name": 100, "price": 2}], [{"name": "    ", "price": 1}], [{"name": "나", "price": 1}],
            *([{"name": label, "price": 3}] for label in (
                "샘플\nPIN", "test@example.com", "홍길동님을 위한 추천", "어떤 계 좌 번 호",
                "샘플 010-1234-5678", "연결 010.1234.5678", "상품명 · 12,000원",
                "서울 금천구 가산로 101", "국산 사과 쿠폰가", "loyalty.example.org", "제품" * 45)),
            *([{"name": "샘플", "price": p}] for p in (None, True, 2.5, "1900", 0, -9, shop.MAX_PRICE + 1)),
            [{"name": "샘플 ABC", "price": 1}, {"name": "샘플abc", "price": 1}],
        ):
            with self.subTest(items=items), self.assertRaises(ValueError):
                shop.manual_shop_result("coupang", items)

    def test_worker_outcomes_are_store_specific_and_canonical(self):
        state, result, detail = shop._native_result("coupang", ITEMS)
        for altered in (
            result.replace("8,900원", "8900원"), result.replace("8,900원", "08,900원"),
            result.replace("8,900원", "999,999,999원"), result + "\n",
            result + "\n계좌 번호 · 1원", result + "\n국산 사과 1kg · 8,900원",
        ):
            with self.subTest(altered=altered):
                self.assertFalse(shop.is_shop_outcome("android_shop", "coupang", state, altered, detail))
        self.assertFalse(shop.is_shop_outcome("ios_shop", "coupang", state, result, detail))
        self.assertFalse(shop.is_shop_outcome("android_shop", "toss", state, result, detail))
        self.assertFalse(shop.is_shop_outcome("android_shop", "coupang", state, result, "untrusted"))
        self.assertFalse(shop.is_shop_outcome("android_shop", "coupang", "needs_user", "unexpected", None))
        self.assertFalse(shop.is_shop_outcome("android_shop", "coupang", "needs_user", None, "unexpected"))
        self.assertFalse(shop.is_shop_outcome("android_shop", "toss", *shop._android_guidance("coupang", shop.NO_ROWS)))
        self.assertTrue(shop.is_shop_outcome("android_shop", "toss", *ex.DEVICE_WAIT))
        with self.assertRaises(ValueError):
            shop._native_result("toss", ITEMS, wow=True)
