//! Montage FUSE en lecture seule d'un point : un fichier disk-<clé>.img par disque, lu à la demande depuis
//! les blocs du dépôt (cache LRU des blocs déchiffrés).

use std::collections::{HashMap, VecDeque};
use std::ffi::OsStr;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, SystemTime};

use anyhow::{bail, Context, Result};
use fuser::{FileAttr, FileType, Filesystem, MountOption, ReplyAttr, ReplyData, ReplyDirectory, ReplyEntry, ReplyOpen, Request};

use crate::index::DiskIndex;
use crate::repo::Repo;

const TTL: Duration = Duration::from_secs(3600);
const ROOT: u64 = 1;

pub struct PointFs {
    repo: Arc<Repo>,
    disks: Vec<(String, DiskIndex)>,
    cache: HashMap<[u8; 32], Arc<Vec<u8>>>,
    order: VecDeque<[u8; 32]>,
    cache_max: usize,
    uid: u32,
    gid: u32,
    time: SystemTime,
}

impl PointFs {
    pub fn new(repo: Arc<Repo>, vm: &str, point: &str, cache_chunks: usize) -> Result<PointFs> {
        if !repo.is_committed(vm, point) {
            bail!("point inexistant ou non validé : {vm}/{point}");
        }
        let mut disks = Vec::new();
        for k in repo.disk_keys(vm, point)? {
            disks.push((format!("disk-{k}.img"), repo.get_index(vm, point, k)?));
        }
        let time = std::fs::metadata(repo.root.join(Repo::manifest_rel(vm, point)))
            .and_then(|m| m.modified())
            .unwrap_or(SystemTime::UNIX_EPOCH);
        Ok(PointFs {
            repo,
            disks,
            cache: HashMap::new(),
            order: VecDeque::new(),
            cache_max: cache_chunks.max(4),
            uid: unsafe { libc::getuid() },
            gid: unsafe { libc::getgid() },
            time,
        })
    }

    fn attr(&self, ino: u64) -> Option<FileAttr> {
        let (kind, size, perm, nlink) = if ino == ROOT {
            (FileType::Directory, 0, 0o555, 2)
        } else {
            let d = self.disks.get((ino - 2) as usize)?;
            (FileType::RegularFile, d.1.capacity, 0o444, 1)
        };
        Some(FileAttr {
            ino,
            size,
            blocks: size.div_ceil(512),
            atime: self.time,
            mtime: self.time,
            ctime: self.time,
            crtime: self.time,
            kind,
            perm,
            nlink,
            uid: self.uid,
            gid: self.gid,
            rdev: 0,
            blksize: 65536,
            flags: 0,
        })
    }

    fn chunk(&mut self, id: [u8; 32], len: usize) -> Result<Arc<Vec<u8>>> {
        if let Some(c) = self.cache.get(&id) {
            return Ok(c.clone());
        }
        let d = Arc::new(self.repo.get_chunk(&id, len)?);
        if self.cache.len() >= self.cache_max {
            if let Some(old) = self.order.pop_front() {
                self.cache.remove(&old);
            }
        }
        self.cache.insert(id, d.clone());
        self.order.push_back(id);
        Ok(d)
    }

    pub fn read_range(&mut self, disk: usize, off: u64, size: usize) -> Result<Vec<u8>> {
        let idx = self.disks[disk].1.clone();
        if off >= idx.capacity {
            return Ok(Vec::new());
        }
        let end = (off + size as u64).min(idx.capacity);
        let cs = idx.chunk_size as u64;
        let mut out = Vec::with_capacity((end - off) as usize);
        let mut p = off;
        while p < end {
            let i = (p / cs) as usize;
            let within = (p % cs) as usize;
            let len = idx.chunk_len(i);
            let take = ((len - within) as u64).min(end - p) as usize;
            if idx.ids[i] == crate::crypto::ZERO_ID {
                out.resize(out.len() + take, 0);
            } else {
                let c = self.chunk(idx.ids[i], len)?;
                out.extend_from_slice(&c[within..within + take]);
            }
            p += take as u64;
        }
        Ok(out)
    }
}

impl Filesystem for PointFs {
    fn lookup(&mut self, _req: &Request<'_>, parent: u64, name: &OsStr, reply: ReplyEntry) {
        if parent != ROOT {
            return reply.error(libc::ENOENT);
        }
        match self.disks.iter().position(|(n, _)| OsStr::new(n) == name) {
            Some(i) => reply.entry(&TTL, &self.attr(i as u64 + 2).unwrap(), 0),
            None => reply.error(libc::ENOENT),
        }
    }

    fn getattr(&mut self, _req: &Request<'_>, ino: u64, _fh: Option<u64>, reply: ReplyAttr) {
        match self.attr(ino) {
            Some(a) => reply.attr(&TTL, &a),
            None => reply.error(libc::ENOENT),
        }
    }

    fn open(&mut self, _req: &Request<'_>, ino: u64, flags: i32, reply: ReplyOpen) {
        if self.attr(ino).is_none() {
            return reply.error(libc::ENOENT);
        }
        if flags & libc::O_ACCMODE != libc::O_RDONLY {
            return reply.error(libc::EROFS);
        }
        reply.opened(0, 0)
    }

    fn read(
        &mut self,
        _req: &Request<'_>,
        ino: u64,
        _fh: u64,
        offset: i64,
        size: u32,
        _flags: i32,
        _lock: Option<u64>,
        reply: ReplyData,
    ) {
        if ino < 2 || (ino - 2) as usize >= self.disks.len() || offset < 0 {
            return reply.error(libc::EINVAL);
        }
        match self.read_range((ino - 2) as usize, offset as u64, size as usize) {
            Ok(d) => reply.data(&d),
            Err(e) => {
                eprintln!("{}", serde_json::json!({"warning": format!("lecture : {e:#}")}));
                reply.error(libc::EIO)
            }
        }
    }

    fn readdir(&mut self, _req: &Request<'_>, ino: u64, _fh: u64, offset: i64, mut reply: ReplyDirectory) {
        if ino != ROOT {
            return reply.error(libc::ENOTDIR);
        }
        let mut entries = vec![(ROOT, FileType::Directory, ".".to_string()), (ROOT, FileType::Directory, "..".to_string())];
        for (i, (n, _)) in self.disks.iter().enumerate() {
            entries.push((i as u64 + 2, FileType::RegularFile, n.clone()));
        }
        for (k, (ino, kind, name)) in entries.into_iter().enumerate().skip(offset as usize) {
            if reply.add(ino, (k + 1) as i64, kind, name) {
                break;
            }
        }
        reply.ok()
    }
}

static STOP: AtomicBool = AtomicBool::new(false);

extern "C" fn on_signal(_: libc::c_int) {
    STOP.store(true, Ordering::SeqCst);
}

/// Monte le point et attend SIGTERM/SIGINT ou un démontage externe.
pub fn run(repo: Arc<Repo>, vm: &str, point: &str, mountpoint: &Path, allow_other: bool, cache_chunks: usize) -> Result<()> {
    let fs = PointFs::new(repo, vm, point, cache_chunks)?;
    let files: Vec<String> = fs.disks.iter().map(|(n, _)| n.clone()).collect();
    let mut opts = vec![MountOption::RO, MountOption::FSName(format!("kastel:{vm}/{point}")), MountOption::Subtype("kastel".into()),
                        MountOption::NoDev, MountOption::NoSuid, MountOption::NoExec];
    if allow_other {
        opts.push(MountOption::AllowOther);
    }
    unsafe {
        libc::signal(libc::SIGTERM, on_signal as *const () as libc::sighandler_t);
        libc::signal(libc::SIGINT, on_signal as *const () as libc::sighandler_t);
    }
    let session = fuser::spawn_mount2(fs, mountpoint, &opts).with_context(|| format!("montage FUSE sur {}", mountpoint.display()))?;
    println!("{}", serde_json::json!({"mounted": mountpoint, "vm": vm, "point": point, "files": files}));
    loop {
        if STOP.load(Ordering::SeqCst) || session.guard.is_finished() {
            break;
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    drop(session);
    Ok(())
}
