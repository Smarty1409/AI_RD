// A fresh on-device session for each request. No tools or action APIs.
import Foundation
import FoundationModels

if #available(macOS 26.0, *), SystemLanguageModel.default.isAvailable,
   let instructions = readLine(), let request = readLine() {
    do {
        let intent = DynamicGenerationSchema(name: "Intent", anyOf: [
            "check", "open", "pendulum", "sine", "clarify", "unsupported"
        ])
        let steps = DynamicGenerationSchema(arrayOf: intent, minimumElements: 1, maximumElements: 4)
        let root = DynamicGenerationSchema(name: "Plan", properties: [
            .init(name: "steps", description: "Only requested operations, in execution order", schema: steps)
        ])
        let schema = try GenerationSchema(root: root, dependencies: [])
        let session = LanguageModelSession(instructions: instructions)
        let response = try await session.respond(to: request, schema: schema,
                                                 options: GenerationOptions(sampling: .greedy))
        let result = try response.content.value([String].self, forProperty: "steps")
        FileHandle.standardOutput.write(try JSONEncoder().encode(result))
    } catch {
        exit(2)
    }
} else {
    exit(3)
}
