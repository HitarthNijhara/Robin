// Robin Moodle Catcher (v2): receives the moodlemobile://token=… address a Moodle SSO login ends on and HANDS IT
// to the waiting `robin setup moodle --catch` over a private Unix socket in Robin's data folder
// (~/Library/Application Support/Robin/moodle_catch.sock, 0600). Then it shows Robin's answer as a notification and
// quits. No Dock icon (LSUIElement), no window.
//
// - It never checks, stores, prints or logs the token, and never touches the Keychain: Robin (Python) is the ONLY
//   writer of the Keychain items, so they always carry Robin's own access list.
// - Apple frameworks only (AppKit, Foundation, POSIX sockets). Nothing goes on the network.
//
// Test mode: RobinMoodleCatcher --send <url> <socket path>  → prints Robin's reply (never the address).
// Build + install + register: bash apple/MoodleCatcher/build.sh

import AppKit
import Foundation

func defaultSocket() -> String {
    FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Application Support/Robin/moodle_catch.sock").path
}

/// Send `text` to the Unix socket at `path`, return the reply ("ok" / "error: …") or a plain failure.
func send(_ text: String, to path: String) -> String {
    let fd = socket(AF_UNIX, SOCK_STREAM, 0)
    guard fd >= 0 else { return "error: no socket" }
    defer { close(fd) }
    var addr = sockaddr_un()
    addr.sun_family = sa_family_t(AF_UNIX)
    let bytes = Array(path.utf8)
    let cap = MemoryLayout.size(ofValue: addr.sun_path)
    guard bytes.count < cap else { return "error: socket path too long" }
    withUnsafeMutableBytes(of: &addr.sun_path) { raw in
        raw.copyBytes(from: bytes)
        raw[bytes.count] = 0
    }
    var timeout = timeval(tv_sec: 20, tv_usec: 0)
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, socklen_t(MemoryLayout<timeval>.size))
    let ok = withUnsafePointer(to: &addr) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { connect(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) }
    }
    guard ok == 0 else { return "error: Robin isn't waiting. Run  uv run robin setup moodle --catch  first" }
    let data = Array(text.utf8)
    var sent = 0
    while sent < data.count {
        let n = data[sent...].withUnsafeBufferPointer { write(fd, $0.baseAddress, $0.count) }
        if n <= 0 { return "error: couldn't hand the login to Robin" }
        sent += n
    }
    shutdown(fd, SHUT_WR)
    var reply = [UInt8](repeating: 0, count: 2048)
    let n = read(fd, &reply, reply.count)
    guard n > 0 else { return "error: Robin didn't answer" }
    return String(decoding: reply[0..<n], as: UTF8.self)
}

func notify(_ title: String, _ text: String) {
    // AppleScript's notification: no extra permission needed. Never contains the token.
    let esc = { (s: String) in s.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"") }
    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
    p.arguments = ["-e", "display notification \"\(esc(text))\" with title \"\(esc(title))\""]
    try? p.run()
    p.waitUntilExit()
}

func handle(_ url: String) {
    let reply = send(url, to: defaultSocket())
    if reply == "ok" {
        notify("Robin", "Moodle connected. Go back to the Terminal.")
    } else {
        notify("Robin: Moodle not connected", String(reply.dropFirst(reply.hasPrefix("error: ") ? 7 : 0)))
    }
}

// ---------------------------------------------------------------- test mode: hand over, print the reply only
let args = CommandLine.arguments
if args.count >= 4, args[1] == "--send" {
    print(send(args[2], to: args[3]))
    exit(0)
}

// ---------------------------------------------------------------- the app: open URL → hand over → quit
final class Delegate: NSObject, NSApplicationDelegate {
    var handled = false

    func application(_ application: NSApplication, open urls: [URL]) {
        handled = true
        for u in urls where u.scheme?.lowercased() == "moodlemobile" { handle(u.absoluteString) }
        NSApp.terminate(nil)
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) {
            if !self.handled {
                notify("Robin Moodle Catcher", "Nothing to catch. Run: uv run robin setup moodle --catch")
                NSApp.terminate(nil)
            }
        }
    }
}

let app = NSApplication.shared
let delegate = Delegate()
app.delegate = delegate
app.setActivationPolicy(.prohibited)
app.run()
