//! Clés et chiffrement du dépôt.
//!
//! - clé maîtresse : 32 octets aléatoires, enveloppée par une clé dérivée de la phrase secrète (Argon2id) ;
//! - sous-clés dérivées par `blake3::derive_key` : identifiant des blocs (BLAKE3 à clé sur le clair) et
//!   chiffrement (XChaCha20-Poly1305, nonce aléatoire de 24 octets).

use anyhow::{anyhow, bail, Context, Result};
use argon2::{Algorithm, Argon2, Params, Version};
use chacha20poly1305::aead::{Aead, KeyInit, Payload};
use chacha20poly1305::{Key, XChaCha20Poly1305, XNonce};
use rand::RngCore;

pub const CTX_CHUNK_ID: &str = "kastel 2026-12 chunk-id v1";
pub const CTX_ENCRYPTION: &str = "kastel 2026-12 encryption v1";

pub const CHUNK_MAGIC: &[u8; 8] = b"KSTLCHK1";
pub const OBJECT_MAGIC: &[u8; 8] = b"KSTLOBJ1";
pub const NONCE_LEN: usize = 24;
pub const TAG_LEN: usize = 16;

pub const COMP_NONE: u8 = 0;
pub const COMP_ZSTD: u8 = 1;
pub const ZSTD_LEVEL: i32 = 3;

/// Identifiant réservé au bloc entièrement nul (jamais stocké).
pub const ZERO_ID: [u8; 32] = [0u8; 32];

#[derive(Clone)]
pub struct Keys {
    pub master: [u8; 32],
    id_key: [u8; 32],
    cipher: XChaCha20Poly1305,
}

impl Keys {
    pub fn from_master(master: [u8; 32]) -> Keys {
        let id_key = blake3::derive_key(CTX_CHUNK_ID, &master);
        let enc_key = blake3::derive_key(CTX_ENCRYPTION, &master);
        Keys { master, id_key, cipher: XChaCha20Poly1305::new(Key::from_slice(&enc_key)) }
    }

    /// Identifiant d'un bloc : BLAKE3 à clé sur le clair ; le bloc nul a l'identifiant réservé.
    pub fn chunk_id(&self, data: &[u8]) -> [u8; 32] {
        if is_zero(data) {
            return ZERO_ID;
        }
        let mut id: [u8; 32] = *blake3::keyed_hash(&self.id_key, data).as_bytes();
        if id == ZERO_ID {
            // probabilité nulle en pratique ; l'identifiant réservé n'est jamais attribué à un bloc non nul
            id[31] = 1;
        }
        id
    }

    fn seal(&self, magic: &[u8; 8], aad: &[u8], comp: u8, data: &[u8]) -> Result<Vec<u8>> {
        let mut nonce = [0u8; NONCE_LEN];
        rand::rngs::OsRng.fill_bytes(&mut nonce);
        let mut plain = Vec::with_capacity(data.len() + 1);
        plain.push(comp);
        plain.extend_from_slice(data);
        let ct = self
            .cipher
            .encrypt(XNonce::from_slice(&nonce), Payload { msg: &plain, aad })
            .map_err(|_| anyhow!("chiffrement impossible"))?;
        let mut out = Vec::with_capacity(8 + NONCE_LEN + ct.len());
        out.extend_from_slice(magic);
        out.extend_from_slice(&nonce);
        out.extend_from_slice(&ct);
        Ok(out)
    }

    fn open(&self, magic: &[u8; 8], aad: &[u8], sealed: &[u8], what: &str) -> Result<Vec<u8>> {
        if sealed.len() < 8 + NONCE_LEN + TAG_LEN + 1 || &sealed[..8] != magic {
            bail!("{what} : en-tête invalide");
        }
        let nonce = XNonce::from_slice(&sealed[8..8 + NONCE_LEN]);
        let plain = self
            .cipher
            .decrypt(nonce, Payload { msg: &sealed[8 + NONCE_LEN..], aad })
            .map_err(|_| anyhow!("{what} : authentification refusée (clé fausse ou données altérées)"))?;
        decompress(plain[0], &plain[1..]).with_context(|| what.to_string())
    }

    /// Chiffre un bloc (compression zstd si elle fait gagner de la place).
    pub fn seal_chunk(&self, id: &[u8; 32], data: &[u8]) -> Result<Vec<u8>> {
        let (comp, payload) = compress(data)?;
        self.seal(CHUNK_MAGIC, &chunk_aad(id), comp, payload.as_deref().unwrap_or(data))
    }

    pub fn open_chunk(&self, id: &[u8; 32], sealed: &[u8]) -> Result<Vec<u8>> {
        self.open(CHUNK_MAGIC, &chunk_aad(id), sealed, &format!("bloc {}", hex::encode(id)))
    }

    /// Chiffre un objet (index, blob, manifeste) lié à son chemin relatif dans le dépôt.
    pub fn seal_object(&self, rel_path: &str, data: &[u8]) -> Result<Vec<u8>> {
        let (comp, payload) = compress(data)?;
        self.seal(OBJECT_MAGIC, &object_aad(rel_path), comp, payload.as_deref().unwrap_or(data))
    }

    pub fn open_object(&self, rel_path: &str, sealed: &[u8]) -> Result<Vec<u8>> {
        self.open(OBJECT_MAGIC, &object_aad(rel_path), sealed, rel_path)
    }
}

pub fn chunk_aad(id: &[u8; 32]) -> Vec<u8> {
    let mut a = b"kastel-chunk:".to_vec();
    a.extend_from_slice(id);
    a
}

pub fn object_aad(rel_path: &str) -> Vec<u8> {
    let mut a = b"kastel-object:".to_vec();
    a.extend_from_slice(rel_path.as_bytes());
    a
}

pub fn key_wrap_aad(repo_id: &str) -> Vec<u8> {
    format!("kastel-repo-key:{repo_id}").into_bytes()
}

fn compress(data: &[u8]) -> Result<(u8, Option<Vec<u8>>)> {
    let c = zstd::bulk::compress(data, ZSTD_LEVEL).context("compression zstd")?;
    if c.len() < data.len() {
        Ok((COMP_ZSTD, Some(c)))
    } else {
        Ok((COMP_NONE, None))
    }
}

fn decompress(comp: u8, data: &[u8]) -> Result<Vec<u8>> {
    match comp {
        COMP_NONE => Ok(data.to_vec()),
        COMP_ZSTD => {
            let mut d = zstd::stream::read::Decoder::new(data)?;
            let mut out = Vec::new();
            std::io::Read::read_to_end(&mut d, &mut out).context("décompression zstd")?;
            Ok(out)
        }
        o => bail!("algorithme de compression inconnu ({o})"),
    }
}

pub fn is_zero(data: &[u8]) -> bool {
    let (pre, mid, post) = unsafe { data.align_to::<u128>() };
    pre.iter().all(|&b| b == 0) && mid.iter().all(|&w| w == 0) && post.iter().all(|&b| b == 0)
}

#[derive(Clone, Copy, Debug, serde::Serialize, serde::Deserialize, PartialEq, Eq)]
pub struct KdfParams {
    pub m_cost_kib: u32,
    pub t_cost: u32,
    pub p_cost: u32,
}

impl Default for KdfParams {
    fn default() -> Self {
        KdfParams { m_cost_kib: 64 * 1024, t_cost: 3, p_cost: 1 }
    }
}

pub fn derive_wrapping_key(passphrase: &[u8], salt: &[u8], p: KdfParams) -> Result<[u8; 32]> {
    if passphrase.is_empty() {
        bail!("phrase secrète vide");
    }
    let params = Params::new(p.m_cost_kib, p.t_cost, p.p_cost, Some(32)).map_err(|e| anyhow!("argon2 : {e}"))?;
    let a = Argon2::new(Algorithm::Argon2id, Version::V0x13, params);
    let mut out = [0u8; 32];
    a.hash_password_into(passphrase, salt, &mut out).map_err(|e| anyhow!("argon2 : {e}"))?;
    Ok(out)
}

/// Enveloppe la clé maîtresse : renvoie (nonce, texte chiffré).
pub fn wrap_key(wrapping: &[u8; 32], master: &[u8; 32], aad: &[u8]) -> Result<([u8; NONCE_LEN], Vec<u8>)> {
    let c = XChaCha20Poly1305::new(Key::from_slice(wrapping));
    let mut nonce = [0u8; NONCE_LEN];
    rand::rngs::OsRng.fill_bytes(&mut nonce);
    let ct = c
        .encrypt(XNonce::from_slice(&nonce), Payload { msg: master, aad })
        .map_err(|_| anyhow!("enveloppe de clé impossible"))?;
    Ok((nonce, ct))
}

pub fn unwrap_key(wrapping: &[u8; 32], nonce: &[u8], ct: &[u8], aad: &[u8]) -> Result<[u8; 32]> {
    if nonce.len() != NONCE_LEN {
        bail!("nonce de clé invalide");
    }
    let c = XChaCha20Poly1305::new(Key::from_slice(wrapping));
    let k = c
        .decrypt(XNonce::from_slice(nonce), Payload { msg: ct, aad })
        .map_err(|_| anyhow!("phrase secrète incorrecte"))?;
    k.try_into().map_err(|_| anyhow!("clé maîtresse de taille invalide"))
}

pub fn random_bytes<const N: usize>() -> [u8; N] {
    let mut b = [0u8; N];
    rand::rngs::OsRng.fill_bytes(&mut b);
    b
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn chunk_roundtrip_and_tamper() {
        let k = Keys::from_master(random_bytes());
        let data = vec![7u8; 100_000];
        let id = k.chunk_id(&data);
        let s = k.seal_chunk(&id, &data).unwrap();
        assert!(s.len() < data.len(), "compressé");
        assert_eq!(k.open_chunk(&id, &s).unwrap(), data);
        let mut bad = s.clone();
        let n = bad.len() - 3;
        bad[n] ^= 1;
        assert!(k.open_chunk(&id, &bad).is_err());
        // un bloc ne peut pas être présenté sous un autre identifiant
        assert!(k.open_chunk(&[9u8; 32], &s).is_err());
    }

    #[test]
    fn incompressible_stored_raw() {
        let k = Keys::from_master(random_bytes());
        let data: Vec<u8> = (0..65536).map(|_| rand::random::<u8>()).collect();
        let id = k.chunk_id(&data);
        let s = k.seal_chunk(&id, &data).unwrap();
        assert_eq!(s.len(), 8 + NONCE_LEN + 1 + data.len() + TAG_LEN);
        assert_eq!(k.open_chunk(&id, &s).unwrap(), data);
    }

    #[test]
    fn ids_keyed_and_zero() {
        let a = Keys::from_master([1; 32]);
        let b = Keys::from_master([2; 32]);
        assert_ne!(a.chunk_id(b"abc"), b.chunk_id(b"abc"));
        assert_eq!(a.chunk_id(b"abc"), a.chunk_id(b"abc"));
        assert_eq!(a.chunk_id(&[0u8; 4096]), ZERO_ID);
    }

    #[test]
    fn object_bound_to_path() {
        let k = Keys::from_master(random_bytes());
        let s = k.seal_object("points/a/b/manifest.kpt", b"{}").unwrap();
        assert_eq!(k.open_object("points/a/b/manifest.kpt", &s).unwrap(), b"{}");
        assert!(k.open_object("points/a/c/manifest.kpt", &s).is_err());
    }

    #[test]
    fn key_wrap() {
        let p = KdfParams { m_cost_kib: 1024, t_cost: 1, p_cost: 1 };
        let salt = random_bytes::<16>();
        let w = derive_wrapping_key(b"secret", &salt, p).unwrap();
        let m = random_bytes::<32>();
        let (n, ct) = wrap_key(&w, &m, b"x").unwrap();
        assert_eq!(unwrap_key(&w, &n, &ct, b"x").unwrap(), m);
        let w2 = derive_wrapping_key(b"autre", &salt, p).unwrap();
        assert!(unwrap_key(&w2, &n, &ct, b"x").is_err());
    }
}
