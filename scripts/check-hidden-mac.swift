// Run while Selflayer is hidden. Reads window metadata and counts new presentation events.
import AppKit
import CoreGraphics
import Foundation

struct CheckFailure: Error, CustomStringConvertible {
    var description: String
    init(_ text: String) { description = text }
}

let bundleID = "com.antonvice.murmur"
let app = URL(fileURLWithPath: "/Applications/Selflayer.app")

func verifyHidden() throws {
    let owners = Set(NSRunningApplication.runningApplications(withBundleIdentifier: bundleID).map { Int($0.processIdentifier) })
    guard !owners.isEmpty else { throw CheckFailure("Selflayer is not running.") }
    guard NSWorkspace.shared.frontmostApplication?.bundleIdentifier != bundleID else { throw CheckFailure("Selflayer became frontmost.") }
    guard let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String:Any]]
    else { throw CheckFailure("Window metadata is unavailable.") }
    for window in windows {
        guard let pid = window[kCGWindowOwnerPID as String] as? Int, owners.contains(pid),
              let bounds = window[kCGWindowBounds as String] as? [String:Any],
              let width = bounds["Width"] as? Double, let height = bounds["Height"] as? Double else { continue }
        if width > 200 && height > 45 { throw CheckFailure("A Selflayer panel is on screen.") }
    }
}

func start(_ executable: URL, _ args: [String]) throws -> Process {
    let child = Process()
    child.executableURL = executable
    child.arguments = args
    child.standardInput = FileHandle.nullDevice
    child.standardOutput = FileHandle.nullDevice
    child.standardError = FileHandle.nullDevice
    try child.run()
    return child
}

func check() throws {
    let args = Array(CommandLine.arguments.dropFirst())
    var seconds = 4, reopen = false, i = 0
    while i < args.count {
        switch args[i] {
        case "--reopen": reopen = true
        case "--seconds":
            i += 1
            guard i < args.count, let n = Int(args[i]), (2...300).contains(n) else { throw CheckFailure("Choose 2–300 seconds.") }
            seconds = n
        default: throw CheckFailure("Usage: check-hidden-mac [--seconds N] [--reopen]")
        }
        i += 1
    }
    try verifyHidden()
    let log = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/\(bundleID)/runtime.log")
    let handle = try FileHandle(forReadingFrom: log)
    defer { try? handle.close() }
    try handle.seekToEnd()
    var duplicate: Process?
    defer { if let child = duplicate, child.isRunning { child.terminate() } }
    if reopen {
        let opened = try start(URL(fileURLWithPath:"/usr/bin/open"), ["-g","-a",app.path])
        opened.waitUntilExit()
        guard opened.terminationStatus == 0 else { throw CheckFailure("Background reopen failed.") }
    }
    let uptime = ProcessInfo.processInfo.systemUptime
    var samples = 1
    repeat {
        // AppKit refreshes running-application properties on the main run loop.
        RunLoop.main.run(until:Date(timeIntervalSinceNow:0.25))
        try autoreleasepool { try verifyHidden() }
        samples += 1
        if reopen && samples == 3 {
            duplicate = try start(app.appendingPathComponent("Contents/MacOS/whisperpunk"), [])
        }
    } while ProcessInfo.processInfo.systemUptime - uptime < Double(seconds)
    if let child = duplicate, child.isRunning || child.terminationStatus != 0 { throw CheckFailure("The duplicate launch did not exit cleanly.") }
    let tail = String(decoding:try handle.readToEnd() ?? Data(), as:UTF8.self)
    guard !tail.contains("response presented source=") else { throw CheckFailure("A response presentation was recorded.") }
    print("Verified \(samples) observations over \(seconds)s. Selflayer stayed in the background with zero visible panels or response presentations.")
}

do { try check() } catch {
    FileHandle.standardError.write(Data("\(error)\n".utf8))
    exit(1)
}
