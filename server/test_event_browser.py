"""Real Chrome exercises with synthetic pages. Every request is intercepted."""

import re
import unittest
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import event_browser as adapter
from playwright.sync_api import sync_playwright

HTML = """<!doctype html><meta charset="utf-8"><title>Public Demo Survey</title>
<h1>Public Demo Survey</h1><p>Public Office</p>
<form action="/apply" method="post">
 <label>Name <input name="name" required></label>
 <button type="submit">제출하기</button></form>
<script>
window.activated = 0;
document.forms[0].onsubmit = ev => {
  ev.preventDefault();
  activated++;
  document.forms[0].outerHTML = '<h2>신청 완료</h2>';
};
</script>"""
NAVER = """<!doctype html><meta charset="utf-8"><title>Public Demo Survey - 네이버 폼</title>
<span class="nsv_survey_reply_progress_bar_text">1/3</span>
<form class="nsv_survey_reply">
 <div class="nsv_survey_header"><h3>Public Demo Survey</h3>Public Office</div>
 <div class="nsv_survey_question"><label>Allow <input id="allow" type="checkbox"></label></div>
 <div class="nsv_survey_question"><label>Mail <textarea id="mail"></textarea></label></div>
 <div class="nsv_survey_question" hidden><label>Answer <textarea id="answer"></textarea></label></div>
 <button type="button" id="nsv_page_control_prev" hidden>이전</button>
 <button type="button" id="nsv_page_control_next">다음</button></form>
<script>
let step=1; window.activated=0;
function draw(){
 const qs=document.querySelectorAll('.nsv_survey_question'), buttons=document.querySelectorAll('button');
 qs[0].hidden=qs[1].hidden=step!==1;
 qs[2].hidden=step!==2;
 buttons[0].hidden=step===1;
 buttons[1].id=step===3?'nsv_page_control_submit':'nsv_page_control_next';
 buttons[1].innerText=step===3?'제출':'다음';
 document.querySelector('span').textContent=step+'/3';
}
document.querySelector('form').onclick=e=>{
 if(e.target.id==='nsv_page_control_next'){step++;draw()}
 else if(e.target.id==='nsv_page_control_prev'){step--;draw()}
 else if(e.target.id==='nsv_page_control_submit'){
  activated++;
  document.forms[0].outerHTML='<div class="nsv_survey_complete"><p class="nsv_survey_complete_title">답변이 제출되었습니다.</p></div>';
 }
};
</script>"""


class EventBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not adapter.CHROME.is_file():
            raise unittest.SkipTest("requires installed Google Chrome")
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(
            channel="chrome", headless=True, args=["--disable-background-networking"]
        )
        cls.addClassCleanup(cls.pw.stop)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(adapter, "BASE", Path(folder) / "private"))
        self.enterContext(patch.object(adapter, "WAIT_MS", 200))
        self.ctx = self.browser.new_context(service_workers="block")
        self.addCleanup(self.ctx.close)
        self.enterContext(
            patch.object(adapter, "_browser", lambda: nullcontext(self.ctx))
        )
        self.page = self.ctx.new_page()
        self.event = {
            "id": "example",
            "title": "Catalog entry",
            "form_title": "Public Demo Survey",
            "form_organizer": "Public Office",
            "organizer": "Catalog organizer",
            "source_url": "https://public.example/notice",
            "form_url": "https://public.example/today",
        }
        self.unexpected = []

        def offline(route):
            if (
                route.request.url == self.event["form_url"]
                and route.request.method == "GET"
            ):
                route.fulfill(content_type="text/html; charset=utf-8", body=self.html)
            else:
                self.unexpected.append(route.request.method)
                route.abort()

        self.ctx.route("**/*", offline)

    def load(self, html=HTML, *, naver=False, install=True):
        if naver:
            self.event["form_url"] = "https://form.naver.com/response/local-fixture"
        self.html = html
        self.page.goto(self.event["form_url"])
        if naver and install:
            self.page.evaluate(adapter._NAVER_OBSERVER)

    def fingerprint(self):
        return adapter.observe(self.event)["fingerprint"]

    def finish_naver(self):
        self.page.locator("#allow").check()
        self.page.locator("#mail").fill("fixture@example.invalid")
        self.page.get_by_text("다음", exact=True).click()
        self.page.locator("#answer").fill("synthetic response")
        self.page.get_by_text("다음", exact=True).click()

    def test_standard_receipt_and_no_answers_in_response_or_keyfile(self):
        self.load()
        self.page.get_by_label("Name").fill("sensitive fixture")
        review = adapter.observe(self.event)
        self.assertRegex(review["fingerprint"], re.compile("^[0-9a-f]{64}$"))
        self.assertNotIn("sensitive", str(review))
        self.assertEqual(
            (adapter.BASE / "fingerprint.key").stat().st_mode & 0o777, 0o600
        )
        self.assertEqual(
            adapter.submit(self.event, review["fingerprint"])["state"], "confirmed"
        )
        self.assertEqual(self.page.evaluate("activated"), 1)
        self.assertEqual(self.unexpected, [])

    def test_changed_answer_and_changed_terms_block(self):
        self.load()
        self.page.get_by_label("Name").fill("original")
        reviewed = self.fingerprint()
        self.page.get_by_label("Name").fill("changed")
        self.assertEqual(adapter.submit(self.event, reviewed)["state"], "needs_user")
        reviewed = self.fingerprint()
        self.page.locator("form").evaluate(
            "(e) => e.insertAdjacentHTML('afterbegin','<p>new terms</p>')"
        )
        self.assertEqual(adapter.submit(self.event, reviewed)["state"], "needs_user")
        self.assertEqual(self.page.evaluate("activated"), 0)

    def test_reloaded_form_with_identical_answers_requires_new_review(self):
        self.load()
        self.page.get_by_label("Name").fill("same")
        approved = self.fingerprint()
        self.page.reload()
        self.page.get_by_label("Name").fill("same")
        self.assertEqual(adapter.submit(self.event, approved)["state"], "needs_user")
        self.assertEqual(self.page.evaluate("activated"), 0)

    def test_uncertain_receipt_never_retries(self):
        self.load(HTML.replace("신청 완료", "처리 중"))
        self.page.get_by_label("Name").fill("test")
        self.assertEqual(
            adapter.submit(self.event, self.fingerprint())["state"], "unknown"
        )
        self.assertEqual(self.page.evaluate("activated"), 1)
        self.assertEqual(self.unexpected, [])

    def test_ineligible_forms_are_untouched(self):
        for injection in (
            "<iframe></iframe>",
            "<input type=password>",
            "<span>결제</span>",
            '<div data-sitekey="x"></div>',
            "<div>본인 인증</div>",
            "<button>신청</button>",
            '<input name="another" required>',
            "<input type=file>",
            '<input autocomplete="cc-number">',
        ):
            with self.subTest(injection=injection):
                self.load(HTML.replace("<label>Name", injection + "<label>Name"))
                self.page.get_by_label("Name").fill("test")
                with self.assertRaises(adapter.NeedsUser):
                    adapter.observe(self.event)
                self.assertEqual(self.page.evaluate("activated"), 0)

    def test_duplicate_tabs_or_wrong_event(self):
        self.load()
        self.page.get_by_label("Name").fill("test")
        for field in ("form_title", "form_organizer", "form_url"):
            with self.subTest(field=field), self.assertRaises(adapter.NeedsUser):
                adapter.observe(dict(self.event, **{field: "other"}))
        self.ctx.new_page().goto(self.event["form_url"])
        self.assertEqual(adapter.submit(self.event, "invalid")["state"], "needs_user")

    def test_naver_owner_next_and_three_step_receipt(self):
        self.load(NAVER, naver=True)
        with self.assertRaises(adapter.NeedsUser):
            adapter.observe(self.event)
        self.finish_naver()
        review = adapter.observe(self.event)
        self.assertNotIn("fixture@example", str(review))
        self.assertEqual(
            adapter.submit(self.event, review["fingerprint"])["state"], "confirmed"
        )
        self.assertEqual(self.page.evaluate("activated"), 1)
        self.assertEqual(self.unexpected, [])

    def test_naver_late_observer_and_changed_earlier_answer(self):
        self.load(NAVER, naver=True, install=False)
        self.finish_naver()
        self.page.evaluate(adapter._NAVER_OBSERVER)
        with self.assertRaises(adapter.NeedsUser):
            adapter.observe(self.event)
        self.load(NAVER, naver=True)
        self.finish_naver()
        approved = self.fingerprint()
        self.page.locator("#mail").evaluate("e=>{e.value='changed'}")
        with self.assertRaises(adapter.NeedsUser):
            adapter.observe(self.event)
        self.assertEqual(adapter.submit(self.event, approved)["state"], "needs_user")
        self.assertEqual(self.page.evaluate("activated"), 0)

    def test_naver_back_and_next_invalidate_old_approval(self):
        self.load(NAVER, naver=True)
        self.finish_naver()
        approved = self.fingerprint()
        self.page.get_by_text("이전", exact=True).click()
        self.page.get_by_text("다음", exact=True).click()
        self.assertNotEqual(approved, self.fingerprint())
        self.assertEqual(adapter.submit(self.event, approved)["state"], "needs_user")
        self.assertEqual(self.page.evaluate("activated"), 0)


class ConnectionTest(unittest.TestCase):
    def test_foreign_listener_is_never_attached(self):
        with (
            TemporaryDirectory() as folder,
            patch.object(adapter, "BASE", Path(folder)),
        ):
            (Path(folder) / "chrome.pid").write_text("111")
            with (
                patch.object(
                    adapter, "_listeners", return_value=["p222", "n127.0.0.1:9335"]
                ),
                self.assertRaises(adapter.NeedsUser),
                adapter._browser(),
            ):
                self.fail("foreign CDP listener was accepted")

    def test_url_boundaries(self):
        for url in (
            None,
            "javascript:alert(0)",
            "http://example.org",
            "https://127.0.0.1",
            "https://user:pass@allowed.example/",
            "https://localhost",
            "https://one.local",
            "https://allowed.example:8443",
            "https://allowed.example\\@private.example",
        ):
            with self.subTest(url=url), self.assertRaises(adapter.NeedsUser):
                adapter._official_url(url)
