//! Sauvegarde d'un disque : lecture des zones changées par blocs alignés, déduplication, index complet.

use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Instant;

use anyhow::{bail, Context, Result};
use serde::Serialize;

use crate::crypto::ZERO_ID;
use crate::http::HttpOpts;
use crate::index::{chunk_count, DiskIndex};
use crate::repo::{check_name, Repo};
use crate::source;
use crate::util::{parallel_ordered, Progress};

pub struct BackupArgs {
    pub vm: String,
    pub point: String,
    pub disk_key: u32,
    pub capacity: u64,
    pub source: String,
    pub http: HttpOpts,
    /// Zones [offset, longueur] : changées (avec parent) ou allouées (sans parent). None = tout le disque.
    pub areas: Option<Vec<(u64, u64)>>,
    pub parent: Option<String>,
    pub threads: usize,
    pub quiet: bool,
}

#[derive(Serialize, Debug, Default)]
pub struct BackupStats {
    pub vm: String,
    pub point: String,
    pub disk_key: u32,
    pub capacity: u64,
    pub parent: Option<String>,
    pub bytes_read: u64,
    pub chunks_total: u64,
    pub chunks_read: u64,
    pub chunks_new: u64,
    pub chunks_reused: u64,
    pub chunks_zero: u64,
    pub bytes_stored: u64,
    pub seconds: f64,
}

/// Indices des blocs touchés par les zones (triés, sans doublon).
pub fn touched_chunks(areas: &[(u64, u64)], capacity: u64, cs: u32) -> Result<Vec<usize>> {
    let n = chunk_count(capacity, cs) as usize;
    let mut mark = vec![false; n];
    for &(off, len) in areas {
        if len == 0 {
            continue;
        }
        if off >= capacity {
            bail!("zone hors du disque : {off}+{len} (capacité {capacity})");
        }
        let end = (off.saturating_add(len)).min(capacity);
        let a = (off / cs as u64) as usize;
        let b = ((end - 1) / cs as u64) as usize;
        mark[a..=b].iter_mut().for_each(|m| *m = true);
    }
    Ok(mark.iter().enumerate().filter(|(_, m)| **m).map(|(i, _)| i).collect())
}

pub fn parse_areas(json: &[u8]) -> Result<Vec<(u64, u64)>> {
    let v: Vec<(u64, u64)> = serde_json::from_slice(json).context("fichier de zones : JSON [[offset, longueur], …] attendu")?;
    Ok(v)
}

pub fn backup_disk(repo: &Repo, a: &BackupArgs) -> Result<BackupStats> {
    check_name("vm", &a.vm)?;
    check_name("point", &a.point)?;
    if a.capacity == 0 {
        bail!("capacité nulle");
    }
    let _lock = repo.lock(false, &format!("backup {}/{} disque {}", a.vm, a.point, a.disk_key))?;
    if repo.is_committed(&a.vm, &a.point) {
        bail!("le point {}/{} est déjà validé", a.vm, a.point);
    }
    let cs = repo.chunk_size();
    let t0 = Instant::now();
    let mut idx = match &a.parent {
        Some(p) => {
            check_name("point", p)?;
            if !repo.is_committed(&a.vm, p) {
                bail!("point parent {}/{p} inexistant ou non validé", a.vm);
            }
            let pi = repo
                .get_index(&a.vm, p, a.disk_key)
                .with_context(|| format!("index du disque {} du point parent {p}", a.disk_key))?;
            if pi.capacity != a.capacity || pi.chunk_size != cs {
                bail!(
                    "capacité du disque différente du point parent ({} au lieu de {}) : sauvegarde complète requise",
                    a.capacity,
                    pi.capacity
                );
            }
            pi
        }
        None => DiskIndex::zeroed(a.capacity, cs),
    };
    let touched = match &a.areas {
        Some(z) => touched_chunks(z, a.capacity, cs)?,
        None => (0..idx.ids.len()).collect(),
    };
    let total_bytes: u64 = touched.iter().map(|&i| idx.chunk_len(i) as u64).sum();
    let prog = Progress::new(total_bytes, a.quiet);
    let read = AtomicU64::new(0);
    let new = AtomicU64::new(0);
    let stored = AtomicU64::new(0);
    // une source (connexion) par fil
    let sources: Vec<std::sync::Mutex<Box<dyn source::Source>>> = (0..a.threads.max(1).min(touched.len().max(1)))
        .map(|_| source::open(&a.source, &a.http).map(std::sync::Mutex::new))
        .collect::<Result<_>>()?;
    let next_src = AtomicU64::new(0);
    // identifiants déjà écrits pendant cette sauvegarde (deux fils ne réécrivent pas le même bloc)
    let seen: std::sync::Mutex<std::collections::HashSet<[u8; 32]>> = Default::default();
    let idx_ro = idx.clone();
    thread_local! {
        static SLOT: std::cell::Cell<usize> = const { std::cell::Cell::new(usize::MAX) };
    }
    let mut new_ids: Vec<(usize, [u8; 32])> = Vec::with_capacity(touched.len());
    parallel_ordered(
        touched.len(),
        sources.len(),
        sources.len() * 4,
        |k| {
            let i = touched[k];
            let slot = SLOT.with(|s| {
                if s.get() == usize::MAX {
                    s.set(next_src.fetch_add(1, Ordering::Relaxed) as usize % sources.len());
                }
                s.get()
            });
            let len = idx_ro.chunk_len(i);
            let mut buf = vec![0u8; len];
            sources[slot]
                .lock()
                .unwrap()
                .read_at(i as u64 * cs as u64, &mut buf)
                .with_context(|| format!("lecture du bloc {i}"))?;
            read.fetch_add(len as u64, Ordering::Relaxed);
            let id = repo.keys.chunk_id(&buf);
            let first = id != ZERO_ID && seen.lock().unwrap().insert(id);
            let w = if first { repo.put_chunk(&id, &buf)? } else { 0 };
            if w > 0 {
                new.fetch_add(1, Ordering::Relaxed);
                stored.fetch_add(w, Ordering::Relaxed);
            }
            prog.add(len as u64);
            Ok(id)
        },
        |k, id| {
            new_ids.push((touched[k], id));
            Ok(())
        },
    )?;
    for (i, id) in new_ids {
        idx.ids[i] = id;
    }
    prog.finish();
    repo.put_index(&a.vm, &a.point, a.disk_key, &idx)?;
    let zero = idx.ids.iter().filter(|i| **i == ZERO_ID).count() as u64;
    let n_new = new.load(Ordering::Relaxed);
    Ok(BackupStats {
        vm: a.vm.clone(),
        point: a.point.clone(),
        disk_key: a.disk_key,
        capacity: a.capacity,
        parent: a.parent.clone(),
        bytes_read: read.load(Ordering::Relaxed),
        chunks_total: idx.ids.len() as u64,
        chunks_read: touched.len() as u64,
        chunks_new: n_new,
        chunks_reused: (idx.ids.len() as u64 - zero).saturating_sub(n_new),
        chunks_zero: zero,
        bytes_stored: stored.load(Ordering::Relaxed),
        seconds: (t0.elapsed().as_secs_f64() * 1000.0).round() / 1000.0,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn touched() {
        let cs = 1 << 16;
        let cap = 10 * cs as u64 + 100;
        assert_eq!(touched_chunks(&[(0, 1)], cap, cs).unwrap(), vec![0]);
        assert_eq!(touched_chunks(&[(65535, 2)], cap, cs).unwrap(), vec![0, 1]);
        assert_eq!(touched_chunks(&[(3 * 65536, 65536), (3 * 65536 + 5, 10)], cap, cs).unwrap(), vec![3]);
        assert_eq!(touched_chunks(&[(10 * 65536, 1 << 30)], cap, cs).unwrap(), vec![10]);
        assert!(touched_chunks(&[(cap, 1)], cap, cs).is_err());
        assert!(touched_chunks(&[(5, 0)], cap, cs).unwrap().is_empty());
    }
}
