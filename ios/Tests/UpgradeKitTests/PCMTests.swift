import XCTest
@testable import UpgradeKit

final class PCMTests: XCTestCase {
    func testFloatsBecomeLittleEndianSixteenBit() {
        let data = PCM.data(fromFloats: [0, 1, -1, 0.5])
        XCTAssertEqual([UInt8](data), [0x00, 0x00, 0xff, 0x7f, 0x01, 0x80, 0x00, 0x40])
    }

    func testFloatsOutOfRangeAreClippedNotWrapped() {
        let data = PCM.data(fromFloats: [2, -2, .nan, .infinity])
        XCTAssertEqual([UInt8](data), [0xff, 0x7f, 0x00, 0x80, 0x00, 0x00, 0x00, 0x00])
    }

    func testSixteenBitSamplesAreWrittenLowByteFirst() {
        let samples: [Int16] = [1, -2, 0x1234]
        let data = samples.withUnsafeBufferPointer { PCM.data(fromInt16: $0) }
        XCTAssertEqual([UInt8](data), [0x01, 0x00, 0xfe, 0xff, 0x34, 0x12])
    }

    func testBytesBecomeFloatsAgain() {
        let floats = PCM.floats(from: Data([0x00, 0x00, 0xff, 0x7f, 0x00, 0x80, 0x00, 0x40, 0x99]))
        XCTAssertEqual(floats.count, 4) // the odd byte at the end is dropped
        XCTAssertEqual(floats[0], 0)
        XCTAssertEqual(floats[1], 32767.0 / 32768.0, accuracy: 1e-6)
        XCTAssertEqual(floats[2], -1)
        XCTAssertEqual(floats[3], 0.5)
        // A slice of a larger buffer reads the same.
        let whole = Data([0xaa, 0xbb, 0x00, 0x40, 0x00, 0xc0])
        XCTAssertEqual(PCM.floats(from: whole.dropFirst(2)), [0.5, -0.5])
    }

    func testLevel() {
        XCTAssertEqual(PCM.level(of: Data()), 0)
        XCTAssertEqual(PCM.level(of: PCM.data(fromFloats: [0, 0, 0])), 0)
        XCTAssertEqual(PCM.level(of: PCM.data(fromFloats: [0.5, -0.5, 0.5, -0.5])), 0.5, accuracy: 1e-3)
        let sine = (0..<1600).map { Float(sin(2 * Double.pi * 440 * Double($0) / 16000)) }
        XCTAssertEqual(PCM.level(of: PCM.data(fromFloats: sine)), 1 / 2.0.squareRoot(), accuracy: 1e-2)
        XCTAssertEqual(sine.withUnsafeBufferPointer { PCM.level(of: $0) }, 1 / 2.0.squareRoot(), accuracy: 1e-2)
    }

    func testDisplayLevelIsZeroInSilenceAndNeverAboveOne() {
        XCTAssertEqual(PCM.display(level: 0), 0)
        XCTAssertEqual(PCM.display(level: 0.005), 0)
        XCTAssertGreaterThan(PCM.display(level: 0.05), 0.3)
        XCTAssertEqual(PCM.display(level: 1), 1)
        XCTAssertLessThan(PCM.display(level: 0.02), PCM.display(level: 0.1))
    }

    func testSeconds() {
        XCTAssertEqual(PCM.seconds(byteCount: 32000, rate: 16000), 1)
        XCTAssertEqual(PCM.seconds(byteCount: 1600, rate: 16000), 0.05)
        XCTAssertEqual(PCM.seconds(byteCount: 100, rate: 0), 0)
        XCTAssertEqual(PCM.micChunkBytes, 1600)
    }

    func testTheChimeIsShortQuietAndClickFree() {
        for rate in [16000, 22050, 48000] {
            let chime = PCM.chime(rate: rate)
            XCTAssertEqual(Double(chime.count) / Double(rate), 0.14, accuracy: 0.01)
            XCTAssertLessThanOrEqual(chime.map { abs($0) }.max() ?? 1, 0.2)
            XCTAssertEqual(chime.first ?? 1, 0, accuracy: 1e-4)
            XCTAssertEqual(chime.last ?? 1, 0, accuracy: 1e-3)
        }
        XCTAssertNotEqual(PCM.chime(rate: 16000, rising: true), PCM.chime(rate: 16000, rising: false))
    }

    // MARK: Cutting into frames

    func testTheChunkerCutsEvenFrames() {
        var chunker = PCMChunker(chunkBytes: 4)
        XCTAssertEqual(chunker.append(Data([1, 2, 3])), [])
        XCTAssertEqual(chunker.append(Data([4, 5, 6, 7, 8, 9])), [Data([1, 2, 3, 4]), Data([5, 6, 7, 8])])
        XCTAssertEqual(chunker.pendingBytes, 1)
        XCTAssertEqual(chunker.append(Data([10])), [])
        XCTAssertEqual(chunker.flush(), Data([9, 10]))
        XCTAssertNil(chunker.flush())
        XCTAssertEqual(chunker.pendingBytes, 0)
    }

    func testTheChunkerFlushesWholeSamplesOnly() {
        var chunker = PCMChunker(chunkBytes: 8)
        _ = chunker.append(Data([1, 2, 3]))
        XCTAssertEqual(chunker.flush(), Data([1, 2]))
        XCTAssertNil(chunker.flush())
    }

    func testTheChunkerLosesNothingOverManyOddSizedPieces() {
        var chunker = PCMChunker()
        var sent = Data()
        var fed = Data()
        var next: UInt8 = 0
        for size in [1, 7, 1599, 1601, 3200, 13, 4801, 2] {
            var piece = Data()
            for _ in 0..<size {
                piece.append(next)
                next = next &+ 1
            }
            fed.append(piece)
            for chunk in chunker.append(piece) {
                XCTAssertEqual(chunk.count, PCM.micChunkBytes)
                XCTAssertEqual(chunk.startIndex, 0)
                sent.append(chunk)
            }
        }
        if let rest = chunker.flush() { sent.append(rest) }
        XCTAssertEqual(sent, fed)
    }

    func testAnOddChunkSizeIsMadeEven() {
        XCTAssertEqual(PCMChunker(chunkBytes: 5).chunkBytes, 4)
        XCTAssertEqual(PCMChunker(chunkBytes: 1).chunkBytes, 2)
    }

    func testTheAssemblerCarriesAHalfSampleOver() {
        var assembler = PCMAssembler()
        XCTAssertEqual(assembler.append(Data([1, 2, 3])), Data([1, 2]))
        XCTAssertEqual(assembler.append(Data([4, 5, 6])), Data([3, 4, 5, 6]))
        XCTAssertEqual(assembler.append(Data([7])), Data())
        XCTAssertEqual(assembler.append(Data([8])), Data([7, 8]))
        _ = assembler.append(Data([9]))
        assembler.reset()
        XCTAssertEqual(assembler.append(Data([10, 11])), Data([10, 11]))
    }

    // MARK: Following a level

    func testTheFollowerRisesFastAndFallsSlowly() {
        var follower = LevelFollower()
        follower.update(target: 1, dt: 0.05)
        let risen = follower.value
        XCTAssertGreaterThan(risen, 0.6)
        follower.update(target: 0, dt: 0.05)
        XCTAssertGreaterThan(follower.value, risen * 0.8)
        for _ in 0..<100 { follower.update(target: 0, dt: 0.05) }
        XCTAssertLessThan(follower.value, 0.001)
    }

    func testTheFollowerStaysInRange() {
        var follower = LevelFollower()
        XCTAssertEqual(follower.update(target: 7, dt: 10), 1, accuracy: 1e-6)
        XCTAssertEqual(follower.update(target: -3, dt: 100), 0, accuracy: 1e-6)
        XCTAssertEqual(follower.update(target: .nan, dt: 1), 0, accuracy: 1e-6)
        XCTAssertEqual(follower.update(target: 0.4, dt: 0), 0.4)
        follower.reset()
        XCTAssertEqual(follower.value, 0)
    }
}
