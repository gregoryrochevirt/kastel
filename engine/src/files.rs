//! Sauvegarde et restauration d'une arborescence de fichiers (partage NFS ou SMB monté en lecture seule).
//!
//! Format, compatible avec le reste du dépôt :
//! - les données de chaque fichier sont découpées en blocs de la taille du dépôt, **alignés sur le début du
//!   fichier** (le dernier bloc d'un fichier est complété par des zéros) : un fichier inchangé redonne les mêmes
//!   blocs, donc la déduplication et l'incrémental permanent fonctionnent comme pour un disque ;
//! - la liste ordonnée des blocs de tous les fichiers forme l'index `disk-0.kidx` du point (même encodage qu'un
//!   disque : `check`, `gc`, l'oubli de point et la rétention ne changent pas) ;
//! - l'arborescence (chemin, type, droits, propriétaire, horodatages en ns, attributs étendus — ACL POSIX, ACL
//!   NFSv4, descripteur de sécurité NTFS/SMB `system.cifs_ntsd` —, cible des liens, premier bloc et nombre de blocs)
//!   est l'objet chiffré `tree.jsonl.zst` du point (JSON, une entrée par ligne, compressé zstd).
//!
//! Incrémental : une entrée de même chemin, même taille, même date de modification et même date de changement que
//! dans le point parent reprend ses blocs sans relire le fichier.

use std::collections::HashMap;
use std::ffi::{CString, OsStr, OsString};
use std::fs::{self, File};
use std::io::Write;
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::os::unix::fs::{FileExt, MetadataExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Instant;

use anyhow::{bail, Context, Result};
use base64::Engine;
use serde::{Deserialize, Serialize};

use crate::crypto::ZERO_ID;
use crate::index::DiskIndex;
use crate::repo::{check_name, Repo};
use crate::util::{parallel_ordered, Progress};

pub const TREE_BLOB: &str = "tree.jsonl.zst";
const B64: base64::engine::GeneralPurpose = base64::engine::general_purpose::STANDARD;

/// Attributs étendus lus explicitement en plus de ceux que liste le noyau : le client CIFS ne liste pas le
/// descripteur de sécurité, il faut le demander par son nom.
pub const XATTR_EXTRA: &[&str] = &["system.cifs_ntsd", "system.nfs4_acl"];

#[derive(Serialize, Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Entry {
    /// Chemin relatif à la racine (« / » séparateur, vide = racine), UTF-8 ; sinon `pb` en base64
    pub p: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pb: Option<String>,
    /// f fichier, d dossier, l lien symbolique
    pub k: char,
    pub mode: u32,
    pub uid: u32,
    pub gid: u32,
    #[serde(default)]
    pub size: u64,
    /// horodatages en nanosecondes depuis l'époque
    pub mtime: i64,
    #[serde(default)]
    pub ctime: i64,
    #[serde(default)]
    pub atime: i64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub link: Option<String>,
    /// attributs étendus : nom → valeur en base64
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub x: Vec<(String, String)>,
    /// premier bloc dans l'index et nombre de blocs (fichiers)
    #[serde(default)]
    pub c: u64,
    #[serde(default)]
    pub n: u64,
}

impl Entry {
    pub fn path_bytes(&self) -> Vec<u8> {
        match &self.pb {
            Some(b) => B64.decode(b).unwrap_or_else(|_| self.p.as_bytes().to_vec()),
            None => self.p.as_bytes().to_vec(),
        }
    }
}

#[derive(Serialize, Debug, Default)]
pub struct FilesStats {
    pub vm: String,
    pub point: String,
    pub parent: Option<String>,
    pub files: u64,
    pub dirs: u64,
    pub links: u64,
    pub skipped: u64,
    pub excluded: u64,
    pub bytes_total: u64,
    pub files_read: u64,
    pub files_reused: u64,
    pub bytes_read: u64,
    pub chunks_total: u64,
    pub chunks_new: u64,
    pub bytes_stored: u64,
    pub changed_during_read: Vec<String>,
    pub errors: Vec<String>,
    pub seconds: f64,
}

pub struct FilesBackupArgs {
    pub vm: String,
    pub point: String,
    pub source: PathBuf,
    pub parent: Option<String>,
    pub include: Vec<String>,
    pub exclude: Vec<String>,
    pub xattrs: bool,
    pub threads: usize,
    pub quiet: bool,
}

// ---------------------------------------------------------------------------------------------- motifs
/// Motif de type glob sur le chemin relatif : `*` (sans « / »), `**` (n'importe quoi), `?`. Un motif sans « / »
/// s'applique au nom de chaque élément (ex. `*.tmp`, `~$*`) ; avec « / », au chemin complet depuis la racine.
pub fn glob_match(pat: &str, path: &str) -> bool {
    fn m(p: &[u8], s: &[u8]) -> bool {
        if p.is_empty() {
            return s.is_empty();
        }
        if p.starts_with(b"**") {
            let rest = p[2..].strip_prefix(b"/").unwrap_or(&p[2..]);
            return (0..=s.len()).any(|i| m(rest, &s[i..])) || m(&p[2..], s);
        }
        match p[0] {
            b'*' => (0..=s.len()).take_while(|&i| i == 0 || s[i - 1] != b'/').any(|i| m(&p[1..], &s[i..])),
            b'?' => !s.is_empty() && s[0] != b'/' && m(&p[1..], &s[1..]),
            c => !s.is_empty() && s[0] == c && m(&p[1..], &s[1..]),
        }
    }
    let pat = pat.trim_start_matches('/');
    if pat.contains('/') {
        m(pat.as_bytes(), path.as_bytes())
    } else {
        let name = path.rsplit('/').next().unwrap_or(path);
        m(pat.as_bytes(), name.as_bytes())
    }
}

fn excluded(rel: &str, a: &FilesBackupArgs) -> bool {
    a.exclude.iter().any(|p| glob_match(p, rel))
}

/// Inclusion : vide = tout ; sinon le chemin doit être sous un motif inclus, ou en être un ancêtre (dossier à
/// parcourir pour l'atteindre).
fn included(rel: &str, is_dir: bool, a: &FilesBackupArgs) -> bool {
    if a.include.is_empty() || rel.is_empty() {
        return true;
    }
    a.include.iter().any(|i| {
        let i = i.trim_matches('/');
        rel == i || rel.starts_with(&format!("{i}/")) || glob_match(i, rel) || (is_dir && i.starts_with(&format!("{rel}/")))
    })
}

// ---------------------------------------------------------------------------------------------- attributs étendus
fn cpath(p: &Path) -> Result<CString> {
    Ok(CString::new(p.as_os_str().as_bytes())?)
}

pub fn read_xattrs(p: &Path) -> Vec<(String, String)> {
    let mut out = Vec::new();
    let Ok(c) = cpath(p) else { return out };
    let mut names: Vec<String> = Vec::new();
    unsafe {
        let n = libc::llistxattr(c.as_ptr(), std::ptr::null_mut(), 0);
        if n > 0 {
            let mut buf = vec![0u8; n as usize];
            let n = libc::llistxattr(c.as_ptr(), buf.as_mut_ptr() as *mut libc::c_char, buf.len());
            if n > 0 {
                for nm in buf[..n as usize].split(|b| *b == 0).filter(|s| !s.is_empty()) {
                    names.push(String::from_utf8_lossy(nm).into_owned());
                }
            }
        }
    }
    for e in XATTR_EXTRA {
        if !names.iter().any(|n| n == e) {
            names.push(e.to_string());
        }
    }
    for nm in names {
        let Ok(cn) = CString::new(nm.clone()) else { continue };
        unsafe {
            let n = libc::lgetxattr(c.as_ptr(), cn.as_ptr(), std::ptr::null_mut(), 0);
            if n < 0 {
                continue;
            }
            let mut buf = vec![0u8; n as usize + 64];
            let n = libc::lgetxattr(c.as_ptr(), cn.as_ptr(), buf.as_mut_ptr() as *mut libc::c_void, buf.len());
            if n >= 0 {
                out.push((nm, B64.encode(&buf[..n as usize])));
            }
        }
    }
    out
}

/// Descripteur NTFS (`system.cifs_ntsd`, auto-relatif : révision, Sbz1, contrôle sur 16 bits) : le serveur SMB
/// efface l'indicateur « DACL héritée automatiquement » (SE_DACL_AUTO_INHERITED, 0x0400) à l'écriture si la
/// demande SE_DACL_AUTO_INHERIT_REQ (0x0100) ne l'accompagne pas ; idem pour la SACL (0x0800 / 0x0200).
pub fn ntsd_pour_ecriture(mut v: Vec<u8>) -> Vec<u8> {
    if v.len() >= 4 {
        let mut c = u16::from_le_bytes([v[2], v[3]]);
        if c & 0x0400 != 0 {
            c |= 0x0100;
        }
        if c & 0x0800 != 0 {
            c |= 0x0200;
        }
        v[2..4].copy_from_slice(&c.to_le_bytes());
    }
    v
}

fn write_xattr(p: &Path, name: &str, b64: &str) -> Result<()> {
    let mut v = B64.decode(b64)?;
    if name == "system.cifs_ntsd" {
        v = ntsd_pour_ecriture(v);
    }
    let c = cpath(p)?;
    let cn = CString::new(name)?;
    let r = unsafe { libc::lsetxattr(c.as_ptr(), cn.as_ptr(), v.as_ptr() as *const libc::c_void, v.len(), 0) };
    if r != 0 {
        bail!("{} : {}", name, std::io::Error::last_os_error());
    }
    Ok(())
}

// ---------------------------------------------------------------------------------------------- parcours
fn rel_string(rel: &Path) -> (String, Option<String>) {
    let b = rel.as_os_str().as_bytes();
    match std::str::from_utf8(b) {
        Ok(s) => (s.to_string(), None),
        Err(_) => (String::from_utf8_lossy(b).into_owned(), Some(B64.encode(b))),
    }
}

fn ns(sec: i64, nsec: i64) -> i64 {
    sec.saturating_mul(1_000_000_000).saturating_add(nsec)
}

/// Parcours en profondeur, ordre alphabétique (octets) : arborescence reproductible d'un point à l'autre. Ne suit
/// pas les liens symboliques et ne traverse pas d'autre système de fichiers (les dossiers de snapshots des NAS,
/// `.zfs`, `#snapshot`, `@Recently-Snapshot`, `~snapshot`, sont exclus par défaut côté contrôleur).
fn walk(a: &FilesBackupArgs, st: &mut FilesStats) -> Result<Vec<Entry>> {
    let root = &a.source;
    let rmeta = fs::symlink_metadata(root).with_context(|| format!("racine {}", root.display()))?;
    if !rmeta.is_dir() {
        bail!("{} n'est pas un dossier", root.display());
    }
    let dev = rmeta.dev();
    let mut out = Vec::new();
    let mut stack: Vec<PathBuf> = vec![PathBuf::new()];
    while let Some(rel) = stack.pop() {
        let full = root.join(&rel);
        let md = match fs::symlink_metadata(&full) {
            Ok(m) => m,
            Err(e) => {
                st.errors.push(format!("{} : {e}", full.display()));
                st.skipped += 1;
                continue;
            }
        };
        let (p, pb) = rel_string(&rel);
        let ft = md.file_type();
        let k = if ft.is_dir() {
            'd'
        } else if ft.is_file() {
            'f'
        } else if ft.is_symlink() {
            'l'
        } else {
            st.skipped += 1; // tubes, sockets, périphériques : sans objet sur un partage
            continue;
        };
        if !p.is_empty() && (excluded(&p, a) || !included(&p, k == 'd', a)) {
            st.excluded += 1;
            continue;
        }
        let mut e = Entry {
            p,
            pb,
            k,
            mode: md.mode() & 0o7777,
            uid: md.uid(),
            gid: md.gid(),
            size: if k == 'f' { md.len() } else { 0 },
            mtime: ns(md.mtime(), md.mtime_nsec()),
            ctime: ns(md.ctime(), md.ctime_nsec()),
            atime: ns(md.atime(), md.atime_nsec()),
            ..Default::default()
        };
        if k == 'l' {
            match fs::read_link(&full) {
                Ok(t) => e.link = Some(String::from_utf8_lossy(t.as_os_str().as_bytes()).into_owned()),
                Err(e2) => st.errors.push(format!("{} : {e2}", full.display())),
            }
        }
        // liens symboliques : pas d'attributs étendus (Linux refuse les ACL et system.* sur un lien ; NFS 4 en
        // renvoie pourtant une, qu'aucune restauration ne pourrait réappliquer)
        if a.xattrs && k != 'l' {
            e.x = read_xattrs(&full);
        }
        match k {
            'd' => {
                st.dirs += 1;
                if md.dev() != dev && !rel.as_os_str().is_empty() {
                    st.excluded += 1; // autre système de fichiers monté dessous : non traversé
                } else {
                    match fs::read_dir(&full) {
                        Ok(rd) => {
                            let mut kids: Vec<OsString> = rd.filter_map(|x| x.ok().map(|d| d.file_name())).collect();
                            kids.sort_by(|x, y| y.as_bytes().cmp(x.as_bytes())); // pile : inverse → ordre croissant
                            for kname in kids {
                                stack.push(rel.join(kname));
                            }
                        }
                        Err(e2) => st.errors.push(format!("{} : {e2}", full.display())),
                    }
                }
            }
            'f' => {
                st.files += 1;
                st.bytes_total += e.size;
            }
            _ => st.links += 1,
        }
        out.push(e);
    }
    Ok(out)
}

// ---------------------------------------------------------------------------------------------- arborescence
pub fn encode_tree(entries: &[Entry]) -> Result<Vec<u8>> {
    let mut raw = Vec::with_capacity(entries.len() * 160);
    for e in entries {
        serde_json::to_writer(&mut raw, e)?;
        raw.push(b'\n');
    }
    Ok(zstd::encode_all(&raw[..], 6)?)
}

pub fn decode_tree(b: &[u8]) -> Result<Vec<Entry>> {
    let raw = zstd::decode_all(b).context("arborescence : décompression")?;
    raw.split(|c| *c == b'\n')
        .filter(|l| !l.is_empty())
        .map(|l| serde_json::from_slice(l).context("arborescence : ligne invalide"))
        .collect()
}

pub fn load_tree(repo: &Repo, vm: &str, point: &str) -> Result<Vec<Entry>> {
    decode_tree(&repo.get_object(&Repo::blob_rel(vm, point, TREE_BLOB))?)
}

// ---------------------------------------------------------------------------------------------- sauvegarde
pub fn backup_files(repo: &Repo, a: &FilesBackupArgs) -> Result<FilesStats> {
    check_name("vm", &a.vm)?;
    check_name("point", &a.point)?;
    let _lock = repo.lock(false, &format!("sauvegarde de fichiers {}/{}", a.vm, a.point))?;
    if repo.is_committed(&a.vm, &a.point) {
        bail!("le point {}/{} est déjà validé", a.vm, a.point);
    }
    let cs = repo.chunk_size() as u64;
    let t0 = Instant::now();
    let mut st = FilesStats { vm: a.vm.clone(), point: a.point.clone(), parent: a.parent.clone(), ..Default::default() };
    // point parent : blocs des fichiers inchangés
    let mut prev: HashMap<Vec<u8>, (Entry, Vec<[u8; 32]>)> = HashMap::new();
    if let Some(p) = &a.parent {
        check_name("point", p)?;
        if !repo.is_committed(&a.vm, p) {
            bail!("point parent {}/{p} inexistant ou non validé", a.vm);
        }
        let pidx = repo.get_index(&a.vm, p, 0)?;
        if pidx.chunk_size as u64 != cs {
            bail!("taille de bloc du point parent différente");
        }
        for e in load_tree(repo, &a.vm, p)? {
            if e.k == 'f' {
                let s = e.c as usize;
                let ids = pidx.ids.get(s..s + e.n as usize).map(|x| x.to_vec()).unwrap_or_default();
                if ids.len() as u64 == e.n {
                    prev.insert(e.path_bytes(), (e, ids));
                }
            }
        }
    }
    let mut entries = walk(a, &mut st)?;
    // fichiers à relire
    let a_lire: Vec<usize> = entries
        .iter()
        .enumerate()
        .filter(|(_, e)| e.k == 'f')
        .filter(|(_, e)| match prev.get(&e.path_bytes()) {
            Some((pe, _)) => !(pe.size == e.size && pe.mtime == e.mtime && pe.ctime == e.ctime),
            None => true,
        })
        .map(|(i, _)| i)
        .collect();
    let a_lire_octets: u64 = a_lire.iter().map(|&i| entries[i].size).sum();
    let prog = Progress::new(a_lire_octets, a.quiet);
    let read = AtomicU64::new(0);
    let new = AtomicU64::new(0);
    let stored = AtomicU64::new(0);
    let seen: std::sync::Mutex<std::collections::HashSet<[u8; 32]>> = Default::default();
    let mut ids_of: HashMap<usize, Vec<[u8; 32]>> = HashMap::new();
    let mut changed: Vec<String> = Vec::new();
    let mut errors: Vec<String> = Vec::new();
    let ent_ro = entries.clone();
    parallel_ordered(
        a_lire.len(),
        a.threads.max(1),
        a.threads.max(1) * 4,
        |k| -> Result<(Vec<[u8; 32]>, bool, Option<String>)> {
            let e = &ent_ro[a_lire[k]];
            let full = a.source.join(OsStr::from_bytes(&e.path_bytes()));
            let f = match File::open(&full) {
                Ok(f) => f,
                Err(er) => return Ok((Vec::new(), false, Some(format!("{} : {er}", e.p)))),
            };
            let n = e.size.div_ceil(cs);
            let mut ids = Vec::with_capacity(n as usize);
            let mut got: u64 = 0;
            for i in 0..n {
                let mut buf = vec![0u8; cs as usize];
                let want = (e.size - i * cs).min(cs) as usize;
                let mut off = 0usize;
                while off < want {
                    match f.read_at(&mut buf[off..want], i * cs + off as u64) {
                        Ok(0) => break,
                        Ok(r) => off += r,
                        Err(er) if er.kind() == std::io::ErrorKind::Interrupted => {}
                        Err(er) => return Ok((Vec::new(), false, Some(format!("{} : {er}", e.p)))),
                    }
                }
                got += off as u64;
                read.fetch_add(off as u64, Ordering::Relaxed);
                prog.add(off as u64);
                let id = repo.keys.chunk_id(&buf);
                let first = id != ZERO_ID && seen.lock().unwrap().insert(id);
                let w = if first { repo.put_chunk(&id, &buf)? } else { 0 };
                if w > 0 {
                    new.fetch_add(1, Ordering::Relaxed);
                    stored.fetch_add(w, Ordering::Relaxed);
                }
                ids.push(id);
            }
            // fichier modifié pendant la lecture : taille ou date différente
            let after = fs::metadata(&full).ok();
            let moved = got != e.size
                || after.map(|m| m.len() != e.size || ns(m.mtime(), m.mtime_nsec()) != e.mtime).unwrap_or(true);
            Ok((ids, moved, None))
        },
        |k, (ids, moved, err)| {
            let i = a_lire[k];
            if let Some(er) = err {
                errors.push(er);
                ids_of.insert(i, Vec::new());
            } else {
                if moved {
                    changed.push(ent_ro[i].p.clone());
                }
                ids_of.insert(i, ids);
            }
            Ok(())
        },
    )?;
    prog.finish();
    // index : blocs dans l'ordre de l'arborescence
    let mut all: Vec<[u8; 32]> = Vec::new();
    let mut keep = Vec::with_capacity(entries.len());
    for (i, mut e) in entries.drain(..).enumerate() {
        if e.k == 'f' {
            let ids = match ids_of.remove(&i) {
                Some(v) => {
                    if v.is_empty() && e.size > 0 {
                        st.skipped += 1; // illisible : absent du point (erreur listée)
                        continue;
                    }
                    st.files_read += 1;
                    v
                }
                None => {
                    st.files_reused += 1;
                    prev.get(&e.path_bytes()).map(|(_, v)| v.clone()).unwrap_or_default()
                }
            };
            e.c = all.len() as u64;
            e.n = ids.len() as u64;
            all.extend(ids);
        }
        keep.push(e);
    }
    let n_chunks = all.len().max(1);
    let mut idx = DiskIndex::zeroed(n_chunks as u64 * cs, cs as u32);
    for (i, id) in all.iter().enumerate() {
        idx.ids[i] = *id;
    }
    repo.put_index(&a.vm, &a.point, 0, &idx)?;
    repo.put_object(&Repo::blob_rel(&a.vm, &a.point, TREE_BLOB), &encode_tree(&keep)?)?;
    st.files = keep.iter().filter(|e| e.k == 'f').count() as u64;
    st.bytes_read = read.load(Ordering::Relaxed);
    st.chunks_total = all.len() as u64;
    st.chunks_new = new.load(Ordering::Relaxed);
    st.bytes_stored = stored.load(Ordering::Relaxed);
    changed.truncate(200);
    errors.truncate(200);
    st.changed_during_read = changed;
    st.errors.extend(errors);
    st.errors.truncate(200);
    st.seconds = (t0.elapsed().as_secs_f64() * 1000.0).round() / 1000.0;
    Ok(st)
}

// ---------------------------------------------------------------------------------------------- lecture
fn under(e: &Entry, prefixes: &[String]) -> bool {
    prefixes.is_empty()
        || prefixes.iter().any(|p| {
            let p = p.trim_matches('/');
            p.is_empty() || e.p == p || e.p.starts_with(&format!("{p}/"))
        })
}

/// Copie les données d'un fichier du point vers un flux.
pub fn copy_file(repo: &Repo, idx: &DiskIndex, e: &Entry, w: &mut dyn Write) -> Result<u64> {
    let cs = idx.chunk_size as u64;
    let mut left = e.size;
    for i in 0..e.n {
        let id = idx.ids.get((e.c + i) as usize).context("arborescence et index incohérents")?;
        let d = repo.get_chunk(id, cs as usize)?;
        let take = left.min(cs) as usize;
        w.write_all(&d[..take])?;
        left -= take as u64;
    }
    if left != 0 {
        bail!("{} : données incomplètes", e.p);
    }
    Ok(e.size)
}

#[derive(Serialize, Debug, Default)]
pub struct RestoreFilesStats {
    pub files: u64,
    pub dirs: u64,
    pub links: u64,
    pub bytes: u64,
    pub skipped_existing: u64,
    pub warnings: Vec<String>,
    pub seconds: f64,
}

pub struct RestoreFilesArgs<'a> {
    pub vm: &'a str,
    pub point: &'a str,
    pub dest: &'a Path,
    pub paths: Vec<String>,
    /// garder (ne rien écraser), ecraser, ignorer = garder
    pub overwrite: bool,
    pub owner: bool,
    pub xattrs: bool,
    /// chemins restaurés sans le préfixe commun (dossier choisi restauré à la racine de la destination)
    pub strip: Option<String>,
}

fn set_times(p: &Path, atime: i64, mtime: i64) {
    let Ok(c) = cpath(p) else { return };
    let ts = [
        libc::timespec { tv_sec: atime.div_euclid(1_000_000_000), tv_nsec: atime.rem_euclid(1_000_000_000) },
        libc::timespec { tv_sec: mtime.div_euclid(1_000_000_000), tv_nsec: mtime.rem_euclid(1_000_000_000) },
    ];
    unsafe {
        libc::utimensat(libc::AT_FDCWD, c.as_ptr(), ts.as_ptr(), libc::AT_SYMLINK_NOFOLLOW);
    }
}

pub fn restore_files(repo: &Repo, a: &RestoreFilesArgs) -> Result<RestoreFilesStats> {
    check_name("vm", a.vm)?;
    check_name("point", a.point)?;
    let t0 = Instant::now();
    let idx = repo.get_index(a.vm, a.point, 0)?;
    let tree = load_tree(repo, a.vm, a.point)?;
    let mut st = RestoreFilesStats::default();
    fs::create_dir_all(a.dest)?;
    let strip = a.strip.as_deref().map(|s| s.trim_matches('/').to_string()).filter(|s| !s.is_empty());
    let target = |e: &Entry| -> Option<PathBuf> {
        let pb = e.path_bytes();
        let rel: Vec<u8> = match &strip {
            Some(s) => {
                if pb == s.as_bytes() {
                    Vec::new()
                } else {
                    pb.strip_prefix(format!("{s}/").as_bytes())?.to_vec()
                }
            }
            None => pb,
        };
        // jamais hors de la destination
        let relp = PathBuf::from(OsString::from_vec(rel));
        if relp.components().any(|c| !matches!(c, std::path::Component::Normal(_))) {
            return None;
        }
        Some(a.dest.join(relp))
    };
    let chosen: Vec<&Entry> = tree.iter().filter(|e| under(e, &a.paths)).collect();
    let mut dirs: Vec<(&Entry, PathBuf)> = Vec::new();
    for e in &chosen {
        let Some(t) = target(e) else { continue };
        match e.k {
            'd' => {
                fs::create_dir_all(&t).with_context(|| format!("création de {}", t.display()))?;
                st.dirs += 1;
                dirs.push((e, t));
                continue;
            }
            'f' | 'l' => {
                if let Some(par) = t.parent() {
                    fs::create_dir_all(par)?;
                }
                if fs::symlink_metadata(&t).is_ok() {
                    if !a.overwrite {
                        st.skipped_existing += 1;
                        continue;
                    }
                    let _ = fs::remove_file(&t);
                }
            }
            _ => continue,
        }
        if e.k == 'l' {
            std::os::unix::fs::symlink(e.link.as_deref().unwrap_or(""), &t)
                .with_context(|| format!("lien {}", t.display()))?;
            st.links += 1;
        } else {
            let tmp = t.with_file_name(format!(".kastel-{}", std::process::id()));
            {
                let mut f = std::io::BufWriter::with_capacity(1 << 20, File::create(&tmp).with_context(|| format!("création de {}", tmp.display()))?);
                st.bytes += copy_file(repo, &idx, e, &mut f)?;
                f.flush()?;
            }
            fs::rename(&tmp, &t)?;
            st.files += 1;
        }
        finish_meta(e, &t, a, &mut st);
    }
    // dossiers : métadonnées après leur contenu (les dates ne bougent plus), du plus profond au plus haut
    dirs.sort_by(|x, y| y.1.as_os_str().len().cmp(&x.1.as_os_str().len()));
    for (e, t) in dirs {
        finish_meta(e, &t, a, &mut st);
    }
    st.warnings.truncate(200);
    st.seconds = (t0.elapsed().as_secs_f64() * 1000.0).round() / 1000.0;
    Ok(st)
}

fn finish_meta(e: &Entry, t: &Path, a: &RestoreFilesArgs, st: &mut RestoreFilesStats) {
    if a.owner {
        if let Ok(c) = cpath(t) {
            if unsafe { libc::lchown(c.as_ptr(), e.uid, e.gid) } != 0 {
                st.warnings.push(format!("{} : propriétaire {}:{} : {}", e.p, e.uid, e.gid, std::io::Error::last_os_error()));
            }
        }
    }
    if a.xattrs && e.k != 'l' {
        for (n, v) in &e.x {
            if let Err(er) = write_xattr(t, n, v) {
                st.warnings.push(format!("{} : {er}", e.p));
            }
        }
    }
    if e.k != 'l' {
        if let Err(er) = fs::set_permissions(t, fs::Permissions::from_mode(e.mode)) {
            st.warnings.push(format!("{} : droits : {er}", e.p));
        }
    }
    set_times(t, e.atime, e.mtime);
}

/// Liste de l'arborescence (sans les blocs), JSON par ligne : indexation et navigation par le contrôleur.
pub fn list(repo: &Repo, vm: &str, point: &str, prefixes: &[String], w: &mut dyn Write) -> Result<u64> {
    let mut n = 0;
    for e in load_tree(repo, vm, point)? {
        if !under(&e, prefixes) {
            continue;
        }
        let v = serde_json::json!({"p": e.p, "k": e.k.to_string(), "size": e.size, "mtime": e.mtime / 1_000_000_000,
            "mode": e.mode, "uid": e.uid, "gid": e.gid, "acl": e.x.iter().any(|(k, _)| k.contains("acl")),
            "link": e.link});
        serde_json::to_writer(&mut *w, &v)?;
        w.write_all(b"\n")?;
        n += 1;
    }
    Ok(n)
}

/// Vérification : chaque bloc de chaque fichier relu, déchiffré et contrôlé (identifiant = empreinte du contenu).
pub fn verify(repo: &Repo, vm: &str, point: &str, quiet: bool) -> Result<serde_json::Value> {
    let idx = repo.get_index(vm, point, 0)?;
    let tree = load_tree(repo, vm, point)?;
    let total: u64 = tree.iter().filter(|e| e.k == 'f').map(|e| e.size).sum();
    let prog = Progress::new(total, quiet);
    let mut bad: Vec<String> = Vec::new();
    let mut files = 0u64;
    for e in tree.iter().filter(|e| e.k == 'f') {
        files += 1;
        let mut sink = Counter(0);
        match copy_file(repo, &idx, e, &mut sink) {
            Ok(_) => {}
            Err(er) => bad.push(format!("{} : {er:#}", e.p)),
        }
        prog.add(e.size);
    }
    prog.finish();
    // contrôle de l'identifiant de chaque bloc distinct
    let mut uniq: Vec<[u8; 32]> = idx.ids.iter().copied().filter(|i| *i != ZERO_ID).collect();
    uniq.sort();
    uniq.dedup();
    for id in &uniq {
        match repo.get_chunk(id, idx.chunk_size as usize) {
            Ok(d) if repo.keys.chunk_id(&d) == *id => {}
            Ok(_) => bad.push(format!("bloc {} : empreinte différente", hex::encode(id))),
            Err(er) => bad.push(format!("{er:#}")),
        }
    }
    bad.truncate(200);
    Ok(serde_json::json!({"ok": bad.is_empty(), "files": files, "bytes": total, "chunks": uniq.len(), "errors": bad}))
}

struct Counter(u64);
impl Write for Counter {
    fn write(&mut self, b: &[u8]) -> std::io::Result<usize> {
        self.0 += b.len() as u64;
        Ok(b.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

/// Lecture d'un seul fichier (téléchargement).
pub fn cat(repo: &Repo, vm: &str, point: &str, path: &str, w: &mut dyn Write) -> Result<u64> {
    let idx = repo.get_index(vm, point, 0)?;
    let p = path.trim_matches('/');
    let e = load_tree(repo, vm, point)?.into_iter().find(|e| e.p == p && e.k == 'f').with_context(|| format!("fichier absent du point : {p}"))?;
    copy_file(repo, &idx, &e, w)
}

#[cfg(test)]
mod tests {
    #[test]
    fn ntsd_indicateur_herite_automatiquement_redemande() {
        // SR|DI|DP (0x8404) → + DR (0x0100) ; SR|PD|DI|DP (0x9404) → + DR ; sans DI : inchangé ; trop court : inchangé
        let sd = |c: u16| { let mut v = vec![1u8, 0]; v.extend_from_slice(&c.to_le_bytes()); v.extend_from_slice(&[9; 16]); v };
        assert_eq!(super::ntsd_pour_ecriture(sd(0x8404)), sd(0x8504));
        assert_eq!(super::ntsd_pour_ecriture(sd(0x9404)), sd(0x9504));
        assert_eq!(super::ntsd_pour_ecriture(sd(0x8004)), sd(0x8004));
        assert_eq!(super::ntsd_pour_ecriture(sd(0x8814)), sd(0x8a14));
        assert_eq!(super::ntsd_pour_ecriture(vec![1, 0, 4]), vec![1, 0, 4]);
    }

    use super::*;
    use crate::repo::Repo;

    #[test]
    fn motifs() {
        assert!(glob_match("*.tmp", "a/b/c.tmp"));
        assert!(!glob_match("*.tmp", "a/b/c.tmpx"));
        assert!(glob_match("~$*", "docs/~$rapport.docx"));
        assert!(glob_match("a/*/c", "a/b/c"));
        assert!(!glob_match("a/*/c", "a/b/x/c"));
        assert!(glob_match("a/**/c", "a/b/x/c"));
        assert!(glob_match("**/cache", "x/y/cache"));
        assert!(glob_match(".zfs", ".zfs"));
        assert!(glob_match("#snapshot", "#snapshot"));
        assert!(glob_match("?.txt", "dir/a.txt"));
    }

    fn repo(dir: &Path) -> Repo {
        Repo::init(&dir.join("depot"), b"phrase-de-test", 1 << 16, crate::crypto::KdfParams { m_cost_kib: 1024, t_cost: 1, p_cost: 1 }).unwrap()
    }

    #[test]
    fn sauvegarde_incrementale_et_restauration() {
        let d = std::env::temp_dir().join(format!("kastel-files-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        let src = d.join("src");
        fs::create_dir_all(src.join("docs/sous")).unwrap();
        fs::write(src.join("docs/a.txt"), b"bonjour").unwrap();
        let gros: Vec<u8> = (0..200_000u32).map(|i| (i % 251) as u8).collect();
        fs::write(src.join("docs/sous/gros.bin"), &gros).unwrap();
        fs::write(src.join("vide"), b"").unwrap();
        fs::write(src.join("x.tmp"), b"exclu").unwrap();
        std::os::unix::fs::symlink("docs/a.txt", src.join("lien")).unwrap();
        fs::set_permissions(src.join("docs/a.txt"), fs::Permissions::from_mode(0o640)).unwrap();
        let r = repo(&d);
        let a = |point: &str, parent: Option<&str>| FilesBackupArgs {
            vm: "share-1".into(), point: point.into(), source: src.clone(), parent: parent.map(String::from),
            include: vec![], exclude: vec!["*.tmp".into()], xattrs: true, threads: 3, quiet: true,
        };
        let s1 = backup_files(&r, &a("p1", None)).unwrap();
        assert_eq!((s1.files, s1.links, s1.excluded, s1.files_read), (3, 1, 1, 3));
        r.commit("share-1", "p1", &serde_json::json!({"kind": "fichiers"})).unwrap();
        // incrémental : seul le fichier modifié est relu ; nouveaux blocs seulement pour lui
        std::thread::sleep(std::time::Duration::from_millis(20));
        fs::write(src.join("docs/a.txt"), b"bonjour modifie").unwrap();
        let s2 = backup_files(&r, &a("p2", Some("p1"))).unwrap();
        assert_eq!((s2.files_read, s2.files_reused), (1, 2));
        assert_eq!(s2.chunks_new, 1);
        r.commit("share-1", "p2", &serde_json::json!({"kind": "fichiers"})).unwrap();
        // restauration complète du premier point
        let dst = d.join("dst");
        let st = restore_files(&r, &RestoreFilesArgs { vm: "share-1", point: "p1", dest: &dst, paths: vec![], overwrite: false,
            owner: false, xattrs: false, strip: None }).unwrap();
        assert_eq!(st.files, 3);
        assert_eq!(fs::read(dst.join("docs/a.txt")).unwrap(), b"bonjour");
        assert_eq!(fs::read(dst.join("docs/sous/gros.bin")).unwrap(), gros);
        assert_eq!(fs::read(dst.join("vide")).unwrap(), b"");
        assert_eq!(fs::read_link(dst.join("lien")).unwrap(), PathBuf::from("docs/a.txt"));
        assert!(!dst.join("x.tmp").exists());
        assert_eq!(fs::metadata(dst.join("docs/a.txt")).unwrap().mode() & 0o777, 0o640);
        // un dossier du point 2, restauré à la racine d'une autre destination, sans écraser l'existant
        let dst2 = d.join("dst2");
        fs::create_dir_all(&dst2).unwrap();
        fs::write(dst2.join("a.txt"), b"existant").unwrap();
        let st2 = restore_files(&r, &RestoreFilesArgs { vm: "share-1", point: "p2", dest: &dst2, paths: vec!["docs".into()],
            overwrite: false, owner: false, xattrs: false, strip: Some("docs".into()) }).unwrap();
        assert_eq!((st2.files, st2.skipped_existing), (1, 1));
        assert_eq!(fs::read(dst2.join("a.txt")).unwrap(), b"existant");
        assert_eq!(fs::read(dst2.join("sous/gros.bin")).unwrap(), gros);
        // lecture d'un fichier, liste, vérification
        let mut out = Vec::new();
        cat(&r, "share-1", "p2", "docs/a.txt", &mut out).unwrap();
        assert_eq!(out, b"bonjour modifie");
        let mut l = Vec::new();
        assert_eq!(list(&r, "share-1", "p2", &["docs/sous".into()], &mut l).unwrap(), 2);
        assert_eq!(verify(&r, "share-1", "p2", true).unwrap()["ok"], true);
        // le gc garde tous les blocs encore référencés
        crate::gc::gc(&r, false).unwrap();
        assert_eq!(verify(&r, "share-1", "p1", true).unwrap()["ok"], true);
        let _ = fs::remove_dir_all(&d);
    }
}
