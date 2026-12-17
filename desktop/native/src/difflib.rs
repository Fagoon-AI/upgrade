//! The part of Python's `difflib` that the companion's app matching uses:
//! `SequenceMatcher.ratio()` and `get_close_matches()`, with the same results
//! (the same longest-match rule and the same tie-breaking), so that
//! "calculater" finds the same app here as in the Python companion.

use std::collections::HashMap;

/// `difflib.SequenceMatcher(None, a, b).ratio()`.
///
/// The strings are short (app names), so difflib's "popular element" shortcut,
/// which only applies from 200 elements, never comes into play.
pub fn ratio(a: &str, b: &str) -> f64 {
    let a: Vec<char> = a.chars().collect();
    let b: Vec<char> = b.chars().collect();
    let total = a.len() + b.len();
    if total == 0 {
        return 1.0;
    }
    let mut b2j: HashMap<char, Vec<usize>> = HashMap::new();
    for (j, &c) in b.iter().enumerate() {
        b2j.entry(c).or_default().push(j);
    }
    let mut matches = 0usize;
    let mut queue = vec![(0usize, a.len(), 0usize, b.len())];
    while let Some((alo, ahi, blo, bhi)) = queue.pop() {
        let (i, j, k) = longest_match(&a, &b, &b2j, alo, ahi, blo, bhi);
        if k > 0 {
            matches += k;
            if alo < i && blo < j {
                queue.push((alo, i, blo, j));
            }
            if i + k < ahi && j + k < bhi {
                queue.push((i + k, ahi, j + k, bhi));
            }
        }
    }
    2.0 * matches as f64 / total as f64
}

/// The longest block a[i..i+k] == b[j..j+k] inside the given ranges; of several
/// equally long ones, the one starting earliest in `a`, then earliest in `b`.
fn longest_match(
    a: &[char], b: &[char], b2j: &HashMap<char, Vec<usize>>, alo: usize, ahi: usize, blo: usize, bhi: usize,
) -> (usize, usize, usize) {
    let (mut best_i, mut best_j, mut best_size) = (alo, blo, 0usize);
    // j2len[j + 1] is the length of the match ending at a[i - 1], b[j].
    let mut j2len = vec![0usize; b.len() + 1];
    let mut next = vec![0usize; b.len() + 1];
    for i in alo..ahi {
        for slot in next.iter_mut() {
            *slot = 0;
        }
        if let Some(indices) = b2j.get(&a[i]) {
            for &j in indices {
                if j < blo {
                    continue;
                }
                if j >= bhi {
                    break;
                }
                let k = j2len[j] + 1;
                next[j + 1] = k;
                if k > best_size {
                    best_i = i + 1 - k;
                    best_j = j + 1 - k;
                    best_size = k;
                }
            }
        }
        std::mem::swap(&mut j2len, &mut next);
    }
    // difflib then extends the block on both ends; without junk this finds
    // nothing new, and is kept for the same behaviour.
    while best_i > alo && best_j > blo && a[best_i - 1] == b[best_j - 1] {
        best_i -= 1;
        best_j -= 1;
        best_size += 1;
    }
    while best_i + best_size < ahi && best_j + best_size < bhi && a[best_i + best_size] == b[best_j + best_size] {
        best_size += 1;
    }
    (best_i, best_j, best_size)
}

/// `difflib.get_close_matches(word, possibilities, n=1, cutoff)`: the best
/// match, if any reaches the cutoff. A tie goes to the string that sorts last.
pub fn closest<'a>(word: &str, possibilities: &[&'a str], cutoff: f64) -> Option<&'a str> {
    let mut best: Option<(f64, &'a str)> = None;
    for &candidate in possibilities {
        let score = ratio(candidate, word);
        if score < cutoff {
            continue;
        }
        let better = match best {
            None => true,
            Some((top, name)) => score > top || (score == top && candidate > name),
        };
        if better {
            best = Some((score, candidate));
        }
    }
    best.map(|(_, name)| name)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ratio_matches_pythons() {
        // Values printed by Python: difflib.SequenceMatcher(None, a, b).ratio()
        assert_eq!(ratio("", ""), 1.0);
        assert_eq!(ratio("abcd", "bcde"), 0.75);
        assert!((ratio("calculator", "calculater") - 0.9).abs() < 1e-12);
        assert_eq!(ratio("abc", "xyz"), 0.0);
        assert_eq!(ratio("notepad", "wordpad"), 0.5714285714285714);
        assert_eq!(ratio("visual studio code", "visual studio"), 0.8387096774193549);
        assert_eq!(ratio("file explorer", "explorer"), 0.7619047619047619);
    }

    #[test]
    fn closest_needs_the_cutoff() {
        assert_eq!(closest("calculater", &["notepad", "calculator"], 0.78), Some("calculator"));
        assert_eq!(closest("photoshop", &["notepad", "calculator"], 0.78), None);
    }
}
