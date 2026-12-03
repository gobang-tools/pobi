// Read-only host diagnostics. Build once on the operator's Mac:
// mkdir -p server/.build && xcrun swiftc server/ios_mirror_probe.swift -o server/.build/ios_mirror_probe
// --self-test works without Accessibility permission, a mirror session or a phone.
import AppKit
import ApplicationServices
import Foundation

enum Observation: String {
    case absent, ambiguous, background, permission, unreadable, dialog, setup, unbound
    case connectionFailed = "connection_failed"
}

struct WindowEvidence {
    let windowCount: Int
    let ownedByMirror: Bool
    let focused: Bool
    let modal: Bool
    let standardWindow: Bool

    func result(windowIdentifier: String? = nil) -> Observation {
        guard windowCount == 1 else { return .ambiguous }
        guard ownedByMirror, focused else { return .unreadable }
        guard !modal, standardWindow else { return .dialog }
        if windowIdentifier == "iphone-mirroring-onboarding" { return .setup }
        // AXUIElementGetPid identifies the Mac app. AXIdentifier identifies a UI
        // element. Neither attests the paired iPhone or the remote Maps process.
        return .unbound
    }
}

func value(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
    var data: CFTypeRef?
    return AXUIElementCopyAttributeValue(element, key as CFString, &data) == .success ? data : nil
}

func setupStage(heading: String?, button: String?) -> Observation {
    switch (heading, button) {
    case ("iPhone에 연결할 수 없음", "다시 시도"), ("Unable to Connect to iPhone", "Try Again"):
        return .connectionFailed
    default:
        return .setup
    }
}

func probe() -> Observation {
    let identifier = "com.apple.ScreenContinuity"
    let apps = NSRunningApplication.runningApplications(withBundleIdentifier: identifier)
    guard !apps.isEmpty else { return .absent }
    guard apps.count == 1, let mirror = apps.first,
          mirror.bundleURL?.standardizedFileURL.path == "/System/Applications/iPhone Mirroring.app"
    else { return .ambiguous }
    guard mirror.isActive else { return .background }
    guard AXIsProcessTrusted() else { return .permission } // No permission prompt.
    let host = AXUIElementCreateApplication(mirror.processIdentifier)
    guard AXUIElementSetMessagingTimeout(host, 1.0) == .success,
          let windows = value(host, kAXWindowsAttribute) as? [AXUIElement]
    else { return .unreadable }
    guard windows.count == 1, let window = windows.first else { return .ambiguous }
    guard let focused = value(host, kAXFocusedWindowAttribute),
          let subrole = value(window, kAXSubroleAttribute) as? String
    else { return .unreadable }

    var pid: pid_t = -1
    let owned = AXUIElementGetPid(window, &pid) == .success && pid == mirror.processIdentifier
    // Check host-level sheet roles without reading titles, values or remote views.
    guard let children = value(window, kAXChildrenAttribute) as? [AXUIElement], children.count <= 64
    else { return .unreadable }
    let hasSheet = children.contains { (value($0, kAXRoleAttribute) as? String) == kAXSheetRole }
    let modal = (value(window, kAXModalAttribute) as? Bool) == true || hasSheet
    guard mirror.isActive else { return .background }
    let evidence = WindowEvidence(windowCount: windows.count, ownedByMirror: owned, focused: CFEqual(window, focused),
                                  modal: modal, standardWindow: subrole == kAXStandardWindowSubrole)
    let observation = evidence.result(windowIdentifier: value(window, kAXIdentifierAttribute) as? String)
    guard observation == .setup,
          let group = children.first, value(group, kAXSubroleAttribute) as? String == "AXHostingView",
          let items = value(group, kAXChildrenAttribute) as? [AXUIElement], items.count == 4,
          items.map({ value($0, kAXRoleAttribute) as? String }) == [kAXStaticTextRole, kAXStaticTextRole, kAXButtonRole, kAXButtonRole]
    else { return observation }
    // Only read fixed controls in Apple's onboarding window. The second text
    // element can include a phone name and is deliberately never read.
    let heading = value(items[0], kAXValueAttribute) as? String
    let button = (value(items[3], kAXTitleAttribute) as? String).flatMap { $0.isEmpty ? nil : $0 }
        ?? (value(items[3], kAXDescriptionAttribute) as? String)
    return setupStage(heading: heading, button: button)
}

if Array(CommandLine.arguments.dropFirst()) == ["--self-test"] {
    let fixtures: [(WindowEvidence, Observation)] = [
        (.init(windowCount: 1, ownedByMirror: true, focused: true, modal: false, standardWindow: true), .unbound),
        (.init(windowCount: 2, ownedByMirror: true, focused: true, modal: false, standardWindow: true), .ambiguous),
        (.init(windowCount: 1, ownedByMirror: false, focused: true, modal: false, standardWindow: true), .unreadable),
        (.init(windowCount: 1, ownedByMirror: true, focused: false, modal: false, standardWindow: true), .unreadable),
        (.init(windowCount: 1, ownedByMirror: true, focused: true, modal: true, standardWindow: true), .dialog),
        (.init(windowCount: 1, ownedByMirror: true, focused: true, modal: false, standardWindow: false), .dialog),
    ]
    guard fixtures.allSatisfy({ $0.0.result() == $0.1 }) else { exit(1) }
    let standard = WindowEvidence(windowCount: 1, ownedByMirror: true, focused: true, modal: false, standardWindow: true)
    guard standard.result(windowIdentifier: "iphone-mirroring-onboarding") == .setup,
          standard.result(windowIdentifier: "iphone-mirroring-onboarding-unknown") == .unbound,
          fixtures.dropFirst().allSatisfy({ $0.0.result(windowIdentifier: "iphone-mirroring-onboarding") == $0.1 })
    else { exit(1) }
    guard setupStage(heading: "iPhone에 연결할 수 없음", button: "다시 시도") == .connectionFailed,
          setupStage(heading: "Unable to Connect to iPhone", button: "Try Again") == .connectionFailed,
          setupStage(heading: nil, button: "Try Again") == .setup,
          setupStage(heading: "Unable to Connect to iPhone", button: nil) == .setup
    else { exit(1) }
    print("six-fixtures-passed")
} else if Array(CommandLine.arguments.dropFirst()) == ["--probe"],
          ProcessInfo.processInfo.environment["POBI_IOS_AX_PROBE"] == "1" {
    // No AX text, window title, remote content, phone name, or identifier leaves this process.
    print(probe().rawValue)
} else {
    print("disabled")
}
