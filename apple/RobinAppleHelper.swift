// Robin's Apple helper: exposes Apple's ON-DEVICE Foundation Model to Robin over 127.0.0.1 only.
//
// - Apple frameworks only (Foundation, Network, FoundationModels). No third-party code.
// - ON-DEVICE ONLY: every session is built from SystemLanguageModel.default, Apple's on-device model. On OS 27
//   that is the newer on-device model (variant core3, or coreAdvanced3 = "AFM Core Advanced" on Macs that get it;
//   the system picks it, an app can't). OS 27 also added a server model class for Apple's Private Cloud Compute:
//   this helper NEVER names, creates or falls back to it, and Robin refuses to start the Apple brain if /health
//   doesn't say on_device=true / pcc=false (core/privacy.py, which also scans this file for it).
// - Listens on 127.0.0.1 (or ::1) and REFUSES to start on any other address.
//
// Endpoints (JSON):
//   GET  /health                      → {"available": bool, "reason": str, "context_size": int, "on_device": true,
//                                        "pcc": false, "variant": str, "core_advanced": bool, "os": str}
//   POST /count   {"text": str}       → {"tokens": int}
//   POST /chat    {"system": str, "prompt": str, "tools": [ollama-style tool schemas]}
//        → newline-delimited JSON events, streamed:
//          {"type":"text","content":"..."}            (plain replies stream word by word)
//          {"type":"tool_calls","calls":[{"name":..., "arguments":{...}}]}
//          {"type":"error","message":"..."}
//          {"type":"done"}
//
// Tool calling uses guided generation: the model fills a schema that is either a reply or a list of
// tool calls (one object type per tool, with that tool's parameters). Robin's Python side runs the
// tools (through its safety gate) and calls /chat again with the results, exactly like with Ollama.
//
// Build:  swiftc -O -swift-version 5 apple/RobinAppleHelper.swift -o apple/build/robin-apple-helper
//         (macOS 26 SDK or later; the OS 27 fields are reported only when running on OS 27)
// Run:    apple/build/robin-apple-helper --host 127.0.0.1 --port 11535

import Foundation
import FoundationModels
import Network

// MARK: - Arguments (localhost only)

var host = "127.0.0.1"
var port: UInt16 = 11535
var argv = CommandLine.arguments.dropFirst().makeIterator()
while let a = argv.next() {
    switch a {
    case "--host": host = argv.next() ?? host
    case "--port": port = UInt16(argv.next() ?? "") ?? port
    default: break
    }
}
let loopback: Set<String> = ["127.0.0.1", "::1", "localhost"]
guard loopback.contains(host) else {
    FileHandle.standardError.write("refusing to start: host must be 127.0.0.1, ::1 or localhost (got \(host))\n".data(using: .utf8)!)
    exit(2)
}
let bindHost = host == "localhost" ? "127.0.0.1" : host

// MARK: - JSON helpers

func jsonLine(_ obj: [String: Any]) -> Data {
    var d = (try? JSONSerialization.data(withJSONObject: obj)) ?? Data("{}".utf8)
    d.append(0x0A)
    return d
}

func parseJSON(_ data: Data) -> [String: Any] {
    (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
}

// MARK: - Schema from Ollama-style tool definitions

func propertySchema(_ spec: [String: Any]) -> DynamicGenerationSchema {
    switch spec["type"] as? String ?? "string" {
    case "integer": return DynamicGenerationSchema(type: Int.self)
    case "number": return DynamicGenerationSchema(type: Double.self)
    case "boolean": return DynamicGenerationSchema(type: Bool.self)
    default: return DynamicGenerationSchema(type: String.self)
    }
}

func turnSchema(tools: [[String: Any]]) throws -> GenerationSchema {
    var callChoices: [DynamicGenerationSchema] = []
    for t in tools {
        guard let fn = t["function"] as? [String: Any], let name = fn["name"] as? String else { continue }
        let params = fn["parameters"] as? [String: Any] ?? [:]
        let props = params["properties"] as? [String: [String: Any]] ?? [:]
        let required = Set(params["required"] as? [String] ?? [])
        var fields = [DynamicGenerationSchema.Property(
            name: "tool", description: fn["description"] as? String,
            schema: DynamicGenerationSchema(name: "tool_\(name)_name", anyOf: [name]))]
        for (pname, pspec) in props.sorted(by: { $0.key < $1.key }) {
            fields.append(DynamicGenerationSchema.Property(
                name: pname, description: pspec["description"] as? String,
                schema: propertySchema(pspec), isOptional: !required.contains(pname)))
        }
        callChoices.append(DynamicGenerationSchema(name: "call_\(name)", properties: fields))
    }
    var fields = [
        DynamicGenerationSchema.Property(
            name: "action", description: "use_tools if a tool is needed for the request, otherwise reply",
            schema: DynamicGenerationSchema(name: "action", anyOf: ["reply", "use_tools"])),
        DynamicGenerationSchema.Property(
            name: "reply", description: "Your answer to the user (when action is reply)",
            schema: DynamicGenerationSchema(type: String.self), isOptional: true),
    ]
    if !callChoices.isEmpty {
        fields.append(DynamicGenerationSchema.Property(
            name: "tool_calls", description: "One entry per tool call (when action is use_tools)",
            schema: DynamicGenerationSchema(arrayOf: DynamicGenerationSchema(name: "tool_call", anyOf: callChoices),
                                            minimumElements: 0, maximumElements: 4),
            isOptional: true))
    }
    return try GenerationSchema(root: DynamicGenerationSchema(name: "robin_turn", properties: fields), dependencies: [])
}

// MARK: - Model calls

// The ONLY model this helper ever uses: Apple's on-device model.
let model = SystemLanguageModel.default

func variantInfo() -> [String: Any] {
    if #available(macOS 27.0, *) {
        let v = model.variant
        return ["variant": v.displayName, "core_advanced": v == .coreAdvanced3]
    }
    return ["variant": "on-device (macOS 26)", "core_advanced": false]
}

func availabilityInfo() -> [String: Any] {
    let os = ProcessInfo.processInfo.operatingSystemVersion
    var info: [String: Any] = ["on_device": true, "pcc": false,
                               "os": "\(os.majorVersion).\(os.minorVersion).\(os.patchVersion)"]
    info.merge(variantInfo()) { a, _ in a }
    switch model.availability {
    case .available:
        info.merge(["available": true, "reason": "available", "context_size": model.contextSize]) { a, _ in a }
    case .unavailable(let why):
        info.merge(["available": false, "reason": String(describing: why), "context_size": 0]) { a, _ in a }
    @unknown default:
        info.merge(["available": false, "reason": "unknown", "context_size": 0]) { a, _ in a }
    }
    return info
}

func chat(_ req: [String: Any], send: @escaping (Data) -> Void) async {
    let system = req["system"] as? String ?? ""
    let prompt = req["prompt"] as? String ?? ""
    let tools = req["tools"] as? [[String: Any]] ?? []
    let options = GenerationOptions(temperature: 0.3, maximumResponseTokens: 600)
    let session = LanguageModelSession(model: model, instructions: system)  // on-device model, explicitly
    do {
        if tools.isEmpty {
            var sent = ""
            for try await snapshot in session.streamResponse(to: prompt, options: options) {
                let full = snapshot.content
                if full.count > sent.count, full.hasPrefix(sent) {
                    send(jsonLine(["type": "text", "content": String(full.dropFirst(sent.count))]))
                    sent = full
                }
            }
        } else {
            let schema = try turnSchema(tools: tools)
            let response = try await session.respond(to: prompt, schema: schema, options: options)
            let turn = parseJSON(Data(response.content.jsonString.utf8))
            let action = turn["action"] as? String ?? "reply"
            let rawCalls = turn["tool_calls"] as? [[String: Any]] ?? []
            if action == "use_tools", !rawCalls.isEmpty {
                let calls: [[String: Any]] = rawCalls.compactMap { c in
                    guard let name = c["tool"] as? String else { return nil }
                    var args = c
                    args.removeValue(forKey: "tool")
                    return ["name": name, "arguments": args]
                }
                send(jsonLine(["type": "tool_calls", "calls": calls]))
            } else {
                send(jsonLine(["type": "text", "content": turn["reply"] as? String ?? ""]))
            }
        }
    } catch {
        send(jsonLine(["type": "error", "message": String(describing: error)]))
    }
    send(jsonLine(["type": "done"]))
}

// MARK: - Tiny HTTP/1.1 server (one request per connection)

final class Connection: @unchecked Sendable {
    let conn: NWConnection
    var buffer = Data()

    init(_ conn: NWConnection) { self.conn = conn }

    func start() {
        conn.start(queue: .global())
        receive()
    }

    func receive() {
        conn.receive(minimumIncompleteLength: 1, maximumLength: 1 << 20) { data, _, done, error in
            if let data { self.buffer.append(data) }
            if let req = self.parse() {
                self.handle(method: req.0, path: req.1, body: req.2)
            } else if done || error != nil {
                self.conn.cancel()
            } else {
                self.receive()
            }
        }
    }

    func parse() -> (String, String, Data)? {
        guard let headerEnd = buffer.range(of: Data("\r\n\r\n".utf8)) else { return nil }
        let head = String(decoding: buffer[..<headerEnd.lowerBound], as: UTF8.self)
        let lines = head.components(separatedBy: "\r\n")
        let first = lines.first?.split(separator: " ").map(String.init) ?? []
        guard first.count >= 2 else { return ("BAD", "/", Data()) }
        var length = 0
        for l in lines.dropFirst() where l.lowercased().hasPrefix("content-length:") {
            length = Int(l.split(separator: ":", maxSplits: 1)[1].trimmingCharacters(in: .whitespaces)) ?? 0
        }
        let bodyStart = headerEnd.upperBound
        guard buffer.count - bodyStart >= length else { return nil }
        return (first[0], first[1], buffer.subdata(in: bodyStart..<(bodyStart + length)))
    }

    func write(_ data: Data, then: (() -> Void)? = nil) {
        conn.send(content: data, completion: .contentProcessed { _ in then?() })
    }

    func respond(status: String, json: [String: Any]) {
        let body = jsonLine(json)
        let head = "HTTP/1.1 \(status)\r\nContent-Type: application/json\r\nContent-Length: \(body.count)\r\nConnection: close\r\n\r\n"
        write(Data(head.utf8) + body) { self.conn.cancel() }
    }

    func handle(method: String, path: String, body: Data) {
        switch (method, path) {
        case ("GET", "/health"):
            respond(status: "200 OK", json: availabilityInfo())
        case ("POST", "/count"):
            let text = parseJSON(body)["text"] as? String ?? ""
            Task {
                let n = (try? await model.tokenCount(for: text)) ?? -1
                self.respond(status: "200 OK", json: ["tokens": n])
            }
        case ("POST", "/chat"):
            let head = "HTTP/1.1 200 OK\r\nContent-Type: application/x-ndjson\r\nConnection: close\r\n\r\n"
            write(Data(head.utf8))
            let req = parseJSON(body)
            Task {
                await chat(req) { data in self.write(data) }
                self.write(Data()) { self.conn.cancel() }
            }
        default:
            respond(status: "404 Not Found", json: ["error": "not found"])
        }
    }
}

let params = NWParameters.tcp
params.requiredLocalEndpoint = NWEndpoint.hostPort(host: NWEndpoint.Host(bindHost), port: NWEndpoint.Port(rawValue: port)!)
params.allowLocalEndpointReuse = true
let listener = try NWListener(using: params)
listener.newConnectionHandler = { Connection($0).start() }
listener.stateUpdateHandler = { state in
    switch state {
    case .ready: print("robin-apple-helper listening on \(bindHost):\(port) (on-device model only)")
    case .failed(let e): FileHandle.standardError.write("listener failed: \(e)\n".data(using: .utf8)!); exit(1)
    default: break
    }
}
listener.start(queue: .main)
dispatchMain()
