use serde::Deserialize;
use std::sync::Mutex;

#[derive(Clone, Copy, Debug, Deserialize)]
pub struct HitRect {
    pub x: f64,
    pub y: f64,
    pub width: f64,
    pub height: f64,
}
impl HitRect {
    pub fn valid(&self) -> bool {
        [self.x, self.y, self.width, self.height]
            .iter()
            .all(|n| n.is_finite())
            && self.width > 0.0
            && self.height > 0.0
            && self.width <= 16_384.0
            && self.height <= 16_384.0
    }
    fn contains(&self, x: f64, y: f64) -> bool {
        x >= self.x && y >= self.y && x < self.x + self.width && y < self.y + self.height
    }
}
#[derive(Default)]
pub struct InputRegions {
    pub companion: Mutex<Vec<HitRect>>,
    pub controls: Mutex<Vec<HitRect>>,
    pub hud_controls: Mutex<Vec<HitRect>>,
}

pub fn interactive(
    regions: &[HitRect],
    x: f64,
    y: f64,
    width: f64,
    height: f64,
    resize: bool,
) -> bool {
    if x < 0.0 || y < 0.0 || x >= width || y >= height {
        return false;
    }
    // The native resize border is a control too.
    (resize && (x < 4.0 || y < 4.0 || x >= width - 4.0 || y >= height - 4.0))
        || regions.iter().any(|region| region.contains(x, y))
}

pub fn hud_height(requested: f64, phase: &str) -> Result<f64, &'static str> {
    if !requested.is_finite() || !(64.0..=260.0).contains(&requested) {
        return Err("Invalid transcript card size");
    }
    Ok(
        if matches!(
            phase,
            "transcribing" | "cleaning" | "deciding" | "delivering" | "success"
        ) {
            requested
        } else {
            64.0
        },
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn answer_body_passes_through_but_controls_and_resize_edges_work() {
        let regions = [
            HitRect {
                x: 15.0,
                y: 410.0,
                width: 760.0,
                height: 35.0,
            },
            HitRect {
                x: 805.0,
                y: 5.0,
                width: 25.0,
                height: 25.0,
            },
        ];
        assert!(!interactive(&regions, 400.0, 200.0, 840.0, 480.0, true));
        assert!(interactive(&regions, 200.0, 425.0, 840.0, 480.0, true));
        assert!(interactive(&regions, 815.0, 15.0, 840.0, 480.0, true));
        assert!(interactive(&regions, 839.0, 200.0, 840.0, 480.0, true));
        assert!(!interactive(&regions, 900.0, 200.0, 840.0, 480.0, true));
        assert!(!HitRect {
            x: f64::NAN,
            ..regions[0]
        }
        .valid());
    }
    #[test]
    fn transcript_card_accepts_only_its_scrollbar_and_resets_on_recording_or_cancel() {
        let regions = [HitRect {
            x: 266.0,
            y: 15.0,
            width: 12.0,
            height: 226.0,
        }];
        assert!(interactive(&regions, 270.0, 100.0, 300.0, 260.0, false));
        assert!(!interactive(&regions, 150.0, 100.0, 300.0, 260.0, false));
        assert!(!interactive(&regions, 1.0, 100.0, 300.0, 260.0, false));
        assert!(!interactive(&[], 270.0, 100.0, 300.0, 260.0, false));
        for phase in ["arming", "recording", "idle", "error"] {
            assert_eq!(hud_height(260.0, phase), Ok(64.0));
        }
        assert_eq!(hud_height(180.0, "delivering"), Ok(180.0));
        for height in [f64::NAN, 63.0, 261.0] {
            assert!(hud_height(height, "transcribing").is_err());
        }
    }
}
