import AppKit
import CryptoKit
import Vision
import ScreenCaptureKit

// One opt-in window. Only a question can take its short clip out of this process.
private final class Motion: NSObject, SCStreamOutput, SCStreamDelegate {
    private let lock = NSLock()
    private var previous = [UInt8]()
    private var changes = [Double]()
    private var frames = [(Double, Data)]()
    private var sampledAt = -Double.infinity
    private var stopped = false
    private var started = false

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        lock.lock(); stopped = true; lock.unlock()
    }
    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, sample.isValid, let pixel = sample.imageBuffer,
              let info = CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false)
                  as? [[SCStreamFrameInfo: Any]], let raw = info.first?[.status] as? Int,
              SCFrameStatus(rawValue: raw) == .complete,
              CVPixelBufferLockBaseAddress(pixel, .readOnly) == kCVReturnSuccess else { return }
        defer { CVPixelBufferUnlockBaseAddress(pixel, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(pixel) else { return }
        let bytes = base.assumingMemoryBound(to: UInt8.self)
        let row = CVPixelBufferGetBytesPerRow(pixel)
        var grid = [UInt8]()
        for y in stride(from: 2, to: CVPixelBufferGetHeight(pixel), by: 5) {
            for x in stride(from: 2, to: CVPixelBufferGetWidth(pixel), by: 5) {
                let i = y * row + x * 4
                grid.append(UInt8((Int(bytes[i]) + 2 * Int(bytes[i + 1]) + Int(bytes[i + 2])) / 4))
            }
        }
        let now = ProcessInfo.processInfo.systemUptime
        observe(grid, at: now)
        // Copy pixels, never retain a ScreenCaptureKit surface. Static windows
        // can deliver just one frame for the entire question.
        lock.lock()
        let due = now - sampledAt >= 0.4
        if due { sampledAt = now }
        lock.unlock()
        guard due, let context = CGContext(data: base, width: CVPixelBufferGetWidth(pixel),
            height: CVPixelBufferGetHeight(pixel), bitsPerComponent: 8, bytesPerRow: row,
            space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.premultipliedFirst.rawValue),
            let image = context.makeImage(),
            let jpeg = NSBitmapImageRep(cgImage: image).representation(using: .jpeg, properties: [.compressionFactor: 0.9])
        else { return }
        lock.lock(); defer { lock.unlock() }
        // Cover the entire 25-second session. A slow speech decode must not
        // evict the endpoint or substitute a later view of the window.
        if frames.last?.1 != jpeg { frames.append((now, jpeg)) }
        if frames.count > 64 { frames.removeFirst() }
    }

    func clip(ending end: Double) throws -> [String] {
        lock.lock(); defer { lock.unlock() }
        guard !stopped, let first = frames.first, first.0 <= end else { try fail("Screen clip unavailable.") }
        return [1.5, 1.0, 0.5, 0.0].map { offset in
            (frames.last(where: { $0.0 <= end - offset }) ?? first).1.base64EncodedString()
        }
    }
    func observe(_ grid: [UInt8], at time: Double) {
        lock.lock(); defer { lock.unlock() }
        var difference = 0
        for (a,b) in zip(previous, grid) where abs(Int(a) - Int(b)) > 18 {
            difference += 1
        }
        if started && difference > grid.count / 50 {
            changes.append(time)
            if changes.count > 150 { changes.removeFirst() }
        }
        previous = grid
        started = true
    }
    func count(from: Double, to: Double) throws -> Int? {
        lock.lock(); defer { lock.unlock() }
        if stopped { try fail("Live capture stopped.") }
        return started ? changes.filter { from <= $0 && $0 <= to }.count : nil
    }
}

private struct Controls {
    var scroll: AXUIElement?
    var search: AXUIElement?
    var actions: [String] = []
    init(_ window: AXUIElement) {
        func writable(_ element: AXUIElement, _ key: String) -> Bool {
            var flag = DarwinBoolean(false)
            return AXUIElementIsAttributeSettable(element, key as CFString, &flag) == .success && flag.boolValue
        }
        if attr(window, "AXFullScreen") as? Bool != true && writable(window, kAXPositionAttribute) {
            actions.append("center")
            if writable(window, kAXSizeAttribute) { actions += ["left", "right", "maximize"] }
        }
        var queue = [window], i = 0
        var bars = [AXUIElement](), fields = [AXUIElement]()
        let deadline = ProcessInfo.processInfo.systemUptime + 0.12
        while i < queue.count && ProcessInfo.processInfo.systemUptime < deadline {
            let item = queue[i]; i += 1
            let role = attr(item, kAXRoleAttribute) as? String
            if role == "AXScrollBar", attr(item, kAXOrientationAttribute) as? String == "AXVerticalOrientation",
               writable(item, kAXValueAttribute) { bars.append(item) }
            if role == "AXTextField", attr(item, kAXSubroleAttribute) as? String == "AXSearchField",
               writable(item, kAXFocusedAttribute) { fields.append(item) }
            if ["AXTable","AXList","AXOutline","AXWebArea","AXTextArea"].contains(role ?? "") { continue }
            var children: CFArray?
            if AXUIElementCopyAttributeValues(item, kAXChildrenAttribute as CFString, 0, 32, &children) == .success,
               let items = children as? [AXUIElement] {
                queue += items
                if queue.count > 120 { return }
            }
        }
        guard i == queue.count else { return }
        if bars.count == 1, let value = attr(bars[0], kAXValueAttribute) as? Double {
            scroll = bars[0]
            if value > 0 { actions.append("up") }
            if value < 1 { actions.append("down") }
        }
        if fields.count == 1 { search = fields[0]; actions.append("search") }
    }

    func apply(_ action: String, app: NSRunningApplication, window: AXUIElement,
               stillCurrent: () -> Bool) throws -> String {
        let fresh = Controls(window)
        guard actions.contains(action), fresh.actions.contains(action), stillCurrent() else {
            try fail("The window or controls changed. Try again.")
        }
        if action == "search" {
            guard let search, let current = fresh.search, CFEqual(search, current),
                  AXUIElementSetAttributeValue(search, kAXFocusedAttribute as CFString, kCFBooleanTrue) == .success,
                  attr(search, kAXFocusedAttribute) as? Bool == true else { try fail("Search focus unverified.") }
            return "Search focused"
        }
        if action == "up" || action == "down" {
            guard let scroll, let current = fresh.scroll, CFEqual(scroll, current),
                  let before = attr(scroll, kAXValueAttribute) as? Double, stillCurrent() else { try fail("Scroll area changed.") }
            let delta = action == "up" ? -0.15 : 0.15
            let next = NSNumber(value: min(1, max(0, before + delta)))
            guard AXUIElementSetAttributeValue(scroll, kAXValueAttribute as CFString, next) == .success,
                  let after = attr(scroll, kAXValueAttribute) as? Double, (after - before) * delta > 0 else {
                try fail("Scrolling unverified.")
            }
            return "Scrolled " + action
        }
        return try layoutWindow(["pid": app.processIdentifier, "layout": action], expected: window, allowed: stillCurrent)
    }
}

private func sendLive(_ value: [String: Any]) throws {
    try FileHandle.standardOutput.write(contentsOf: JSONSerialization.data(withJSONObject: value) + Data([10]))
}

// Capture can start in one app and finish in another only through an explicit
// spoken plan. Re-enumerate capabilities at each step, with no synthetic clicks.
private func untouched(since start: Double) -> Bool {
    let elapsed = ProcessInfo.processInfo.systemUptime - start
    return elapsed < 45 && getppid() != 1 && ![CGEventType.keyDown, .leftMouseDown, .rightMouseDown, .otherMouseDown, .scrollWheel, .leftMouseDragged].contains {
        CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: $0) < elapsed
    }
}

@MainActor private func calculate(_ expression: String, window: AXUIElement, check: () throws -> Void) async throws -> String {
    guard expression.range(of: #"^[0-9]{1,7}[+*/-][0-9]{1,7}$"#, options: .regularExpression) != nil else { try fail("Unsupported calculation.") }
    let names = ["Zero","One","Two","Three","Four","Five","Six","Seven","Eight","Nine"]
    let operators: [Character:String] = ["+":"Add", "-":"Subtract", "*":"Multiply", "/":"Divide"]
    let keys = expression.compactMap { ch in ch.wholeNumberValue.map { names[$0] } ?? operators[ch] } + ["Equals"]
    func elements() -> [String:AXUIElement] {
        var nodes = [window], found = [String:AXUIElement]()
        var i = 0
        while i < nodes.count && i < 240 {
            let el = nodes[i]; i += 1
            if let id = attr(el,kAXIdentifierAttribute) as? String { found[id] = el }
            if attr(el,kAXRoleAttribute) as? String != "AXButton" {
                nodes += attr(el,kAXChildrenAttribute) as? [AXUIElement] ?? []
            }
        }
        return found
    }
    func display(_ field: AXUIElement?) -> String {
        guard let field, let label = (attr(field,kAXChildrenAttribute) as? [AXUIElement])?.first else { return "" }
        return (attr(label,kAXValueAttribute) as? String ?? "").replacingOccurrences(of:"\u{200e}",with:"")
    }
    let controls = elements()
    guard controls["StandardInputView"] != nil, keys.allSatisfy({ controls[$0] != nil }) else {
        try fail("Switch Calculator to Basic or Scientific mode.")
    }
    guard controls["AllClear"] != nil || display(controls["StandardInputView"]) == "0" else {
        try fail("Finish your current calculation first.")
    }
    for key in keys {
        try check()
        guard let button = controls[key], attr(button,kAXRoleAttribute) as? String == "AXButton",
              AXUIElementPerformAction(button,kAXPressAction as CFString) == .success else { try fail("Calculator stopped accepting input.") }
        try await Task.sleep(nanoseconds: 65_000_000)
    }
    for _ in 0..<10 {
        try check()
        let updated = elements()
        let value = display(updated["StandardInputView"])
        let last = display(updated["StandardResultView"]).replacingOccurrences(of:"−",with:"-")
            .replacingOccurrences(of:"×",with:"*").replacingOccurrences(of:"÷",with:"/")
            .filter { !$0.isWhitespace && $0 != "," && $0 != "=" }
        if last == expression && !value.isEmpty { return "\(expression) = \(value)" }
        try await Task.sleep(nanoseconds: 60_000_000)
    }
    try fail("Couldn’t verify the result. Check Calculator.")
}

// Restrict page commands to Chrome's rendered document. Never read field values,
// target browser chrome, or fall back to a mouse click.
// Render a transient marker beside the actual target without moving the user's mouse.
@MainActor private func pointAt(_ frame: CGRect, linger: Bool = false) async {
    guard !frame.isEmpty, frame.midX.isFinite, frame.midY.isFinite, let primary = NSScreen.screens.first else { return }
    let point = CGPoint(x:frame.midX,y:primary.frame.maxY-frame.midY)
    let panel = NSPanel(contentRect:NSRect(x:point.x-12,y:point.y-12,width:67,height:64),
                        styleMask:[.borderless,.nonactivatingPanel],backing:.buffered,defer:false)
    panel.isOpaque = false
    panel.backgroundColor = .clear
    panel.hasShadow = false
    panel.ignoresMouseEvents = true
    panel.level = .statusBar
    panel.collectionBehavior = [.canJoinAllSpaces,.fullScreenAuxiliary,.ignoresCycle]
    let ring = NSView(frame:NSRect(x:2,y:2,width:20,height:20))
    ring.wantsLayer = true
    ring.layer?.cornerRadius = 10
    ring.layer?.borderWidth = 2
    ring.layer?.borderColor = NSColor.systemTeal.cgColor
    ring.layer?.backgroundColor = NSColor.systemIndigo.withAlphaComponent(0.32).cgColor
    panel.contentView?.addSubview(ring)
    let sprite = NSImageView(frame:NSRect(x:17,y:14,width:46,height:46))
    panel.contentView?.addSubview(sprite)
    let url = Bundle.main.executableURL?.deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("Resources/selfie-poses.png")
    let sheet = url.flatMap { NSImage(contentsOf:$0) }?.cgImage(forProposedRect:nil,context:nil,hints:nil)
    panel.orderFrontRegardless()
    defer { panel.orderOut(nil) }
    let reduce = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
    for index in (reduce ? [3] : [0,1,2,1,3]) {
        if let pose = sheet?.cropping(to:CGRect(x:34+480*(index%3),y:512*(index/3),width:480,height:512)) {
            sprite.image = NSImage(cgImage:pose,size:NSSize(width:43,height:46))
        }
        if !reduce { ring.alphaValue = index == 2 ? 0.45 : 1 }
        try? await Task.sleep(nanoseconds:reduce ? 160_000_000 : 42_000_000)
    }
    if linger {try? await Task.sleep(nanoseconds:1_800_000_000)}
}

// OCR is a hint, never authorization to click a pixel. Limit it to the bound window.
@available(macOS 14.0,*)
@MainActor private func locateText(_ label: String, app:NSRunningApplication, window:AXUIElement) async throws -> CGRect? {
    guard !label.isEmpty, let number = windowNumber(window,onScreenOnly:true),
          let target = try await SCShareableContent.excludingDesktopWindows(true,onScreenWindowsOnly:true).windows.first(where:{
            $0.windowID == number && $0.owningApplication?.processID == app.processIdentifier
          }) else { return nil }
    let config = SCStreamConfiguration()
    let scale = min(2,1800/max(1,target.frame.width))
    config.width = Int(target.frame.width*scale)
    config.height = Int(target.frame.height*scale)
    config.showsCursor = false
    let image = try await SCScreenshotManager.captureImage(contentFilter:SCContentFilter(desktopIndependentWindow:target),configuration:config)
    let request = VNRecognizeTextRequest()
    request.recognitionLanguages = ["en-US","ru-RU"]
    try VNImageRequestHandler(cgImage:image,options:[:]).perform([request])
    let hits = (request.results ?? []).filter { observation in
        guard let top = observation.topCandidates(1).first else {return false}
        return top.confidence > 0.75 && top.string.localizedCaseInsensitiveCompare(label) == .orderedSame
    }
    guard hits.count == 1, let box = hits.first?.boundingBox else { return nil }
    let f = target.frame
    return CGRect(x:f.minX+box.minX*f.width,y:f.minY+(1-box.maxY)*f.height,width:box.width*f.width,height:box.height*f.height)
}

private func liveEffect(_ label: String) -> String {
    let destructive = #"(?i)\b(delete|trash|erase|remove|close|clear|discard|uninstall|reset|unsubscribe|wipe|destroy|удал\w*|очист\w*|закры\w*|сброс\w*|стереть|корзин\w*)\b"#
    return label.range(of:destructive,options:.regularExpression) == nil ? "write" : "delete"
}

@MainActor private func pageControl(_ request: [String:String], app: NSRunningApplication,
                                   window: AXUIElement, next: [String:String]? = nil, desiredExpansion: Bool? = nil,
                                   listing: ([[String:String]]) -> Void = { _ in },
                                   gate: ((String,String) throws -> Void)? = nil,
                                   beforePress: () throws -> Void = {},
                                   check: () throws -> Void) async throws -> String {
    let chrome = app.bundleIdentifier == "com.google.Chrome"
    guard let kind = request["kind"],
          ["list","field","click","link","button","sources","dislike"].contains(kind), var label = request["label"] else {
        try fail("Focus Chrome to use page controls.")
    }
    let application = AXUIElementCreateApplication(app.processIdentifier)
    let originalTitle = windowTitle(window)
    func key(_ s: String) -> String {
        s.lowercased().replacingOccurrences(of:"ё", with:"е").replacingOccurrences(of:"’", with:"'")
            .split(whereSeparator: { $0.isWhitespace }).joined(separator:" ")
    }
    func frame(_ el: AXUIElement) -> CGRect {
        var p = CGPoint.zero, s = CGSize.zero
        guard let origin = attr(el, "AXPosition"), let size = attr(el, "AXSize"),
              CFGetTypeID(origin) == AXValueGetTypeID(), CFGetTypeID(size) == AXValueGetTypeID(),
              AXValueGetValue(unsafeBitCast(origin, to: AXValue.self), .cgPoint, &p),
              AXValueGetValue(unsafeBitCast(size, to: AXValue.self), .cgSize, &s) else { return .null }
        return CGRect(origin:p, size:s)
    }
    func exposed(_ el: AXUIElement, in page: AXUIElement) -> Bool {
        let box = frame(el).intersection(frame(page))
        guard !box.isEmpty else { return false }
        var hit: AXUIElement?
        guard AXUIElementCopyElementAtPosition(application, Float(box.midX), Float(box.midY), &hit) == .success else { return false }
        // A link's text or an icon inside a button may own the hit.
        for _ in 0..<8 {
            guard let child = hit else { return false }
            if CFEqual(child, el) { return true }
            guard let parent = attr(child,"AXParent"), CFGetTypeID(parent) == AXUIElementGetTypeID() else { return false }
            hit = unsafeBitCast(parent, to: AXUIElement.self)
        }
        return false
    }
    func name(_ el: AXUIElement) -> String? {
        for attribute in ["AXTitle","AXDescription","AXPlaceholderValue"] {
            if let raw = attr(el,attribute) as? String, !key(raw).isEmpty {
                return raw.split(whereSeparator: { $0.isWhitespace }).joined(separator:" ")
            }
        }
        return nil
    }
    var document: AXUIElement?
    // Match only the video reaction, never a similar button under a comment.
    let dislikes = ["dislike this video", "i dislike this", "dislike this video along with other people",
                    "мне не нравится это видео", "это видео мне не нравится", "не нравится это видео"]
    func pressed(_ button: AXUIElement) -> Bool? {
        for attribute in ["AXValue", "AXPressed"] {
            if let value = attr(button, attribute) as? NSNumber, [0,1].contains(value.intValue) {
                return value.boolValue
            }
        }
        return nil
    }
    let pressable = ["AXButton","AXCheckBox","AXRadioButton","AXMenuButton","AXMenuItem","AXPopUpButton","AXSwitch","AXTab"]
    func scan(_ kind: String, _ label: String, limit:Int = 6) throws -> [(AXUIElement, String, String)] {
        let deadline = ProcessInfo.processInfo.systemUptime + 2
        var queue = [(window, !chrome)], i = 0
        var results = [(AXUIElement,String,String)]()
        var page: AXUIElement? = chrome ? nil : window
        while i < queue.count {
            if i % 64 == 0 { try check() }
            guard ProcessInfo.processInfo.systemUptime < deadline, queue.count <= 3000 else {
                try fail("Page too complex to identify controls safely.")
            }
            let (el, inside) = queue[i]; i += 1
            guard let role = attr(el,"AXRole") as? String else { try fail("Page changed. Try again.") }
            if role == "AXWebArea" {
                if inside { continue } // Embedded frames belong to another document.
                guard page == nil else { try fail("Several pages are visible. Focus just one.") }
                page = el
            }
            if inside, let page {
                if kind == "dislike" && ["AXButton", "AXCheckBox"].contains(role) {
                    if let title = name(el), dislikes.contains(key(title)),
                       attr(el,"AXEnabled") as? Bool == true, exposed(el, in:page) {
                        results.append((el,title,"dislike"))
                    }
                    continue
                }
                if kind == "sources" {
                    if role == "AXHeading" || role == "AXStaticText" {
                        let title = name(el) ?? (attr(el,"AXValue") as? String ?? "")
                        let heading = key(title).trimmingCharacters(in: CharacterSet(charactersIn: " :"))
                        if ["sources","references","bibliography","sources and references","works cited","citations","источники","ссылки","список литературы"].contains(heading) {
                            results.append((el, title, role))
                        }
                        continue
                    }
                    if ["AXTextField","AXTextArea","AXLink","AXButton"].contains(role) { continue }
                }
                let field = role == "AXTextField" || role == "AXTextArea"
                if field || pressable.contains(role) || role == "AXLink" {
                    let type = field ? "field" : (role == "AXLink" ? "link" : "button")
                    guard kind == "list" || kind == type || (kind == "click" && !field),
                          attr(el,"AXEnabled") as? Bool == true, attr(el,"AXHidden") as? Bool != true,
                          attr(el,"AXSubrole") as? String != "AXSecureTextField",
                          let title = name(el), title.count <= 80,
                          kind == "list" || key(title) == key(label)
                            || (key(label).count >= 4 && key(title).hasPrefix(key(label) + " ")),
                          exposed(el, in:page) else { continue }
                    var actions: CFArray?
                    guard AXUIElementCopyActionNames(el,&actions) == .success,
                          (actions as? [String])?.contains("AXPress") == true else { continue }
                    results.append((el,title,type))
                    if kind == "list" && results.count == limit { break }
                    continue
                }
            }
            if ["AXStaticText","AXImage","AXButton","AXMenuBar"].contains(role) || (chrome && ["AXToolbar","AXTabGroup"].contains(role)) { continue }
            if let children = attr(el, "AXChildren") as? [AXUIElement] {
                queue += children.map { ($0, inside || role == "AXWebArea") }
            }
        }
        document = page
        guard page != nil else { try fail("Controls aren’t available yet. Try again when it loads.") }
        try check()
        guard windowTitle(window) == originalTitle else { try fail("The active page changed.") }
        if kind == "sources" {
            let headings = results.filter { $0.2 == "AXHeading" }
            if !headings.isEmpty { return headings }
        }
        if kind != "list" && !label.isEmpty {
            let exact = results.filter { key($0.1) == key(label) }
            if !exact.isEmpty { return exact }
        }
        return results
    }
    var matches = try scan(kind,label)
    // A previous click can mount a menu asynchronously. Only repeat observation.
    let until = ProcessInfo.processInfo.systemUptime + 1.2
    while matches.isEmpty && kind != "dislike" && ProcessInfo.processInfo.systemUptime < until {
        try await Task.sleep(nanoseconds:120_000_000)
        matches = try scan(kind,label)
    }
    var inferred: AXUIElement?
    if gate != nil, matches.isEmpty, ["click","button","field","link"].contains(kind), !label.isEmpty {
        let options = try scan("list","",limit:20).filter { kind == "click" ? $0.2 != "field" : $0.2 == kind }
        if !options.isEmpty {
            try sendLive(["checkpoint":["goal":label,"options":options.map { $0.1 }]])
            guard let line = readLine(), let response = try JSONSerialization.jsonObject(with:Data(line.utf8)) as? [String:Int],
                  let index = response["choice"] else {try fail("Live stopped.")}
            try check()
            if index > 0 && index <= options.count {
                let selected = options[index-1]
                inferred = selected.0
                label = selected.1
                matches = try scan(kind,label)
                guard matches.count == 1, CFEqual(matches[0].0,selected.0) else {try fail("The suggested control changed.")}
            }
        }
        if matches.isEmpty, #available(macOS 14.0,*), CGPreflightScreenCaptureAccess(),
           let hint = try? await locateText(label,app:app,window:window) {
            try check()
            guard windowTitle(window) == originalTitle else {try fail("The window changed.")}
            await pointAt(hint,linger:true)
            try fail("Found the text but no accessible control. Click the marked spot yourself.")
        }
    }
    guard let (target,title,type) = matches.first else {
        if kind == "dislike" { try fail("Show the video’s Dislike button. Tab left open.") }
        if kind == "sources" { try fail("No Sources or References heading found on this page.") }
        try fail(kind == "list" ? "No visible buttons, links or fields." : "No visible match. Ask “What can I click?”")
    }
    if kind == "list" {
        listing(matches.map { ["label":$0.1, "kind":$0.2] })
        return matches.enumerated().map { "\($0.offset + 1). \($0.element.1) (\($0.element.2))" }.joined(separator:" · ")
    }
    guard matches.count == 1 else { try fail("Several visible controls match. Use a unique name.") }
    // Some SPA menus add nodes without exposing AXExpanded. Check the
    // requested successor before pressing so a pre-existing button isn't proof.
    var awaiting: (String,String)?
    if let next, let k = next["kind"], ["click","field","link","button"].contains(k),
       let l = next["label"], try scan(k,l).isEmpty {
        awaiting = (k,l)
    }
    if let gate, kind != "sources" {
        let effect = inferred != nil ? "visual" : (type == "field" ? "read" : liveEffect(title))
        try gate(effect, (inferred == nil ? "" : "Suggested match · ") + (type == "field" ? "Focus " : "Press ") + title)
        try check()
        if exposed(target, in:window) { await pointAt(frame(target)) }
        try check()
    }
    // Browser automation is expensive. Verify the pinned tab at the action boundary,
    // keeping AX checks inside every observation and postcondition poll.
    if kind != "sources" { try beforePress() }
    let fresh = try scan(kind,label)
    guard fresh.count == 1, CFEqual(fresh[0].0,target), fresh[0].2 == type, fresh[0].1 == title else { try fail("The control changed.") }
    try check()
    if kind == "dislike" {
        guard let selected = pressed(target) else { try fail("Can’t read the Dislike state. Tab left open.") }
        if selected { return "Already disliked" }
        guard AXUIElementPerformAction(target, kAXPressAction as CFString) == .success else {
            try fail("Chrome refused Dislike. Tab left open.")
        }
        for _ in 0..<8 {
            try await Task.sleep(nanoseconds: 150_000_000)
            try check()
            if pressed(target) == true {
                try await Task.sleep(nanoseconds: 350_000_000)
                try check()
                if pressed(target) == true { return "Disliked video" }
            }
        }
        try fail("Couldn’t confirm Dislike. Tab left open.")
    }
    if kind == "sources" {
        guard let page = document else { try fail("The page changed.") }
        if !exposed(target, in:page) {
            guard AXUIElementPerformAction(target, "AXScrollToVisible" as CFString) == .success else {
                try fail("Chrome couldn’t scroll to that heading.")
            }
            for _ in 0..<12 {
                try await Task.sleep(nanoseconds:60_000_000)
                try check()
                if exposed(target, in:page) { break }
            }
        }
        guard windowTitle(window) == originalTitle, exposed(target, in:page) else { try fail("Couldn’t verify the heading is visible.") }
        return "Found " + title
    }
    let before = pressed(target)
    let expanded = attr(target,"AXExpanded") as? Bool
    if let desiredExpansion {
        guard let expanded else { try fail("Can’t check whether " + title + " is expanded. No press sent.") }
        if expanded == desiredExpansion { return (expanded ? "Already expanded " : "Already collapsed ") + title }
    }
    let oldURL = document.flatMap { attr($0,"AXURL") as? URL }
    // Setting AXFocused can fire onfocus while Chrome keeps keyboard focus on the web area.
    guard AXUIElementPerformAction(target, kAXPressAction as CFString) == .success else { try fail("The app didn’t accept the press.") }
    if type == "field" {
        for _ in 0..<10 {
            try await Task.sleep(nanoseconds:50_000_000)
            try check()
            if let focused = attr(application,"AXFocusedUIElement"), CFEqual(focused,target),
               attr(target,"AXFocused") as? Bool == true { return "Focused " + title }
        }
        try fail("Field focus unverified.")
    }
    for _ in 0..<10 {
        try await Task.sleep(nanoseconds:75_000_000)
        try check()
        if let desiredExpansion {
            if attr(target,"AXExpanded") as? Bool == desiredExpansion {
                return (desiredExpansion ? "Expanded " : "Collapsed ") + title
            }
            continue
        }
        if let now = attr(target,"AXExpanded") as? Bool, now != expanded {
            return (now ? "Expanded " : "Collapsed ") + title
        }
        if let before, let now = pressed(target), now != before {
            return title + (now ? " · on" : " · off")
        }
        if windowTitle(window) != originalTitle || name(target) != title ||
           document.flatMap({ attr($0,"AXURL") as? URL }) != oldURL {
            return "Pressed " + title + " · page changed"
        }
    }
    if desiredExpansion != nil { try fail("Couldn’t verify the requested expansion state. Check " + title + ".") }
    if let (k,l) = awaiting {
        let deadline = ProcessInfo.processInfo.systemUptime + 1
        repeat {
            if try scan(k,l).count == 1 { return "Pressed " + title + " · " + l + " appeared" }
            try await Task.sleep(nanoseconds:120_000_000)
        } while ProcessInfo.processInfo.systemUptime < deadline
    }
    return "Pressed " + title + " · effect unverified"
}

// Advertise real launchable Mac apps, once per request. Never accept a path from the model.
@MainActor private func liveApps() -> [String:String] {
    var apps = [String:String]()
    for root in ["/Applications", "/System/Applications", "/System/Applications/Utilities"] {
        for name in (try? FileManager.default.contentsOfDirectory(atPath:root)) ?? [] where name.hasSuffix(".app") {
            guard let bundle = Bundle(path:root + "/" + name), let id = bundle.bundleIdentifier,
                  bundle.object(forInfoDictionaryKey:"LSBackgroundOnly") as? Bool != true,
                  bundle.object(forInfoDictionaryKey:"LSUIElement") as? Bool != true else { continue }
            apps[id] = String(name.dropLast(4))
        }
    }
    for app in NSWorkspace.shared.runningApplications where app.activationPolicy == .regular {
        if let id = app.bundleIdentifier, let name = app.localizedName { apps[id] = name }
    }
    return apps
}

@MainActor private func performPlan(_ plan: [String:Any], start: Double, prefocused: String? = nil) async throws -> [String:Any] {
    guard var steps = plan["steps"] as? [[String:Any]], (1...5).contains(steps.count) else { try fail("Unsupported steps.") }
    var start = start
    let interactive = plan["interactive"] as? Bool == true
    let tracked = interactive && plan["track"] as? Bool == true
    let count = steps.count
    let expansion = plan["expansion"] as? [String:Bool] ?? [:]
    let resume = plan["resume"] as? String
    let workspace = NSWorkspace.shared
    var app = workspace.frontmostApplication
    // Resolve the destination at execution time, after any earlier voice command.
    // Keep ordinary tab navigation in an already focused browser.
    let front = app?.bundleIdentifier ?? ""
    let firstPage = steps[0]["page"] as? [String:String]
    let video = ["dislike", "dislike_close", "close_video"].contains(firstPage?["kind"] ?? "")
    if video && front != "com.google.Chrome" { try fail("Focus the YouTube video in Chrome first.") }
    if resume == nil && steps[0]["focus"] == nil && steps[0]["window"] == nil && steps[0]["control"] == nil && !(front != "com.google.Chrome" && ["list","click","field","button"].contains(firstPage?["kind"] ?? "")) {
        if steps[0]["calculate"] != nil {
            if front != "com.apple.calculator" { steps.insert(["focus":"com.apple.calculator"], at:0) }
        } else if front == "com.google.Chrome", let app, focusedWindow(app) == nil, !video, plan["reference"] == nil {
            steps.insert(["focus":"com.google.Chrome"], at:0)
        } else if front != "com.google.Chrome" && (steps.contains { $0["page"] != nil } || !browsers.contains(front)) {
            steps.insert(["focus":"com.google.Chrome"], at:0)
        }
    }
    var window = app.flatMap(focusedWindow)
    var receipt = ""
    var completed = [String]()
    var controls: [String:Any]?
    let origin = front
    var selected: [String:Any]?
    func check() throws {
        guard untouched(since: start), let app, app.isActive, let window, let current = focusedWindow(app), CFEqual(window,current)
        else { try fail("Live stopped because the active window changed.") }
    }
    func identity(_ tab: [String:Any]) -> [String:String] {
        Dictionary(uniqueKeysWithValues: ["bundle_id","browser_window_id","tab_id","url","title"].map { ($0, tab[$0] as? String ?? "") })
    }
    func selectedTab(_ target: [String:Any]) throws -> Bool {
        guard let id = app?.bundleIdentifier else {return false}
        return try tabInventory(only:id, activeOnly:true).contains { row in
            row["frontmost"] as? Bool == true && ["pid","browser_window_id","tab_id","url","title"].allSatisfy {
                (row[$0] as? NSObject) == (target[$0] as? NSObject)
            }
        }
    }
    // Bind an interrupted task to this app instance and document. Only the
    // digest crosses the checkpoint boundary, never a URL or window title.
    func binding() -> String {
        guard let app, let id = app.bundleIdentifier, let window,
              let number = windowNumber(window,onScreenOnly:true) else { return "" }
        var parts = [id,String(app.processIdentifier),String(number),windowTitle(window)]
        if browsers.contains(id) {
            guard let tab = try? tabInventory(only:id,activeOnly:true).first(where:{$0["frontmost"] as? Bool == true}),
                  let tabID = tab["tab_id"] as? String, !tabID.isEmpty else {return ""}
            parts += [tabID,tab["url"] as? String ?? ""]
        }
        return Data(SHA256.hash(data:Data(parts.joined(separator:"\0").utf8))).base64EncodedString()
    }
    let extra = steps.count - count
    var position = 0
    func exchange(_ event:[String:Any]) throws {
        try sendLive(["checkpoint":event])
        guard readLine() == #""continue""# else {try fail("Task interrupted.")}
    }
    func evidence(_ message:String) throws {
        guard !message.isEmpty, !message.hasSuffix("effect unverified") else {try fail(message)}
        if tracked && position > extra {
            try exchange(["verified_step":position-extra, "action":steps[position-1], "uptime":ProcessInfo.processInfo.systemUptime,
                          "receipt":String(message.prefix(180)), "bundle":app?.bundleIdentifier ?? ""])
        }
    }
    func gate(_ effect:String, _ label:String, inspect:Bool = false) throws {
        guard interactive else {return}
        try sendLive(["checkpoint":["effect":effect,"label":label,"inspect":inspect,"step":position,"total":steps.count,"app":app?.localizedName ?? "Mac"]])
        guard let line = readLine(), line == #""approved""# || line == #""continue""# else {try fail("Action cancelled.")}
        if line == #""approved""# {start = ProcessInfo.processInfo.systemUptime}
    }
    var authorize: ((String,String) throws -> Void)?
    if interactive { authorize = { effect,label in try gate(effect,label) } }
    for (index,step) in steps.enumerated() {
        if index > 0 {
            try evidence(receipt)
            completed.append(receipt)
            receipt = ""
        }
        position = index+1
        let ordinal = position-extra
        if tracked && ordinal > 0 {
            let context = count > 1 || resume != nil ? binding() : ""
            if ordinal == 1, let resume {
                guard !context.isEmpty, resume == context else {try fail("The original window or tab changed. Nothing resumed.")}
            }
            try exchange(["start_step":ordinal, "action":step, "binding":context])
        }
        let desired = expansion[String(ordinal)]
        if let id = step["focus"] as? String {
            if index > 0 { try check() }
            guard untouched(since:start), liveApps()[id] != nil,
                  let url = workspace.urlForApplication(withBundleIdentifier:id) else { try fail("That app isn’t available.") }
            try gate("read","Focus " + (liveApps()[id] ?? id))
            guard untouched(since:start) else {try fail("Input changed.")}
            if index == 0, id == prefocused {
                guard app?.bundleIdentifier == id else { try fail("The destination changed.") }
                try check()
                receipt = "Focused " + (app?.localizedName ?? "app")
                continue
            }
            let opened = try await workspace.openApplication(at:url, configuration:NSWorkspace.OpenConfiguration())
            guard opened.bundleIdentifier == id else {try fail("Unexpected application.")}
            app = opened
            window = nil
            selected = nil
            if !opened.isActive { opened.activate(options:[]) }
            for attempt in 0..<50 {
                guard untouched(since:start) else { try fail("Live stopped because of new input.") }
                if opened.isActive, let target = focusedWindow(opened) {window = target; break}
                // Activation alone can leave all of Chrome's windows on a different Space.
                // Raise its existing front window without choosing a tab by title.
                if attempt == 5, id == "com.google.Chrome", opened.isActive {
                    _ = try browserCall(id,"raise_front")
                }
                try await Task.sleep(nanoseconds:60_000_000)
            }
            guard window != nil else { try fail("Couldn’t bring a window of " + (opened.localizedName ?? "that app") + " to the front.") }
            try check()
            receipt = "Focused " + (opened.localizedName ?? "app")
            continue
        }
        try check()
        guard let active = app, let id = active.bundleIdentifier, let targetWindow = window else {try fail("No focused app.")}
        if let action = step["window"] as? String {
            try gate(["up","down","search"].contains(action) ? "read" : "write","Window · " + action)
            try check()
            receipt = try Controls(targetWindow).apply(action, app:active, window:targetWindow) {
                (try? check()) != nil
            }
            continue
        }
        if let expression = step["calculate"] as? String {
            guard id == "com.apple.calculator" else {try fail("Open Calculator first.")}
            try gate("read","Calculate " + expression)
            receipt = try await calculate(expression, window:targetWindow, check:check)
            continue
        }
        let page = step["page"] as? [String:String]
        if id != "com.google.Chrome", step["control"] != nil || ["list","button","click","field"].contains(page?["kind"] ?? "") {
            guard !["com.apple.SecurityAgent","com.apple.Passwords","com.1password.1password","com.agilebits.onepassword7","com.apple.systempreferences"].contains(id),
                  active.activationPolicy == .regular else {try fail("This window needs manual control.")}
            let request = page ?? ["kind":"click","label":step["control"] as? String ?? ""]
            try gate("read","Inspect visible controls",inspect:request["kind"] != "list")
            let identity = ["bundle_id":id,"pid":String(active.processIdentifier),
                            "window":String(windowNumber(targetWindow,onScreenOnly:true) ?? 0),"title":windowTitle(targetWindow)]
            if let reference = plan["reference"] as? [String:Any] {
                let stale = "That list is stale. Ask “What can I click?” again."
                guard steps.count == 1, reference["target"] as? [String:String] == identity,
                      let choices = reference["choices"] as? [[String:String]], choices.contains(request)
                else { try fail(stale) }
                var visible = [[String:String]]()
                _ = try await pageControl(["kind":"list","label":""],app:active,window:targetWindow,listing:{ visible=$0 },check:check)
                guard visible == choices else { try fail(stale) }
            }
            receipt = try await pageControl(request,app:active,window:targetWindow,desiredExpansion:desired,listing:{ choices in
                controls = ["target":identity,"choices":choices]
            },gate:authorize,check:check)
            if receipt.hasSuffix("effect unverified") {try fail(receipt)}
            continue
        }
        guard browsers.contains(id) else {try fail("Focus a browser or say “Switch to Chrome” first.")}
        try gate("read","Check active tab",inspect:step["control"] != nil || ["click","button","link","field"].contains(page?["kind"] ?? ""))
        if let page = page ?? (step["control"] as? String).map({ ["kind":"click","label":$0] }) {
            if video || ["list","sources","article"].contains(page["kind"] ?? "") {
                guard index == steps.count - 1, plan["read"] as? Bool != true else { try fail("Use that as the last step.") }
            }
            if let selected, try !selectedTab(selected) { try fail("The selected tab changed.") }
            if video {
                guard steps.count == 1, let tab = try tabInventory(only:id, activeOnly:true).first(where: { $0["frontmost"] as? Bool == true }),
                      let url = URLComponents(string: tab["url"] as? String ?? ""),
                      url.scheme == "https", ["youtube.com","www.youtube.com","m.youtube.com"].contains(url.host ?? ""),
                      url.path == "/watch", url.queryItems?.contains(where: { $0.name == "v" && $0.value?.isEmpty == false }) == true
                else { try fail("Focus a YouTube video in Chrome. No action taken.") }
                let target = identity(tab)
                if page["kind"] == "close_video" {
                    guard plan["expected"] as? [String:String] == target else { try fail("Video changed. Tab left open.") }
                } else {
                    let result = try await pageControl(["kind":"dislike","label":""], app:active, window:targetWindow, gate:authorize, beforePress:{
                        guard try selectedTab(tab) else {try fail("Video changed. Tab left open.")}
                    }, check:check)
                    if page["kind"] == "dislike" {
                        guard try selectedTab(tab) else { try fail("Video changed. Check the reaction.") }
                        try evidence(result)
                        return ["message":result, "video":target, "verified":true]
                    }
                    receipt = result + " · "
                }
                try check()
                try gate("delete","Close tab · " + String((target["title"] ?? "YouTube").prefix(92)))
                try check()
                guard try selectedTab(tab) else { try fail(receipt + "Tab changed before close.") }
                do {
                    guard try browserCall(id, "close_current_tab", tab).booleanValue else { try fail("Tab still open.") }
                } catch { try fail(receipt + "Couldn’t confirm tab close.") }
                try evidence(receipt + "Closed video tab")
                return ["message":receipt + "Closed video tab","verified":true]
            }
            if page["kind"] == "article" || page["kind"] == "sources" {
                guard id == "com.google.Chrome",
                      let tab = try tabInventory(only:id, activeOnly:true).first(where: { $0["frontmost"] as? Bool == true }) else { try fail("No active Chrome article.") }
                let target = identity(tab)
                if let expected = plan["expected"] as? [String:String], target != expected {
                    try fail("Chrome changed tabs. Say “Verify this tab” to use the current one.")
                }
                try check()
                var message = "Article selected"
                if page["kind"] == "sources" {
                    message = try await pageControl(page, app:active, window:targetWindow, check:check)
                }
                guard try selectedTab(tab) else { try fail("The article changed.") }
                try evidence(message)
                return ["target":target, "message":message,"verified":true]
            }
            guard id == "com.google.Chrome", let tab = try tabInventory(only:id, activeOnly:true).first(where: { $0["frontmost"] as? Bool == true })
            else { try fail("No active Chrome tab.") }
            if let reference = plan["reference"] as? [String:Any] {
                let stale = "That list is stale. Ask “What can I click?” again."
                guard steps.count == 1, reference["target"] as? [String:String] == identity(tab),
                      let choices = reference["choices"] as? [[String:String]], choices.contains(page)
                else { try fail(stale) }
                var visible = [[String:String]]()
                _ = try await pageControl(["kind":"list","label":""], app:active, window:targetWindow,
                                         listing: { visible = $0 }, check:check)
                guard visible == choices else { try fail(stale) }
            }
            try check()
            let next = index + 1 < steps.count ? steps[index+1]["page"] as? [String:String] : nil
            receipt = try await pageControl(page, app:active, window:targetWindow, next:next, desiredExpansion:desired, listing: { choices in
                controls = ["target":identity(tab), "choices":choices]
            }, gate:authorize, beforePress:{
                guard try selectedTab(tab) else {try fail("The active tab changed.")}
            },check:check)
            guard let after = try tabInventory(only:id, activeOnly:true).first(where: { $0["frontmost"] as? Bool == true }),
                  after["tab_id"] as? String == tab["tab_id"] as? String,
                  after["browser_window_id"] as? String == tab["browser_window_id"] as? String else {
                try fail("Chrome changed tabs. Stopped after " + receipt)
            }
            if receipt.hasSuffix("effect unverified") && (index + 1 < steps.count || plan["read"] as? Bool == true) {
                try fail(receipt + ". Stopped before the next action.")
            }
            selected = after
            continue
        }
        let tabs = try tabInventory(only:id)
        guard let front = tabs.first(where: {$0["frontmost"] as? Bool == true}),
              let windowID = front["browser_window_id"] as? String else {try fail("No active browser tab.")}
        var matches: [[String:Any]]
        if let position = step["tab"] as? Int {
            matches = tabs.filter { $0["browser_window_id"] as? String == windowID && $0["tab_index"] as? Int == position }
        } else if step["other_tab"] as? Bool == true {
            matches = tabs.filter { $0["browser_window_id"] as? String == windowID && $0["frontmost"] as? Bool == false }
        } else if let query = step["find"] as? String, !query.isEmpty {
            matches = tabs.filter { tab in
                let title = tab["title"] as? String ?? ""
                let host = URL(string:tab["url"] as? String ?? "")?.host ?? ""
                return title.localizedCaseInsensitiveContains(query) || host.localizedCaseInsensitiveContains(query)
            }
            if matches.isEmpty, let indexed = plan["indexed"] as? [String], !indexed.isEmpty {
                matches = tabs.filter { tab in
                    guard var parts = URLComponents(string: tab["url"] as? String ?? "") else { return false }
                    parts.query = nil
                    parts.fragment = nil
                    return indexed.contains(parts.string ?? "")
                }
            }
        } else { try fail("Unsupported browser action.") }
        guard matches.count == 1, let target = matches.first else {
            try fail(matches.isEmpty ? "No matching tab." : "Several tabs match. Give a more specific title.")
        }
        try check()
        guard try browserCall(id,"switch_tab",target).booleanValue else {try fail("The browser didn’t confirm the switch.")}
        try await Task.sleep(nanoseconds:180_000_000)
        guard untouched(since:start), active.isActive, try selectedTab(target) else {try fail("The selected tab changed.")}
        window = focusedWindow(active)
        try check()
        selected = target
        receipt = "Selected " + (target["title"] as? String ?? "tab")
    }
    try evidence(receipt)
    if plan["read"] as? Bool == true {
        guard #available(macOS 14.0,*), let app, let window, let number = windowNumber(window, onScreenOnly:true),
              let target = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly:true).windows.first(where: {
                  $0.windowID == number && $0.owningApplication?.processID == app.processIdentifier
              }) else {try fail("Page preview unavailable.")}
        try check()
        let title = windowTitle(window)
        let config = SCStreamConfiguration()
        let scale = min(1120 / max(1,target.frame.width), 800 / max(1,target.frame.height))
        config.width = Int(target.frame.width * scale)
        config.height = Int(target.frame.height * scale)
        config.showsCursor = false
        let cg = try await SCScreenshotManager.captureImage(contentFilter:SCContentFilter(desktopIndependentWindow:target),configuration:config)
        try check()
        if let selected, try !selectedTab(selected) {try fail("The tab changed before reading.")}
        guard windowTitle(window) == title, let jpeg = NSBitmapImageRep(cgImage:cg).representation(using:.jpeg, properties:[.compressionFactor:0.9])
        else {try fail("The page changed before reading.")}
        return ["frames":[jpeg.base64EncodedString()],"page":true,"verified":true,"app":app.bundleIdentifier ?? ""]
    }
    var result: [String:Any] = ["uptime":ProcessInfo.processInfo.systemUptime, "message":(completed + [receipt]).joined(separator:" → "),
                                "app":app?.bundleIdentifier ?? "", "origin":origin]
    result["verified"] = !receipt.hasSuffix("effect unverified")
    result["controls"] = controls
    if let selected { result["target"] = identity(selected) }
    return result
}

@MainActor private func runLive() async throws {
    AXUIElementSetMessagingTimeout(AXUIElementCreateSystemWide(), 0.2)
    let clock = ProcessInfo.processInfo
    var start = clock.systemUptime
    guard AXIsProcessTrusted(), let app = NSWorkspace.shared.frontmostApplication else {
        try fail("Allow Accessibility to use Live.")
    }
    let initialWindow = focusedWindow(app)
    let initialTitle = initialWindow.map(windowTitle)
    if CommandLine.arguments.contains("--tools") {
        try sendLive(["ready":true, "app":app.bundleIdentifier ?? "", "apps":liveApps(),
                      "actions":initialWindow.map { Controls($0).actions } ?? []])
        func next(_ owner: NSRunningApplication) throws -> [String:Any] {
            guard let line = readLine(), let cmd = try JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String:Any],
                  NSWorkspace.shared.frontmostApplication == owner, untouched(since:start)
            else { try fail("Live stopped because the window or input changed.") }
            return cmd
        }
        var command = try next(app)
        var prefocused: String?
        if let id = command["lead"] as? String {
            let reply = try await performPlan(["steps":[["focus":id]], "interactive":true], start:start)
            guard reply["verified"] as? Bool == true, let owner = NSWorkspace.shared.frontmostApplication,
                  owner.bundleIdentifier == id, let target = focusedWindow(owner) else { try fail("Focus not verified.") }
            let title = windowTitle(target)
            try sendLive(reply)
            command = try next(owner)
            guard let now = focusedWindow(owner), CFEqual(now,target), windowTitle(now) == title,
                  let full = command["plan"] as? [String:Any], let steps = full["steps"] as? [[String:Any]],
                  steps.first?["focus"] as? String == id else { try fail("The destination changed during planning.") }
            prefocused = id
        }
        guard let plan = command["plan"] as? [String:Any] else { try fail("Missing Live plan.") }
        if (plan["steps"] as? [[String:Any]])?.first?["focus"] == nil, let initialWindow {
            guard let now = focusedWindow(app), CFEqual(now,initialWindow), windowTitle(now) == initialTitle
            else { try fail("The focused window changed.") }
        }
        var result = try await performPlan(plan,start:start,prefocused:prefocused)
        if prefocused != nil { result["origin"] = app.bundleIdentifier ?? "" }
        try sendLive(result)
        return
    }
    // A desktop with no document can still launch an app or answer a
    // nonvisual request. Never substitute a previously focused document.
    guard app.activationPolicy == .regular, app.bundleIdentifier?.hasPrefix("com.antonvice.murmur") != true,
          let window = initialWindow, let number = windowNumber(window, onScreenOnly:true), CGPreflightScreenCaptureAccess() else {
        try sendLive(["ready": true])
        guard let line = readLine(), let command = try JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String:Any],
              NSWorkspace.shared.frontmostApplication == app, untouched(since:start) else { return }
        if let plan = command["plan"] as? [String:Any], let steps = plan["steps"] as? [[String:Any]],
           plan["read"] as? Bool != true {
            // Multiple Chrome windows may share bounds. AX-only commands don't
            // need a screen capture ID, but still need the same focused window.
            if steps.first?["focus"] == nil, let initialWindow {
                guard let now = focusedWindow(app), CFEqual(initialWindow, now),
                      windowTitle(now) == initialTitle else { try fail("The focused window changed.") }
            }
            try sendLive(try await performPlan(plan,start:start))
            return
        }
        if !CGPreflightScreenCaptureAccess() {
            _ = CGRequestScreenCaptureAccess()
            try fail("Allow Screen Recording for Selflayer, then try Live again.")
        }
        try fail("Focus a window to ask about it.")
    }
    let title = windowTitle(window)
    func current() -> Bool {
        guard clock.systemUptime - start < 44, untouched(since:start), NSWorkspace.shared.frontmostApplication == app,
              let now = focusedWindow(app), CFEqual(window, now) else { return false }
        return windowTitle(now) == title
    }
    let shareable = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
    guard current(), let target = shareable.windows.first(where: {
        $0.windowID == number && $0.owningApplication?.processID == app.processIdentifier
    }) else { try fail("Live window unavailable.") }
    let config = SCStreamConfiguration()
    let scale = min(576 / max(1, target.frame.width), 384 / max(1, target.frame.height))
    config.width = max(64, Int(target.frame.width * scale))
    config.height = max(64, Int(target.frame.height * scale))
    config.queueDepth = 3
    config.pixelFormat = kCVPixelFormatType_32BGRA
    config.minimumFrameInterval = CMTime(value: 1, timescale: 10)
    config.showsCursor = false; config.capturesAudio = false
    let motion = Motion()
    let stream = SCStream(filter: SCContentFilter(desktopIndependentWindow: target), configuration: config, delegate: motion)
    try stream.addStreamOutput(motion, type: .screen, sampleHandlerQueue: DispatchQueue(label: "Selflayer.motion"))
    try await stream.startCapture()
    defer { stream.stopCapture(completionHandler: nil) }
    var pollInput = pollfd(fd: STDIN_FILENO, events: Int16(POLLIN), revents: 0)
    var timeline: [(Double, Controls)] = []
    var selected: Controls?
    while current() {
        let now = clock.systemUptime
        let started = try motion.count(from: start, to: now) != nil
        if started && (timeline.last?.0 ?? start - 1) + 0.4 <= now {
            let controls = Controls(window)
            timeline.append((clock.systemUptime, controls))
            if timeline.count > 36 { timeline.removeFirst() }
            if timeline.count == 1 { try sendLive(["ready": true]) }
        }
        if poll(&pollInput, 1, 0) > 0 {
            guard let line = readLine(), let command = try JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any] else { return }
            if let plan = command["plan"] as? [String:Any] {
                guard current() else {try fail("The focused window changed.")}
                let result = try await performPlan(plan, start:start)
                try sendLive(result)
                return
            }
            if command["fresh"] as? Bool == true {
                // A queued turn refers to the result of the preceding action.
                // Do not reuse pixels or controls from before that action.
                if command["question"] as? Bool == true {
                    let frames = try motion.clip(ending: clock.systemUptime)
                    try sendLive(["frames": [frames.last!]])
                    return
                }
                let controls = Controls(window)
                selected = controls
                try sendLive(["actions": controls.actions, "changes": 0, "age_ms": 0])
            } else if let end = command["end"] as? Double, let duration = command["duration"] as? Double,
               (0.2...32.1).contains(duration), end <= clock.systemUptime, end >= start {
                if command["question"] as? Bool == true {
                    let frames = try motion.clip(ending: end)
                    guard current() else { try fail("The focused window changed.") }
                    try sendLive(["frames": frames])
                    return
                }
                // The recorder reports the last voiced frame, independent of the pause length.
                guard let (at, controls) = timeline.last(where: { $0.0 <= end }), end - at < 0.9,
                      let changes = try motion.count(from: max(start, end - duration), to: end)
                else { try fail("No synchronized screen. Try Live again.") }
                selected = controls
                try sendLive(["actions": controls.actions, "changes": changes, "age_ms": Int((end - at) * 1000)])
            } else if let action = command["action"] as? String, let selected {
                if command["interactive"] as? Bool == true {
                    guard current() else {try fail("Window changed.")}
                    let effect = ["up","down","search"].contains(action) ? "read" : "write"
                    try sendLive(["checkpoint":["effect":effect,"label":"Window · " + action,"app":app.localizedName ?? "Mac"]])
                    guard let line = readLine(), line == #""approved""# || line == #""continue""# else {try fail("Action cancelled.")}
                    if line == #""approved""# { start = clock.systemUptime }
                }
                guard current() else {try fail("Window changed.")}
                let receipt = try selected.apply(action, app: app, window: window, stillCurrent: current)
                try sendLive(["message": receipt, "app":app.bundleIdentifier ?? "", "uptime":clock.systemUptime])
                return
            } else { try fail("No synchronized screen. Try Live again.") }
        }
        try await Task.sleep(nanoseconds: 40_000_000)
    }
    try fail("Live stopped. Window or input changed.")
}

@MainActor func liveSession() -> Never {
    Task {
        do { try await runLive() }
        catch { try? sendLive(["error": (error as NSError).domain == "Selflayer" ? error.localizedDescription : "Live screen unavailable. Check Screen Recording access."]) }
        exit(0)
    }
    RunLoop.main.run()
    exit(0)
}
