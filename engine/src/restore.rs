//! Restauration d'un disque : image brute, VMDK streamOptimized, envoi HTTP (bail NFC ESXi).

use std::fs::{File, OpenOptions};
use std::io::{self, Write};
use std::os::unix::fs::FileExt;
use std::path::Path;

use anyhow::{bail, Context, Result};
use serde::Serialize;

use crate::crypto::ZERO_ID;
use crate::http::{Client, HttpOpts};
use crate::index::DiskIndex;
use crate::repo::Repo;
use crate::util::{parallel_ordered, Progress};
use crate::vmdk::{compress_grain, StreamVmdk, GRAIN_BYTES};

#[derive(Serialize, Debug)]
pub struct RestoreStats {
    pub vm: String,
    pub point: String,
    pub disk_key: u32,
    pub capacity: u64,
    pub format: String,
    pub bytes_out: u64,
    pub chunks_read: u64,
    pub seconds: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub http_status: Option<u16>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sha256: Option<String>,
}

pub struct Ctx<'a> {
    pub repo: &'a Repo,
    pub vm: &'a str,
    pub point: &'a str,
    pub disk_key: u32,
    pub threads: usize,
    pub quiet: bool,
}

impl Ctx<'_> {
    pub fn index(&self) -> Result<DiskIndex> {
        if !self.repo.is_committed(self.vm, self.point) {
            bail!("point inexistant ou non validé : {}/{}", self.vm, self.point);
        }
        self.repo.get_index(self.vm, self.point, self.disk_key).with_context(|| format!("disque {}", self.disk_key))
    }
}

/// Image brute vers un fichier (creux : les blocs nuls ne sont pas écrits).
pub fn raw_to_file(c: &Ctx, out: &Path) -> Result<u64> {
    let idx = c.index()?;
    let f = OpenOptions::new().create(true).write(true).truncate(true).open(out)
        .with_context(|| format!("création de {}", out.display()))?;
    f.set_len(idx.capacity)?;
    let prog = Progress::new(idx.capacity, c.quiet);
    parallel_ordered(
        idx.ids.len(),
        c.threads,
        c.threads * 4,
        |i| {
            let id = idx.ids[i];
            let len = idx.chunk_len(i);
            if id != ZERO_ID {
                let d = c.repo.get_chunk(&id, len)?;
                f.write_all_at(&d, i as u64 * idx.chunk_size as u64)?;
            }
            prog.add(len as u64);
            Ok(())
        },
        |_, _| Ok(()),
    )?;
    f.sync_all()?;
    prog.finish();
    Ok(idx.capacity)
}

/// Image brute en flux (zéros compris).
pub fn raw_to_writer(c: &Ctx, w: &mut dyn Write) -> Result<u64> {
    let idx = c.index()?;
    let prog = Progress::new(idx.capacity, c.quiet);
    let mut n = 0u64;
    parallel_ordered(
        idx.ids.len(),
        c.threads,
        c.threads * 4,
        |i| c.repo.get_chunk(&idx.ids[i], idx.chunk_len(i)),
        |_, d| {
            w.write_all(&d)?;
            n += d.len() as u64;
            prog.add(d.len() as u64);
            Ok(())
        },
    )?;
    w.flush()?;
    prog.finish();
    Ok(n)
}

/// VMDK streamOptimized vers un flux d'écriture ; renvoie le nombre d'octets produits.
pub fn vmdk_to_writer(c: &Ctx, w: &mut dyn Write, file_name: &str, adapter: &str) -> Result<u64> {
    let idx = c.index()?;
    let prog = Progress::new(idx.capacity, c.quiet);
    let counter = CountW { inner: w, n: 0 };
    let mut sv = StreamVmdk::new(counter, idx.capacity, file_name, adapter)?;
    let gpc = (idx.chunk_size as usize / GRAIN_BYTES) as u64; // grains par bloc
    parallel_ordered(
        idx.ids.len(),
        c.threads,
        c.threads * 4,
        |i| -> Result<Vec<(u64, Vec<u8>)>> {
            let id = idx.ids[i];
            let len = idx.chunk_len(i);
            let mut v = Vec::new();
            if id != ZERO_ID {
                let d = c.repo.get_chunk(&id, len)?;
                for (g, part) in d.chunks(GRAIN_BYTES).enumerate() {
                    if let Some(z) = compress_grain(part)? {
                        v.push((i as u64 * gpc + g as u64, z));
                    }
                }
            }
            prog.add(len as u64);
            Ok(v)
        },
        |_, grains| {
            for (g, z) in grains {
                sv.write_grain(g, &z)?;
            }
            Ok(())
        },
    )?;
    let cw = sv.finish()?;
    prog.finish();
    Ok(cw.n)
}

pub struct CountW<'a> {
    pub inner: &'a mut dyn Write,
    pub n: u64,
}

impl Write for CountW<'_> {
    fn write(&mut self, b: &[u8]) -> io::Result<usize> {
        let k = self.inner.write(b)?;
        self.n += k as u64;
        Ok(k)
    }
    fn flush(&mut self) -> io::Result<()> {
        self.inner.flush()
    }
}

pub struct UploadArgs<'a> {
    pub url: &'a str,
    pub method: &'a str,
    pub http: HttpOpts,
    pub format: &'a str,
    pub spool: Option<&'a Path>,
    pub file_name: &'a str,
    pub adapter: &'a str,
}

/// Envoie le disque en HTTP (corps chunked, ou longueur connue en passant par un fichier temporaire).
pub fn upload(c: &Ctx, u: &UploadArgs) -> Result<(u16, u64)> {
    let mut client = Client::new(u.url, u.http.clone())?;
    let ctype = match u.format {
        "vmdk-stream" => "application/x-vnd.vmware-streamVmdk",
        "raw" => "application/octet-stream",
        f => bail!("format inconnu : {f}"),
    };
    let extra = vec![("Content-Type".to_string(), ctype.to_string())];
    let produce = |w: &mut dyn Write| -> Result<u64> {
        if u.format == "raw" { raw_to_writer(c, w) } else { vmdk_to_writer(c, w, u.file_name, u.adapter) }
    };
    let (status, body, n) = match u.spool {
        Some(dir) => {
            std::fs::create_dir_all(dir)?;
            let tmp = dir.join(format!(".kastel-spool-{}", hex::encode(crate::crypto::random_bytes::<6>())));
            let res = (|| -> Result<(u16, String, u64)> {
                let mut f = io::BufWriter::new(File::create(&tmp)?);
                let n = produce(&mut f)?;
                f.flush()?;
                drop(f);
                let quiet = c.quiet;
                let prog = Progress::new(n, quiet);
                let (st, b) = client.send(u.method, &extra, Some(n), &mut |w| {
                    let mut f = File::open(&tmp)?;
                    let mut buf = vec![0u8; 1 << 20];
                    loop {
                        let k = io::Read::read(&mut f, &mut buf)?;
                        if k == 0 {
                            break;
                        }
                        w.write_all(&buf[..k])?;
                        prog.add(k as u64);
                    }
                    Ok(())
                })?;
                prog.finish();
                Ok((st, b, n))
            })();
            let _ = std::fs::remove_file(&tmp);
            res?
        }
        None => {
            let mut n = 0;
            let (st, b) = client.send(u.method, &extra, None, &mut |w| {
                n = produce(w)?;
                Ok(())
            })?;
            (st, b, n)
        }
    };
    if !(200..300).contains(&status) {
        bail!("envoi refusé : HTTP {status} {}", body.chars().take(300).collect::<String>());
    }
    Ok((status, n))
}
