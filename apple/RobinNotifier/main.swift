// Robin's notifier: shows a macOS notification as "Robin" (not Script Editor), and reports whether notifications
// are allowed. Robin writes each notification to a private file and launches this app with:
//   --file <path.json>     {"title": "...", "body": "..."}: shown, then the file is removed
//   --status <out.txt>     writes "allowed on" / "denied off" / "not asked off" for `robin doctor`
// It reads nothing else, sends nothing anywhere and quits right after.
import AppKit
import Foundation
import UserNotifications

let args = CommandLine.arguments
func arg(_ key: String) -> String? {
    guard let i = args.firstIndex(of: key), i + 1 < args.count else { return nil }
    return args[i + 1]
}

let center = UNUserNotificationCenter.current()

func quit(_ code: Int32 = 0) {
    DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { exit(code) }
}

if let out = arg("--status") {
    center.getNotificationSettings { s in
        let state: String
        switch s.authorizationStatus {
        case .authorized, .provisional, .ephemeral: state = "allowed"
        case .denied: state = "denied"
        case .notDetermined: state = "not-asked"
        @unknown default: state = "unknown"
        }
        let alerts = s.alertSetting == .enabled ? "on" : "off"
        try? "\(state) \(alerts)".write(toFile: out, atomically: true, encoding: .utf8)
        quit()
    }
} else if let path = arg("--file") {
    let data = (try? Data(contentsOf: URL(fileURLWithPath: path))) ?? Data()
    try? FileManager.default.removeItem(atPath: path)
    let obj = ((try? JSONSerialization.jsonObject(with: data)) as? [String: String]) ?? [:]
    center.requestAuthorization(options: [.alert, .sound]) { granted, _ in
        guard granted else { quit(2); return }
        let content = UNMutableNotificationContent()
        content.title = obj["title"] ?? "Robin"
        content.body = obj["body"] ?? ""
        let request = UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil)
        center.add(request) { _ in quit() }
    }
} else {
    quit()
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
app.run()
