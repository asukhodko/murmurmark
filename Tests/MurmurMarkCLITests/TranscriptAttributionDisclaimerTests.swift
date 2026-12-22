import XCTest
@testable import MurmurMarkCLI

final class TranscriptAttributionDisclaimerTests: XCTestCase {
    func testPreservedAnnotationsAreUsedOnlyForTheSameSelection() {
        typealias Reader = SpeakerResolvedTranscriptState
        func publication(_ key: String, _ path: String, warning: String? = nil) -> Reader.Selection {
            Reader.Selection(payload: ["semantic_fingerprint": key], transcript: URL(fileURLWithPath: path),
                             state: "selected", speakerProfile: "remote_speaker_coverage_v3",
                             fallbackReason: nil, readViewWarning: warning)
        }
        let annotated = publication("previous", "/transcript.read.md", warning: "archived")
        let source = publication("previous", "/transcript.rich.shadow.md", warning: "source only")
        let newer = publication("reviewed", "/new.md", warning: "source only")
        let current = publication("previous", "/current.md")
        XCTAssertEqual(Reader.preferredPublication(current: source, preserved: annotated)?.transcript, annotated.transcript)
        XCTAssertEqual(Reader.preferredPublication(current: newer, preserved: annotated)?.transcript, newer.transcript)
        XCTAssertEqual(Reader.preferredPublication(current: current, preserved: annotated)?.transcript, current.transcript)
        XCTAssertEqual(Reader.preferredPublication(current: source, preserved: nil)?.transcript, source.transcript)
    }

    func testRichViewDoesNotClaimWordAccuracyOrIdentity() {
        let warning = TranscriptCommands.attributionDisclaimer(kind: "remote_speaker_coverage_v3")
        XCTAssertTrue(warning.contains("does not certify transcript words"))
        XCTAssertTrue(warning.contains("not verified people"))
        XCTAssertEqual(TranscriptCommands.attributionDisclaimer(kind: "aggregate_colleagues"), "")
    }
}
