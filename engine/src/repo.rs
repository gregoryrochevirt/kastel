//! Dépôt kastel : fichier de description, blocs, objets chiffrés, points, verrous.

use std::collections::HashSet;
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Write};
use std::os::unix::io::AsRawFd;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use anyhow::{anyhow, bail, Context, Result};
use base64::engine::general_purpose::STANDARD as B64;
use base64::Engine;
use serde::{Deserialize, Serialize};

use crate::crypto::{self, KdfParams, Keys, ZERO_ID};
use crate::index::DiskIndex;

pub const REPO_FILE: &str = "kastel-repo.json";
pub const FORMAT: &str = "kastel-repo";
pub const VERSION: u32 = 1;
pub const DEFAULT_CHUNK_SIZE: u32 = 1 << 20;
pub const MANIFEST: &str = "manifest.kpt";

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct KdfDesc {
    pub algorithm: String,
    pub version: u32,
    pub m_cost_kib: u32,
    pub t_cost: u32,
    pub p_cost: u32,
    pub salt: String,
}

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct KeyDesc {
    pub algorithm: String,
    pub nonce: String,
    pub ciphertext: String,
}

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct RepoDesc {
    pub format: String,
    pub version: u32,
    pub id: String,
    pub created: String,
    pub chunk_size: u32,
    pub kdf: KdfDesc,
    pub key: KeyDesc,
}

#[derive(Serialize, Deserialize)]
pub struct KeyFile {
    pub format: String,
    pub version: u32,
    pub repo_id: String,
    pub master_key: String,
}

pub enum KeySource {
    Passphrase(Vec<u8>),
    KeyFile(PathBuf),
}

pub struct Repo {
    pub root: PathBuf,
    pub desc: RepoDesc,
    pub keys: Keys,
    made_dirs: Mutex<HashSet<PathBuf>>,
}

/// Noms de VM, de point et de blob : [A-Za-z0-9._-], 1 à 128 caractères, sans point initial.
pub fn check_name(kind: &str, n: &str) -> Result<()> {
    let ok = !n.is_empty()
        && n.len() <= 128
        && !n.starts_with('.')
        && n.chars().all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '_' || c == '-');
    if !ok {
        bail!("{kind} invalide : « {n} » (lettres, chiffres, . _ -, 128 caractères au plus, pas de point initial)");
    }
    Ok(())
}

pub fn now_rfc3339() -> String {
    let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default().as_secs() as i64;
    rfc3339(t)
}

pub fn rfc3339(t: i64) -> String {
    // conversion UTC sans dépendance (algorithme des jours civils de H. Hinnant)
    let days = t.div_euclid(86400);
    let s = t.rem_euclid(86400);
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = if m <= 2 { y + 1 } else { y };
    format!("{y:04}-{m:02}-{d:02}T{:02}:{:02}:{:02}Z", s / 3600, (s % 3600) / 60, s % 60)
}

/// Écriture atomique : fichier temporaire dans le même dossier, fsync, renommage.
pub fn atomic_write(path: &Path, data: &[u8]) -> Result<()> {
    let dir = path.parent().ok_or_else(|| anyhow!("chemin sans dossier parent"))?;
    let tmp = dir.join(format!(
        ".tmp-{}-{}",
        path.file_name().and_then(|s| s.to_str()).unwrap_or("x"),
        hex::encode(crypto::random_bytes::<6>())
    ));
    {
        let mut f = File::create(&tmp).with_context(|| format!("création de {}", tmp.display()))?;
        f.write_all(data)?;
        f.sync_all()?;
    }
    fs::rename(&tmp, path).with_context(|| format!("renommage vers {}", path.display()))?;
    Ok(())
}

impl Repo {
    pub fn init(root: &Path, passphrase: &[u8], chunk_size: u32, kdf: KdfParams) -> Result<Repo> {
        if !(64 * 1024..=16 << 20).contains(&chunk_size) || !chunk_size.is_power_of_two() {
            bail!("taille de bloc invalide ({chunk_size}) : puissance de 2 entre 64 Kio et 16 Mio");
        }
        fs::create_dir_all(root).with_context(|| format!("création de {}", root.display()))?;
        if root.join(REPO_FILE).exists() {
            bail!("un dépôt existe déjà dans {}", root.display());
        }
        let id = hex::encode(crypto::random_bytes::<16>());
        let salt = crypto::random_bytes::<16>();
        let master = crypto::random_bytes::<32>();
        let w = crypto::derive_wrapping_key(passphrase, &salt, kdf)?;
        let (nonce, ct) = crypto::wrap_key(&w, &master, &crypto::key_wrap_aad(&id))?;
        let desc = RepoDesc {
            format: FORMAT.into(),
            version: VERSION,
            id,
            created: now_rfc3339(),
            chunk_size,
            kdf: KdfDesc {
                algorithm: "argon2id".into(),
                version: 19,
                m_cost_kib: kdf.m_cost_kib,
                t_cost: kdf.t_cost,
                p_cost: kdf.p_cost,
                salt: B64.encode(salt),
            },
            key: KeyDesc { algorithm: "xchacha20poly1305".into(), nonce: B64.encode(nonce), ciphertext: B64.encode(ct) },
        };
        for d in ["chunks", "points", "locks"] {
            fs::create_dir_all(root.join(d))?;
        }
        atomic_write(&root.join(REPO_FILE), &serde_json::to_vec_pretty(&desc)?)?;
        Ok(Repo { root: root.to_path_buf(), desc, keys: Keys::from_master(master), made_dirs: Mutex::default() })
    }

    pub fn read_desc(root: &Path) -> Result<RepoDesc> {
        let p = root.join(REPO_FILE);
        let raw = fs::read(&p).with_context(|| format!("lecture de {} (dépôt absent ?)", p.display()))?;
        let d: RepoDesc = serde_json::from_slice(&raw).context("kastel-repo.json illisible")?;
        if d.format != FORMAT {
            bail!("format de dépôt inconnu : {}", d.format);
        }
        if d.version != VERSION {
            bail!("version de dépôt {} non prise en charge (attendu {VERSION})", d.version);
        }
        Ok(d)
    }

    pub fn open(root: &Path, key: &KeySource) -> Result<Repo> {
        let desc = Self::read_desc(root)?;
        let master = match key {
            KeySource::Passphrase(p) => {
                if desc.kdf.algorithm != "argon2id" || desc.kdf.version != 19 {
                    bail!("dérivation de clé non prise en charge : {}", desc.kdf.algorithm);
                }
                let salt = B64.decode(&desc.kdf.salt)?;
                let w = crypto::derive_wrapping_key(
                    p,
                    &salt,
                    KdfParams { m_cost_kib: desc.kdf.m_cost_kib, t_cost: desc.kdf.t_cost, p_cost: desc.kdf.p_cost },
                )?;
                crypto::unwrap_key(
                    &w,
                    &B64.decode(&desc.key.nonce)?,
                    &B64.decode(&desc.key.ciphertext)?,
                    &crypto::key_wrap_aad(&desc.id),
                )?
            }
            KeySource::KeyFile(f) => {
                let kf: KeyFile = serde_json::from_slice(
                    &fs::read(f).with_context(|| format!("lecture du fichier de clé {}", f.display()))?,
                )
                .context("fichier de clé illisible")?;
                if kf.format != "kastel-key" {
                    bail!("fichier de clé : format inconnu");
                }
                if kf.repo_id != desc.id {
                    bail!("le fichier de clé appartient au dépôt {}, pas à {}", kf.repo_id, desc.id);
                }
                B64.decode(&kf.master_key)?.try_into().map_err(|_| anyhow!("clé de taille invalide"))?
            }
        };
        Ok(Repo { root: root.to_path_buf(), desc, keys: Keys::from_master(master), made_dirs: Mutex::default() })
    }

    pub fn export_key(&self) -> KeyFile {
        KeyFile {
            format: "kastel-key".into(),
            version: 1,
            repo_id: self.desc.id.clone(),
            master_key: B64.encode(self.keys.master),
        }
    }

    pub fn chunk_size(&self) -> u32 {
        self.desc.chunk_size
    }

    // ------------------------------------------------------------------------------------------ blocs
    pub fn chunk_rel(id: &[u8; 32]) -> String {
        let h = hex::encode(id);
        format!("chunks/{}/{}/{}", &h[0..2], &h[2..4], h)
    }

    pub fn chunk_path(&self, id: &[u8; 32]) -> PathBuf {
        self.root.join(Self::chunk_rel(id))
    }

    pub fn has_chunk(&self, id: &[u8; 32]) -> bool {
        *id == ZERO_ID || self.chunk_path(id).exists()
    }

    fn ensure_dir(&self, d: &Path) -> Result<()> {
        let mut m = self.made_dirs.lock().unwrap();
        if !m.contains(d) {
            fs::create_dir_all(d).with_context(|| format!("création de {}", d.display()))?;
            m.insert(d.to_path_buf());
        }
        Ok(())
    }

    /// Écrit un bloc s'il n'existe pas. Renvoie le nombre d'octets écrits (0 si déjà présent ou nul).
    pub fn put_chunk(&self, id: &[u8; 32], data: &[u8]) -> Result<u64> {
        if *id == ZERO_ID || self.chunk_path(id).exists() {
            return Ok(0);
        }
        let sealed = self.keys.seal_chunk(id, data)?;
        let p = self.chunk_path(id);
        self.ensure_dir(p.parent().unwrap())?;
        let tmp = p.with_file_name(format!(".tmp-{}-{}", hex::encode(&id[..8]), hex::encode(crypto::random_bytes::<6>())));
        {
            let mut f = File::create(&tmp).with_context(|| format!("création de {}", tmp.display()))?;
            f.write_all(&sealed)?;
            f.sync_data()?;
        }
        fs::rename(&tmp, &p)?;
        Ok(sealed.len() as u64)
    }

    pub fn get_chunk(&self, id: &[u8; 32], len: usize) -> Result<Vec<u8>> {
        if *id == ZERO_ID {
            return Ok(vec![0u8; len]);
        }
        let p = self.chunk_path(id);
        let sealed = fs::read(&p).with_context(|| format!("bloc manquant : {}", hex::encode(id)))?;
        let d = self.keys.open_chunk(id, &sealed)?;
        if d.len() != len {
            bail!("bloc {} : taille {} au lieu de {len}", hex::encode(id), d.len());
        }
        Ok(d)
    }

    // ------------------------------------------------------------------------------------------ objets
    pub fn point_rel(vm: &str, point: &str) -> String {
        format!("points/{vm}/{point}")
    }

    pub fn point_dir(&self, vm: &str, point: &str) -> PathBuf {
        self.root.join(Self::point_rel(vm, point))
    }

    pub fn put_object(&self, rel: &str, data: &[u8]) -> Result<()> {
        let p = self.root.join(rel);
        fs::create_dir_all(p.parent().unwrap())?;
        atomic_write(&p, &self.keys.seal_object(rel, data)?)
    }

    pub fn get_object(&self, rel: &str) -> Result<Vec<u8>> {
        let p = self.root.join(rel);
        let s = fs::read(&p).with_context(|| format!("objet absent : {rel}"))?;
        self.keys.open_object(rel, &s)
    }

    pub fn index_rel(vm: &str, point: &str, disk: u32) -> String {
        format!("{}/disk-{disk}.kidx", Self::point_rel(vm, point))
    }

    pub fn blob_rel(vm: &str, point: &str, name: &str) -> String {
        format!("{}/blob-{name}.kblb", Self::point_rel(vm, point))
    }

    pub fn put_index(&self, vm: &str, point: &str, disk: u32, idx: &DiskIndex) -> Result<()> {
        self.put_object(&Self::index_rel(vm, point, disk), &idx.encode())
    }

    pub fn get_index(&self, vm: &str, point: &str, disk: u32) -> Result<DiskIndex> {
        DiskIndex::decode(&self.get_object(&Self::index_rel(vm, point, disk))?)
    }

    /// Clés des disques d'un point (fichiers disk-<n>.kidx présents).
    pub fn disk_keys(&self, vm: &str, point: &str) -> Result<Vec<u32>> {
        let mut v = Vec::new();
        let d = self.point_dir(vm, point);
        for e in fs::read_dir(&d).with_context(|| format!("point absent : {vm}/{point}"))? {
            let n = e?.file_name().to_string_lossy().to_string();
            if let Some(k) = n.strip_prefix("disk-").and_then(|s| s.strip_suffix(".kidx")) {
                if let Ok(k) = k.parse::<u32>() {
                    v.push(k);
                }
            }
        }
        v.sort_unstable();
        Ok(v)
    }

    pub fn blob_names(&self, vm: &str, point: &str) -> Result<Vec<String>> {
        let mut v = Vec::new();
        for e in fs::read_dir(self.point_dir(vm, point))? {
            let n = e?.file_name().to_string_lossy().to_string();
            if let Some(b) = n.strip_prefix("blob-").and_then(|s| s.strip_suffix(".kblb")) {
                v.push(b.to_string());
            }
        }
        v.sort();
        Ok(v)
    }

    pub fn manifest_rel(vm: &str, point: &str) -> String {
        format!("{}/{MANIFEST}", Self::point_rel(vm, point))
    }

    pub fn is_committed(&self, vm: &str, point: &str) -> bool {
        self.root.join(Self::manifest_rel(vm, point)).exists()
    }

    pub fn commit(&self, vm: &str, point: &str, manifest: &serde_json::Value) -> Result<()> {
        if !self.point_dir(vm, point).is_dir() {
            bail!("point {vm}/{point} : aucun disque sauvegardé");
        }
        if self.is_committed(vm, point) {
            bail!("point {vm}/{point} déjà validé");
        }
        if self.disk_keys(vm, point)?.is_empty() {
            bail!("point {vm}/{point} : aucun index de disque");
        }
        self.put_object(&Self::manifest_rel(vm, point), &serde_json::to_vec(manifest)?)
    }

    pub fn manifest(&self, vm: &str, point: &str) -> Result<serde_json::Value> {
        if !self.is_committed(vm, point) {
            bail!("point inexistant ou non validé : {vm}/{point}");
        }
        Ok(serde_json::from_slice(&self.get_object(&Self::manifest_rel(vm, point))?)?)
    }

    pub fn vms(&self) -> Result<Vec<String>> {
        let mut v = Vec::new();
        let d = self.root.join("points");
        if d.is_dir() {
            for e in fs::read_dir(d)? {
                let e = e?;
                if e.file_type()?.is_dir() {
                    let n = e.file_name().to_string_lossy().to_string();
                    if check_name("vm", &n).is_ok() {
                        v.push(n);
                    }
                }
            }
        }
        v.sort();
        Ok(v)
    }

    /// Tous les dossiers de points d'une VM (validés ou non), triés.
    pub fn point_dirs(&self, vm: &str) -> Result<Vec<String>> {
        let mut v = Vec::new();
        let d = self.root.join("points").join(vm);
        if d.is_dir() {
            for e in fs::read_dir(d)? {
                let e = e?;
                if e.file_type()?.is_dir() {
                    let n = e.file_name().to_string_lossy().to_string();
                    if check_name("point", &n).is_ok() {
                        v.push(n);
                    }
                }
            }
        }
        v.sort();
        Ok(v)
    }

    pub fn committed_points(&self, vm: &str) -> Result<Vec<String>> {
        Ok(self.point_dirs(vm)?.into_iter().filter(|p| self.is_committed(vm, p)).collect())
    }

    /// Retire un point : le manifeste d'abord (le point cesse d'exister), puis le dossier.
    pub fn forget(&self, vm: &str, point: &str) -> Result<()> {
        let d = self.point_dir(vm, point);
        if !d.is_dir() {
            bail!("point inexistant : {vm}/{point}");
        }
        let m = self.root.join(Self::manifest_rel(vm, point));
        if m.exists() {
            fs::remove_file(&m)?;
        }
        fs::remove_dir_all(&d)?;
        let vd = self.root.join("points").join(vm);
        if fs::read_dir(&vd).map(|mut r| r.next().is_none()).unwrap_or(false) {
            let _ = fs::remove_dir(&vd);
        }
        Ok(())
    }

    // ------------------------------------------------------------------------------------------ verrous
    pub fn lock(&self, exclusive: bool, what: &str) -> Result<RepoLock> {
        let dir = self.root.join("locks");
        // dépôt monté en lecture seule (restauration autonome, copie hors site) : lecture sans verrou, aucune
        // écriture n'étant possible ; une écriture (exclusive) reste refusée par le système de fichiers
        let opened = fs::create_dir_all(&dir)
            .and_then(|_| OpenOptions::new().create(true).read(true).write(true).truncate(false).open(dir.join("repo.lock")));
        let f = match opened {
            Ok(f) => f,
            Err(e) if !exclusive && e.raw_os_error() == Some(libc::EROFS) => return Ok(RepoLock { _f: None, info: None }),
            Err(e) => return Err(e.into()),
        };
        let op = if exclusive { libc::LOCK_EX } else { libc::LOCK_SH } | libc::LOCK_NB;
        if unsafe { libc::flock(f.as_raw_fd(), op) } != 0 {
            if exclusive {
                bail!("dépôt occupé : une sauvegarde ou une restauration est en cours (verrou partagé détenu)");
            }
            bail!("dépôt verrouillé par un nettoyage (gc) en cours");
        }
        let info = dir.join(format!("{}-{}.json", if exclusive { "exclusive" } else { "shared" }, std::process::id()));
        let host = fs::read_to_string("/proc/sys/kernel/hostname").unwrap_or_default().trim().to_string();
        let _ = atomic_write(
            &info,
            serde_json::json!({"what": what, "pid": std::process::id(), "host": host, "since": now_rfc3339()})
                .to_string()
                .as_bytes(),
        );
        Ok(RepoLock { _f: Some(f), info: Some(info) })
    }

    /// Lecture de tous les fichiers de blocs (pour gc / info).
    pub fn walk_chunks(&self, mut f: impl FnMut([u8; 32], &Path, u64) -> Result<()>) -> Result<()> {
        let base = self.root.join("chunks");
        if !base.is_dir() {
            return Ok(());
        }
        for a in fs::read_dir(&base)? {
            let a = a?;
            if !a.file_type()?.is_dir() {
                continue;
            }
            for b in fs::read_dir(a.path())? {
                let b = b?;
                if !b.file_type()?.is_dir() {
                    continue;
                }
                for c in fs::read_dir(b.path())? {
                    let c = c?;
                    let n = c.file_name().to_string_lossy().to_string();
                    if n.len() == 64 {
                        if let Ok(v) = hex::decode(&n) {
                            let id: [u8; 32] = v.try_into().unwrap();
                            let len = c.metadata()?.len();
                            f(id, &c.path(), len)?;
                        }
                    }
                }
            }
        }
        Ok(())
    }
}

pub struct RepoLock {
    _f: Option<File>,
    info: Option<PathBuf>,
}

impl Drop for RepoLock {
    fn drop(&mut self) {
        if let Some(i) = &self.info {
            let _ = fs::remove_file(i);
        }
    }
}

pub fn read_passphrase_file(p: &Path) -> Result<Vec<u8>> {
    let mut s = Vec::new();
    File::open(p).with_context(|| format!("lecture de {}", p.display()))?.read_to_end(&mut s)?;
    while s.last() == Some(&b'\n') || s.last() == Some(&b'\r') {
        s.pop();
    }
    Ok(s)
}

#[cfg(test)]
mod tests {
    use super::*;

    pub fn kdf_test() -> KdfParams {
        KdfParams { m_cost_kib: 1024, t_cost: 1, p_cost: 1 }
    }

    #[test]
    fn init_open_keyfile() {
        let d = crate::testutil::tempdir("repo");
        let r = Repo::init(&d, b"pp", 1 << 16, kdf_test()).unwrap();
        assert!(Repo::open(&d, &KeySource::Passphrase(b"faux".to_vec())).is_err());
        let r2 = Repo::open(&d, &KeySource::Passphrase(b"pp".to_vec())).unwrap();
        assert_eq!(r.keys.master, r2.keys.master);
        let kf = d.join("cle.json");
        fs::write(&kf, serde_json::to_vec(&r.export_key()).unwrap()).unwrap();
        let r3 = Repo::open(&d, &KeySource::KeyFile(kf)).unwrap();
        assert_eq!(r3.keys.master, r.keys.master);
        assert!(Repo::init(&d, b"pp", 1 << 16, kdf_test()).is_err());
        fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn names() {
        assert!(check_name("vm", "vm-123_a.b").is_ok());
        for n in ["", ".x", "a/b", "a b", "..", &"x".repeat(129)] {
            assert!(check_name("vm", n).is_err(), "{n}");
        }
    }

    #[test]
    fn dates() {
        assert_eq!(rfc3339(0), "1970-01-01T00:00:00Z");
        assert_eq!(rfc3339(1_798_200_000), "2026-12-25T12:00:00Z");
        assert_eq!(rfc3339(951_782_400), "2000-02-29T00:00:00Z");
    }

    #[test]
    fn locks_conflict() {
        let d = crate::testutil::tempdir("lock");
        let r = Repo::init(&d, b"pp", 1 << 16, kdf_test()).unwrap();
        let s = r.lock(false, "backup").unwrap();
        assert!(r.lock(true, "gc").is_err());
        drop(s);
        let x = r.lock(true, "gc").unwrap();
        assert!(r.lock(false, "backup").is_err());
        drop(x);
        fs::remove_dir_all(&d).unwrap();
    }
}
