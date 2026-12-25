//! Index d'un disque : taille, taille de bloc, liste ordonnée des identifiants de blocs.
//!
//! Encodage (avant chiffrement) : "KIDX" | version u32 LE (1) | capacité u64 LE | taille de bloc u32 LE |
//! nombre de blocs u64 LE | identifiants (32 octets chacun). L'identifiant tout à zéro désigne un bloc nul.

use anyhow::{bail, Result};

use crate::crypto::ZERO_ID;

pub const MAGIC: &[u8; 4] = b"KIDX";

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DiskIndex {
    pub capacity: u64,
    pub chunk_size: u32,
    pub ids: Vec<[u8; 32]>,
}

pub fn chunk_count(capacity: u64, chunk_size: u32) -> u64 {
    capacity.div_ceil(chunk_size as u64)
}

impl DiskIndex {
    pub fn zeroed(capacity: u64, chunk_size: u32) -> DiskIndex {
        DiskIndex { capacity, chunk_size, ids: vec![ZERO_ID; chunk_count(capacity, chunk_size) as usize] }
    }

    /// Longueur réelle du bloc i (le dernier peut être plus court).
    pub fn chunk_len(&self, i: usize) -> usize {
        let cs = self.chunk_size as u64;
        let start = i as u64 * cs;
        (self.capacity - start).min(cs) as usize
    }

    pub fn encode(&self) -> Vec<u8> {
        let mut v = Vec::with_capacity(28 + self.ids.len() * 32);
        v.extend_from_slice(MAGIC);
        v.extend_from_slice(&1u32.to_le_bytes());
        v.extend_from_slice(&self.capacity.to_le_bytes());
        v.extend_from_slice(&self.chunk_size.to_le_bytes());
        v.extend_from_slice(&(self.ids.len() as u64).to_le_bytes());
        for id in &self.ids {
            v.extend_from_slice(id);
        }
        v
    }

    pub fn decode(b: &[u8]) -> Result<DiskIndex> {
        if b.len() < 28 || &b[..4] != MAGIC {
            bail!("index de disque invalide");
        }
        let ver = u32::from_le_bytes(b[4..8].try_into().unwrap());
        if ver != 1 {
            bail!("version d'index {ver} non prise en charge");
        }
        let capacity = u64::from_le_bytes(b[8..16].try_into().unwrap());
        let chunk_size = u32::from_le_bytes(b[16..20].try_into().unwrap());
        let n = u64::from_le_bytes(b[20..28].try_into().unwrap());
        if chunk_size == 0 || n != chunk_count(capacity, chunk_size) || b.len() as u64 != 28 + n * 32 {
            bail!("index de disque incohérent");
        }
        let ids = b[28..].chunks_exact(32).map(|c| c.try_into().unwrap()).collect();
        Ok(DiskIndex { capacity, chunk_size, ids })
    }

    pub fn zero_chunks(&self) -> usize {
        self.ids.iter().filter(|i| **i == ZERO_ID).count()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn roundtrip_and_partial_last() {
        let mut i = DiskIndex::zeroed(3 * 65536 + 512, 65536);
        assert_eq!(i.ids.len(), 4);
        assert_eq!(i.chunk_len(3), 512);
        i.ids[1] = [5; 32];
        let d = DiskIndex::decode(&i.encode()).unwrap();
        assert_eq!(d, i);
        assert_eq!(d.zero_chunks(), 3);
        let mut bad = i.encode();
        bad.pop();
        assert!(DiskIndex::decode(&bad).is_err());
    }
}
