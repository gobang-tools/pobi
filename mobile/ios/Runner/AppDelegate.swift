import AVFoundation
import Flutter
import LocalAuthentication
import MapKit
import PhotosUI
import Security
import Speech
import UIKit
import UniformTypeIdentifiers
import WebKit

@main
@objc class AppDelegate: FlutterAppDelegate {
  private let vault = "dev.pobi.mobile.private-state.v1"
  private let proofTag = Data("dev.pobi.mobile.biometric.v1".utf8)
  private var groceryPicker: AnyObject?
  private var receiptPicker: AnyObject?
  private let keyQueue = DispatchQueue(label: "dev.pobi.private-key")
  private var speechChannel: FlutterMethodChannel?
  private var speechRecognizer: SFSpeechRecognizer?
  private var recognitionRequest: SFSpeechAudioBufferRecognitionRequest?
  private var recognitionTask: SFSpeechRecognitionTask?
  private var audioEngine: AVAudioEngine?
  private var hasAudioTap = false
  private var speechGeneration: Int = 0

  override func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
  ) -> Bool {
    GeneratedPluginRegistrant.register(with: self)
    guard let registrar = registrar(forPlugin: "PobiPrivate") else {
      return false
    }
    let collections = OwnerCollections()
    let shopping = FlutterMethodChannel(name: "pobi/shopping", binaryMessenger: registrar.messenger())
    shopping.setMethodCallHandler { call, reply in
      self.keyQueue.async {
        do {
          let result: String?
          switch call.method {
          case "readShoppingInterests": result = try collections.read(.shopping)
          case "writeShoppingInterests":
            guard let text = call.arguments as? String else { throw StoreError.invalid }
            try collections.write(text, to: .shopping)
            result = nil
          default:
            DispatchQueue.main.async { reply(FlutterMethodNotImplemented) }
            return
          }
          DispatchQueue.main.async { reply(result) }
        } catch {
          DispatchQueue.main.async { reply(FlutterError(code: "shopping_storage", message: "관심 제품을 저장하거나 읽을 수 없어요.", details: nil)) }
        }
      }
    }
    let channel = FlutterMethodChannel(name: "pobi/private", binaryMessenger: registrar.messenger())
    channel.setMethodCallHandler { call, reply in
      self.keyQueue.async {
        do {
          let value: Any?
          switch call.method {
          case "openFinanceDocuments", "openFinancePortfolio":
            let portfolio = call.method == "openFinancePortfolio"
            let asset = registrar.lookupKey(forAsset: portfolio ? "assets/finance/portfolio.html" : "assets/finance/index.html")
            guard let url = Bundle.main.url(forResource: asset, withExtension: nil),
                  let html = try? String(contentsOf: url, encoding: .utf8) else { throw StoreError.invalid }
            DispatchQueue.main.async {
              guard let owner = self.window?.rootViewController ??
                UIApplication.shared.connectedScenes.compactMap({ ($0 as? UIWindowScene)?.windows.first(where: { $0.isKeyWindow })?.rootViewController }).first,
                owner.presentedViewController == nil else {
                reply(FlutterError(code: "reader_unavailable", message: nil, details: nil))
                return
              }
              let reader = FinanceDocumentController(html: html, portfolio: portfolio)
              owner.present(UINavigationController(rootViewController: reader), animated: true) { reply(nil) }
            }
            return
          case "pickReceiptDocument":
            let kind = (call.arguments as? String) ?? "photo"
            DispatchQueue.main.async {
              guard self.receiptPicker == nil,
                    let owner = self.window?.rootViewController ??
                      UIApplication.shared.connectedScenes.compactMap({ ($0 as? UIWindowScene)?.windows.first(where: { $0.isKeyWindow })?.rootViewController }).first,
                    owner.presentedViewController == nil else {
                reply(FlutterError(code: "picker_unavailable", message: nil, details: nil))
                return
              }
              let helper = ReceiptDocumentPicker { result in
                self.receiptPicker = nil
                reply(result)
              }
              self.receiptPicker = helper
              if kind == "pdf" {
                let types: [UTType] = [.pdf, .image, .plainText]
                let docPicker = UIDocumentPickerViewController(forOpeningContentTypes: types, asCopy: true)
                docPicker.allowsMultipleSelection = false
                docPicker.delegate = helper
                owner.present(docPicker, animated: true)
              } else if #available(iOS 14, *) {
                var config = PHPickerConfiguration()
                config.filter = .images
                config.selectionLimit = 1
                let photoPicker = PHPickerViewController(configuration: config)
                photoPicker.delegate = helper
                owner.present(photoPicker, animated: true)
              } else {
                self.receiptPicker = nil
                reply(FlutterError(code: "picker_unavailable", message: nil, details: nil))
              }
            }
            return
          case "pickGroceryScreen":
            guard let labels = call.arguments as? [String], (1...100).contains(labels.count),
                  labels.allSatisfy({ (1...32).contains($0.count) }) else { throw StoreError.invalid }
            DispatchQueue.main.async {
              guard #available(iOS 14, *), self.groceryPicker == nil,
                    let owner = UIApplication.shared.connectedScenes.compactMap({ ($0 as? UIWindowScene)?.windows.first(where: { $0.isKeyWindow })?.rootViewController }).first,
                    owner.presentedViewController == nil else {
                reply(FlutterError(code: "picker_unavailable", message: nil, details: nil))
                return
              }
              let reader = GroceryScreenPicker(labels: Set(labels)) { value in
                self.groceryPicker = nil
                reply(value)
              }
              self.groceryPicker = reader
              var config = PHPickerConfiguration()
              config.filter = .images
              config.selectionLimit = 1
              let picker = PHPickerViewController(configuration: config)
              picker.delegate = reader
              owner.present(picker, animated: true)
            }
            return
          case "openTablingApp":
            guard call.arguments == nil, let url = URL(string: "https://apps.apple.com/kr/app/id1388891287") else { throw StoreError.invalid }
            DispatchQueue.main.async {
              UIApplication.shared.open(url) { opened in
                if opened { reply(nil) }
                else { reply(FlutterError(code: "tabling_unavailable", message: "App Store를 열 수 없어요.", details: nil)) }
              }
            }
            return
          case "openKorailPlusApp":
            guard call.arguments == nil, let url = URL(string: "https://apps.apple.com/kr/app/id1000558562") else { throw StoreError.invalid }
            DispatchQueue.main.async {
              UIApplication.shared.open(url) { opened in
                if opened { reply(nil) }
                else { reply(FlutterError(code: "korail_unavailable", message: "코레일+ 페이지를 열 수 없어요.", details: nil)) }
              }
            }
            return
          case "openTmoneyGoApp":
            guard call.arguments == nil, let url = URL(string: "https://apps.apple.com/kr/app/id1483433931") else { throw StoreError.invalid }
            DispatchQueue.main.async {
              UIApplication.shared.open(url) { opened in
                if opened { reply(nil) }
                else { reply(FlutterError(code: "tmoneygo_unavailable", message: "티머니GO 페이지를 열 수 없어요.", details: nil)) }
              }
            }
            return
          case "openCatchTableApp":
            guard call.arguments == nil, let url = URL(string: "https://apps.apple.com/kr/app/id1485193566") else { throw StoreError.invalid }
            DispatchQueue.main.async {
              UIApplication.shared.open(url) { opened in
                if opened { reply(nil) }
                else { reply(FlutterError(code: "catchtable_unavailable", message: "캐치테이블 페이지를 열 수 없어요.", details: nil)) }
              }
            }
            return
          case "openGroceryCart":
            let carts = ["coupang": "https://checkout.coupang.com/", "kurly": "https://www.kurly.com/cart",
                         "naver": "https://shopping.naver.com/cart"]
            guard let store = call.arguments as? String, let address = carts[store],
                  let url = URL(string: address) else { throw StoreError.invalid }
            DispatchQueue.main.async {
              UIApplication.shared.open(url) { opened in
                if opened { reply(nil) }
                else { reply(FlutterError(code: "cart_unavailable", message: nil, details: nil)) }
              }
            }
            return
          case "openPlace":
            guard let name = call.arguments as? String, let place = Self.mapDestination(named: name) else {
              throw StoreError.invalid
            }
            DispatchQueue.main.async {
              let didOpen: (Bool) -> Void = { opened in
                if opened { reply(nil) } else {
                  reply(FlutterError(code: "map_open", message: "Apple 지도를 열 수 없어요.", details: nil))
                }
              }
              if #available(iOS 18.4, *) {
                UIApplication.shared.open(place.search, options: [.universalLinksOnly: true], completionHandler: didOpen)
              } else {
                let mapItem = MKMapItem(placemark: MKPlacemark(coordinate: place.position))
                mapItem.name = name
                didOpen(mapItem.openInMaps(launchOptions: nil))
              }
            }
            return
          case "readDiningObservation": value = try collections.read(.dining)
          case "writeDiningObservation":
            guard let text = call.arguments as? String else { throw StoreError.invalid }
            try collections.write(text, to: .dining)
            value = nil
          case "readContestBookmarks": value = try collections.read(.contests)
          case "writeContestBookmarks":
            guard let text = call.arguments as? String else { throw StoreError.invalid }
            try collections.write(text, to: .contests)
            value = nil
          case "openSource", "openEventSource", "openContestSource", "openProductSource", "openRepurchaseProduct":
            let sources: Set<String> = [
              "https://en.wikipedia.org/wiki/Seoul_Station", "https://en.wikipedia.org/wiki/Busan_station",
              "https://chatgpt.com/settings/usage", "https://claude.ai/new",
              "https://www.mimefestival.com/library/contestView?no=1249",
              "https://www.tabling.co.kr/",
              "https://app.catchtable.co.kr/",
              "https://www.shillahotels.com/ko/theshilla/seoul/dining/restaurant/palsun.do",
              "https://www.korail.com/ticket/search/general",
              "https://www.kobus.co.kr/main.do",
              "https://txbus.t-money.co.kr/",
              "https://en.wikipedia.org/wiki/Gwanghwamun", "https://www.data.go.kr/data/15098552/openapi.do",
              "https://snxbest.naver.com/product/best/buy?ageType=ALL&categoryId=A&periodType=DAILY&sortType=PRODUCT_BUY",
              "https://pages.coupang.com/m/149139"
            ]
            guard let raw = call.arguments as? String,
              (sources.contains(raw) && call.method == "openSource" ||
               call.method == "openContestSource" && Self.isContestSource(raw) ||
               call.method == "openEventSource" && Self.isEventSource(raw) ||
               call.method == "openProductSource" && Self.isProductSource(raw) ||
               call.method == "openRepurchaseProduct" && Self.isRepurchaseProduct(raw)),
              let url = URL(string: raw) else { throw StoreError.invalid }
            DispatchQueue.main.async {
              UIApplication.shared.open(url, options: [:]) { opened in
                if opened { reply(nil) } else {
                  reply(FlutterError(code: "source_open", message: "원문을 열 수 없어요.", details: nil))
                }
              }
            }
            return
          case "openWebHandoff":
            // A web task the Mac could not finish, opened on the phone. Checked here again, not only in Dart.
            guard let raw = call.arguments as? String, let url = Self.webHandoffURL(raw) else { throw StoreError.invalid }
            DispatchQueue.main.async {
              UIApplication.shared.open(url, options: [:]) { opened in
                if opened { reply(nil) } else {
                  reply(FlutterError(code: "handoff_open", message: "이 휴대폰에서 페이지를 열 수 없어요.", details: nil))
                }
              }
            }
            return
          case "openAdvisor":
            guard let raw = call.arguments as? String,
              raw.range(of: "^https://discord[.]com/channels/@me/[0-9]+$", options: .regularExpression) != nil,
              let url = URL(string: raw) else { throw StoreError.invalid }
            DispatchQueue.main.async {
              UIApplication.shared.open(url, options: [:]) { opened in
                if opened { reply(nil) } else {
                  reply(FlutterError(code: "open_url", message: "Discord를 열 수 없어요.", details: nil))
                }
              }
            }
            return
          case "canOpenRemoteScreen":
            guard let url = URL(string: "vnc://127.0.0.1:5900") else { throw StoreError.invalid }
            DispatchQueue.main.async {
              reply(UIApplication.shared.canOpenURL(url))
            }
            return
#if targetEnvironment(simulator)
          case "simConfig":
            let env = ProcessInfo.processInfo.environment
            let args = ProcessInfo.processInfo.arguments
            func argVal(_ prefix: String) -> String? {
              args.first(where: { $0.hasPrefix(prefix) }).map { String($0.dropFirst(prefix.count)) }
            }
            let cfg: [String: String] = [
              "pair": env["POBI_SIM_PAIR"] ?? argVal("--pobi-sim-pair=") ?? "",
              "scene": env["POBI_SIM_SCENE"] ?? argVal("--pobi-sim-scene=") ?? "",
              "ca_b64": env["POBI_SIM_CA_B64"] ?? argVal("--pobi-sim-ca-b64=") ?? "",
            ]
            NSLog("POBI_SIM_CONFIG hasPair=%d scene=%@ hasCa=%d",
                  cfg["pair"]!.isEmpty ? 0 : 1,
                  cfg["scene"]!,
                  cfg["ca_b64"]!.isEmpty ? 0 : 1)
            value = cfg
#endif
          case "usbBootstrap":
            let args = ProcessInfo.processInfo.arguments
            let argPair = args.first(where: { $0.hasPrefix("--pobi-usb-pair=") })
              .map { String($0.dropFirst("--pobi-usb-pair=".count)).trimmingCharacters(in: .whitespacesAndNewlines) } ?? ""
            var filePair = ""
            if argPair.isEmpty,
               let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first {
              let bootUrl = docs.appendingPathComponent("pobi_usb_bootstrap.json")
              if let rawData = try? Data(contentsOf: bootUrl),
                 let obj = try? JSONSerialization.jsonObject(with: rawData) as? [String: Any],
                 let s = obj["pair"] as? String {
                filePair = s.trimmingCharacters(in: .whitespacesAndNewlines)
              }
            }
            value = ["pair": argPair.isEmpty ? filePair : argPair]
          case "clearUsbBootstrap":
            if let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first {
              let bootUrl = docs.appendingPathComponent("pobi_usb_bootstrap.json")
              try? FileManager.default.removeItem(at: bootUrl)
            }
            value = true
          case "openRemoteScreen":
            guard let host = call.arguments as? String,
              let url = Self.remoteScreenURL(host: host) else { throw StoreError.invalid }
            DispatchQueue.main.async {
              UIApplication.shared.open(url, options: [:]) { opened in
                if opened { reply(nil) } else {
                  reply(FlutterError(code: "remote_screen_unavailable", message: "화면 공유 앱을 열 수 없어요.", details: nil))
                }
              }
            }
            return
          case "openNaverMap":
            guard let args = call.arguments as? [String: Any],
              let rawQuery = (args["query"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
              !rawQuery.isEmpty, rawQuery.count <= 80 else {
              throw StoreError.invalid
            }
            var webComp = URLComponents(string: "https://m.map.naver.com/search2/search.naver")!
            webComp.queryItems = [URLQueryItem(name: "query", value: rawQuery)]
            var appComp = URLComponents()
            appComp.scheme = "nmap"
            appComp.host = "search"
            let appBundle = Bundle.main.bundleIdentifier ?? "dev.pobi.pobiMobile"
            appComp.queryItems = [
              URLQueryItem(name: "query", value: rawQuery),
              URLQueryItem(name: "appname", value: appBundle),
            ]
            guard let webUrl = webComp.url else { throw StoreError.invalid }
            let appUrl = appComp.url
            DispatchQueue.main.async {
              let target = (appUrl != nil && UIApplication.shared.canOpenURL(appUrl!)) ? appUrl! : webUrl
              UIApplication.shared.open(target, options: [:]) { opened in
                reply(opened)
              }
            }
            return
          case "openKakaoMap":
            guard let args = call.arguments as? [String: Any],
              let rawQuery = (args["query"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
              !rawQuery.isEmpty, rawQuery.count <= 80 else {
              throw StoreError.invalid
            }
            var webComp = URLComponents(string: "https://m.map.kakao.com/actions/searchView")!
            webComp.queryItems = [URLQueryItem(name: "q", value: rawQuery)]
            var appComp = URLComponents()
            appComp.scheme = "kakaomap"
            appComp.host = "search"
            appComp.queryItems = [URLQueryItem(name: "q", value: rawQuery)]
            guard let webUrl = webComp.url else { throw StoreError.invalid }
            let appUrl = appComp.url
            DispatchQueue.main.async {
              let target = (appUrl != nil && UIApplication.shared.canOpenURL(appUrl!)) ? appUrl! : webUrl
              UIApplication.shared.open(target, options: [:]) { opened in
                reply(opened)
              }
            }
            return
          case "openPayCompanion":
            guard let args = call.arguments as? [String: Any],
              let method = (args["method"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) else {
              throw StoreError.invalid
            }
            let pair: (app: URL?, web: URL)
            switch method {
            case "naver_pay":
              pair = (URL(string: "naversearchapp://"), URL(string: "https://new-m.pay.naver.com/")!)
            case "kakao_pay":
              pair = (URL(string: "kakaotalk://"), URL(string: "https://www.kakaopay.com/")!)
            case "toss_pay":
              pair = (URL(string: "supertoss://"), URL(string: "https://toss.im/")!)
            default:
              throw StoreError.invalid
            }
            DispatchQueue.main.async {
              let target = (pair.app != nil && UIApplication.shared.canOpenURL(pair.app!)) ? pair.app! : pair.web
              UIApplication.shared.open(target, options: [:]) { opened in
                reply(opened)
              }
            }
            return
          case "shareText":
            guard let args = call.arguments as? [String: Any],
              let rawText = (args["text"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
              !rawText.isEmpty, rawText.count <= 4000 else {
              throw StoreError.invalid
            }
            let rawSubject = (args["subject"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
            DispatchQueue.main.async {
              guard let root = self.window?.rootViewController ??
                UIApplication.shared.connectedScenes.compactMap({ ($0 as? UIWindowScene)?.windows.first(where: { $0.isKeyWindow })?.rootViewController }).first else {
                reply(false)
                return
              }
              var owner = root
              while let presented = owner.presentedViewController {
                owner = presented
              }
              let item: Any
              if let rawSubject, !rawSubject.isEmpty {
                item = PobiShareItem(text: rawText, subject: String(rawSubject.prefix(120)))
              } else {
                item = rawText
              }
              let vc = UIActivityViewController(activityItems: [item], applicationActivities: nil)
              if let popover = vc.popoverPresentationController {
                popover.sourceView = owner.view
                popover.sourceRect = CGRect(x: owner.view.bounds.midX, y: owner.view.bounds.midY, width: 1, height: 1)
                popover.permittedArrowDirections = []
              }
              owner.present(vc, animated: true) {
                reply(true)
              }
            }
            return
          case "read": value = try self.read()
          case "write":
            guard let text = call.arguments as? String else { throw StoreError.invalid }
            try self.write(Data(text.utf8))
            value = nil
          case "clear":
            try self.checkDeletion(SecItemDelete(self.vaultQuery as CFDictionary))
            try self.checkDeletion(SecItemDelete(self.proofQuery as CFDictionary))
#if targetEnvironment(simulator)
            UserDefaults.standard.removeObject(forKey: "sim_vault_fallback")
#endif
            value = nil
          case "publicKey": value = try self.publicKey()
          case "sign":
            guard let challenge = call.arguments as? String else { throw StoreError.invalid }
            value = try self.sign(Data(challenge.utf8))
          default:
            DispatchQueue.main.async { reply(FlutterMethodNotImplemented) }
            return
          }
          DispatchQueue.main.async { reply(value) }
        } catch {
          let message = call.method == "sign" ? "본인 확인을 마치지 못했어요." : "기기 보안 기능을 사용할 수 없어요."
          DispatchQueue.main.async { reply(FlutterError(code: "device_security", message: message, details: nil)) }
        }
      }
    }
    let speech = FlutterMethodChannel(name: "pobi/speech", binaryMessenger: registrar.messenger())
    self.speechChannel = speech
    speech.setMethodCallHandler { [weak self] call, reply in
      guard let self else {
        reply(FlutterError(code: "unavailable", message: "음성 입력을 준비하지 못했어요.", details: nil))
        return
      }
      switch call.method {
      case "isAvailable":
        let info = Self.speechAvailability()
        reply(["available": info.available, "onDevice": info.onDevice])
      case "startListening":
        self.startSpeechRecognition(reply: reply)
      case "stopListening":
        self.stopSpeechRecognition(cancel: false)
        reply(nil)
      case "cancel":
        self.stopSpeechRecognition(cancel: true)
        reply(nil)
      default:
        reply(FlutterMethodNotImplemented)
      }
    }
    return super.application(application, didFinishLaunchingWithOptions: launchOptions)
  }

  private func stopSpeechRecognition(cancel: Bool = true) {
    if let engine = audioEngine {
      if hasAudioTap {
        engine.inputNode.removeTap(onBus: 0)
        hasAudioTap = false
      }
      if engine.isRunning {
        engine.stop()
      }
    }
    recognitionRequest?.endAudio()
    recognitionRequest = nil
    audioEngine = nil
    if cancel {
      speechGeneration += 1
      recognitionTask?.cancel()
      recognitionTask = nil
      try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    } else {
      recognitionTask?.finish()
    }
  }

  private func startSpeechRecognition(reply: @escaping FlutterResult) {
    SFSpeechRecognizer.requestAuthorization { [weak self] auth in
      DispatchQueue.main.async {
        guard let self else { return }
        guard auth == .authorized else {
          reply(FlutterError(code: "permission_denied", message: "설정에서 음성 인식 권한을 허용해 주세요.", details: nil))
          return
        }
        AVAudioSession.sharedInstance().requestRecordPermission { [weak self] micAllowed in
          DispatchQueue.main.async {
            guard let self else { return }
            guard micAllowed else {
              reply(FlutterError(code: "permission_denied", message: "설정에서 마이크 권한을 허용해 주세요.", details: nil))
              return
            }
            self.beginAudioCapture(reply: reply)
          }
        }
      }
    }
  }

  private func beginAudioCapture(reply: @escaping FlutterResult) {
    stopSpeechRecognition(cancel: true)
    let gen = self.speechGeneration
    guard let recognizer = SFSpeechRecognizer(locale: Locale(identifier: "ko-KR")), recognizer.isAvailable else {
      reply(FlutterError(code: "speech_unavailable", message: "이 기기에서 한국어 음성 인식을 사용할 수 없어요.", details: nil))
      return
    }
    let session = AVAudioSession.sharedInstance()
    do {
      try session.setCategory(.record, mode: .measurement, options: .duckOthers)
      try session.setActive(true, options: .notifyOthersOnDeactivation)
    } catch {
      reply(FlutterError(code: "audio_error", message: "마이크 세션을 시작하지 못했어요.", details: nil))
      return
    }
    let engine = AVAudioEngine()
    let req = SFSpeechAudioBufferRecognitionRequest()
    req.shouldReportPartialResults = true
    if recognizer.supportsOnDeviceRecognition {
      req.requiresOnDeviceRecognition = true
    }
    self.speechRecognizer = recognizer
    self.recognitionRequest = req
    self.audioEngine = engine

    let node = engine.inputNode
    let format = node.outputFormat(forBus: 0)
    guard Self.isValidAudioInputFormat(sampleRate: format.sampleRate, channelCount: format.channelCount) else {
      stopSpeechRecognition()
      reply(FlutterError(code: "audio_unavailable", message: "현재 기기 오디오 입력을 사용할 수 없어요.", details: nil))
      return
    }
    node.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
      req.append(buffer)
    }
    hasAudioTap = true
    engine.prepare()
    do {
      try engine.start()
    } catch {
      stopSpeechRecognition()
      reply(FlutterError(code: "audio_error", message: "마이크 입력을 시작하지 못했어요.", details: nil))
      return
    }

    self.recognitionTask = recognizer.recognitionTask(with: req) { [weak self] result, error in
      DispatchQueue.main.async {
        guard let self, gen == self.speechGeneration else { return }
        if let result {
          self.speechChannel?.invokeMethod("onSpeechResult", arguments: [
            "text": result.bestTranscription.formattedString,
            "isFinal": result.isFinal,
          ])
          if result.isFinal {
            self.stopSpeechRecognition(cancel: true)
          }
        } else if error != nil {
          self.speechChannel?.invokeMethod("onSpeechError", arguments: "음성을 인식하지 못했어요.")
          self.stopSpeechRecognition(cancel: true)
        }
      }
    }
    reply(["onDevice": recognizer.supportsOnDeviceRecognition])
  }

  static func remoteScreenURL(host: String) -> URL? {
    let trimmed = host.trimmingCharacters(in: .whitespacesAndNewlines)
    guard trimmed.range(of: #"\A[A-Za-z0-9.-]{1,120}\z"#, options: .regularExpression) != nil else {
      return nil
    }
    return URL(string: "vnc://\(trimmed):5900")
  }

  static func isValidAudioInputFormat(sampleRate: Double, channelCount: AVAudioChannelCount) -> Bool {
    sampleRate > 0 && channelCount > 0
  }

  static func speechAvailability() -> (available: Bool, onDevice: Bool) {
    let rec = SFSpeechRecognizer(locale: Locale(identifier: "ko-KR"))
    return (rec?.isAvailable ?? false, rec?.supportsOnDeviceRecognition ?? false)
  }

  static func isRepurchaseProduct(_ raw: String) -> Bool {
    raw.range(of: #"\Ahttps://(?:www\.coupang\.com/vp/products/[1-9][0-9]{0,19}\?itemId=[1-9][0-9]{0,19}&vendorItemId=[1-9][0-9]{0,19}|smartstore\.naver\.com/[a-z0-9][a-z0-9_-]{0,49}/products/[1-9][0-9]{0,19})\z"#,
              options: .regularExpression) != nil
  }

  // POBI_HANDOFF_HOSTS_BEGIN — must equal pobiHandoffHosts in lib/web_handoff.dart (test/web_handoff_test.dart).
  static let webHandoffHosts: Set<String> = [
    "msearch.shopping.naver.com", "m.place.naver.com", "m.search.naver.com", "booking.naver.com",
    "www.korail.com", "etk.srail.kr", "www.kobus.co.kr", "txbus.t-money.co.kr",
    "app.catchtable.co.kr", "www.tabling.co.kr", "www.oliveyoung.co.kr", "www.daisomall.co.kr",
    "www.musinsa.com", "ohou.se", "www.coupang.com", "www.kurly.com",
    "www.11st.co.kr", "m.gmarket.co.kr", "yeyak.seoul.go.kr", "www.gov.kr",
  ]
  // POBI_HANDOFF_HOSTS_END

  static let webHandoffBlockedSuffixes = [
    ".local", ".localhost", ".internal", ".lan", ".home", ".ts.net", ".test", ".invalid",
    "kbstar.com", "shinhan.com", "wooribank.com", "hanabank.com", "ibk.co.kr", "nonghyup.com",
    "kakaobank.com", "tossbank.com", "citibank.co.kr", "standardchartered.co.kr", "busanbank.co.kr",
    "kfcc.co.kr", "epostbank.go.kr", "kdb.co.kr", "suhyup-bank.com", "knbank.co.kr", "dgb.co.kr",
  ]

  /// https only, no user/password, default port, no IP or local name, no bank, built-in hosts only.
  static func webHandoffURL(_ raw: String) -> URL? {
    guard raw.count <= 2048, let parts = URLComponents(string: raw), parts.scheme == "https",
      parts.user == nil, parts.password == nil, parts.port == nil || parts.port == 443,
      let host = parts.host?.lowercased(), !host.isEmpty, !host.contains(":"),
      host.range(of: #"\A[0-9.]+\z"#, options: .regularExpression) == nil, host != "localhost",
      !webHandoffBlockedSuffixes.contains(where: { host.hasSuffix($0) }),
      webHandoffHosts.contains(host) else { return nil }
    return parts.url
  }

  static func isProductSource(_ raw: String) -> Bool {
    raw.range(of: #"\Ahttps://www\.10x10\.co\.kr/shopping/category_prd\.asp\?itemid=[1-9][0-9]{0,9}\z"#,
              options: .regularExpression) != nil
  }

  static func isEventSource(_ raw: String) -> Bool {
    raw.range(of: #"\Ahttps://(?:health\.kdca\.go\.kr|www\.goodprice\.go\.kr|yeyak\.seoul\.go\.kr)/[^\s\\]*\z"#,
              options: .regularExpression) != nil
  }

  static func isContestSource(_ raw: String) -> Bool {
    if ["https://www.drivendata.org/competitions/", "https://dacon.io/competitions/"].contains(raw) { return true }
    return raw.range(of: #"\Ahttps://(?:www\.drivendata\.org|platform\.k12-ai-infrastructure\.org)/competitions/[0-9]+/[a-z0-9-]+/\z"#,
                     options: .regularExpression) != nil
  }

  static func mapDestination(named name: String) -> (position: CLLocationCoordinate2D, search: URL)? {
    let pins: [String: CLLocationCoordinate2D] = [
      "서울역": CLLocationCoordinate2D(latitude: 37.55319, longitude: 126.97260),
      "부산역": CLLocationCoordinate2D(latitude: 35.11520, longitude: 129.04137),
      "광화문": CLLocationCoordinate2D(latitude: 37.57604, longitude: 126.97702)
    ]
    guard let position = pins[name] else { return nil }
    var search = URLComponents()
    search.scheme = "https"
    search.host = "maps.apple.com"
    search.path = "/search"
    search.queryItems = [
      URLQueryItem(name: "query", value: name),
      URLQueryItem(name: "center", value: "\(position.latitude),\(position.longitude)")
    ]
    guard let url = search.url else { return nil }
    return (position, url)
  }

  private enum StoreError: Error { case invalid }
  private var vaultQuery: [String: Any] {
    [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: vault,
     kSecAttrAccount as String: "session", kSecAttrSynchronizable as String: false]
  }
  private var proofQuery: [String: Any] {
    [kSecClass as String: kSecClassKey, kSecAttrApplicationTag as String: proofTag,
     kSecAttrKeyType as String: kSecAttrKeyTypeECSECPrimeRandom, kSecAttrKeyClass as String: kSecAttrKeyClassPrivate]
  }
  private func checkDeletion(_ status: OSStatus) throws {
#if targetEnvironment(simulator)
    if status == errSecMissingEntitlement { return }
#endif
    if status != errSecSuccess && status != errSecItemNotFound { throw StoreError.invalid }
  }

  private func read() throws -> String? {
    var query = vaultQuery
    query[kSecReturnData as String] = true
    var result: CFTypeRef?
    let status = SecItemCopyMatching(query as CFDictionary, &result)
#if targetEnvironment(simulator)
    if status == errSecMissingEntitlement {
      return UserDefaults.standard.string(forKey: "sim_vault_fallback")
    }
#endif
    if status == errSecItemNotFound { return nil }
    guard status == errSecSuccess, let data = result as? Data, let text = String(data: data, encoding: .utf8)
    else { throw StoreError.invalid }
    return text
  }

  private func write(_ data: Data) throws {
    let change = [kSecValueData as String: data] as CFDictionary
    let status = SecItemUpdate(vaultQuery as CFDictionary, change)
    if status == errSecSuccess { return }
#if targetEnvironment(simulator)
    if status == errSecMissingEntitlement {
      if let text = String(data: data, encoding: .utf8) {
        UserDefaults.standard.set(text, forKey: "sim_vault_fallback")
      }
      return
    }
#endif
    guard status == errSecItemNotFound else { throw StoreError.invalid }
    var entry = vaultQuery
    entry[kSecValueData as String] = data
    entry[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
    let addStatus = SecItemAdd(entry as CFDictionary, nil)
#if targetEnvironment(simulator)
    if addStatus == errSecMissingEntitlement {
      if let text = String(data: data, encoding: .utf8) {
        UserDefaults.standard.set(text, forKey: "sim_vault_fallback")
      }
      return
    }
#endif
    guard addStatus == errSecSuccess else { throw StoreError.invalid }
  }

  private func publicKey() throws -> String? {
    let context = LAContext()
    guard context.canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: nil) else { return nil }
    var query = proofQuery
    query[kSecReturnRef as String] = true
    var item: CFTypeRef?
    let status = SecItemCopyMatching(query as CFDictionary, &item)
    let secret: SecKey
    if status == errSecSuccess, let item = item {
      secret = item as! SecKey
    } else {
      guard status == errSecItemNotFound,
        let access = SecAccessControlCreateWithFlags(nil,
          kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly, [.privateKeyUsage, .biometryCurrentSet], nil)
      else { return nil }
      let attributes: [String: Any] = [
        kSecAttrKeyType as String: kSecAttrKeyTypeECSECPrimeRandom, kSecAttrKeySizeInBits as String: 256,
        kSecAttrTokenID as String: kSecAttrTokenIDSecureEnclave,
        kSecPrivateKeyAttrs as String: [kSecAttrIsPermanent as String: true,
          kSecAttrApplicationTag as String: proofTag, kSecAttrAccessControl as String: access]
      ]
      guard let key = SecKeyCreateRandomKey(attributes as CFDictionary, nil) else { return nil }
      secret = key
    }
    guard let key = SecKeyCopyPublicKey(secret),
      let point = SecKeyCopyExternalRepresentation(key, nil) as Data?,
      point.count == 65, point.first == 0x04 else { return nil }
    // DER SubjectPublicKeyInfo header for an uncompressed P-256 public point.
    let header = Data([0x30,0x59,0x30,0x13,0x06,0x07,0x2a,0x86,0x48,0xce,0x3d,0x02,0x01,
       0x06,0x08,0x2a,0x86,0x48,0xce,0x3d,0x03,0x01,0x07,0x03,0x42,0x00])
    return (header + point).base64EncodedString()
  }

  private func sign(_ data: Data) throws -> String {
    let context = LAContext()
    context.localizedReason = "포비 모의 주문 1,000원을 승인합니다."
    context.localizedFallbackTitle = ""
    guard context.canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: nil) else { throw StoreError.invalid }
    var query = proofQuery
    query[kSecReturnRef as String] = true
    query[kSecUseAuthenticationContext as String] = context
    var item: CFTypeRef?
    guard SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess, let item = item,
      let sig = SecKeyCreateSignature(item as! SecKey, .ecdsaSignatureMessageX962SHA256, data as CFData, nil)
    else { throw StoreError.invalid }
    return (sig as Data).base64EncodedString()
  }
}

final class PobiSceneDelegate: FlutterSceneDelegate {
  private var privacyCover: UIView?

  override func sceneWillResignActive(_ scene: UIScene) {
    guard let window, privacyCover == nil else { return }
    let cover = UIView(frame: window.bounds)
    cover.backgroundColor = UIColor(white: 0.94, alpha: 1)
    cover.autoresizingMask = [.flexibleWidth, .flexibleHeight]
    window.addSubview(cover)
    privacyCover = cover
  }

  override func sceneDidBecomeActive(_ scene: UIScene) {
    privacyCover?.removeFromSuperview()
    privacyCover = nil
  }
}

final class FinanceDocumentController: UIViewController, WKNavigationDelegate {
  private let html: String
  private var reader: WKWebView!
  private let privacyCover = UIView()
  private let portfolio: Bool
  private var screenRequest: String?
  private lazy var sources: [String:[String:String]] = {
    let key = FlutterDartProject.lookupKey(forAsset: "assets/finance/sources.json")
    guard let file = Bundle.main.url(forResource: key, withExtension: nil), let data = try? Data(contentsOf: file) else { return [:] }
    return (try? JSONDecoder().decode([String:[String:String]].self, from: data)) ?? [:]
  }()
  init(html: String, portfolio: Bool = false) { self.html = html; self.portfolio = portfolio; super.init(nibName: nil, bundle: nil) }
  required init?(coder: NSCoder) { nil }

  override func loadView() {
    let configuration = WKWebViewConfiguration()
    configuration.websiteDataStore = .nonPersistent()
    if #available(iOS 14, *), portfolio {
      configuration.userContentController.addUserScript(WKUserScript(
        source: "window.pobiCanPickScreen = true", injectionTime: .atDocumentStart, forMainFrameOnly: true))
    }
    reader = WKWebView(frame: .zero, configuration: configuration)
    reader.navigationDelegate = self
    view = reader
  }
  override func viewDidLoad() {
    super.viewDidLoad()
    if portfolio { edgesForExtendedLayout = [] }
    navigationItem.title = portfolio ? "내 카드와 보험" : "내 문서 비교"
    navigationItem.rightBarButtonItem = UIBarButtonItem(title: "대화로", style: .plain, target: self, action: #selector(finish))
    navigationItem.rightBarButtonItem?.accessibilityLabel = "포비 대화로 돌아가기"
    reader.loadHTMLString(html, baseURL: URL(string: "https://documents.pobi.invalid/"))
    privacyCover.backgroundColor = .systemBackground
    privacyCover.autoresizingMask = [.flexibleWidth, .flexibleHeight]
    NotificationCenter.default.addObserver(self, selector: #selector(coverPreview), name: UIApplication.willResignActiveNotification, object: nil)
    NotificationCenter.default.addObserver(self, selector: #selector(foregrounded), name: UIApplication.didBecomeActiveNotification, object: nil)
    NotificationCenter.default.addObserver(self, selector: #selector(backgrounded), name: UIApplication.didEnterBackgroundNotification, object: nil)
  }
  @objc private func finish() { dismiss(animated: true) }
  @objc private func coverPreview() {
    guard portfolio else { return }
    privacyCover.frame = view.bounds
    view.addSubview(privacyCover)
  }
  @objc private func foregrounded() {
    privacyCover.removeFromSuperview()
    reader.evaluateJavaScript("window.pobiPortfolioForeground?.()", completionHandler: nil)
  }
  @objc private func backgrounded() {
    screenRequest = nil
    reader.evaluateJavaScript("window.pobiForgetFiles?.();window.pobiPortfolioBackground?.()", completionHandler: nil)
  }
  func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
    if portfolio, action.navigationType == .linkActivated, action.sourceFrame.isMainFrame,
       let url = action.request.url, url.scheme == "https", url.host == "sources.pobi.invalid",
       url.port == nil, url.user == nil, url.password == nil, url.query == nil, url.fragment == nil {
      decisionHandler(.cancel)
      let id = String(url.path.dropFirst())
      if id.hasPrefix("screen/") {
        if #available(iOS 14, *), let token = UUID(uuidString: String(id.dropFirst(7))),
           presentedViewController == nil {
          screenRequest = token.uuidString.lowercased()
          var config = PHPickerConfiguration()
          config.filter = .images
          config.selectionLimit = 1
          let picker = PHPickerViewController(configuration: config)
          picker.delegate = self
          present(picker, animated: true)
        }
      } else if id == "pdf" {
        let key = FlutterDartProject.lookupKey(forAsset: "assets/finance/index.html")
        if let file = Bundle.main.url(forResource: key, withExtension: nil), let page = try? String(contentsOf: file, encoding: .utf8) {
          navigationController?.pushViewController(FinanceDocumentController(html: page), animated: true)
        }
      } else if let source = sources[id], let address = source["web"], let web = URL(string: address) {
        let notify: (String) -> Void = { [weak self] route in
          // Both tokens come from the fixed, bundled route table.
          self?.reader.evaluateJavaScript("window.pobiSourceOpened?.('\(id)','\(route)')", completionHandler: nil)
        }
        let fallback = {
          if id == "toss" { notify("missing"); return }
          UIApplication.shared.open(web) { notify($0 ? "web" : "failed") }
        }
        if let scheme = source["ios"], let app = URL(string: scheme) {
          UIApplication.shared.open(app) { $0 ? notify("app") : fallback() }
        } else if source["android"] != nil {
          UIApplication.shared.open(web, options: [.universalLinksOnly:true]) { $0 ? notify("app") : fallback() }
        } else { fallback() }
      }
      return
    }
    let url = action.request.url?.absoluteString
    decisionHandler(action.navigationType == .other && (url == "about:blank" || url == "https://documents.pobi.invalid/") ? .allow : .cancel)
  }
}

@available(iOS 14, *)
extension FinanceDocumentController: PHPickerViewControllerDelegate {
  func picker(_ picker: PHPickerViewController, didFinishPicking results: [PHPickerResult]) {
    picker.dismiss(animated: true)
    guard let token = screenRequest else { return }
    guard let provider = results.first?.itemProvider else {
      deliverScreen(token, status: "cancelled", rows: [])
      return
    }
    provider.loadFileRepresentation(forTypeIdentifier: "public.image") { [weak self] url, _ in
      // The picker owns this URL and may remove it as soon as this callback returns.
      let rows = url.flatMap { try? PortfolioScreenReader.read($0) }
      DispatchQueue.main.async {
        self?.deliverScreen(token, status: rows == nil ? "failed" : "read", rows: rows ?? [])
      }
    }
  }

  private func deliverScreen(_ token: String, status: String, rows: [ScreenHolding]) {
    guard screenRequest == token, viewIfLoaded?.window != nil else { return }
    screenRequest = nil
    reader.callAsyncJavaScript("window.pobiScreenRead?.(token, status, rows)", arguments: [
      "token": token, "status": status, "rows": rows.map { $0.fields }
    ], in: nil, in: .page, completionHandler: nil)
  }
}

@available(iOS 14, *)
private final class GroceryScreenPicker: NSObject, PHPickerViewControllerDelegate {
  private let finish: (Any?) -> Void
  private let labels: Set<String>
  init(labels: Set<String>, finish: @escaping (Any?) -> Void) {
    self.labels = labels
    self.finish = finish
  }

  func picker(_ picker: PHPickerViewController, didFinishPicking results: [PHPickerResult]) {
    picker.dismiss(animated: true)
    guard let provider = results.first?.itemProvider else { finish(nil); return }
    provider.loadFileRepresentation(forTypeIdentifier: "public.image") { url, _ in
      // Read the picker-owned file during this callback. No copy is retained.
      guard let url, let text = try? GroceryScreenReader.read(url, labels: self.labels) else {
        DispatchQueue.main.async { self.finish(FlutterError(code: "screen_unreadable", message: nil, details: nil)) }
        return
      }
      DispatchQueue.main.async { self.finish(text) }
    }
  }
}

/// Private collections survive re-pairing. Each namespace has its own atomic file.
struct OwnerCollections {
  enum Collection: String { case shopping, contests, dining }
  private let directory: URL?
  init(directory: URL? = nil) { self.directory = directory }

  private func folder() throws -> URL {
    if let directory { return directory }
    let support = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                               appropriateFor: nil, create: false)
    return support.appendingPathComponent("PobiCollections", isDirectory: true)
  }

  func read(_ collection: Collection) throws -> String? {
    let url = try folder().appendingPathComponent(collection.rawValue)
    do { return try String(contentsOf: url, encoding: .utf8) }
    catch let error as CocoaError where error.code == .fileReadNoSuchFile { return nil }
  }

  func write(_ text: String, to collection: Collection) throws {
    guard text.utf8.count <= 262_144 else { throw CocoaError(.fileWriteOutOfSpace) }
    var dir = try folder()
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    var values = URLResourceValues()
    values.isExcludedFromBackup = true
    try dir.setResourceValues(values)
    try Data(text.utf8).write(to: dir.appendingPathComponent(collection.rawValue),
                              options: [.atomic, .completeFileProtection])
  }
}

@available(iOS 14, *)
private final class ReceiptDocumentPicker: NSObject, PHPickerViewControllerDelegate, UIDocumentPickerDelegate {
  private let finish: (Any?) -> Void
  private let maxBytes = 4 * 1024 * 1024
  init(finish: @escaping (Any?) -> Void) {
    self.finish = finish
  }

  func picker(_ picker: PHPickerViewController, didFinishPicking results: [PHPickerResult]) {
    picker.dismiss(animated: true)
    guard let provider = results.first?.itemProvider else { finish(nil); return }
    provider.loadFileRepresentation(forTypeIdentifier: "public.image") { url, _ in
      guard let url, let raw = try? Data(contentsOf: url) else {
        DispatchQueue.main.async { self.finish(nil) }
        return
      }
      var payload = raw
      if payload.count > self.maxBytes, let img = UIImage(data: raw), let jpg = img.jpegData(compressionQuality: 0.72) {
        payload = jpg
      }
      guard payload.count <= self.maxBytes else {
        DispatchQueue.main.async {
          self.finish(FlutterError(code: "file_too_large", message: "4MB 이하 이미지만 선택할 수 있어요.", details: nil))
        }
        return
      }
      DispatchQueue.main.async {
        self.finish([
          "kind": "image",
          "name": url.lastPathComponent,
          "b64": payload.base64EncodedString(),
        ])
      }
    }
  }

  func documentPicker(_ controller: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL]) {
    guard let url = urls.first else { finish(nil); return }
    let scoped = url.startAccessingSecurityScopedResource()
    defer { if scoped { url.stopAccessingSecurityScopedResource() } }
    guard let raw = try? Data(contentsOf: url) else {
      finish(nil)
      return
    }
    guard raw.count <= maxBytes else {
      finish(FlutterError(code: "file_too_large", message: "4MB 이하 파일만 선택할 수 있어요.", details: nil))
      return
    }
    let ext = url.pathExtension.lowercased()
    let kind = ext == "pdf" ? "pdf" : (ext == "txt" ? "text" : "image")
    finish([
      "kind": kind,
      "name": url.lastPathComponent,
      "b64": raw.base64EncodedString(),
    ])
  }

  func documentPickerWasCancelled(_ controller: UIDocumentPickerViewController) {
    finish(nil)
  }
}

private final class PobiShareItem: NSObject, UIActivityItemSource {
  let text: String
  let subject: String
  init(text: String, subject: String) {
    self.text = text
    self.subject = subject
  }
  func activityViewControllerPlaceholderItem(_ activityViewController: UIActivityViewController) -> Any { text }
  func activityViewController(_ activityViewController: UIActivityViewController, itemForActivityType activityType: UIActivity.ActivityType?) -> Any? { text }
  func activityViewController(_ activityViewController: UIActivityViewController, subjectForActivityType activityType: UIActivity.ActivityType?) -> String { subject }
}
