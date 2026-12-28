import Foundation

// One field of an unexpected type must never blank the whole app. Swift's own decoding
// throws on the first mismatch, so these same-named methods take its place for every
// optional field in this module: a field that can't be read counts as missing, and one
// unreadable row is dropped from its list instead of taking the list with it.

extension KeyedDecodingContainer {
    func decodeIfPresent(_ type: String.Type, forKey key: K) throws -> String? {
        if let text = try? decode(String.self, forKey: key) { return text }
        if let whole = try? decode(Int.self, forKey: key) { return String(whole) }
        return nil
    }

    func decodeIfPresent(_ type: Double.Type, forKey key: K) throws -> Double? {
        if let number = try? decode(Double.self, forKey: key) { return number }
        if let text = try? decode(String.self, forKey: key) { return Double(text) }
        return nil
    }

    func decodeIfPresent(_ type: Int.Type, forKey key: K) throws -> Int? {
        if let whole = try? decode(Int.self, forKey: key) { return whole }
        if let number = try? decode(Double.self, forKey: key), number.isFinite, abs(number) < 1e15 {
            return Int(number.rounded())
        }
        if let text = try? decode(String.self, forKey: key) { return Int(text) }
        return nil
    }

    func decodeIfPresent(_ type: Bool.Type, forKey key: K) throws -> Bool? {
        try? decode(Bool.self, forKey: key)
    }

    func decodeIfPresent<T: Decodable>(_ type: T.Type, forKey key: K) throws -> T? {
        guard contains(key) else { return nil }
        return try? decode(T.self, forKey: key)
    }

    func decodeIfPresent<E: Decodable>(_ type: [E].Type, forKey key: K) throws -> [E]? {
        guard contains(key), var list = try? nestedUnkeyedContainer(forKey: key) else { return nil }
        var rows: [E] = []
        while !list.isAtEnd {
            if let row = try? list.decode(E.self) {
                rows.append(row)
            } else if (try? list.decodeNil()) == true {
                continue
            } else if (try? list.decode(Unreadable.self)) == nil {
                break // can't step past it; keep what was read so far
            }
        }
        return rows
    }
}

/// Stands in for a row that could not be read, so the list can move on to the next one.
private struct Unreadable: Decodable {}
