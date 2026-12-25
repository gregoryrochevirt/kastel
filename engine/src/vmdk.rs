//! Écriture d'un VMDK « streamOptimized » (spécification VMware Virtual Disk Format 5.0).
//!
//! Structure produite : en-tête (gdOffset = GD_AT_END) | descripteur | grains compressés (marqueur
//! lba + taille, données zlib, complétés au secteur) avec, après chaque groupe de 512 grains, le marqueur GT et la
//! table de grains | marqueur GD et répertoire de grains | marqueur de pied et copie de l'en-tête (gdOffset réel) |
//! marqueur de fin de flux.

use std::io::{self, Write};

use anyhow::Result;
use flate2::write::ZlibEncoder;
use flate2::Compression;

pub const SECTOR: u64 = 512;
pub const GRAIN_SECTORS: u64 = 128; // 64 Kio
pub const GRAIN_BYTES: usize = (GRAIN_SECTORS * SECTOR) as usize;
pub const GTES_PER_GT: u64 = 512;
pub const GD_AT_END: u64 = 0xFFFF_FFFF_FFFF_FFFF;
const MAGIC: u32 = 0x564d_444b; // "KDMV"
const FLAGS: u32 = 0x0001 | 0x1_0000 | 0x2_0000; // détection des fins de ligne, grains compressés, marqueurs
const MARKER_EOS: u32 = 0;
const MARKER_GT: u32 = 1;
const MARKER_GD: u32 = 2;
const MARKER_FOOTER: u32 = 3;
const OVERHEAD_ALIGN: u64 = 128;

/// Compresse un grain (zlib) ; renvoie None si le grain est entièrement nul.
pub fn compress_grain(data: &[u8]) -> io::Result<Option<Vec<u8>>> {
    if crate::crypto::is_zero(data) {
        return Ok(None);
    }
    let mut e = ZlibEncoder::new(Vec::with_capacity(data.len() / 2), Compression::fast());
    e.write_all(data)?;
    if data.len() < GRAIN_BYTES {
        e.write_all(&vec![0u8; GRAIN_BYTES - data.len()])?;
    }
    Ok(Some(e.finish()?))
}

pub struct StreamVmdk<W: Write> {
    out: W,
    pos: u64, // en octets, toujours multiple de 512 entre deux écritures
    capacity_sectors: u64,
    gt: Vec<u32>,
    gd: Vec<u32>,
    flushed_gts: u64,
    header: [u8; 512],
}

fn header_bytes(capacity_sectors: u64, desc_sectors: u64, overhead: u64, gd_offset: u64) -> [u8; 512] {
    let mut h = [0u8; 512];
    h[0..4].copy_from_slice(&MAGIC.to_le_bytes());
    h[4..8].copy_from_slice(&3u32.to_le_bytes());
    h[8..12].copy_from_slice(&FLAGS.to_le_bytes());
    h[12..20].copy_from_slice(&capacity_sectors.to_le_bytes());
    h[20..28].copy_from_slice(&GRAIN_SECTORS.to_le_bytes());
    h[28..36].copy_from_slice(&1u64.to_le_bytes()); // descriptorOffset
    h[36..44].copy_from_slice(&desc_sectors.to_le_bytes());
    h[44..48].copy_from_slice(&(GTES_PER_GT as u32).to_le_bytes());
    h[48..56].copy_from_slice(&0u64.to_le_bytes()); // rgdOffset
    h[56..64].copy_from_slice(&gd_offset.to_le_bytes());
    h[64..72].copy_from_slice(&overhead.to_le_bytes());
    h[72] = 0; // uncleanShutdown
    h[73] = b'\n';
    h[74] = b' ';
    h[75] = b'\r';
    h[76] = b'\n';
    h[77..79].copy_from_slice(&1u16.to_le_bytes()); // compressAlgorithm = deflate
    h
}

pub fn descriptor(capacity_sectors: u64, file_name: &str, adapter: &str) -> String {
    let cid = u32::from_le_bytes(crate::crypto::random_bytes::<4>()) | 1;
    let cyl = (capacity_sectors / (255 * 63)).clamp(1, 65535);
    format!(
        "# Disk DescriptorFile\nversion=1\nencoding=\"UTF-8\"\nCID={cid:08x}\nparentCID=ffffffff\n\
createType=\"streamOptimized\"\n\n# Extent description\nRW {capacity_sectors} SPARSE \"{file_name}\"\n\n\
# The Disk Data Base\n#DDB\n\nddb.adapterType = \"{adapter}\"\nddb.geometry.cylinders = \"{cyl}\"\n\
ddb.geometry.heads = \"255\"\nddb.geometry.sectors = \"63\"\nddb.virtualHWVersion = \"4\"\n"
    )
}

impl<W: Write> StreamVmdk<W> {
    pub fn new(mut out: W, capacity_bytes: u64, file_name: &str, adapter: &str) -> Result<StreamVmdk<W>> {
        let capacity_sectors = capacity_bytes.div_ceil(SECTOR);
        let desc = descriptor(capacity_sectors, file_name, adapter);
        let desc_sectors = (desc.len() as u64).div_ceil(SECTOR).max(1);
        let overhead = (1 + desc_sectors).div_ceil(OVERHEAD_ALIGN) * OVERHEAD_ALIGN;
        let header = header_bytes(capacity_sectors, desc_sectors, overhead, GD_AT_END);
        out.write_all(&header)?;
        let mut d = desc.into_bytes();
        d.resize((desc_sectors * SECTOR) as usize, 0);
        out.write_all(&d)?;
        let pad = (overhead - 1 - desc_sectors) * SECTOR;
        out.write_all(&vec![0u8; pad as usize])?;
        let grains = capacity_sectors.div_ceil(GRAIN_SECTORS);
        Ok(StreamVmdk {
            out,
            pos: overhead * SECTOR,
            capacity_sectors,
            gt: vec![0u32; grains as usize],
            gd: Vec::new(),
            flushed_gts: 0,
            header,
        })
    }

    fn sector(&self) -> u64 {
        self.pos / SECTOR
    }

    fn write_padded(&mut self, b: &[u8]) -> Result<()> {
        self.out.write_all(b)?;
        let rem = (b.len() as u64) % SECTOR;
        let pad = if rem == 0 { 0 } else { SECTOR - rem };
        self.out.write_all(&vec![0u8; pad as usize])?;
        self.pos += b.len() as u64 + pad;
        Ok(())
    }

    fn marker(&mut self, val: u64, kind: u32) -> Result<()> {
        let mut m = [0u8; 512];
        m[0..8].copy_from_slice(&val.to_le_bytes());
        m[12..16].copy_from_slice(&kind.to_le_bytes());
        self.write_padded(&m)
    }

    /// Écrit les tables de grains de tous les groupes strictement avant `upto_gt`.
    fn flush_gts(&mut self, upto_gt: u64) -> Result<()> {
        while self.flushed_gts < upto_gt {
            let g = self.flushed_gts as usize;
            self.marker(GTES_PER_GT * 4 / SECTOR, MARKER_GT)?;
            self.gd.push(self.sector() as u32);
            let mut t = vec![0u8; (GTES_PER_GT * 4) as usize];
            let base = g * GTES_PER_GT as usize;
            for k in 0..GTES_PER_GT as usize {
                if let Some(v) = self.gt.get(base + k) {
                    t[k * 4..k * 4 + 4].copy_from_slice(&v.to_le_bytes());
                }
            }
            self.write_padded(&t)?;
            self.flushed_gts += 1;
        }
        Ok(())
    }

    /// Ajoute un grain compressé (numéro de grain croissant).
    pub fn write_grain(&mut self, grain_no: u64, compressed: &[u8]) -> Result<()> {
        self.flush_gts(grain_no / GTES_PER_GT)?;
        if self.sector() > u32::MAX as u64 {
            anyhow::bail!("VMDK trop grand pour des entrées de table de 32 bits");
        }
        self.gt[grain_no as usize] = self.sector() as u32;
        let mut b = Vec::with_capacity(12 + compressed.len());
        b.extend_from_slice(&(grain_no * GRAIN_SECTORS).to_le_bytes());
        b.extend_from_slice(&(compressed.len() as u32).to_le_bytes());
        b.extend_from_slice(compressed);
        self.write_padded(&b)
    }

    pub fn finish(mut self) -> Result<W> {
        let n_gts = (self.gt.len() as u64).div_ceil(GTES_PER_GT);
        self.flush_gts(n_gts)?;
        let gd_bytes = (self.gd.len() * 4) as u64;
        self.marker(gd_bytes.div_ceil(SECTOR), MARKER_GD)?;
        let gd_offset = self.sector();
        let gd: Vec<u8> = self.gd.iter().flat_map(|v| v.to_le_bytes()).collect();
        self.write_padded(&gd)?;
        self.marker(1, MARKER_FOOTER)?;
        let desc_sectors = u64::from_le_bytes(self.header[36..44].try_into().unwrap());
        let overhead = u64::from_le_bytes(self.header[64..72].try_into().unwrap());
        let footer = header_bytes(self.capacity_sectors, desc_sectors, overhead, gd_offset);
        self.write_padded(&footer)?;
        self.marker(0, MARKER_EOS)?;
        self.out.flush()?;
        Ok(self.out)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn header_layout() {
        let h = header_bytes(2048, 1, 128, GD_AT_END);
        assert_eq!(&h[0..4], b"KDMV");
        assert_eq!(u64::from_le_bytes(h[56..64].try_into().unwrap()), GD_AT_END);
        assert_eq!(u16::from_le_bytes(h[77..79].try_into().unwrap()), 1);
    }

    #[test]
    fn structure_sizes() {
        let mut w = StreamVmdk::new(Vec::new(), 3 * 1024 * 1024, "x.vmdk", "lsilogic").unwrap();
        let g = compress_grain(&vec![1u8; GRAIN_BYTES]).unwrap().unwrap();
        w.write_grain(5, &g).unwrap();
        let v = w.finish().unwrap();
        assert_eq!(v.len() % 512, 0);
        // fin de flux : 512 octets nuls
        assert!(v[v.len() - 512..].iter().all(|b| *b == 0));
        // pied : marqueur de type 3 puis en-tête avec gdOffset réel
        let fm = &v[v.len() - 1536..v.len() - 1024];
        assert_eq!(u32::from_le_bytes(fm[12..16].try_into().unwrap()), MARKER_FOOTER);
        let f = &v[v.len() - 1024..v.len() - 512];
        assert_eq!(&f[0..4], b"KDMV");
        assert_ne!(u64::from_le_bytes(f[56..64].try_into().unwrap()), GD_AT_END);
    }
}
