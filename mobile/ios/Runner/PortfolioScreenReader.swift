import Foundation
import ImageIO
import Vision

/// The reader returns candidate fields for review. Raw OCR lines stay in memory.
struct ScreenHolding {
  let kind: String
  let issuer: String
  let name: String
  var values: [String: String] = [:]

  var fields: [String: Any] {
    ["kind": kind, "issuer": issuer, "name": name, "values": values]
  }
}

enum PortfolioScreenReader {
  enum ReadError: Error { case invalidImage }
  struct Line {
    let text: String
    let box: CGRect // top-left origin, normalized coordinates
  }

  private static let cardIssuers = ["현대카드", "우리카드", "신한카드", "삼성카드", "롯데카드", "하나카드", "KB국민카드", "NH농협카드", "BC카드", "비씨카드"]
  private static let policyIssuers = ["삼성생명", "한화생명", "교보생명", "신한라이프", "삼성화재", "현대해상", "DB손해보험", "KB손해보험", "메리츠화재", "한화손해보험", "흥국화재", "NH농협생명", "DB생명", "동양생명", "미래에셋생명", "라이나생명"]
  private static let forbidden = #"(?:카드|증권|계좌|전화)\s*번호|주민\s*등록|고객\s*명|피보험자\s*[:：]|계약자\s*[:：]|[•●*＊@]|(?:\d[ -]*){4,}|[가-힣]{2,5}\s*(?:고객님|님)(?:\s|$)"#
  private static func matches(_ s: String, _ regex: String) -> Bool {
    s.range(of: regex, options: .regularExpression) != nil
  }
  private static func cleaned(_ text: String) -> String {
    text.precomposedStringWithCompatibilityMapping
      .replacingOccurrences(of: #"\s+"#, with: " ", options: .regularExpression)
      .trimmingCharacters(in: .whitespacesAndNewlines)
  }

  static func read(_ url: URL) throws -> [ScreenHolding] {
    try candidates(recognizedLines(url))
  }

  static func recognizedLines(_ url: URL) throws -> [Line] {
    let bytes = try url.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0
    guard bytes > 0, bytes <= 32 * 1024 * 1024,
          let source = CGImageSourceCreateWithURL(url as CFURL, [kCGImageSourceShouldCache: false] as CFDictionary),
          let image = CGImageSourceCreateThumbnailAtIndex(source, 0, [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: 3200
          ] as CFDictionary) else { throw ReadError.invalidImage }
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["ko-KR", "en-US"]
    request.usesLanguageCorrection = false
    try VNImageRequestHandler(cgImage: image).perform([request])
    let lines: [Line] = (request.results ?? []).compactMap { observation in
      guard let top = observation.topCandidates(1).first, top.confidence >= 0.5 else { return nil }
      let b = observation.boundingBox
      return Line(text: cleaned(top.string), box: CGRect(x: b.minX, y: 1 - b.maxY, width: b.width, height: b.height))
    }
    return lines
  }

  private static func product(_ raw: String, kind: String, explicitlyLabelled: Bool) -> String? {
    let s = cleaned(raw)
    guard (2...65).contains(s.count), !matches(s, forbidden),
          !matches(s, #"조회|추천|광고|납입|납부|카드사|보험사|카드명[:：]|상품명[:：]|내 카드|내 보험|자세히|결제|발급|혜택|[0-9,]+\s*원|가입하기|^[0-9 -]+$"#),
          !["카드", "보험", "신용카드", "체크카드", "내카드", "내보험", "보유카드", "가입보험"].contains(s),
          !matches(s, #"[^\p{L}\p{N} ()&+./·\-]"#) else { return nil }
    if explicitlyLabelled { return s }
    let pattern = kind == "policy" ? #"보험|보장|연금|공제"# : #"카드|체크|[A-Za-z]{2,}|카드의정석"#
    return matches(s, pattern) ? s : nil
  }

  private static func accepts(_ value: String, field: String, kind: String) -> Bool {
    let won = #"^(?:0|[1-9]\d{0,8}|[1-9]\d{0,2}(?:,\d{3}){1,2})\s*원$"#
    if kind == "policy" {
      switch field {
      case "월 보험료", "보장 한도": return matches(value, won)
      case "보장 항목": return !matches(value, forbidden) && matches(value, #"^[가-힣 ]{1,24}(?:진단비|수술비|입원비|일당|보장)$"#)
      default: return false
      }
    }
    if field == "기준월" { return matches(value, #"^20\d{2}-(0[1-9]|1[0-2])$"#) }
    if matches(field, #"^(카페|온라인 쇼핑|대중교통) 할인율$"#) {
      return matches(value, #"^(?:\d{1,2}(?:\.\d{1,2})?|100)\s*%$"#)
    }
    if ["확인된 전월 실적", "필요 전월 실적", "건당 최소 결제금액"].contains(field)
        || matches(field, #"^남은 (카페|온라인 쇼핑|대중교통) 할인 한도$|^(온라인 쇼핑|대중교통) 건당 최소 결제금액$"#) {
      return matches(value, won)
    }
    return false
  }

  static func candidates(_ lines: [Line]) -> [ScreenHolding] {
    guard lines.count <= 350 else { return [] }
    let sorted = lines.sorted { $0.box.minY < $1.box.minY }
    // Merge fragments on the same baseline only when the gap is small.
    var groups: [[Line]] = []
    for line in sorted where !line.text.isEmpty {
      if let previous = groups.last?.first,
         abs(previous.box.midY - line.box.midY) < min(previous.box.height, line.box.height) * 0.45 {
        groups[groups.count - 1].append(line)
      } else { groups.append([line]) }
    }
    var rows: [Line] = []
    for group in groups {
      let parts = group.sorted { $0.box.minX < $1.box.minX }
      let baseline = cleaned(parts.map(\.text).joined()).filter { !$0.isWhitespace }
      if matches(baseline, #"비밀번호|인증번호|본인인증|송금하기|결제하기"#) { return [] }
      var row = parts[0]
      for next in parts.dropFirst() {
        if next.box.minX - row.box.maxX > 0.12 {
          rows.append(row)
          row = next
        } else {
          row = Line(text: row.text + " " + next.text, box: row.box.union(next.box))
        }
      }
      rows.append(row)
    }
    let issuers = cardIssuers + policyIssuers
    func adjacent(_ a: Line, _ b: Line) -> Bool {
      let gap = b.box.minY - a.box.maxY
      return gap >= -0.006 && gap <= min(0.047, max(a.box.height, b.box.height) * 1.8)
        && abs(a.box.minX - b.box.minX) <= 0.085
    }
    func issuerIn(_ s: String) -> [String] {
      issuers.filter { s.localizedCaseInsensitiveContains($0) }
    }
    func issuerRemainder(_ text: String, issuer: String) -> String? {
      let label = cardIssuers.contains(issuer) ? #"^카드사(?:명)?\s*[:：]\s*"# : #"^보험사(?:명)?\s*[:：]\s*"#
      let base = cleaned(text).replacingOccurrences(of: label, with: "", options: .regularExpression)
      guard base.lowercased().hasPrefix(issuer.lowercased()) else { return nil }
      return String(base.dropFirst(issuer.count)).trimmingCharacters(in: CharacterSet(charactersIn: " ·:：-"))
    }
    var result: [ScreenHolding] = []
    var consumed = Set<Int>()
    for (index, line) in rows.enumerated() {
      if matches(line.text, #"추천|광고|가입해\s*보|인기\s*상품|발급\s*받"#) { break }
      let found = issuerIn(line.text)
      guard found.count == 1, let issuer = found.first,
            !matches(line.text, forbidden) else { continue }
      let kind = cardIssuers.contains(issuer) ? "card" : "policy"
      guard var namePart = issuerRemainder(line.text, issuer: issuer) else { continue }
      var nameIndex = index
      if namePart.isEmpty {
        // Accept an adjacent product row in either order; ambiguous neighbours are left for review.
        let choices = [index + 1, index - 1].filter { i in
          guard rows.indices.contains(i), !consumed.contains(i),
                adjacent(rows[min(i,index)], rows[max(i,index)]), issuerIn(rows[i].text).isEmpty else { return false }
          let raw = rows[i].text
          return !matches(raw, #"^보장\s*항목|^월\s*보험료"#)
            && (product(raw, kind: kind, explicitlyLabelled: false) != nil || matches(raw, #"^(카드명|상품명|보험명)\s*[:：]"#))
        }
        guard choices.count == 1 else { continue }
        nameIndex = choices[0]
        let otherSide = nameIndex + (nameIndex - index)
        if rows.indices.contains(otherSide),
           adjacent(rows[min(nameIndex, otherSide)], rows[max(nameIndex, otherSide)]),
           issuerIn(rows[otherSide].text).contains(where: {
             issuerRemainder(rows[otherSide].text, issuer: $0) == ""
           }) { continue }
        namePart = rows[nameIndex].text
      }
      let labelled = matches(namePart, #"^(카드명|상품명|보험명)\s*[:：]"#)
      namePart = namePart.replacingOccurrences(of: #"^(카드명|상품명|보험명)\s*[:：]\s*"#, with: "", options: .regularExpression)
      guard let name = product(namePart, kind: kind, explicitlyLabelled: labelled) else { continue }
      consumed.insert(nameIndex)
      var candidate = ScreenHolding(kind: kind, issuer: issuer, name: name)
      var conflicts = Set<String>()
      var j = max(index, nameIndex) + 1
      while j < rows.count && adjacent(rows[j-1], rows[j]) {
        let field = rows[j].text.components(separatedBy: CharacterSet(charactersIn: ":："))
        guard field.count == 2 else { break }
        let key = cleaned(field[0]), value = cleaned(field[1])
        guard accepts(value, field: key, kind: kind) else { break }
        if let earlier = candidate.values[key], earlier != value {
          conflicts.insert(key)
          candidate.values.removeValue(forKey: key)
        } else if !conflicts.contains(key) {
          candidate.values[key] = value
        }
        j += 1
      }
      if conflicts.contains("보장 항목") { candidate.values.removeValue(forKey: "보장 한도") }
      result.append(candidate)
    }
    return result
  }
}

enum GroceryScreenReader {
  static func read(_ url: URL, labels: Set<String>) throws -> String {
    let lines = try PortfolioScreenReader.recognizedLines(url)
    guard lines.count <= 350 else { throw PortfolioScreenReader.ReadError.invalidImage }
    // Order forms often separate the label and price on the same baseline.
    var rows: [[PortfolioScreenReader.Line]] = []
    for line in lines.sorted(by: { $0.box.midY < $1.box.midY }) {
      if let head = rows.last?.first,
         abs(line.box.midY - head.box.midY) < min(line.box.height, head.box.height) * 0.45 {
        rows[rows.count - 1].append(line)
      } else { rows.append([line]) }
    }
    let field = try NSRegularExpression(pattern: #"^([가-힣A-Za-z ]+?)\s*[:：]?\s*([0-9+−-].*|무료)$"#)
    var results: [String] = []
    for row in rows {
      let text = row.sorted(by: { $0.box.minX < $1.box.minX }).map(\.text).joined(separator: " ")
      let compact = text.replacingOccurrences(of: " ", with: "").lowercased()
      if ["결제하기", "결제예정금액", "결제예정액", "예상결제금액"].contains(where: compact.contains) {
        results.append("결제하기")
      }
      // Only allow-listed checkout headings cross the native reader boundary.
      // Vision may split the brand and page title into separate observations.
      for heading in Set([compact] + row.map { $0.text.replacingOccurrences(of: " ", with: "").lowercased() }).sorted()
          where labels.contains("store:" + heading) {
        results.append(heading)
      }
      let source = text as NSString
      guard text.count <= 150, let match = field.firstMatch(in: text, range: NSRange(location: 0, length: source.length)) else { continue }
      let label = source.substring(with: match.range(at: 1)).replacingOccurrences(of: " ", with: "").lowercased()
      guard labels.contains(label) else { continue }
      let value = source.substring(with: match.range(at: 2))
      // Drop unrelated names, contact/address rows and order identifiers before returning to Flutter.
      // An unreadable recognized field can still invalidate a conflicting second reading.
      let allowed = #"^(?:[ 0-9.,:+/()−-]|P|Z|T|KST|한국시간|오전|오후|년|월|일|시|분|화|수|목|금|토|원|포인트|무료)+$"#
      let candidate = value.range(of: allowed, options: .regularExpression) != nil ? value : ""
      results.append(label + ":" + candidate)
    }
    let text = results.joined(separator: "\n")
    guard text.utf8.count <= 32000 else { throw PortfolioScreenReader.ReadError.invalidImage }
    return text
  }
}
