//! Progression (lignes JSON sur la sortie d'erreur) et traitement parallèle ordonné.

use std::io::Write;
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering};
use std::sync::{Condvar, Mutex};
use std::time::{Duration, Instant};

use anyhow::{anyhow, Result};

pub struct Progress {
    total: u64,
    done: AtomicU64,
    last: Mutex<Instant>,
    quiet: bool,
}

impl Progress {
    pub fn new(total: u64, quiet: bool) -> Progress {
        Progress { total, done: AtomicU64::new(0), last: Mutex::new(Instant::now() - Duration::from_secs(10)), quiet }
    }

    pub fn add(&self, n: u64) {
        let d = self.done.fetch_add(n, Ordering::Relaxed) + n;
        let mut l = self.last.lock().unwrap();
        if l.elapsed() >= Duration::from_millis(500) {
            *l = Instant::now();
            self.emit(d);
        }
    }

    pub fn finish(&self) {
        self.emit(self.done.load(Ordering::Relaxed).max(self.total));
    }

    fn emit(&self, d: u64) {
        if self.quiet {
            return;
        }
        let p = if self.total == 0 { 1.0 } else { (d as f64 / self.total as f64).min(1.0) };
        let mut e = std::io::stderr().lock();
        let _ = writeln!(e, "{{\"progress\":{p:.4},\"bytes\":{d}}}");
    }
}

/// Applique `f` à 0..count sur `threads` fils, et livre les résultats à `sink` dans l'ordre, avec au plus
/// `window` résultats en avance. La première erreur arrête tout.
pub fn parallel_ordered<T: Send>(
    count: usize,
    threads: usize,
    window: usize,
    f: impl Fn(usize) -> Result<T> + Sync,
    mut sink: impl FnMut(usize, T) -> Result<()>,
) -> Result<()> {
    let threads = threads.max(1).min(count.max(1));
    let window = window.max(threads);
    let next = AtomicUsize::new(0);
    let abort = AtomicBool::new(false);
    let state: Mutex<(usize, std::collections::BTreeMap<usize, Result<T>>)> =
        Mutex::new((0, std::collections::BTreeMap::new()));
    let cv = Condvar::new();
    std::thread::scope(|s| -> Result<()> {
        for _ in 0..threads {
            s.spawn(|| loop {
                if abort.load(Ordering::Relaxed) {
                    return;
                }
                let i = next.fetch_add(1, Ordering::Relaxed);
                if i >= count {
                    return;
                }
                {
                    let mut st = state.lock().unwrap();
                    while i >= st.0 + window && !abort.load(Ordering::Relaxed) {
                        st = cv.wait(st).unwrap();
                    }
                }
                if abort.load(Ordering::Relaxed) {
                    return;
                }
                let r = f(i);
                let failed = r.is_err();
                state.lock().unwrap().1.insert(i, r);
                cv.notify_all();
                if failed {
                    abort.store(true, Ordering::Relaxed);
                    return;
                }
            });
        }
        let mut res = Ok(());
        for want in 0..count {
            let item = {
                let mut st = state.lock().unwrap();
                loop {
                    if let Some(r) = st.1.remove(&want) {
                        break Some(r);
                    }
                    if abort.load(Ordering::Relaxed) && st.1.values().any(|r| r.is_err()) {
                        let k = *st.1.iter().find(|(_, r)| r.is_err()).unwrap().0;
                        break st.1.remove(&k);
                    }
                    st = cv.wait(st).unwrap();
                }
            };
            match item {
                Some(Ok(v)) => {
                    if let Err(e) = sink(want, v) {
                        res = Err(e);
                    }
                }
                Some(Err(e)) => res = Err(e),
                None => res = Err(anyhow!("traitement interrompu")),
            }
            {
                let mut st = state.lock().unwrap();
                st.0 = want + 1;
            }
            cv.notify_all();
            if res.is_err() {
                abort.store(true, Ordering::Relaxed);
                cv.notify_all();
                break;
            }
        }
        res
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ordered() {
        let mut got = Vec::new();
        parallel_ordered(100, 4, 8, |i| Ok(i * 2), |i, v| {
            assert_eq!(v, i * 2);
            got.push(i);
            Ok(())
        })
        .unwrap();
        assert_eq!(got, (0..100).collect::<Vec<_>>());
    }

    #[test]
    fn error_stops() {
        let r = parallel_ordered(1000, 4, 8, |i| if i == 37 { Err(anyhow!("x")) } else { Ok(i) }, |_, _| Ok(()));
        assert!(r.is_err());
        let r = parallel_ordered(50, 3, 4, Ok, |i, _| if i == 10 { Err(anyhow!("puits")) } else { Ok(()) });
        assert!(r.is_err());
    }
}
