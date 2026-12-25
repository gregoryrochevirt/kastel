//! Nettoyage (marquage / balayage des blocs non référencés) et contrôle de cohérence du dépôt.

use std::collections::HashSet;
use std::fs;
use std::time::{Duration, SystemTime};

use anyhow::Result;
use serde::Serialize;

use crate::crypto::ZERO_ID;
use crate::repo::Repo;
use crate::util::Progress;

#[derive(Serialize, Default, Debug)]
pub struct GcStats {
    pub dry_run: bool,
    pub points: u64,
    pub uncommitted_points: Vec<String>,
    pub chunks_referenced: u64,
    pub chunks_total: u64,
    pub chunks_removed: u64,
    pub bytes_removed: u64,
    pub temp_files_removed: u64,
}

/// Identifiants référencés par tous les index présents (points validés ou en cours d'écriture).
fn referenced(repo: &Repo, st: &mut GcStats) -> Result<HashSet<[u8; 32]>> {
    let mut refs = HashSet::new();
    for vm in repo.vms()? {
        for p in repo.point_dirs(&vm)? {
            if repo.is_committed(&vm, &p) {
                st.points += 1;
            } else {
                st.uncommitted_points.push(format!("{vm}/{p}"));
            }
            for k in repo.disk_keys(&vm, &p)? {
                for id in repo.get_index(&vm, &p, k)?.ids {
                    if id != ZERO_ID {
                        refs.insert(id);
                    }
                }
            }
        }
    }
    Ok(refs)
}

pub fn gc(repo: &Repo, dry_run: bool) -> Result<GcStats> {
    let _lock = repo.lock(true, "gc")?;
    let mut st = GcStats { dry_run, ..Default::default() };
    let refs = referenced(repo, &mut st)?;
    st.chunks_referenced = refs.len() as u64;
    let old = SystemTime::now() - Duration::from_secs(24 * 3600);
    let mut removed = (0u64, 0u64);
    let mut total = 0u64;
    repo.walk_chunks(|id, path, len| {
        total += 1;
        if !refs.contains(&id) {
            removed.0 += 1;
            removed.1 += len;
            if !dry_run {
                fs::remove_file(path)?;
            }
        }
        Ok(())
    })?;
    st.chunks_total = total;
    st.chunks_removed = removed.0;
    st.bytes_removed = removed.1;
    // fichiers temporaires d'écritures interrompues (plus d'un jour)
    let mut stack = vec![repo.root.join("chunks"), repo.root.join("points")];
    while let Some(d) = stack.pop() {
        let Ok(rd) = fs::read_dir(&d) else { continue };
        for e in rd.flatten() {
            let p = e.path();
            let Ok(ft) = e.file_type() else { continue };
            if ft.is_dir() {
                stack.push(p);
            } else if e.file_name().to_string_lossy().starts_with(".tmp-")
                && e.metadata().and_then(|m| m.modified()).map(|t| t < old).unwrap_or(false)
            {
                st.temp_files_removed += 1;
                if !dry_run {
                    let _ = fs::remove_file(&p);
                }
            }
        }
    }
    Ok(st)
}

#[derive(Serialize, Default, Debug)]
pub struct CheckStats {
    pub ok: bool,
    pub read_data: bool,
    pub points: u64,
    pub disks: u64,
    pub chunks_referenced: u64,
    pub chunks_checked: u64,
    pub missing: Vec<String>,
    pub corrupt: Vec<String>,
    pub bad_objects: Vec<String>,
}

pub fn check(repo: &Repo, read_data: bool, quiet: bool) -> Result<CheckStats> {
    let _lock = repo.lock(false, "check")?;
    let mut st = CheckStats { read_data, ..Default::default() };
    let mut refs: HashSet<[u8; 32]> = HashSet::new();
    let mut lens: std::collections::HashMap<[u8; 32], usize> = std::collections::HashMap::new();
    for vm in repo.vms()? {
        for p in repo.committed_points(&vm)? {
            st.points += 1;
            if let Err(e) = repo.manifest(&vm, &p) {
                st.bad_objects.push(format!("{vm}/{p}/manifest : {e:#}"));
            }
            for k in repo.disk_keys(&vm, &p)? {
                st.disks += 1;
                match repo.get_index(&vm, &p, k) {
                    Ok(idx) => {
                        for (i, id) in idx.ids.iter().enumerate() {
                            if *id != ZERO_ID && refs.insert(*id) {
                                lens.insert(*id, idx.chunk_len(i));
                            }
                        }
                    }
                    Err(e) => st.bad_objects.push(format!("{vm}/{p}/disk-{k} : {e:#}")),
                }
            }
            for b in repo.blob_names(&vm, &p)? {
                if let Err(e) = repo.get_object(&Repo::blob_rel(&vm, &p, &b)) {
                    st.bad_objects.push(format!("{vm}/{p}/blob-{b} : {e:#}"));
                }
            }
        }
    }
    st.chunks_referenced = refs.len() as u64;
    let prog = Progress::new(refs.len() as u64, quiet);
    for id in &refs {
        let p = repo.chunk_path(id);
        if !p.exists() {
            st.missing.push(hex::encode(id));
        } else if read_data {
            match fs::read(&p).map_err(anyhow::Error::from).and_then(|s| repo.keys.open_chunk(id, &s)) {
                Ok(d) if d.len() == lens[id] && repo.keys.chunk_id(&d) == *id => {}
                Ok(_) => st.corrupt.push(format!("{} : contenu différent de son identifiant", hex::encode(id))),
                Err(e) => st.corrupt.push(format!("{} : {e:#}", hex::encode(id))),
            }
        }
        st.chunks_checked += 1;
        prog.add(1);
    }
    prog.finish();
    st.missing.sort();
    st.ok = st.missing.is_empty() && st.corrupt.is_empty() && st.bad_objects.is_empty();
    Ok(st)
}
