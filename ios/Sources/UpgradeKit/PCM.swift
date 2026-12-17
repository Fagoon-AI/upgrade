import Foundation

/// Helpers for the audio the protocol carries: PCM, 16-bit signed
/// little-endian, mono.
public enum PCM {
    /// Bytes of microphone audio per frame sent to the brain: 50 ms at 16 kHz.
    public static let micChunkBytes = LiveProtocol.micRate / 20 * 2

    /// Samples in -1...1 as 16-bit little-endian bytes.
    public static func data(fromFloats samples: [Float]) -> Data {
        var data = Data(capacity: samples.count * 2)
        for sample in samples {
            append(sample: int16(sample), to: &data)
        }
        return data
    }

    /// 16-bit samples as little-endian bytes, whatever the machine's byte order.
    public static func data(fromInt16 samples: UnsafeBufferPointer<Int16>) -> Data {
        var data = Data(capacity: samples.count * 2)
        for sample in samples {
            append(sample: sample, to: &data)
        }
        return data
    }

    /// 16-bit little-endian bytes as samples in -1...1. A trailing odd byte is
    /// dropped.
    public static func floats(from data: Data) -> [Float] {
        let bytes = [UInt8](data)
        var samples = [Float]()
        samples.reserveCapacity(bytes.count / 2)
        var index = 0
        while index + 1 < bytes.count {
            let value = Int16(bitPattern: UInt16(bytes[index]) | (UInt16(bytes[index + 1]) << 8))
            samples.append(Float(value) / 32768)
            index += 2
        }
        return samples
    }

    /// How loud a stretch of audio is: the root mean square, 0...1.
    public static func level(of data: Data) -> Double {
        let bytes = [UInt8](data)
        var sum = 0.0
        var count = 0
        var index = 0
        while index + 1 < bytes.count {
            let value = Int16(bitPattern: UInt16(bytes[index]) | (UInt16(bytes[index + 1]) << 8))
            let sample = Double(value) / 32768
            sum += sample * sample
            count += 1
            index += 2
        }
        return count == 0 ? 0 : (sum / Double(count)).squareRoot()
    }

    /// How loud a stretch of audio is, from samples in -1...1.
    public static func level(of samples: UnsafeBufferPointer<Float>) -> Double {
        guard !samples.isEmpty else { return 0 }
        var sum = 0.0
        for sample in samples {
            let value = Double(sample)
            sum += value * value
        }
        return (sum / Double(samples.count)).squareRoot()
    }

    /// A level as something to draw: speech sits low on a linear scale, so it
    /// is lifted, and silence is cut off.
    public static func display(level: Double) -> Double {
        let floor = 0.008
        guard level > floor else { return 0 }
        return min(1, ((level - floor) * 6).squareRoot())
    }

    /// Seconds of audio in `byteCount` bytes at `rate`.
    public static func seconds(byteCount: Int, rate: Int) -> Double {
        rate > 0 ? Double(byteCount / 2) / Double(rate) : 0
    }

    /// A short two-note cue, played when the assistant starts listening.
    /// Quiet and brief, so the microphone does not take it for speech.
    public static func chime(rate: Int, rising: Bool = true) -> [Float] {
        let noteSeconds = 0.07
        let notes: [Double] = rising ? [880, 1318.5] : [1318.5, 880]
        let perNote = max(1, Int(Double(rate) * noteSeconds))
        var samples = [Float]()
        samples.reserveCapacity(perNote * notes.count)
        for frequency in notes {
            for index in 0..<perNote {
                let time = Double(index) / Double(rate)
                let position = Double(index) / Double(perNote)
                // A quick rise and a slower fall: no click at either end.
                let envelope = min(1, position * 12) * (1 - position) * (1 - position)
                samples.append(Float(sin(2 * Double.pi * frequency * time) * envelope * 0.18))
            }
        }
        return samples
    }

    private static func int16(_ sample: Float) -> Int16 {
        guard sample.isFinite else { return 0 }
        let scaled = (Double(sample) * 32767).rounded()
        return Int16(max(-32768, min(32767, scaled)))
    }

    private static func append(sample: Int16, to data: inout Data) {
        let bits = UInt16(bitPattern: sample)
        data.append(UInt8(bits & 0xff))
        data.append(UInt8(bits >> 8))
    }
}

/// Cuts a stream of bytes into frames of one size, keeping what is left over
/// for the next call.
public struct PCMChunker: Equatable {
    public let chunkBytes: Int
    private var pending = Data()

    public init(chunkBytes: Int = PCM.micChunkBytes) {
        self.chunkBytes = max(2, chunkBytes - chunkBytes % 2)
    }

    /// Adds audio and returns the whole frames now available.
    public mutating func append(_ data: Data) -> [Data] {
        pending.append(data)
        var chunks: [Data] = []
        while pending.count >= chunkBytes {
            chunks.append(Data(pending.prefix(chunkBytes)))
            pending = Data(pending.dropFirst(chunkBytes))
        }
        return chunks
    }

    /// What is left: the last, shorter frame of a recording. Whole samples only.
    public mutating func flush() -> Data? {
        let usable = pending.count - pending.count % 2
        defer { pending = Data() }
        return usable > 0 ? Data(pending.prefix(usable)) : nil
    }

    public var pendingBytes: Int { pending.count }
}

/// Joins incoming audio frames into whole 16-bit samples: a frame may end in
/// the middle of one.
public struct PCMAssembler: Equatable {
    private var carry: UInt8?

    public init() {}

    public mutating func append(_ data: Data) -> Data {
        var bytes = Data()
        if let first = carry {
            bytes.append(first)
            carry = nil
        }
        bytes.append(data)
        if bytes.count % 2 != 0 {
            carry = bytes.last
            bytes = Data(bytes.dropLast())
        }
        return bytes
    }

    public mutating func reset() {
        carry = nil
    }
}

/// Follows a level for drawing: rises quickly, falls slowly, so the orb moves
/// with speech instead of flickering with every frame of audio.
public struct LevelFollower: Equatable {
    public private(set) var value: Double = 0
    public var attack: Double
    public var release: Double

    /// - Parameters:
    ///   - attack: seconds to cover most of a rise.
    ///   - release: seconds to cover most of a fall.
    public init(attack: Double = 0.05, release: Double = 0.35) {
        self.attack = attack
        self.release = release
    }

    /// Moves toward `target` over `dt` seconds and returns the new value.
    @discardableResult
    public mutating func update(target: Double, dt: Double) -> Double {
        let goal = max(0, min(1, target.isFinite ? target : 0))
        let time = goal > value ? attack : release
        guard dt > 0, time > 0 else {
            value = goal
            return value
        }
        let step = 1 - exp(-dt / time)
        value += (goal - value) * step
        return value
    }

    public mutating func reset() {
        value = 0
    }
}
