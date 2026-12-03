import Flutter
import UIKit
import XCTest
import WebKit
@testable import Runner

class RunnerTests: XCTestCase {

  func testRepurchaseOpensOnlyExactSellerProductDestinations() {
    let naver = "https://smartstore.naver.com/sample_store/products/123"
    let coupang = "https://www.coupang.com/vp/products/123?itemId=456&vendorItemId=789"
    XCTAssertTrue(AppDelegate.isRepurchaseProduct(naver))
    XCTAssertTrue(AppDelegate.isRepurchaseProduct(coupang))
    for address in [naver + "?redirect=other", naver + "/checkout", coupang + "&redirect=other",
                    "https://smartstore.naver.com.other.invalid/sample_store/products/123"] {
      XCTAssertFalse(AppDelegate.isRepurchaseProduct(address), address)
    }
  }

  func testProductSourceOnlyOpensPublicProductDetail() {
    let item = "https://www.10x10.co.kr/shopping/category_prd.asp?itemid=6318756"
    XCTAssertTrue(AppDelegate.isProductSource(item))
    for address in [item + "&next=pay", item + "#checkout", item + "\n",
                    item.replacingOccurrences(of: "www.", with: "evil.example@www."),
                    item.replacingOccurrences(of: "https://", with: "http://")] {
      XCTAssertFalse(AppDelegate.isProductSource(address), address)
    }
  }

  func testContestSourcesOnlyOpenOfficialDirectoryOrDetails() {
    for address in ["https://www.drivendata.org/competitions/",
                    "https://www.drivendata.org/competitions/123/test-ai/",
                    "https://platform.k12-ai-infrastructure.org/competitions/123/test-ai/",
                    "https://dacon.io/competitions/"] {
      XCTAssertTrue(AppDelegate.isContestSource(address), address)
    }
    for address in ["https://www.drivendata.org.evil.example/competitions/",
                    "https://evil.example@www.drivendata.org/competitions/",
                    "https://www.drivendata.org:443/competitions/",
                    "https://www.drivendata.org/competitions/123/test-ai/?next=other",
                    "https://www.drivendata.org/competitions/11/a/#login",
                    "https://www.drivendata.org/competitions/../account/",
                    "https://dacon.io/competitions/\n"] {
      XCTAssertFalse(AppDelegate.isContestSource(address), address)
    }
  }

  func testLocalCollectionsRemainIndependentAndRejectOversizeWrites() throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let items = OwnerCollections(directory: directory)
    XCTAssertNil(try items.read(.shopping))
    try items.write("저장 상품", to: .shopping)
    try items.write("마감일", to: .contests)
    XCTAssertThrowsError(try items.write(String(repeating: "가", count: 100_000), to: .shopping))
    let reopened = OwnerCollections(directory: directory)
    XCTAssertEqual(try reopened.read(.shopping), "저장 상품")
    XCTAssertEqual(try reopened.read(.contests), "마감일")
  }

  @MainActor
  func testBundledDocumentReaderOnWebKit() async throws {
    let path = FlutterDartProject.lookupKey(forAsset: "assets/finance/index.html")
    let asset = try XCTUnwrap(Bundle.main.url(forResource: path, withExtension: nil))
    let controller = FinanceDocumentController(html: try String(contentsOf: asset, encoding: .utf8))
    controller.loadViewIfNeeded()
    let web = try XCTUnwrap(controller.view as? WKWebView)
    func waitFor(_ expression: String) async throws {
      for _ in 0..<120 {
        if (try? await web.evaluateJavaScript(expression)) as? Bool == true { return }
        try await Task.sleep(nanoseconds: 100_000_000)
      }
      let status = try? await web.evaluateJavaScript("document.body?.innerText || ''")
      XCTFail("Expected \(expression). Synthetic page: \(status ?? "")")
      throw NSError(domain: "PobiDocumentTest", code: 1)
    }
    try await waitFor("!!document.querySelector('[data-kind=card] .samples')")
    _ = try await web.evaluateJavaScript("document.querySelector('[data-kind=card] .samples').click(); true")
    try await waitFor("document.querySelector('[data-kind=card]').textContent.includes('374,000원')")
    _ = try await web.evaluateJavaScript("document.querySelector('[data-kind=card] > button.primary').click(); true")
    try await waitFor("document.querySelector('#discount').textContent === '1,800원'")
  }

  func testPublicPlacesOpenANearbySearch() throws {
    let expectedCenters = ["서울역": "37.55319,126.9726", "부산역": "35.1152,129.04137", "광화문": "37.57604,126.97702"]
    for (name, center) in expectedCenters {
      let place = try XCTUnwrap(AppDelegate.mapDestination(named: name))
      let parts = try XCTUnwrap(URLComponents(url: place.search, resolvingAgainstBaseURL: false))
      XCTAssertEqual(parts.scheme, "https")
      XCTAssertEqual(parts.host, "maps.apple.com")
      XCTAssertEqual(parts.path, "/search")
      XCTAssertEqual(parts.queryItems, [URLQueryItem(name: "query", value: name), URLQueryItem(name: "center", value: center)])
    }
    for unsupported in ["", "우리 집", "https://example.com"] {
      XCTAssertNil(AppDelegate.mapDestination(named: unsupported))
    }
  }

  @MainActor
  func testApplicationSceneHostsFlutterAndCoversItsWindowWhileInactive() throws {
    let scene = try XCTUnwrap(UIApplication.shared.connectedScenes
      .compactMap { $0 as? UIWindowScene }.first { $0.session.role == .windowApplication })
    let delegate = try XCTUnwrap(scene.delegate as? FlutterSceneDelegate)
    let window = try XCTUnwrap(delegate.window)
    XCTAssertTrue(window.rootViewController is FlutterViewController)

    delegate.sceneDidBecomeActive(scene)
    let originalViews = window.subviews
    defer { delegate.sceneDidBecomeActive(scene) }
    delegate.sceneWillResignActive(scene)
    let cover = try XCTUnwrap(window.subviews.last)
    XCTAssertEqual(window.subviews.count, originalViews.count + 1)
    XCTAssertEqual(cover.frame, window.bounds)
    XCTAssertEqual(cover.backgroundColor?.cgColor.alpha, 1)
    delegate.sceneWillResignActive(scene)
    XCTAssertTrue(window.subviews.last === cover)
    delegate.sceneDidBecomeActive(scene)
    XCTAssertEqual(window.subviews, originalViews)
  }

  @MainActor
  func testLaunchRendersFlutterWindowAndCapturesScreenshot() async throws {
    let scene = try XCTUnwrap(UIApplication.shared.connectedScenes
      .compactMap { $0 as? UIWindowScene }.first { $0.session.role == .windowApplication })
    let delegate = try XCTUnwrap(scene.delegate as? FlutterSceneDelegate)
    let window = try XCTUnwrap(delegate.window)
    XCTAssertTrue(window.rootViewController is FlutterViewController)
    delegate.sceneDidBecomeActive(scene)

    for _ in 0..<30 {
      if !window.isHidden && window.bounds.width > 0 && window.bounds.height > 0 { break }
      try await Task.sleep(nanoseconds: 100_000_000)
    }
    XCTAssertFalse(window.isHidden)
    XCTAssertGreaterThan(window.bounds.width, 0)
    XCTAssertGreaterThan(window.bounds.height, 0)

    try await Task.sleep(nanoseconds: 800_000_000)
    let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
      window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
    }
    let pngData = try XCTUnwrap(image.pngData())
    XCTAssertGreaterThan(pngData.count, 1000)

    let attachment = XCTAttachment(data: pngData, uniformTypeIdentifier: "public.png")
    attachment.name = "ios-launch-home.png"
    attachment.lifetime = .keepAlways
    add(attachment)
  }

}

final class PortfolioScreenTests: XCTestCase {
  func testSelectedImageGuards() throws {
    func line(_ text: String, _ y: CGFloat) -> PortfolioScreenReader.Line {
      .init(text: text, box: CGRect(x: 0.1, y: y, width: 0.65, height: 0.025))
    }
    let rows = [
      line("현대카드", 0.1), line("ZERO Edition3(할인형)", 0.14),
      line("삼성생명 합성 건강보험", 0.4), line("월 보험료: 12,000원", 0.44),
      line("보장 항목: 암진단비", 0.48), line("카드번호: 0000-0000", 0.52),
      line("우리카드 0000-0000 가상 체크카드", 0.6),
      line("추천 상품", 0.7), line("신한카드 가상 체크카드", 0.74)
    ]
    let results = PortfolioScreenReader.candidates(rows)
    XCTAssertEqual(results.map(\.issuer), ["현대카드", "삼성생명"])
    XCTAssertEqual(try XCTUnwrap(results.last).values, ["월 보험료":"12,000원", "보장 항목":"암진단비"])
    let card = PortfolioScreenReader.candidates([line("신한카드 합성 체크카드", 0.1),
      line("기준월: 2026-11", 0.14), line("카페 할인율: 5%", 0.18),
      line("남은 카페 할인 한도: 2,000원", 0.22), line("보장 한도: 1,000원", 0.26)])
    XCTAssertEqual(try XCTUnwrap(card.first).values, ["기준월":"2026-11", "카페 할인율":"5%", "남은 카페 할인 한도":"2,000원"])
    XCTAssertTrue(PortfolioScreenReader.candidates(rows + [line("인증번호 입력", 0.05)]).isEmpty)
    XCTAssertTrue(PortfolioScreenReader.candidates([line("현대카드", 0.1), line("가상 체크카드", 0.14), line("우리카드", 0.18)]).isEmpty)
    XCTAssertTrue(PortfolioScreenReader.candidates([line("삼성생명", 0.1), line("건강보험", 0.7)]).isEmpty)
  }

  private func lines(_ texts: [String]) -> [PortfolioScreenReader.Line] {
    texts.enumerated().map { index, text in
      .init(text: text, box: CGRect(x: 0.1, y: 0.1 + CGFloat(index) * 0.04, width: 0.65, height: 0.025))
    }
  }

  func testConflictsStayUnknownForEntireProduct() throws {
    let title = "삼성생명 합성 건강보험"
    let first = "월 보험료: 12,000원", different = "월 보험료: 18,000원"
    for sequence in [[first, first, different], [first, different, first]] {
      let rows = lines([title] + sequence + ["보장 항목: 암진단비", "교보생명 합성 건강보험", different])
      let products = PortfolioScreenReader.candidates(rows)
      XCTAssertEqual(products.map(\.issuer), ["삼성생명", "교보생명"])
      XCTAssertEqual(products.first?.values, ["보장 항목": "암진단비"])
      XCTAssertEqual(products.last?.values, ["월 보험료": "18,000원"])
    }
    XCTAssertEqual(PortfolioScreenReader.candidates(lines([title, first, first])).first?.values,
                   ["월 보험료": "12,000원"])
  }

  func testIssuerHeadingsUseTheSameRulesOnEitherSide() {
    let name = "상품명: 합성 체크카드"
    for left in ["현대카드", "카드사명： 현대카드"] {
      for right in ["우리카드", "카드사: 우리카드"] {
        XCTAssertTrue(PortfolioScreenReader.candidates(lines([left, name, right])).isEmpty)
      }
      XCTAssertEqual(PortfolioScreenReader.candidates(lines([name, left])).first?.issuer, "현대카드")
    }
    XCTAssertTrue(PortfolioScreenReader.candidates(lines(["보험사명: 삼성생명", "상품명: 합성 건강보험", "보험사: 교보생명"])).isEmpty)
  }

  func testSensitiveTextInSpacedAndFragmentedObservations() {
    let product = lines(["현대카드 합성 체크카드"])
    for text in ["인증 번호 입력", "비밀 번호", "본 인 인증", "송금 하기", "결 제하기"] {
      XCTAssertTrue(PortfolioScreenReader.candidates(product + lines([text])).isEmpty, text)
    }
    let fragments: [PortfolioScreenReader.Line] = [
      .init(text: "인증", box: CGRect(x: 0.1, y: 0.4, width: 0.08, height: 0.025)),
      .init(text: "번호 입력", box: CGRect(x: 0.19, y: 0.4, width: 0.2, height: 0.025))
    ]
    XCTAssertTrue(PortfolioScreenReader.candidates(product + fragments.reversed()).isEmpty)
    XCTAssertEqual(PortfolioScreenReader.candidates(product).count, 1)
  }

  @MainActor
  func testGroceryVisionReadsSyntheticCheckoutRowsLocally() throws {
    let format = UIGraphicsImageRendererFormat()
    format.scale = 1
    let size = CGSize(width: 1170, height: 1300)
    let png = UIGraphicsImageRenderer(size: size, format: format).pngData { ctx in
      UIColor.white.setFill()
      ctx.fill(CGRect(origin: .zero, size: size))
      let style: [NSAttributedString.Key: Any] = [.font: UIFont.systemFont(ofSize: 52), .foregroundColor: UIColor.black]
      ("마켓컬리 주문서" as NSString).draw(at: CGPoint(x: 60, y: 30), withAttributes: style)
      for (label, value, y) in [("총 상품금액", "32,000원", 140), ("배송비", "3,000원", 290), ("주문번호", "123456", 440)] {
        (label as NSString).draw(at: CGPoint(x: 60, y: y), withAttributes: style)
        (value as NSString).draw(at: CGPoint(x: 700, y: y), withAttributes: style)
      }
    }
    let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".png")
    defer { try? FileManager.default.removeItem(at: url) }
    try png.write(to: url)
    let text = try GroceryScreenReader.read(url, labels: ["총상품금액", "배송비", "store:마켓컬리주문서"])
      .replacingOccurrences(of: " ", with: "")
    XCTAssertEqual(text.components(separatedBy: "\n"), ["마켓컬리주문서", "총상품금액:32,000원", "배송비:3,000원"])
  }

  @MainActor
  func testProductionOCRReadsSyntheticKoreanImage() throws {
    let format = UIGraphicsImageRendererFormat()
    format.scale = 1
    let size = CGSize(width: 1170, height: 1400)
    let png = UIGraphicsImageRenderer(size: size, format: format).pngData { ctx in
      UIColor.white.setFill()
      ctx.fill(CGRect(origin: .zero, size: size))
      let style: [NSAttributedString.Key:Any] = [.font:UIFont.systemFont(ofSize:52), .foregroundColor:UIColor.black]
      for (text, y) in [("내 카드와 보험", 60), ("현대카드 ZERO Edition3", 200),
                        ("삼성생명 합성 건강보험", 500), ("월 보험료: 12,000원", 566)] {
        (text as NSString).draw(at: CGPoint(x:60, y:y), withAttributes: style)
      }
    }
    let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".png")
    defer { try? FileManager.default.removeItem(at:url) }
    try png.write(to:url)
    let rows = try PortfolioScreenReader.read(url)
    XCTAssertEqual(rows.map(\.kind), ["card", "policy"])
    XCTAssertEqual(rows.map(\.issuer), ["현대카드", "삼성생명"])
    XCTAssertTrue(rows.last?.name.contains("보험") == true)
    XCTAssertEqual(rows.last?.values["월 보험료"]?.replacingOccurrences(of: " ", with: ""), "12,000원")
  }

  func testStage4RemoteScreenAndSpeechChannelSafety() {
    XCTAssertEqual(AppDelegate.remoteScreenURL(host: "100.64.0.10")?.absoluteString, "vnc://100.64.0.10:5900")
    for invalidHost in ["", "127.0.0.1:5900/evil", "host with space", "https://mac.local", "user@host"] {
      XCTAssertNil(AppDelegate.remoteScreenURL(host: invalidHost), invalidHost)
    }

    // D1 zero-channel / zero-sampleRate audio input guard prevents AVAudioEngine NSInvalidArgumentException crash
    XCTAssertFalse(AppDelegate.isValidAudioInputFormat(sampleRate: 0, channelCount: 0))
    XCTAssertFalse(AppDelegate.isValidAudioInputFormat(sampleRate: 48000, channelCount: 0))
    XCTAssertTrue(AppDelegate.isValidAudioInputFormat(sampleRate: 48000, channelCount: 1))

    // Speech availability check safely returns booleans on Simulator without blocking or throwing
    let speech = AppDelegate.speechAvailability()
    _ = speech.available
    _ = speech.onDevice
  }
}
