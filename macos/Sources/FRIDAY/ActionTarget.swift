import Foundation

/// The same target validation is compiled into the UI and the signed launch
/// bridge. Python independently checks this vocabulary before every effect.
enum ActionTarget: Equatable, Sendable {
    case application(String), workspace, website(String)

    init?(operation: String, target: String) {
        switch (operation, target) {
        case ("app.open", "Calculator"), ("app.open", "TextEdit"): self = .application(target)
        case ("vscode.open_folder", "AI_RD"): self = .workspace
        case ("web.open", _) where Self.validWebsite(target): self = .website(target)
        default: return nil
        }
    }

    static func validWebsite(_ text: String) -> Bool {
        guard text.utf8.count <= 200,
              text.wholeMatch(of: #/https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}(?:/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*)*/?/#) != nil,
              let url = URL(string: text), url.absoluteString == text, let host = url.host,
              let suffix = host.split(separator: ".").last,
              !["local", "localhost", "internal", "home", "lan", "onion", "arpa", "invalid", "test", "example"]
                .contains(String(suffix)) else { return false }
        return !host.split(separator: ".").contains { $0.hasPrefix("xn--") }
    }

    func matches(_ text: String) -> Bool {
        guard text.utf8.allSatisfy({ (32...126).contains($0) }) else { return false }
        let lower = text.lowercased()
        switch self {
        case .application(let name):
            guard let match = lower.wholeMatch(of: /(?:please )?(?:open|launch) (?:the )?(calculator|textedit)(?: app)?[.!]?/)
            else { return false }
            return match.1 == name.lowercased()
        case .workspace:
            return lower.wholeMatch(of: /(?:please )?open (?:my |the )?ai[_ ]rd(?: project| workspace)? in (?:vs code|vscode|visual studio code)[.!]?/) != nil
        case .website(let url):
            return text.hasSuffix(url) && ["open ", "please open ", "open website ", "please open website "]
                .contains(String(lower.dropLast(url.count)))
        }
    }

    var title: String {
        switch self {
        case .application(let name): return "Open " + name
        case .workspace: return "Open AI_RD in VS Code"
        case .website: return "Open website in the default browser"
        }
    }

    var details: String {
        switch self {
        case .application(let name): return "/System/Applications/\(name).app"
        case .workspace: return "Registered AI_RD checkout · isolated VS Code profile"
        case .website(let url): return url
        }
    }

    var risk: String {
        switch self {
        case .application: return "Low · Local application"
        case .workspace: return "Medium · Workspace access"
        case .website: return "External · Sends a request to a website"
        }
    }

    var evidence: String {
        switch self {
        case .application(let name): return "Verified that Apple \(name) is running."
        case .workspace: return "Verified AI_RD in the running FRIDAY VS Code window."
        case .website: return "The default browser accepted the address. Page loading was not verified."
        }
    }
}
