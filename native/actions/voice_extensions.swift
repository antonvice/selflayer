import Foundation
import AppKit
import ApplicationServices
import Carbon.HIToolbox
import Darwin

// Script sources are fixed adapters. All dictated text and tab metadata travel as
// Apple-event arguments, never interpolated AppleScript or JavaScript source.
func fourCC(_ value: String) -> UInt32 { value.utf8.reduce(0) { ($0 << 8) | UInt32($1) } }
func scriptCall(_ source: String, _ arguments: [NSAppleEventDescriptor]) throws -> NSAppleEventDescriptor {
    guard let script = NSAppleScript(source: source) else { try fail("Cannot create the native app adapter.") }
    let event = NSAppleEventDescriptor.appleEvent(withEventClass: fourCC("ascr"), eventID: fourCC("psbr"), targetDescriptor: nil, returnID: -1, transactionID: 0)
    event.setParam(NSAppleEventDescriptor(string: "performaction"), forKeyword: fourCC("snam"))
    let parameters = NSAppleEventDescriptor.list()
    for (i, argument) in arguments.enumerated() { parameters.insert(argument, at: i + 1) }
    event.setParam(parameters, forKeyword: fourCC("----"))
    var error: NSDictionary?
    let output = script.executeAppleEvent(event, error: &error)
    if let error {
        if error[NSAppleScript.errorNumber] as? Int == -1743 { try fail("Allow Selflayer to control this app in System Settings → Privacy & Security → Automation, then retry.") }
        try fail("App adapter: \(error[NSAppleScript.errorMessage] ?? error)")
    }
    return output
}
func focusedWindow(_ app: NSRunningApplication) -> AXUIElement? {
    guard let value = attr(AXUIElementCreateApplication(app.processIdentifier), kAXFocusedWindowAttribute), CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
    return unsafeBitCast(value, to: AXUIElement.self)
}
func foregroundWindow() throws -> [String: Any]? {
    guard AXIsProcessTrusted() else { try fail("Grant Selflayer Accessibility access to remember windows.") }
    guard let app = NSWorkspace.shared.frontmostApplication, app.activationPolicy == .regular, app.bundleIdentifier != "com.antonvice.murmur", app.bundleIdentifier != "com.antonvice.murmur.dev", let window = focusedWindow(app) else { return nil }
    var item = identity(app)
    item["title"] = windowTitle(window)
    item["window_id"] = windowNumber(window)
    return item
}
enum DictationTarget: String {
    case editor, responder, clipboard
}
struct SecureField: LocalizedError {
    var errorDescription: String? { "Dictation is disabled in password fields." }
}
func dictationTarget(role: String, subrole: String, enabled: Bool, editable: Bool?) throws -> DictationTarget {
    if role == "AXSecureTextField" || subrole == "AXSecureTextField" { throw SecureField() }
    guard enabled, editable != false else { return .clipboard }
    if editable == true || [kAXTextFieldRole, kAXTextAreaRole, kAXComboBoxRole].contains(role) { return .editor }
    // Web and custom editors may expose only a container, or no focused AX
    // element at all. Their window still routes ordinary keyboard paste.
    switch role {
    case "", "AXUnknown", "AXGroup", "AXWebArea", "AXScrollArea", "AXLayoutArea", "AXSplitGroup", "AXWindow", "AXApplication":
        return .responder
    default:
        return .clipboard
    }
}
func dictationContext() throws -> [String: Any] {
    guard AXIsProcessTrusted() else { try fail("Grant Selflayer Accessibility access to detect the dictation destination.") }
    guard let app = NSWorkspace.shared.frontmostApplication else { try fail("Cannot determine focused app.") }
    var result = identity(app)
    if let window = focusedWindow(app) { result["window_id"] = windowNumber(window); result["window_title"] = windowTitle(window) }
    let application = AXUIElementCreateApplication(app.processIdentifier)
    var focused: CFTypeRef?
    let status = AXUIElementCopyAttributeValue(application, kAXFocusedUIElementAttribute as CFString, &focused)
    guard [.success, .noValue, .attributeUnsupported].contains(status) else { try fail("Cannot inspect the focused field.") }
    var target = DictationTarget.responder
    if let focused, CFGetTypeID(focused) == AXUIElementGetTypeID() {
        let element = unsafeBitCast(focused, to: AXUIElement.self)
        let role = attr(element, kAXRoleAttribute) as? String ?? ""
        target = try dictationTarget(role: role, subrole: attr(element, kAXSubroleAttribute) as? String ?? "",
                                     enabled: attr(element, kAXEnabledAttribute) as? Bool ?? true,
                                     editable: attr(element, "AXEditable") as? Bool)
        result["role"] = role
        result["field_id"] = attr(element, kAXIdentifierAttribute) as? String ?? ""
        result["field_dom_id"] = attr(element, "AXDOMIdentifier") as? String ?? ""
    }
    if target == .responder && IsSecureEventInputEnabled() { throw SecureField() }
    result["input"] = target == .editor
    result["paste_target"] = target.rawValue
    return result
}
func sameDestination(_ original: [String: Any], _ current: [String: Any]) -> Bool {
    for key in ["pid", "bundle_id", "path", "paste_target", "role", "field_id", "field_dom_id"] {
        let left = original[key] as? NSObject, right = current[key] as? NSObject
        if left != right { return false }
    }
    // A document becoming modified, a page title update, or a field moving while
    // speaking must not discard a completed transcript. Keep the window identity.
    if let left = original["window_id"] as? Int, let right = current["window_id"] as? Int {
        return left == right
    }
    let title = original["window_title"] as? String ?? ""
    return title == (current["window_title"] as? String ?? "")
        && (original["paste_target"] as? String != DictationTarget.responder.rawValue || !title.isEmpty)
}
func checkDeliveryCancellation() throws {
    var descriptor = pollfd(fd: STDIN_FILENO, events: Int16(POLLIN), revents: 0)
    if poll(&descriptor, 1, 0) > 0 && descriptor.revents & Int16(POLLIN | POLLHUP | POLLERR | POLLNVAL) != 0 { try fail("Cancelled") }
}
func pasteEvents() throws -> (CGEvent, CGEvent) {
    guard let source = CGEventSource(stateID: .privateState), let down = CGEvent(keyboardEventSource: source, virtualKey: 9, keyDown: true), let up = CGEvent(keyboardEventSource: source, virtualKey: 9, keyDown: false) else { try fail("Cannot create the paste keystroke.") }
    down.flags = .maskCommand; up.flags = []
    // The shortcut listener ignores only this app's own output.
    down.setIntegerValueField(.eventSourceUserData, value: 0x57504B50)
    up.setIntegerValueField(.eventSourceUserData, value: 0x57504B50)
    return (down, up)
}
enum PasteOutcome: String {
    case pasted = "Pasted"
    case copied = "Copied · press ⌘V to paste"
    case changed = "Clipboard changed · check the field"
}
// A responder can ignore ⌘V. Promising the string lets us distinguish an
// unread pasteboard from one whose text was requested during delivery.
private final class PasteTextProvider: NSObject, NSPasteboardItemDataProvider {
    let text: String
    private let lock = NSLock()
    private var supplied = false
    var wasRead: Bool { lock.withLock { supplied } }
    init(_ text: String) { self.text = text }
    func pasteboard(_ pasteboard: NSPasteboard?, item: NSPasteboardItem, provideDataForType type: NSPasteboard.PasteboardType) {
        if item.setString(text, forType: type) { lock.withLock { supplied = true } }
    }
}
private let transientPasteboardType = NSPasteboard.PasteboardType("org.nspasteboard.TransientType")

func withPasteboardText(_ text: String, board: NSPasteboard = .general, beforeWrite: () throws -> Void = {}, action: () throws -> Void) throws -> PasteOutcome {
    let previousCount = board.changeCount
    let saved = (board.pasteboardItems ?? []).map { item in
        item.types.compactMap { type -> (NSPasteboard.PasteboardType, Data)? in
            guard let data = item.data(forType: type) else { return nil }; return (type, data)
        }
    }
    let provider = PasteTextProvider(text), item = NSPasteboardItem()
    guard item.setData(Data(), forType: transientPasteboardType),
          item.setDataProvider(provider, forTypes: [.string]) else { try fail("Cannot prepare the dictation pasteboard.") }
    try beforeWrite()
    guard board.changeCount == previousCount else { return .changed }
    var count = board.clearContents()
    var leaveText = false
    defer {
        if !leaveText && board.changeCount == count {
            board.clearContents()
            board.writeObjects(saved.map { pairs in
                let item = NSPasteboardItem(); for (type, data) in pairs { item.setData(data, forType: type) }; return item
            })
        }
    }
    guard board.writeObjects([item]) else { try fail("Cannot prepare the dictation pasteboard.") }
    count = board.changeCount
    try action()
    if provider.wasRead { return .pasted }
    guard board.changeCount == count else { return .changed }
    // Materialize the unread string before this short-lived helper exits.
    count = board.clearContents()
    guard board.setString(text, forType: .string) else { try fail("Cannot keep the transcript on the clipboard.") }
    leaveText = true
    return .copied
}
func deliverDictation(_ body: [String: Any]) throws -> String {
    guard let text = body["text"] as? String, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, text.utf8.count <= 100_000, let original = body["target"] as? [String: Any] else { try fail("Missing dictation destination or text.") }
    let deadline = Date().addingTimeInterval(2)
    let modifiers: CGEventFlags = [.maskCommand, .maskAlternate, .maskControl, .maskShift]
    let board = NSPasteboard.general, initialCount = board.changeCount
    do {
        while !CGEventSource.flagsState(.hidSystemState).intersection(modifiers).isEmpty {
            try checkDeliveryCancellation()
            guard Date() < deadline else { try fail("Release the modifier keys, then try dictation again.") }
            RunLoop.current.run(until: Date().addingTimeInterval(0.01))
        }
        func checkFocus() throws {
            let current = try dictationContext()
            guard sameDestination(original, current) else { try fail("Dictation focus changed.") }
            try checkDeliveryCancellation()
        }
        guard let raw = original["paste_target"] as? String, let target = DictationTarget(rawValue: raw),
              let pid = (original["pid"] as? NSNumber)?.int32Value, pid > 0 else { try fail("Missing dictation destination.") }
        if target == .clipboard {
            try checkFocus()
            guard board.changeCount == initialCount else { return PasteOutcome.changed.rawValue }
            board.clearContents()
            guard board.setString(text, forType: .string) else { try fail("Cannot copy the transcript.") }
            return PasteOutcome.copied.rawValue
        }
        let (down, up) = try pasteEvents()
        // Recheck focus after snapshotting a potentially slow rich clipboard.
        let outcome = try withPasteboardText(text, beforeWrite: checkFocus) {
            try checkDeliveryCancellation()
            down.postToPid(pid); up.postToPid(pid)
            RunLoop.current.run(until: Date().addingTimeInterval(0.45))
        }
        return outcome.rawValue
    } catch {
        if error is SecureField || error.localizedDescription == "Cancelled" { throw error }
        try checkDeliveryCancellation()
        if board.changeCount == initialCount {
            board.clearContents()
            if board.setString(text, forType: .string) { try fail("\(error.localizedDescription) Text copied · press ⌘V.") }
        }
        throw error
    }
}

// Supported adapters use the browser's own scripting dictionary. No page content,
// cookies or JavaScript execution is requested.
let browsers = ["com.apple.Safari", "com.google.Chrome", "org.chromium.Chromium", "com.brave.Browser", "com.microsoft.edgemac", "com.vivaldi.Vivaldi"]
func browserScript(_ id: String) throws -> String {
    guard browsers.contains(id) else { try fail("Unsupported browser. Use Safari, Chrome, Brave, Edge, Chromium or Vivaldi.") }
    let safari = id == "com.apple.Safari"
    let label = safari ? "name" : "title"
    let tabID = safari ? "i" : "item i of tabIDs"
    let fetchIDs = safari ? "" : "set tabIDs to id of every tab of w"
    let current = safari ? "(index of current tab of w)" : "active tab index of w"
    let lookup = safari ? "tab tabPosition of w" : "tab id (tabIdentity as integer) of w"
    let restore = safari ? "set miniaturized of w to false" : "set minimized of w to false"
    let focus = safari ? "set current tab of w to t" : "set active tab index of w to tabPosition"
    return """
    on performaction(operation, windowIdentity, tabIdentity, tabPosition, expectedTitle, expectedURL)
        tell application id "\(id)"
            if operation is "raise_front" then
                if (count of windows) is 0 then return false
                set w to front window
                set wid to id of w
                \(restore)
                set index of w to 1
                activate
                return (id of front window) is wid
            end if
            if operation is "active" then
                if (count of windows) is 0 then return {}
                set w to front window
                set i to \(current)
                set t to tab i of w
                return {{(id of w) as text, (\(safari ? "i" : "id of t")) as text, i as integer, \(label) of t, URL of t, true}}
            end if
            if operation is "inventory" then
                set rows to {}
                if (count of windows) is 0 then return rows
                -- Chrome window indexes can have gaps, including before the front window.
                set frontID to (id of front window) as text
                repeat with w in windows
                    set wid to (id of w) as text
                    set isFront to (wid is frontID)
                    set selectedPosition to \(current)
                    set titles to \(label) of every tab of w
                    set addresses to URL of every tab of w
                    \(fetchIDs)
                    repeat with i from 1 to count titles
                        set end of rows to {wid, (\(tabID)) as text, i as integer, item i of titles, item i of addresses, (isFront and i is selectedPosition)}
                    end repeat
                end repeat
                return rows
            end if
            set w to window id windowIdentity
            set t to \(lookup)
            set actualTitle to ""
            set actualURL to ""
            try
                set actualTitle to (\(label) of t) as text
            end try
            try
                set actualURL to (URL of t) as text
            end try
            if actualTitle is not expectedTitle or actualURL is not expectedURL then error "The selected tab closed or changed; try again."
            if \(String(!safari)) then
                if ((id of tab tabPosition of w) as text) is not tabIdentity then error "The selected tab closed or changed; try again."
            end if
            if operation is "close_tab" or operation is "close_current_tab" then
                if operation is "close_current_tab" then
                    if frontmost is false then error "The browser lost focus."
                    if (id of front window) is not (id of w) then error "The browser window changed."
                    if (\(current)) is not tabPosition then error "The active tab changed."
                end if
                set priorCount to count of tabs of w
                close t
                repeat 15 times
                    delay 0.06
                    if not (exists window id windowIdentity) then return true
                    if \(String(safari)) then
                        if (count of tabs of w) < priorCount then return true
                    else
                        if not (exists tab id (tabIdentity as integer) of w) then return true
                    end if
                end repeat
                return false
            else if operation is "switch_tab" then
                \(restore)
                \(focus)
                set index of w to 1
                activate
            else
                error "Unsupported tab action"
            end if
            return true
        end tell
    end performaction
    """
}
func browserCall(_ id: String, _ operation: String, _ target: [String: Any] = [:]) throws -> NSAppleEventDescriptor {
    let window = (target["browser_window_id"] as? String).flatMap(Int32.init) ?? 0
    // Chrome returns IDs as strings. Coercing a large Apple-event number
    // back to text can round it to scientific notation.
    let tab = target["tab_id"] as? String ?? ""
    let position = target["tab_index"] as? Int ?? 0
    return try scriptCall(browserScript(id), [NSAppleEventDescriptor(string: operation), NSAppleEventDescriptor(int32: window), NSAppleEventDescriptor(string: tab), NSAppleEventDescriptor(int32: Int32(position)), NSAppleEventDescriptor(string: target["title"] as? String ?? ""), NSAppleEventDescriptor(string: target["url"] as? String ?? "")])
}
func tabInventory(only browser: String? = nil, activeOnly: Bool = false) throws -> [[String: Any]] {
    var result = [[String: Any]](), failures = [String]()
    for app in NSWorkspace.shared.runningApplications where browsers.contains(app.bundleIdentifier ?? "") && !app.isTerminated {
        if let browser, app.bundleIdentifier != browser { continue }
        do {
            let rows = try browserCall(app.bundleIdentifier!, activeOnly ? "active" : "inventory")
            if rows.numberOfItems > 0 {
                for i in 1...rows.numberOfItems {
                    guard let row = rows.atIndex(i), row.numberOfItems == 6 else { continue }
                    var item = identity(app)
                    item["browser_window_id"] = row.atIndex(1)?.stringValue ?? ""
                    item["tab_id"] = row.atIndex(2)?.stringValue ?? ""
                    item["tab_index"] = Int(row.atIndex(3)?.int32Value ?? 0)
                    item["title"] = row.atIndex(4)?.stringValue ?? ""
                    item["url"] = row.atIndex(5)?.stringValue ?? ""
                    item["frontmost"] = app.isActive && row.atIndex(6)?.booleanValue == true
                    result.append(item)
                }
            }
        } catch { failures.append("\(app.localizedName ?? "Browser"): \(error.localizedDescription)") }
    }
    // A partial snapshot could close the wrong equally named tab in another browser.
    guard failures.isEmpty else { try fail(failures.joined(separator: "; ")) }
    return result
}
func executeTab(_ kind: String, _ target: [String: Any]) throws -> String {
    guard let id = target["bundle_id"] as? String, browsers.contains(id), let pid = target["pid"] as? Int, let app = NSRunningApplication(processIdentifier: pid_t(pid)), !app.isTerminated, app.bundleIdentifier == id, app.bundleURL?.path == target["path"] as? String else { try fail("The selected browser closed or changed; try again.") }
    // Validate one exact live tab, including Safari's positional fallback.
    let matching = try tabInventory().filter { row in
        ["pid", "bundle_id", "path", "browser_window_id", "tab_id", "title", "url"].allSatisfy { (row[$0] as? NSObject) == (target[$0] as? NSObject) }
    }
    guard matching.count == 1 else { try fail("The selected tab closed or changed; try again.") }
    if target["requires_current"] as? Bool == true && matching[0]["frontmost"] as? Bool != true { try fail("The current tab changed; no tab was closed or switched.") }
    let currentOnly = kind == "close_tab" && target["requires_current"] as? Bool == true
    let output = try browserCall(id, currentOnly ? "close_current_tab" : kind, matching[0])
    guard output.booleanValue else { try fail("The browser did not confirm the tab action.") }
    return "\(kind == "close_tab" ? "Closed tab" : "Switched to tab"): \(target["title"] as? String ?? "Untitled") · \(app.localizedName ?? id)"
}
func searchFinder(_ target: [String: Any]) throws -> String {
    guard let query = target["query"] as? String, !query.isEmpty, query.utf8.count <= 500, !query.contains("\n"), !query.contains("\0") else { try fail("Name what to find in Finder.") }
    let type = target["file_type"] as? String ?? ""
    guard ["", "pdf", "image", "folder"].contains(type) else { try fail("Unsupported Finder file type.") }
    let terms = type.isEmpty ? query : "kind:\(type) \(query)"
    guard NSWorkspace.shared.showSearchResults(forQueryString: terms) else { try fail("Finder could not open the search results.") }
    return "Finder search: \(terms)"
}
func watchWindows() {
    let parent = getppid()
    var last = Data()
    while getppid() == parent && parent > 1 {
        autoreleasepool {
            if let window = try? foregroundWindow(), let data = try? JSONSerialization.data(withJSONObject: window, options: [.sortedKeys]), data != last {
                FileHandle.standardOutput.write(data + Data([10])); last = data
            }
            RunLoop.current.run(until: Date().addingTimeInterval(0.4))
        }
    }
}
func extensionSelfTest() throws -> String {
    let (down, up) = try pasteEvents()
    precondition(down.flags.contains(.maskCommand) && !up.flags.contains(.maskCommand))
    precondition(down.getIntegerValueField(.eventSourceUserData) == 0x57504B50 && up.getIntegerValueField(.eventSourceUserData) == 0x57504B50)
    // A private pasteboard verifies restoration without touching the user's
    // clipboard or posting a keystroke into any application.
    let board = NSPasteboard.withUniqueName()
    defer { board.releaseGlobally() }
    let custom = NSPasteboard.PasteboardType("com.antonvice.whisperpunk.test")
    let item = NSPasteboardItem()
    item.setString("Original clipboard", forType: .string)
    item.setData(Data([0, 1, 255]), forType: custom)
    board.writeObjects([item])
    let delivered = try withPasteboardText("Dictation", board: board) {
        precondition(board.types?.contains(transientPasteboardType) == true)
        precondition(board.string(forType: .string) == "Dictation")
    }
    precondition(delivered == .pasted)
    precondition(board.string(forType: .string) == "Original clipboard" && board.data(forType: custom) == Data([0, 1, 255]))
    enum ExpectedCancellation: Error { case cancelled }
    do {
        _ = try withPasteboardText("Cancelled dictation", board: board) { throw ExpectedCancellation.cancelled }
        preconditionFailure("Expected cancellation")
    } catch ExpectedCancellation.cancelled {}
    precondition(board.string(forType: .string) == "Original clipboard" && board.data(forType: custom) == Data([0, 1, 255]))
    let unread = try withPasteboardText("Keep this transcript", board: board) {}
    precondition(unread == .copied && board.string(forType: .string) == "Keep this transcript")
    let concurrent = try withPasteboardText("Dictation", board: board) { board.clearContents(); board.setString("New user copy", forType: .string) }
    precondition(concurrent == .changed && board.string(forType: .string) == "New user copy")
    let cases: [(String, Bool, Bool?, DictationTarget)] = [
        ("AXTextArea", true, nil, .editor), ("AXTextField", true, nil, .editor), ("AXGroup", true, true, .editor),
        ("", true, nil, .responder), ("AXWebArea", true, nil, .responder), ("AXGroup", true, nil, .responder),
        ("AXButton", true, nil, .clipboard), ("AXTextArea", true, false, .clipboard), ("AXTextField", false, nil, .clipboard)
    ]
    for (role, enabled, editable, expected) in cases {
        let target = try dictationTarget(role: role, subrole: "", enabled: enabled, editable: editable)
        precondition(target == expected)
    }
    for (role, subrole) in [("AXSecureTextField", ""), ("AXTextField", "AXSecureTextField")] {
        do { _ = try dictationTarget(role: role, subrole: subrole, enabled: true, editable: true); preconditionFailure("Secure field accepted") }
        catch is SecureField {}
    }
    let original: [String: Any] = ["pid": 10, "paste_target": "editor", "window_id": 5, "field_id": "message"]
    precondition(sameDestination(original, original))
    var moved = original; moved["window_title"] = "Edited document"; moved["field_x"] = 200; moved["field_y"] = 500
    precondition(sameDestination(original, moved))
    var anotherWindow = original; anotherWindow["window_id"] = 6
    precondition(!sameDestination(original, anotherWindow))
    var changed = original; changed["field_id"] = "search"
    precondition(!sameDestination(original, changed))
    changed = original; changed["paste_target"] = "clipboard"
    precondition(!sameDestination(original, changed))
    let opaque: [String: Any] = ["pid": 10, "paste_target": "responder", "window_id": 8]
    precondition(sameDestination(opaque, opaque))
    var unverified = opaque; unverified.removeValue(forKey: "window_id")
    precondition(!sameDestination(unverified, unverified))
    var differentApp = opaque; differentApp["pid"] = 11
    precondition(!sameDestination(opaque, differentApp))
    for id in browsers {
        if NSWorkspace.shared.urlForApplication(withBundleIdentifier: id) != nil {
            guard let adapter = NSAppleScript(source: try browserScript(id)) else { try fail("Cannot create browser adapter") }
            var error: NSDictionary?
            guard adapter.compileAndReturnError(&error) else { try fail("Browser adapter does not compile: \(error ?? [:])") }
        }
    }
    // Execute a local, non-application handler to prove quotes/newlines stay data.
    let argument = "\"; tell application \"Finder\" to quit\n<&>"
    let echo = try scriptCall("on performaction(value)\nreturn value\nend performaction", [NSAppleEventDescriptor(string: argument)])
    precondition(echo.stringValue == argument)
    return "PASS: targeted paste, rich clipboard restore, unread transcript recovery, cancellation, concurrent copy, editor and keyboard focus, secure fields, changed targets and browser adapters"
}

func layoutWindow(_ body: [String: Any], expected: AXUIElement? = nil, allowed: () -> Bool = { true }) throws -> String {
    guard AXIsProcessTrusted() else { try fail("Allow Selflayer in Accessibility to move windows.") }
    guard let pid = body["pid"] as? Int32, let app = NSWorkspace.shared.frontmostApplication,
          app.processIdentifier == pid else { try fail("The active app changed. Open Punk Bar again over the intended window.") }
    let axApp = AXUIElementCreateApplication(pid)
    guard let target = attr(axApp, kAXFocusedWindowAttribute), CFGetTypeID(target) == AXUIElementGetTypeID() else { try fail("This app has no focused window.") }
    let win = unsafeBitCast(target, to: AXUIElement.self)
    if let expected, !CFEqual(win, expected) { try fail("Window changed.") }
    guard (attr(win, "AXFullScreen") as? Bool) != true else { try fail("Exit full screen before arranging this window.") }
    func frame() throws -> CGRect {
        var origin = CGPoint.zero, size = CGSize.zero
        guard let p = attr(win, kAXPositionAttribute), let s = attr(win, kAXSizeAttribute),
              CFGetTypeID(p) == AXValueGetTypeID(), CFGetTypeID(s) == AXValueGetTypeID(),
              AXValueGetValue(unsafeBitCast(p, to: AXValue.self), .cgPoint, &origin),
              AXValueGetValue(unsafeBitCast(s, to: AXValue.self), .cgSize, &size) else { try fail("Cannot read the window frame.") }
        return CGRect(origin: origin, size: size)
    }
    guard let primary = NSScreen.screens.first else { try fail("No display available.") }
    func ax(_ r: CGRect) -> CGRect { CGRect(x:r.minX, y:primary.frame.maxY-r.maxY, width:r.width, height:r.height) }
    let old = try frame()
    func overlap(_ screen: NSScreen) -> CGFloat {
        let area = old.intersection(ax(screen.frame))
        return area.isNull ? 0 : area.width * area.height
    }
    guard let screen = NSScreen.screens.max(by: {overlap($0) < overlap($1)}) else { try fail("No display available.") }
    var rect = ax(screen.visibleFrame).integral
    switch body["layout"] as? String {
    case "left": rect.size.width = floor(rect.width / 2)
    case "right":
        let leftWidth = floor(rect.width / 2)
        rect.origin.x += leftWidth; rect.size.width -= leftWidth
    case "center":
        rect.size = CGSize(width:min(old.width,rect.width),height:min(old.height,rect.height))
        rect.origin = CGPoint(x:floor(ax(screen.visibleFrame).midX-rect.width/2),y:floor(ax(screen.visibleFrame).midY-rect.height/2))
    case "maximize": break
    default: try fail("Unknown window layout.")
    }
    func set(_ name: String, _ type: AXValueType, _ pointer: UnsafeRawPointer) throws {
        guard allowed(), let value = AXValueCreate(type,pointer), AXUIElementSetAttributeValue(win,name as CFString,value) == .success
        else { try fail("This window does not support that layout.") }
    }
    var size = rect.size, origin = rect.origin
    // AppKit can clamp a resize against the bottom edge at the old position.
    try set(kAXPositionAttribute, .cgPoint, &origin)
    if old.size != size { try set(kAXSizeAttribute, .cgSize, &size) }
    try set(kAXPositionAttribute, .cgPoint, &origin)
    for _ in 0..<12 {
        let actual = try frame()
        if abs(actual.minX - rect.minX) <= 2 && abs(actual.minY - rect.minY) <= 2 &&
            abs(actual.width - rect.width) <= 2 && abs(actual.height - rect.height) <= 2 { return "Window arranged" }
        Thread.sleep(forTimeInterval: 0.025)
    }
    try fail("This app limited its window size or position.")
}
