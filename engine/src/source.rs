//! Sources de lecture d'un disque : image brute locale (`file:/chemin`) ou HTTP(S) par plages.

use std::fs::File;
use std::os::unix::fs::FileExt;

use anyhow::{bail, Context, Result};

use crate::http::{Client, HttpOpts};

pub trait Source: Send {
    /// Remplit `buf` avec les octets à partir de `off` (au-delà de la fin d'un fichier : zéros).
    fn read_at(&mut self, off: u64, buf: &mut [u8]) -> Result<()>;
}

pub struct FileSource {
    f: File,
}

impl Source for FileSource {
    fn read_at(&mut self, off: u64, buf: &mut [u8]) -> Result<()> {
        let mut pos = 0;
        while pos < buf.len() {
            let n = self.f.read_at(&mut buf[pos..], off + pos as u64)?;
            if n == 0 {
                buf[pos..].fill(0);
                break;
            }
            pos += n;
        }
        Ok(())
    }
}

pub struct HttpSource {
    c: Client,
}

impl Source for HttpSource {
    fn read_at(&mut self, off: u64, buf: &mut [u8]) -> Result<()> {
        self.c.get_range(off, buf)
    }
}

pub fn open(url: &str, opts: &HttpOpts) -> Result<Box<dyn Source>> {
    if let Some(p) = url.strip_prefix("file:") {
        let f = File::open(p).with_context(|| format!("ouverture de {p}"))?;
        Ok(Box::new(FileSource { f }))
    } else if url.starts_with("https://") || url.starts_with("http://") {
        Ok(Box::new(HttpSource { c: Client::new(url, opts.clone())? }))
    } else {
        bail!("source non prise en charge : {url} (file:/chemin, http:// ou https://)")
    }
}
