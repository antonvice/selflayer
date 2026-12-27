import Foundation
import AppKit
import ApplicationServices
import Contacts
import Darwin
import NaturalLanguage

func fail(_ message: String) throws -> Never { throw NSError(domain: "Selflayer", code: 1, userInfo: [NSLocalizedDescriptionKey: message]) }
func contactAccess() -> String {
    let status = CNContactStore.authorizationStatus(for: .contacts)
    if status == .authorized { return "ready" }
    return status == .notDetermined ? "ask" : "denied"
}
func launcherContacts(_ body: [String: Any]) throws -> [String: Any] {
    var access = contactAccess()
    if access == "ask", body["authorize"] as? Bool == true {
        let done = DispatchSemaphore(value: 0)
        CNContactStore().requestAccess(for: .contacts) { _, _ in done.signal() }
        guard done.wait(timeout: .now() + 60) == .success else { try fail("Contacts permission timed out.") }
        access = contactAccess()
    }
    let query = (body["query"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    guard access == "ready", query.count >= 2, query.utf8.count <= 120 else {
        return ["access": access, "contacts": []]
    }
    func fold(_ name: String) -> String {
        (name.applyingTransform(.toLatin, reverse: false) ?? name)
            .folding(options: [.caseInsensitive, .diacriticInsensitive], locale: .current)
    }
    let sought = fold(query)
    func terms(_ name: String) -> [Substring] {
        name.split(whereSeparator: { !$0.isLetter && !$0.isNumber })
    }
    let words = terms(sought)
    guard !words.isEmpty else { return ["access": access, "contacts": []] }
    let store = CNContactStore()
    let keys = [CNContactIdentifierKey, CNContactGivenNameKey, CNContactFamilyNameKey,
                CNContactMiddleNameKey, CNContactNicknameKey, CNContactOrganizationNameKey] as [CNKeyDescriptor]
    var results: [(score: Int, id: String, name: String)] = []
    try store.enumerateContacts(with: CNContactFetchRequest(keysToFetch: keys)) { contact, _ in
        let full = [contact.givenName, contact.middleName, contact.familyName].filter { !$0.isEmpty }.joined(separator: " ")
        let fields = [full, contact.nickname, contact.organizationName].filter { !$0.isEmpty }
        let values = fields.map(fold)
        let tokens = terms(values.joined(separator: " "))
        guard let name = fields.first, words.allSatisfy({ word in tokens.contains { $0.hasPrefix(word) } }) else { return }
        results.append((values.contains(sought) ? 0 : 1, contact.identifier, name))
    }
    results.sort { $0.score == $1.score ? $0.name.localizedStandardCompare($1.name) == .orderedAscending : $0.score < $1.score }
    return ["access": access, "contacts": results.prefix(5).map { ["id": $0.id, "name": $0.name] }]
}
func openLauncherContact(_ body: [String: Any]) throws -> String {
    guard contactAccess() == "ready", let id = body["id"] as? String, (1...256).contains(id.utf8.count) else {
        try fail("Allow Contacts access to open this card.")
    }
    let contact = try CNContactStore().unifiedContact(withIdentifier: id, keysToFetch: [CNContactIdentifierKey as CNKeyDescriptor])
    let allowed = CharacterSet.alphanumerics.union(CharacterSet(charactersIn: "-._"))
    guard let encoded = contact.identifier.addingPercentEncoding(withAllowedCharacters: allowed),
          let url = URL(string: "addressbook://\(encoded)"), NSWorkspace.shared.open(url)
    else { try fail("Could not open the contact card.") }
    return "Opened contact"
}
func attr(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
    var value: CFTypeRef?
    return AXUIElementCopyAttributeValue(element, name as CFString, &value) == .success ? value : nil
}
func windows(_ app: NSRunningApplication) -> [AXUIElement] {
    attr(AXUIElementCreateApplication(app.processIdentifier), kAXWindowsAttribute) as? [AXUIElement] ?? []
}
func windowNumber(_ window: AXUIElement, onScreenOnly: Bool = false) -> Int? {
    if let number = (attr(window, "AXWindowNumber") as? NSNumber)?.intValue { return number }
    var pid: pid_t = 0
    guard AXUIElementGetPid(window, &pid) == .success,
          let position = attr(window, kAXPositionAttribute), let size = attr(window, kAXSizeAttribute),
          CFGetTypeID(position) == AXValueGetTypeID(), CFGetTypeID(size) == AXValueGetTypeID() else { return nil }
    var point = CGPoint.zero, extent = CGSize.zero
    guard AXValueGetValue(unsafeBitCast(position, to: AXValue.self), .cgPoint, &point),
          AXValueGetValue(unsafeBitCast(size, to: AXValue.self), .cgSize, &extent),
          let rows = CGWindowListCopyWindowInfo([onScreenOnly ? .optionOnScreenOnly : .optionAll, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else { return nil }
    let matches = rows.filter { row in
        guard row[kCGWindowOwnerPID as String] as? Int == Int(pid), row[kCGWindowLayer as String] as? Int == 0,
              let bounds = row[kCGWindowBounds as String] as? [String: Any], let rect = CGRect(dictionaryRepresentation: bounds as CFDictionary) else { return false }
        return abs(rect.origin.x - point.x) < 2 && abs(rect.origin.y - point.y) < 2 && abs(rect.width - extent.width) < 2 && abs(rect.height - extent.height) < 2
    }
    return matches.count == 1 ? (matches[0][kCGWindowNumber as String] as? NSNumber)?.intValue : nil
}
func windowTitle(_ window: AXUIElement) -> String { attr(window, kAXTitleAttribute) as? String ?? "" }
func identity(_ app: NSRunningApplication) -> [String: Any] {
    ["pid": Int(app.processIdentifier), "bundle_id": app.bundleIdentifier ?? "", "path": app.bundleURL?.path ?? "", "name": app.localizedName ?? "Application"]
}
func inventory(_ kind: String) throws -> [[String: Any]] {
    if kind == "dictation_context" { return [try dictationContext()] }
    if kind == "front_window" { return try foregroundWindow().map { [$0] } ?? [] }
    if kind == "switch_tab" || kind == "close_tab" { return try tabInventory() }
    if kind == "active_display" {
        var point = NSEvent.mouseLocation
        if let app = NSWorkspace.shared.frontmostApplication,
           let focused = attr(AXUIElementCreateApplication(app.processIdentifier), kAXFocusedWindowAttribute),
           CFGetTypeID(focused) == AXUIElementGetTypeID() {
            let window = unsafeBitCast(focused, to: AXUIElement.self)
            if let position = attr(window, kAXPositionAttribute), let size = attr(window, kAXSizeAttribute),
               CFGetTypeID(position) == AXValueGetTypeID(), CFGetTypeID(size) == AXValueGetTypeID() {
                var origin = CGPoint.zero, extent = CGSize.zero
                if AXValueGetValue(unsafeBitCast(position, to: AXValue.self), .cgPoint, &origin),
                   AXValueGetValue(unsafeBitCast(size, to: AXValue.self), .cgSize, &extent) {
                    let top = NSScreen.screens.first?.frame.maxY ?? 0
                    point = CGPoint(x: origin.x + extent.width / 2, y: top - origin.y - extent.height / 2)
                }
            }
        }
        guard let screen = NSScreen.screens.first(where: { $0.frame.contains(point) }) ?? NSScreen.main else { try fail("No active display") }
        return [["x": screen.frame.midX, "y": screen.frame.midY]]
    }
    let running = NSWorkspace.shared.runningApplications.filter { $0.activationPolicy == .regular && !$0.isTerminated }
    if kind == "open_app" {
        var result = [[String: Any]](), seen = Set<String>()
        // Prefer installed release bundles when a development copy shares its identity.
        let roots = ["/Applications", NSHomeDirectory() + "/Applications", "/System/Applications", "/System/Library/CoreServices/Applications"]
        for root in roots {
            let keys: Set<URLResourceKey> = [.isHiddenKey, .isSymbolicLinkKey]
            guard let enumerator = FileManager.default.enumerator(at: URL(fileURLWithPath: root), includingPropertiesForKeys: Array(keys), options: [.skipsPackageDescendants]) else { continue }
            for case let url as URL in enumerator {
                let isApp = url.pathExtension.lowercased() == "app"
                let flags = try? url.resourceValues(forKeys: keys)
                // macOS exposes Safari through a hidden, normally named .app symlink.
                if url.lastPathComponent.hasPrefix(".") || (flags?.isHidden == true && !(isApp && flags?.isSymbolicLink == true)) {
                    enumerator.skipDescendants()
                    continue
                }
                if isApp {
                    enumerator.skipDescendants()
                    guard let bundle = Bundle(url: url), let id = bundle.bundleIdentifier, seen.insert(id).inserted else { continue }
                    let shortName = bundle.object(forInfoDictionaryKey: "CFBundleName") as? String ?? url.deletingPathExtension().lastPathComponent
                    let name = bundle.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String ?? shortName
                    result.append(["bundle_id": id, "path": url.path, "name": name, "short_name": shortName, "running": running.contains { $0.bundleIdentifier == id }])
                } else if enumerator.level > 4 { enumerator.skipDescendants() }
            }
        }
        for app in running {
            guard let id = app.bundleIdentifier, app.bundleURL != nil, seen.insert(id).inserted else { continue }
            result.append(identity(app))
        }
        return result.sorted { ($0["name"] as? String ?? "") < ($1["name"] as? String ?? "") }
    }
    guard kind == "close_app" || kind == "switch_window" else { try fail("Unknown inventory type") }
    guard AXIsProcessTrusted() else { try fail("Grant Selflayer Accessibility access to list and focus windows.") }
    var result = [[String: Any]]()
    for app in running {
        let list = windows(app)
        if kind == "close_app" {
            var item = identity(app)
            item["titles"] = list.map(windowTitle)
            result.append(item)
        } else {
            for window in list {
                var item = identity(app)
                item["title"] = windowTitle(window)
                item["window_id"] = windowNumber(window)
                item["minimized"] = (attr(window, kAXMinimizedAttribute) as? Bool) ?? false
                item["frontmost"] = app.isActive && attr(AXUIElementCreateApplication(app.processIdentifier), kAXFocusedWindowAttribute).map { CFEqual($0, window) } == true
                // Empty titles may still be useful, but identical untitled windows cannot be resolved safely.
                result.append(item)
            }
        }
    }
    return result
}
func launcherIcon(_ target: [String: Any]) throws -> String {
    guard let path = target["path"] as? String,
          URL(fileURLWithPath: path).pathExtension.lowercased() == "app",
          FileManager.default.fileExists(atPath: path) else { try fail("Application icon unavailable") }
    let pixels = 64
    guard let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels,
        bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
        bytesPerRow: 0, bitsPerPixel: 0),
        let context = NSGraphicsContext(bitmapImageRep: bitmap) else { try fail("Cannot draw application icon") }
    let image = NSWorkspace.shared.icon(forFile: path)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = context
    image.draw(in: NSRect(x: 0, y: 0, width: pixels, height: pixels))
    NSGraphicsContext.restoreGraphicsState()
    guard let png = bitmap.representation(using: .png, properties: [:]) else { try fail("Cannot encode application icon") }
    return "data:image/png;base64," + png.base64EncodedString()
}
func execute(_ body: [String: Any]) throws -> String {
    guard let kind = body["kind"] as? String else { try fail("Missing action") }
    let target = body["target"] as? [String: Any] ?? [:]
    if kind == "layout_window" { return try layoutWindow(body) }
    if kind == "deliver_dictation" { return try deliverDictation(body) }
    if kind == "switch_tab" || kind == "close_tab" { return try executeTab(kind, target) }
    if kind == "finder_search" { return try searchFinder(target) }
    if kind == "launcher_icon" { return try launcherIcon(target) }
    if kind == "mute_sound" {
        // Fixed source; no model or window text is interpolated into executable code.
        var error: NSDictionary?
        NSAppleScript(source: "set volume with output muted")?.executeAndReturnError(&error)
        if let error { try fail("Cannot mute sound: \(error)") }
        return "Sound muted"
    }
    if kind == "screen_off" || kind == "screen_on" {
        guard let lib = dlopen("/System/Library/PrivateFrameworks/DisplayServices.framework/DisplayServices", RTLD_NOW), let symbol = dlsym(lib, "DisplayServicesSetBrightness") else { try fail("Brightness control is unavailable on this display.") }
        defer { dlclose(lib) }
        typealias SetBrightness = @convention(c) (UInt32, Float) -> Int32
        let setBrightness = unsafeBitCast(symbol, to: SetBrightness.self)
        let level: Float = kind == "screen_on" ? 1 : 0
        guard setBrightness(CGMainDisplayID(), level) == 0 else { try fail("This display does not support native brightness control.") }
        return level == 0 ? "Display brightness set to minimum" : "Display brightness set to maximum"
    }
    guard let id = target["bundle_id"] as? String, !id.isEmpty else { try fail("Missing application identity") }
    if kind == "open_app" || kind == "reveal_app" {
        guard let path = target["path"] as? String, let bundle = Bundle(path: path), bundle.bundleIdentifier == id else { try fail("The selected application moved or changed; try again.") }
        if kind == "reveal_app" {
            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
            return "Revealed application in Finder"
        }
        var launchURL = bundle.bundleURL
        // Docker.app is the backend. Reopen its live dashboard when the engine is already running.
        if id == "com.docker.docker" {
            let dashboard = launchURL.appendingPathComponent("Contents/MacOS/Docker Desktop.app")
            if NSRunningApplication.runningApplications(withBundleIdentifier: "com.electron.dockerdesktop")
                .contains(where: { !$0.isTerminated && $0.bundleURL?.path == dashboard.path }) {
                launchURL = dashboard
            }
        }
        let configuration = NSWorkspace.OpenConfiguration()
        configuration.activates = true
        var completed = false, failure: Error?
        NSWorkspace.shared.openApplication(at: launchURL, configuration: configuration) { _, error in failure = error; completed = true }
        let deadline = Date().addingTimeInterval(8)
        while !completed && Date() < deadline { RunLoop.current.run(until: Date().addingTimeInterval(0.02)) }
        guard completed else { try fail("macOS did not finish opening the application.") }
        if let failure { throw failure }
        return "Opened \(target["name"] as? String ?? id)"
    }
    guard let pid = target["pid"] as? Int, let app = NSRunningApplication(processIdentifier: pid_t(pid)), !app.isTerminated, app.bundleIdentifier == id, app.bundleURL?.path == target["path"] as? String else { try fail("The selected application closed or changed; try again.") }
    if kind == "close_app" {
        guard app.terminate() else { try fail("The application refused to quit. Check for a save dialog.") }
        return "Requested quit: \(app.localizedName ?? id)"
    }
    guard kind == "switch_window", AXIsProcessTrusted() else { try fail("Window switching requires Accessibility access.") }
    let title = target["title"] as? String ?? ""
    let number = target["window_id"] as? Int
    let matches = windows(app).filter { window in number.map { windowNumber(window) == $0 } ?? (windowTitle(window) == title) }
    guard matches.count == 1, let window = matches.first else { try fail("The selected window changed or is ambiguous; try again.") }
    if (attr(window, kAXMinimizedAttribute) as? Bool) == true {
        guard AXUIElementSetAttributeValue(window, kAXMinimizedAttribute as CFString, kCFBooleanFalse) == .success else { try fail("Cannot restore the selected window.") }
    }
    let application = AXUIElementCreateApplication(app.processIdentifier)
    let focused = AXUIElementSetAttributeValue(application, kAXFrontmostAttribute as CFString, kCFBooleanTrue)
    guard focused == .success else { try fail("macOS could not activate that app (\(focused.rawValue)).") }
    // Some SwiftUI windows omit AXRaise. Request main/focused window as well,
    // then verify the actual result rather than treating an unsupported hint as failure.
    _ = AXUIElementSetAttributeValue(window, kAXMainAttribute as CFString, kCFBooleanTrue)
    _ = AXUIElementSetAttributeValue(application, kAXFocusedWindowAttribute as CFString, window)
    _ = AXUIElementPerformAction(window, kAXRaiseAction as CFString)
    let deadline = Date().addingTimeInterval(1)
    func selected() -> Bool {
        NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier && attr(application, kAXFocusedWindowAttribute).map { CFEqual($0, window) } == true
    }
    while !selected() && Date() < deadline { RunLoop.current.run(until: Date().addingTimeInterval(0.02)) }
    guard selected() else { try fail("macOS could not focus the selected window. It may be on another Space or inaccessible.") }
    return "Switched to \(app.localizedName ?? id): \(title)"
}
private func watchClipboard() throws {
    let parent = getppid()
    let clipboard = NSPasteboard.general
    var previous = clipboard.changeCount
    while getppid() == parent {
        Thread.sleep(forTimeInterval: 0.65)
        let count = clipboard.changeCount
        guard count != previous else { continue }
        previous = count
        guard let types = clipboard.types, types.contains(.string),
              !types.contains(.fileURL), !types.contains(where: {
                  let name = $0.rawValue.lowercased()
                  return name.contains("concealed") || name.contains("transient") ||
                         name.contains("autogenerated") || name.contains("password")
              }),
              let data = clipboard.data(forType: .string), (1...16384).contains(data.count),
              let value = String(data: data, encoding: .utf8),
              clipboard.changeCount == count else { continue }
        let line = try JSONEncoder().encode(value) + Data([10])
        try FileHandle.standardOutput.write(contentsOf: line)
    }
}

@main struct MacActions {
    static func main() {
        // Cancellation arrives as a second line. Do not let readLine prefetch
        // it into stdio's buffer, where poll(STDIN_FILENO) could not see it.
        setvbuf(stdin, nil, _IONBF, 0)
        do {
            if CommandLine.arguments.contains("--live") {
                guard readLine() == #""begin""# else { return }
                liveSession()
            }
            if CommandLine.arguments.contains("--watch-clipboard") { try watchClipboard(); return }
            if CommandLine.arguments.contains("--watch-windows") { watchWindows(); return }
            if CommandLine.arguments.contains("--self-test") { print(try extensionSelfTest()); return }
            let body = try JSONSerialization.jsonObject(with: Data((readLine() ?? "{}").utf8)) as? [String: Any] ?? [:]
            let response: [String: Any]
            if body["kind"] as? String == "speech_languages", let phrases = body["phrases"] as? [String] {
                response = ["scores": phrases.map { phrase -> [String: Double] in
                    let recognizer = NLLanguageRecognizer()
                    recognizer.processString(phrase)
                    return Dictionary(uniqueKeysWithValues: recognizer.languageHypotheses(withMaximum: 5).map { ($0.key.rawValue, $0.value) })
                }]
            }
            else if body["kind"] as? String == "article_note" {
                guard let title = body["title"] as? String, let text = body["text"] as? String,
                      !title.isEmpty, !text.isEmpty, text.utf8.count <= 24000 else { try fail("Invalid article note.") }
                let html = text.replacingOccurrences(of:"&", with:"&amp;").replacingOccurrences(of:"<", with:"&lt;")
                    .replacingOccurrences(of:">", with:"&gt;").replacingOccurrences(of:"\n", with:"<br>")
                let result = try scriptCall("""
                on performaction(noteTitle, noteBody)
                    tell application id "com.apple.Notes"
                        set savedNote to make new note at default folder of default account with properties {name:noteTitle, body:noteBody}
                        return id of savedNote
                    end tell
                end performaction
                """, [NSAppleEventDescriptor(string:title), NSAppleEventDescriptor(string:html)])
                guard result.stringValue?.isEmpty == false else { try fail("Notes did not confirm the save.") }
                response = ["message":"Saved to Notes"]
            }
            else if body["kind"] as? String == "chrome_access" {
                guard AXIsProcessTrusted() else { try fail("Enable Selflayer in Privacy & Security → Accessibility.") }
                guard !NSRunningApplication.runningApplications(withBundleIdentifier: "com.google.Chrome").isEmpty
                else { try fail("Open Chrome, then check access again.") }
                _ = try scriptCall("""
                on performaction()
                    tell application id "com.google.Chrome" to return count of windows
                end performaction
                """, [])
                response = [:]
            }
            else if body["kind"] as? String == "launcher_contacts" { response = try launcherContacts(body) }
            else if body["kind"] as? String == "access_status" { response = accessStatus(request: body["request"] as? String) }
            else if body["kind"] as? String == "launcher_calendar" { response = try launcherCalendar(body) }
            else if let kind = body["kind"] as? String, ["launcher_copy","copy_transcript"].contains(kind) {
                guard let text = body["text"] as? String, (1...(kind == "copy_transcript" ? 100000 : 24000)).contains(text.utf8.count) else { try fail("Nothing to copy.") }
                NSPasteboard.general.clearContents()
                guard NSPasteboard.general.setString(text, forType: .string) else { try fail("Clipboard write failed.") }
                response = [:]
            }
            else if body["kind"] as? String == "launcher_open_contact" { response = ["message": try openLauncherContact(body)] }
            else if body["kind"] as? String == "triage_permissions" { response = ["message": triageMacPermissions()] }
            else if let kind = body["kind"] as? String, ["triage_bill", "triage_event"].contains(kind) {
                response = ["message": try triageMacAction(kind, body)]
            }
            else if let kind = body["inventory"] as? String { response = ["targets": try inventory(kind)] }
            else { response = ["message": try execute(body)] }
            let data = try JSONSerialization.data(withJSONObject: response)
            FileHandle.standardOutput.write(data + Data([10]))
        } catch {
            let data = try? JSONSerialization.data(withJSONObject: ["error": error.localizedDescription])
            if let data { FileHandle.standardOutput.write(data + Data([10])) }
            exit(1)
        }
    }
}
