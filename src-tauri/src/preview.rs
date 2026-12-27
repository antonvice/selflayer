use std::time::{Duration, Instant};

/// One draft at a time: start early, then pace snapshots behind actual decoding.
pub struct Cadence {
    next: Instant,
    busy: bool,
}
impl Cadence {
    pub fn new(ready: Instant) -> Self {
        Self {
            next: ready + Duration::from_secs(1),
            busy: false,
        }
    }
    pub fn poll(&mut self, now: Instant) -> bool {
        if self.busy || now < self.next {
            return false;
        }
        self.busy = true;
        self.next = now + Duration::from_millis(1500);
        true
    }
    pub fn complete(&mut self) {
        self.busy = false;
    }
    pub fn retry_short_audio(&mut self, now: Instant) {
        self.busy = false;
        self.next = now + Duration::from_millis(200);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn first_words_are_requested_early_and_later_drafts_stay_paced() {
        let ready = Instant::now();
        let mut cadence = Cadence::new(ready);
        let mut requests = Vec::new();
        for ms in (0..=4500).step_by(50) {
            if cadence.poll(ready + Duration::from_millis(ms)) {
                requests.push(ms);
                cadence.complete();
            }
        }
        assert_eq!(requests, [1000, 2500, 4000]);
    }
    #[test]
    fn a_slow_decoder_cannot_accumulate_preview_requests() {
        let ready = Instant::now();
        let mut cadence = Cadence::new(ready);
        assert!(cadence.poll(ready + Duration::from_secs(1)));
        for ms in (1050..=10000).step_by(50) {
            assert!(!cadence.poll(ready + Duration::from_millis(ms)));
        }
        cadence.complete();
        assert!(cadence.poll(ready + Duration::from_secs(10)));
        assert!(!cadence.poll(ready + Duration::from_secs(10)));
    }
    #[test]
    fn a_short_first_buffer_retries_without_another_full_interval() {
        let ready = Instant::now();
        let mut cadence = Cadence::new(ready);
        assert!(cadence.poll(ready + Duration::from_secs(1)));
        cadence.retry_short_audio(ready + Duration::from_millis(1050));
        assert!(!cadence.poll(ready + Duration::from_millis(1200)));
        assert!(cadence.poll(ready + Duration::from_millis(1250)));
    }
}
