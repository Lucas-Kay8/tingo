//! Align natural breaks in a decoded turn without changing its words. If
//! formatting or model output makes the alignment ambiguous, keep it whole.
use super::{is_cjk, tidy_cjk_spaces, SR};

pub(super) fn decoded(
    raw: &str,
    tokens: &[String],
    times: Option<&[f32]>,
    samples: usize,
) -> (String, Vec<(u64, usize)>) {
    let text = tidy_cjk_spaces(raw);
    let points = times
        .filter(|t| samples >= 5 * SR && t.len() == tokens.len())
        .and_then(|t| align(&text, tokens, t))
        .unwrap_or_default();
    (text, points)
}

fn align(text: &str, tokens: &[String], times: &[f32]) -> Option<Vec<(u64, usize)>> {
    let mut letters = text.char_indices().filter(|(_, c)| c.is_alphanumeric());
    let mut prior = None::<(usize, char, u64)>;
    let mut last = 0.0;
    let mut points = Vec::new();
    for (token, &time) in tokens.iter().zip(times) {
        if !time.is_finite() || time < last || time > 120. {
            return None;
        }
        last = time;
        let ms = (time * 1000.).round() as u64;
        for (index, ch) in token.chars().filter(|c| c.is_alphanumeric()).enumerate() {
            let (byte, emitted) = letters.next()?;
            if !ch.eq_ignore_ascii_case(&emitted) {
                return None;
            }
            if let Some((end, prev, t)) = prior.filter(|_| index == 0) {
                let between = &text[end..byte];
                let punct = between.chars().any(|p| "。？！；，.?!;,".contains(p));
                let word_start = !between.is_empty() || is_cjk(prev) || is_cjk(ch);
                let number = prev.is_ascii_digit() && ch.is_ascii_digit();
                if !number && word_start && (punct || ms - t >= 480) {
                    points.push(((t + ms) / 2, byte));
                }
            }
            prior = Some((byte + emitted.len_utf8(), emitted, ms));
        }
    }
    letters.next().is_none().then_some(points)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn punctuation_stays_on_the_left_and_word_pieces_stay_together() {
        let tokens = [" 先", " 看", " 。", " Test", "ing", " 2", ".", "5"].map(String::from);
        let times = [0.4, 2.0, 2.1, 2.8, 3.6, 3.9, 4.1, 4.6];
        let (text, breaks) = decoded("先看。 Testing 2.5", &tokens, Some(&times), 6 * SR);
        assert_eq!(text, "先看。Testing 2.5.");
        assert_eq!(breaks, [(1200, 3), (2400, 9)]);
        assert_eq!(&text[breaks[1].1..], "Testing 2.5.");
    }

    #[test]
    fn alignment_fails_closed_but_recognition_text_survives() {
        let tokens = [" 你", " 好"].map(String::from);
        for times in [
            None,
            Some(&[1.][..]),
            Some(&[2., 1.]),
            Some(&[1., f32::NAN]),
        ] {
            assert_eq!(
                decoded("你好", &tokens, times, 7 * SR),
                ("你好。".into(), vec![])
            );
        }
        for word in ["你", "你好呀", "你们"] {
            assert!(decoded(word, &tokens, Some(&[1., 3.]), 7 * SR).1.is_empty());
        }
        assert!(decoded("你好", &tokens, Some(&[1., 3.]), SR).1.is_empty());
    }
}
