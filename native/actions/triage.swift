import EventKit
import Foundation

private func authorize(_ calendar: Bool, _ store: EKEventStore) -> Bool {
    guard #available(macOS 14.0, *) else { return false }
    let done = DispatchSemaphore(value: 0)
    if calendar { store.requestFullAccessToEvents { _, _ in done.signal() } }
    else { store.requestFullAccessToReminders { _, _ in done.signal() } }
    guard done.wait(timeout: .now() + 25) == .success else { return false }
    return EKEventStore.authorizationStatus(for: calendar ? .event : .reminder) == .fullAccess
}

func launcherCalendar(_ body: [String: Any]) throws -> [String: Any] {
    guard #available(macOS 14.0, *) else { return ["access":"unavailable","rows":[]] }
    guard let query = body["query"] as? String, query.utf8.count <= 512 else { try fail("Enter a shorter Calendar search.") }
    let store = EKEventStore()
    var access = EKEventStore.authorizationStatus(for: .event)
    if access == .notDetermined, body["authorize"] as? Bool == true {
        _ = authorize(true, store)
        access = EKEventStore.authorizationStatus(for: .event)
    }
    guard access == .fullAccess else { return ["access":access == .notDetermined ? "ask" : "denied","rows":[]] }

    let now = Date()
    let calendar = Calendar.current
    if let range = body["agenda"] as? String {
        let today = calendar.startOfDay(for:now)
        guard ["today","tomorrow","week"].contains(range),
              let start = calendar.date(byAdding:.day,value:range == "tomorrow" ? 1 : 0,to:today),
              let end = calendar.date(byAdding:.day,value:range == "week" ? 7 : 1,to:start) else { try fail("Invalid calendar range.") }
        let events = store.events(matching:store.predicateForEvents(withStart:start,end:end,calendars:nil))
            .filter { $0.status != .canceled && $0.startDate < end && $0.endDate > start }
            .sorted { $0.startDate < $1.startDate }
        let date = DateFormatter()
        date.dateFormat = "EEE, MMM d"
        let time = DateFormatter()
        time.timeStyle = .short
        let rows = events.prefix(40).map { event in
            let day = date.string(from:max(start,event.startDate))
            let hours = event.isAllDay ? "All day" : time.string(from:event.startDate) + " – " + time.string(from:event.endDate)
            return ["day":day,"time":hours,"title":String((event.title ?? "Untitled event").prefix(120))]
        }
        return ["access":"ready","rows":rows,"count":events.count,"start":date.string(from:start),"zone":TimeZone.current.identifier]
    }
    let end = calendar.date(byAdding: .day, value: 30, to: now) ?? now
    let formatter = DateFormatter()
    formatter.dateStyle = .medium
    formatter.timeStyle = .short
    let events = store.events(matching: store.predicateForEvents(withStart: now, end: end, calendars: nil))
        .filter { query.isEmpty || ($0.title ?? "").localizedStandardContains(query) || ($0.location ?? "").localizedStandardContains(query) }
        .sorted { $0.startDate < $1.startDate }
    let rows = events.prefix(25).map { event in
        let date = formatter.string(from: event.startDate)
        return ["id":"\(event.calendarItemIdentifier):\(event.startDate.timeIntervalSince1970)",
                "kind":"calendar", "name":event.title ?? "Untitled event", "path":event.calendar.title,
                "preview":date + (event.location.map { " · " + $0 } ?? "")]
    }
    return ["access":"ready","rows":rows]
}

func triageMacPermissions() -> String {
    let store = EKEventStore()
    let events = authorize(true, store)
    let reminders = authorize(false, store)
    return events && reminders ? "Calendar and Reminders are ready" :
        events ? "Calendar ready · Reminders access needed" :
        reminders ? "Reminders ready · Calendar access needed" : "Allow Calendar and Reminders in System Settings"
}

private struct CalendarBounds {
    let start: Date
    let end: Date
    let allDay: Bool
}

private func inviteBounds(_ ical: String) -> CalendarBounds? {
    let lines = ical.replacingOccurrences(of: "\r\n", with: "\n")
        .replacingOccurrences(of: "\n ", with: "").replacingOccurrences(of: "\n\t", with: "")
        .split(separator: "\n").map(String.init)
    guard lines.filter({ $0 == "BEGIN:VEVENT" }).count == 1,
          let begin = lines.firstIndex(of: "BEGIN:VEVENT"),
          let finish = lines.firstIndex(of: "END:VEVENT"), begin < finish,
          !lines.contains("METHOD:CANCEL") else { return nil }
    let event = lines[(begin + 1)..<finish]
    guard !event.contains(where: { $0.hasPrefix("RRULE:") || $0.hasPrefix("RECURRENCE-ID") }) else { return nil }
    func date(_ key: String) -> (Date, Bool)? {
        guard let row = event.first(where: { $0.hasPrefix(key + ":") || $0.hasPrefix(key + ";") }),
              let colon = row.firstIndex(of: ":") else { return nil }
        let params = row[..<colon].split(separator: ";")
        let value = String(row[row.index(after: colon)...])
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.isLenient = false
        if value.hasSuffix("Z") {
            formatter.timeZone = TimeZone(secondsFromGMT: 0)
        } else if let parameter = params.first(where: { $0.hasPrefix("TZID=") }) {
            guard let zone = TimeZone(identifier: String(parameter.dropFirst(5))) else { return nil }
            formatter.timeZone = zone
        } else { formatter.timeZone = .current }
        let allDay = value.count == 8
        formatter.dateFormat = allDay ? "yyyyMMdd" : value.hasSuffix("Z") ? "yyyyMMdd'T'HHmmss'Z'" : "yyyyMMdd'T'HHmmss"
        guard let result = formatter.date(from: value) else { return nil }
        return (result, allDay)
    }
    guard let (start, allDay) = date("DTSTART"), let (end, otherAllDay) = date("DTEND"),
          allDay == otherAllDay, start < end else { return nil }
    return CalendarBounds(start: start, end: end, allDay: allDay)
}

func triageMacAction(_ kind: String, _ body: [String: Any]) throws -> String {
    guard #available(macOS 14.0, *),
          let subject = body["subject"] as? String, (1...1500).contains(subject.utf8.count),
          let thread = body["thread"] as? String,
          thread.range(of: "^[a-fA-F0-9]{8,64}$", options: .regularExpression) != nil
    else { try fail("Invalid mail action") }
    let source = "https://mail.google.com/mail/u/0/#all/" + thread
    let store = EKEventStore()
    if kind == "triage_bill" {
        guard EKEventStore.authorizationStatus(for: .reminder) == .fullAccess,
              let destination = store.defaultCalendarForNewReminders() else { try fail("Reminders access needed") }
        let done = DispatchSemaphore(value: 0)
        final class Receipt: @unchecked Sendable { var existing = false; var read = false }
        let result = Receipt()
        store.fetchReminders(matching: store.predicateForReminders(in: [destination])) { reminders in
            result.read = reminders != nil
            result.existing = reminders?.contains(where: { $0.url?.absoluteString == source }) == true
            done.signal()
        }
        guard done.wait(timeout: .now() + 6) == .success, result.read else { try fail("Cannot read reminders") }
        if result.existing { return "existing" }
        let item = EKReminder(eventStore: store)
        item.title = "Review bill · " + subject
        item.url = URL(string: source)
        item.calendar = destination
        try store.save(item, commit: true)
    } else {
        guard EKEventStore.authorizationStatus(for: .event) == .fullAccess,
              let destination = store.defaultCalendarForNewEvents,
              let ical = body["ical"] as? String, ical.utf8.count < 100_000,
              let bounds = inviteBounds(ical), bounds.end > Date()
        else { try fail("Calendar access or a supported future invitation is needed") }
        let events = store.events(matching: store.predicateForEvents(withStart: bounds.start, end: bounds.end, calendars: [destination]))
        if events.contains(where: { $0.url?.absoluteString == source }) { return "existing" }
        let item = EKEvent(eventStore: store)
        item.title = subject
        item.startDate = bounds.start
        item.endDate = bounds.end
        item.isAllDay = bounds.allDay
        item.url = URL(string: source)
        item.calendar = destination
        try store.save(item, span: .thisEvent)
    }
    return "created"
}

import AppKit
import Contacts
import ApplicationServices

// Preflight in the same helper that runs Live and EventKit. Only the named
// target can prompt, and checking access never fetches any personal records.
func accessStatus(request: String?) -> [String: Any] {
    var result: [String: String] = [:]
    if #available(macOS 14, *) {
        for (name, type) in [("calendar", EKEntityType.event), ("reminders", .reminder)] {
            if request == name && EKEventStore.authorizationStatus(for: type) == .notDetermined {
                _ = authorize(type == .event, EKEventStore())
            }
            switch EKEventStore.authorizationStatus(for: type) {
            case .fullAccess: result[name] = "ready"
            case .notDetermined: result[name] = "ask"
            case .writeOnly: result[name] = "limited"
            default: result[name] = "denied"
            }
        }
    }
    if request == "contacts" && contactAccess() == "ask" {
        let done = DispatchSemaphore(value: 0)
        CNContactStore().requestAccess(for: .contacts) { _, _ in done.signal() }
        _ = done.wait(timeout: .now() + 60)
    }
    result["contacts"] = contactAccess()
    if request == "screen" { _ = CGRequestScreenCaptureAccess() }
    result["screen"] = CGPreflightScreenCaptureAccess() ? "ready" : "ask"
    for bundle in browsers + ["com.apple.Notes"] {
        if NSRunningApplication.runningApplications(withBundleIdentifier: bundle).isEmpty {
            result[bundle] = NSWorkspace.shared.urlForApplication(withBundleIdentifier: bundle) == nil ? "missing" : "closed"
            continue
        }
        let target = NSAppleEventDescriptor(bundleIdentifier: bundle)
        switch AEDeterminePermissionToAutomateTarget(target.aeDesc, typeWildCard, typeWildCard, request == bundle) {
        case noErr: result[bundle] = "ready"
        case -1744: result[bundle] = "ask"
        case -1743: result[bundle] = "denied"
        case -600: result[bundle] = "closed"
        default: result[bundle] = "unknown"
        }
    }
    return result
}
