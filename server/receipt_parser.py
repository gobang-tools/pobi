"""Local-first receipt & reservation parser (macOS Vision OCR / PDF text / regex PII scrubbing -> N-split or Ledger)."""
from __future__ import annotations

import base64
from datetime import datetime
import os
from pathlib import Path
import platform
import re
import subprocess
import tempfile
import uuid
import zlib

from agent_memory import KST, _clean_safe_str
from ledger import LedgerError

MAX_IMAGE_BYTES = 4 * 1024 * 1024

_SWIFT_VISION_OCR = r"""
import Foundation
import Vision
import AppKit

let args = CommandLine.arguments
guard args.count > 1 else { exit(2) }
let path = args[1]
guard let img = NSImage(contentsOfFile: path),
      let tiff = img.tiffRepresentation,
      let rep = NSBitmapImageRep(data: tiff),
      let cg = rep.cgImage else { exit(3) }

let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.recognitionLanguages = ["ko-KR", "en-US"]
request.usesLanguageCorrection = true

let handler = VNImageRequestHandler(cgImage: cg, options: [:])
try handler.perform([request])
let lines = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
print(lines.joined(separator: "\n"))
"""


def scrub_receipt_pii(raw_text: str) -> str:
    """Redact card numbers, bank accounts, phone numbers, emails, and resident IDs locally BEFORE LLM or mini-app use."""
    text = str(raw_text or '')
    text = re.sub(r'\d{6}[- ]?[1-8]\d{6}', '[주민번호-보호]', text)
    text = re.sub(r'(?<!\d)01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)', '[연락처-보호]', text)
    text = re.sub(r'(?<!\d)(?:\d{2,4}[- ]){2,5}\d{2,6}(?!\d)', '[카드·계좌-보호]', text)
    text = re.sub(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', '[이메일-보호]', text)
    return text


def run_local_vision_ocr(image_bytes: bytes) -> str:
    """Extract text locally via macOS Vision framework without sending receipt image bytes to any cloud API."""
    if platform.system() != 'Darwin' or not Path('/usr/bin/swift').is_file():
        raise LedgerError(400, '이미지 자동 OCR은 macOS Vision 환경에서 동작합니다. 텍스트를 직접 붙여넣어 주세요.')
    if not image_bytes or len(image_bytes) > MAX_IMAGE_BYTES:
        raise LedgerError(400, '영수증 이미지 크기는 최대 4MB까지 지원해요.')
    with tempfile.TemporaryDirectory(prefix='pobi-ocr-') as tmp:
        img_path = Path(tmp) / 'receipt.img'
        swift_path = Path(tmp) / 'ocr.swift'
        img_path.write_bytes(image_bytes)
        swift_path.write_text(_SWIFT_VISION_OCR, encoding='utf-8')
        try:
            out = subprocess.check_output(
                ['/usr/bin/swift', str(swift_path), str(img_path)],
                text=True,
                timeout=20,
                stderr=subprocess.DEVNULL,
            )
            return out.strip()
        except (OSError, subprocess.SubprocessError):
            raise LedgerError(422, '이미지에서 글자를 충분히 읽지 못했어요. 영수증 텍스트를 붙여넣어 주세요.') from None


def _parse_amount_won(raw: str) -> int:
    digits = re.sub(r'[^0-9]', '', raw)
    return int(digits) if digits else 0


def parse_receipt_text(raw_text: str, *, default_party: int = 2) -> dict:
    """Extract structured Dutch-pay items or reservation slot from locally scrubbed text."""
    cleaned_raw = scrub_receipt_pii(raw_text)
    lines = [' '.join(ln.split()).strip() for ln in cleaned_raw.splitlines() if ln.strip()]
    if not lines:
        raise LedgerError(400, '분석할 영수증 또는 예약 확정 텍스트를 입력해 주세요.')

    title = lines[0][:40]
    for ln in lines[:4]:
        if not any(tok in ln for tok in ('승인', '영수증', '합계', '결제금액', '총액', '일시', '날짜')) and len(ln) >= 2:
            title = ln[:40]
            break

    total_krw = 0
    total_patterns = (
        re.compile(r'(?:합계|총액|결제금액|청구금액|합\s*계)\s*[:：]?\s*([0-9,]{3,12})\s*원?'),
        re.compile(r'([0-9]{1,3}(?:,[0-9]{3})+)\s*원'),
        re.compile(r'\b([1-9][0-9]{3,7})\s*원'),
    )
    for pat in total_patterns:
        matches = pat.findall(cleaned_raw)
        if matches:
            vals = [_parse_amount_won(m) for m in matches]
            vals = [v for v in vals if 100 <= v <= 100_000_000]
            if vals:
                total_krw = max(vals)
                break

    party_match = re.search(r'(\d{1,2})\s*(?:명|인분|인)', cleaned_raw)
    party_size = int(party_match.group(1)) if party_match else max(1, min(int(default_party), 20))
    party_size = max(1, min(party_size, 50))

    # Extract itemized lines like "삼겹살 2 36,000원" or "아메리카노 4,500"
    items: list[str] = []
    for ln in lines[:18]:
        if any(skip in ln for skip in ('합계', '총액', '결제금액', '부가세', '사업자', '카드·계좌-보호', '연락처-보호')):
            continue
        if re.search(r'[0-9,]{3,}', ln) and re.search(r'[가-힣A-Za-z]', ln):
            items.append(ln[:55])
    if not items:
        items = [f'{title} 정산 확인']

    # Detect date/time for reservation confirmation messages (e.g., "2026-12-06 19:00" or "12월 6일 19시 30분").
    start_at: str | None = None
    iso_dt = re.search(r'(20\d{2})[-./](\d{1,2})[-./](\d{1,2})\s+(\d{1,2}):(\d{2})', cleaned_raw)
    if iso_dt:
        y, m, d, hh, mm = [int(g) for g in iso_dt.groups()]
        try:
            start_at = datetime(y, m, d, hh, mm, tzinfo=KST).isoformat()
        except ValueError:
            start_at = None
    elif re.search(r'(\d{1,2})월\s*(\d{1,2})일\s*(\d{1,2})시(?:\s*(\d{1,2})분)?', cleaned_raw):
        km = re.search(r'(\d{1,2})월\s*(\d{1,2})일\s*(\d{1,2})시(?:\s*(\d{1,2})분)?', cleaned_raw)
        if km:
            m, d, hh = int(km.group(1)), int(km.group(2)), int(km.group(3))
            mm = int(km.group(4) or 0)
            y = datetime.now(KST).year
            try:
                start_at = datetime(y, m, d, hh, mm, tzinfo=KST).isoformat()
            except ValueError:
                start_at = None

    is_reservation = bool(
        start_at and (total_krw == 0 or any(w in cleaned_raw for w in ('예약 확정', '열차', 'KTX', 'SRT', '승차권', '예약번호', '체크인')))
    )
    kind = 'reservation' if is_reservation else 'dutch_pay'

    return {
        'kind': kind,
        'title': title,
        'total_krw': total_krw,
        'party_size': party_size,
        'per_person_krw': (total_krw // party_size) if total_krw and party_size else 0,
        'items': items[:10],
        'start_at': start_at,
        'location': '',
        'scrubbed_text': cleaned_raw[:1500],
    }


_SWIFT_PDF_OCR = r"""
import Foundation
import PDFKit
import Vision
import AppKit

let args = CommandLine.arguments
guard args.count > 1 else { exit(2) }
let url = URL(fileURLWithPath: args[1])
guard let doc = PDFDocument(url: url), doc.pageCount > 0 else { exit(3) }
var chunks: [String] = []
for idx in 0..<min(doc.pageCount, 10) {
    if let txt = doc.page(at: idx)?.string, !txt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
        chunks.append(txt)
    }
}
let joined = chunks.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
if !joined.isEmpty {
    print(joined)
    exit(0)
}
if let page = doc.page(at: 0) {
    let rect = page.bounds(for: .mediaBox)
    let scale: CGFloat = 2.0
    let img = page.thumbnail(of: CGSize(width: max(rect.width * scale, 800), height: max(rect.height * scale, 1000)), for: .mediaBox)
    if let tiff = img.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff), let cg = rep.cgImage {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["ko-KR", "en-US"]
        let handler = VNImageRequestHandler(cgImage: cg, options: [:])
        try handler.perform([request])
        let lines = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        print(lines.joined(separator: "\n"))
    }
}
"""


def _decode_pdf_literal(raw: bytes) -> str:
    """Decode PDF string literal bytes with octal and backslash escapes."""
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == 92 and i + 1 < n:  # backslash
            nxt = raw[i + 1]
            if 48 <= nxt <= 55:
                oct_digits = bytes([nxt])
                j = i + 2
                while j < min(i + 4, n) and 48 <= raw[j] <= 55:
                    oct_digits += bytes([raw[j]])
                    j += 1
                out.append(int(oct_digits, 8) & 0xFF)
                i = j
                continue
            escapes = {ord('n'): 10, ord('r'): 13, ord('t'): 9, ord('b'): 8, ord('f'): 12}
            out.append(escapes.get(nxt, nxt))
            i += 2
            continue
        out.append(ch)
        i += 1
    if out.startswith(b'\xfe\xff'):
        return out[2:].decode('utf-16-be', errors='replace')
    if out.startswith(b'\xff\xfe'):
        return out[2:].decode('utf-16-le', errors='replace')
    try:
        return out.decode('utf-8')
    except UnicodeDecodeError:
        return out.decode('cp949', errors='replace')


def _extract_pdf_streams_python(pdf_bytes: bytes) -> str:
    """Pure-Python fallback extractor for uncompressed and FlateDecode PDF text streams."""
    chunks: list[bytes] = [pdf_bytes]
    for m in re.finditer(rb'stream\r?\n(.*?)\r?\n?endstream', pdf_bytes, re.DOTALL):
        blob = m.group(1)
        try:
            chunks.append(zlib.decompress(blob))
        except zlib.error:
            chunks.append(blob)

    lines: list[str] = []
    for chunk in chunks:
        # Match literal strings (...) followed by Tj or inside [...] TJ
        for lit in re.finditer(rb'\(((?:\\.|[^\\()])*)\)\s*(?:Tj|\'|\")', chunk):
            txt = _decode_pdf_literal(lit.group(1)).strip()
            if txt:
                lines.append(txt)
        for arr in re.finditer(rb'\[(.*?)\]\s*TJ', chunk, re.DOTALL):
            parts = []
            for lit in re.finditer(rb'\(((?:\\.|[^\\()])*)\)', arr.group(1)):
                parts.append(_decode_pdf_literal(lit.group(1)))
            for hx in re.finditer(rb'<([0-9A-Fa-f]{4,})>', arr.group(1)):
                try:
                    raw_hx = bytes.fromhex(hx.group(1).decode('ascii'))
                    parts.append(raw_hx.decode('utf-16-be', errors='ignore'))
                except ValueError:
                    pass
            joined = ''.join(parts).strip()
            if joined:
                lines.append(joined)
        for hx_tj in re.finditer(rb'<([0-9A-Fa-f]{4,})>\s*Tj', chunk):
            try:
                raw_hx = bytes.fromhex(hx_tj.group(1).decode('ascii'))
                txt = raw_hx.decode('utf-16-be', errors='ignore').strip()
                if txt:
                    lines.append(txt)
            except ValueError:
                pass
    return '\n'.join(lines).strip()


def extract_local_pdf_text(pdf_bytes: bytes) -> str:
    """Extract PDF text locally via pure-Python stream parser and macOS PDFKit/Vision without cloud calls."""
    if not pdf_bytes or len(pdf_bytes) > MAX_IMAGE_BYTES:
        raise LedgerError(400, 'PDF 영수증 크기는 최대 4MB까지 지원해요.')
    if not pdf_bytes.lstrip().startswith(b'%PDF'):
        raise LedgerError(400, '올바른 PDF 파일이 아니에요.')

    py_text = _extract_pdf_streams_python(pdf_bytes)
    if len(re.findall(r'[0-9가-힣A-Za-z]', py_text)) >= 12:
        return py_text

    if platform.system() == 'Darwin' and Path('/usr/bin/swift').is_file():
        with tempfile.TemporaryDirectory(prefix='pobi-pdf-') as tmp:
            pdf_path = Path(tmp) / 'receipt.pdf'
            swift_path = Path(tmp) / 'pdf_ocr.swift'
            pdf_path.write_bytes(pdf_bytes)
            swift_path.write_text(_SWIFT_PDF_OCR, encoding='utf-8')
            try:
                out = subprocess.check_output(
                    ['/usr/bin/swift', str(swift_path), str(pdf_path)],
                    text=True,
                    timeout=25,
                    stderr=subprocess.DEVNULL,
                ).strip()
                if out:
                    return out
            except (OSError, subprocess.SubprocessError):
                pass
    if py_text:
        return py_text
    raise LedgerError(422, 'PDF에서 텍스트를 추출하지 못했어요. 영수증 내용을 복사해 붙여넣어 주세요.')


def parse_receipt_payload(body: dict) -> dict:
    if not isinstance(body, dict):
        raise LedgerError(400, '영수증 분석 요청 형식을 확인해 주세요.')
    text = str(body.get('text') or '').strip()
    if not text and isinstance(body.get('pdf_b64'), str) and body['pdf_b64'].strip():
        try:
            raw_pdf = base64.b64decode(body['pdf_b64'].strip(), validate=True)
        except Exception:
            raise LedgerError(400, 'PDF 인코딩을 확인할 수 없어요.') from None
        text = extract_local_pdf_text(raw_pdf)
    if not text and isinstance(body.get('image_b64'), str) and body['image_b64'].strip():
        try:
            raw_bytes = base64.b64decode(body['image_b64'].strip(), validate=True)
        except Exception:
            raise LedgerError(400, '이미지 인코딩을 확인할 수 없어요.') from None
        text = run_local_vision_ocr(raw_bytes)
    default_party = body.get('party_size', 2)
    if type(default_party) is not int or not (1 <= default_party <= 50):
        default_party = 2
    return parse_receipt_text(text, default_party=default_party)


def apply_parsed_receipt(parsed: dict, *, mini_apps=None, ledger=None) -> dict:
    """Create a filled Dutch-pay Mini-App or ReservationLedger slot from parsed receipt metadata."""
    if not isinstance(parsed, dict):
        raise LedgerError(400, '반영할 분석 결과를 확인해 주세요.')
    target = str(parsed.get('target') or ('reservation' if parsed.get('kind') == 'reservation' else 'mini_app'))
    title = _clean_safe_str(str(parsed.get('title') or '모임 정산'), max_len=40, field='제목')

    if target == 'reservation':
        if ledger is None:
            raise LedgerError(503, '일정 원장이 준비되지 않았어요.')
        start_at = str(parsed.get('start_at') or '').strip()
        if not start_at:
            raise LedgerError(400, '일정 원장에 등록할 날짜와 시각(예: 2026-12-06T19:00:00+09:00)이 필요해요.')
        slot = ledger.upsert_slot(
            slot_id=f'rcpt_{uuid.uuid4().hex[:8]}',
            kind='event',
            title=title,
            start_at=start_at,
            location_query=str(parsed.get('location') or ''),
            status='confirmed',
        )
        return {'applied': 'reservation_ledger', 'slot': slot}

    if mini_apps is None:
        raise LedgerError(503, '미니앱 보관함이 준비되지 않았어요.')
    total_krw = parsed.get('total_krw') or 0
    if type(total_krw) is not int or total_krw < 0:
        total_krw = 0
    party = parsed.get('party_size') or 2
    if type(party) is not int or not (1 <= party <= 50):
        party = 2
    raw_items = [str(x)[:55] for x in (parsed.get('items') or []) if isinstance(x, str) and x.strip()]
    if not raw_items:
        raw_items = [f'{title} 정산']

    template = {
        'format': 'pobi-miniapp-v1',
        'title': f'{title} 정산'[:48],
        'description': f'총 {total_krw:,}원 · {party}명 N빵',
        'icon_emoji': '🧾',
        'category': 'money',
        'theme': 'butter',
        'blocks': [
            {
                'id': 'split_1',
                'type': 'split_calc',
                'title': '1인당 N빵 계산기',
                'total_krw': total_krw,
                'people': party,
                'labels': [],
            },
            {
                'id': 'items_1',
                'type': 'checklist',
                'title': '영수증 품목 · 송금 확인',
                'items': raw_items[:12],
            },
        ],
    }
    saved = mini_apps.import_template({'template': template})
    return {'applied': 'mini_app', 'app': saved}
