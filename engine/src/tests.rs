//! Tests de bout en bout du moteur : sauvegarde depuis un fichier et depuis HTTP, incrémental, déduplication,
//! restauration brute et VMDK (contrôle par qemu-img), export OVF, gc, check, montage FUSE.

use std::fs;
use std::io::{Read, Write};
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::process::Command;

use crate::backup::{backup_disk, BackupArgs};
use crate::crypto::KdfParams;
use crate::http::HttpOpts;
use crate::repo::{KeySource, Repo};
use crate::restore::{self, Ctx};
use crate::testutil::tempdir;

const CS: u32 = 1 << 16;

fn kdf() -> KdfParams {
    KdfParams { m_cost_kib: 1024, t_cost: 1, p_cost: 1 }
}

/// Image de test : motifs variés, zones nulles, blocs répétés (déduplication).
fn make_image(p: &Path, size: usize) -> Vec<u8> {
    let mut v = vec![0u8; size];
    let mut x: u32 = 12345;
    for (i, b) in v.iter_mut().enumerate() {
        let chunk = i / CS as usize;
        if chunk % 5 == 1 {
            continue; // bloc nul
        }
        if chunk % 7 == 3 {
            *b = ((i % CS as usize) % 251) as u8; // contenu répété d'un bloc à l'autre
            continue;
        }
        x ^= x << 13;
        x ^= x >> 17;
        x ^= x << 5;
        *b = if chunk % 3 == 0 { (x & 0x0f) as u8 } else { x as u8 };
    }
    fs::write(p, &v).unwrap();
    v
}

fn args(vm: &str, point: &str, cap: u64, src: String, areas: Option<Vec<(u64, u64)>>, parent: Option<&str>) -> BackupArgs {
    BackupArgs {
        vm: vm.into(),
        point: point.into(),
        disk_key: 2000,
        capacity: cap,
        source: src,
        http: HttpOpts::default(),
        areas,
        parent: parent.map(|s| s.to_string()),
        threads: 3,
        quiet: true,
    }
}

fn manifest(cap: u64) -> serde_json::Value {
    serde_json::json!({"vm": {"name": "essai", "guest_id": "debian12_64Guest", "num_cpu": 1, "memory_mb": 512,
        "disks": [{"key": 2000, "capacity": cap, "controller": "pvscsi", "unit": 0}],
        "nics": [{"network": "VM Network", "type": "vmxnet3"}]}})
}

fn restore_raw(r: &Repo, vm: &str, p: &str, out: &Path) -> Vec<u8> {
    restore::raw_to_file(&Ctx { repo: r, vm, point: p, disk_key: 2000, threads: 2, quiet: true }, out).unwrap();
    fs::read(out).unwrap()
}

#[test]
fn full_incremental_dedup_gc_check() {
    let d = tempdir("e2e");
    let r = Repo::init(&d.join("repo"), b"phrase", CS, kdf()).unwrap();
    let img = d.join("disk.img");
    let size = 40 * CS as usize + 4096; // dernier bloc partiel
    let mut data = make_image(&img, size);
    let cap = size as u64;

    // complète, sans zones : tout le disque est lu
    let s1 = backup_disk(&r, &args("vm-1", "p1", cap, format!("file:{}", img.display()), None, None)).unwrap();
    assert_eq!(s1.chunks_total, 41);
    assert_eq!(s1.bytes_read, cap);
    assert!(s1.chunks_zero >= 8);
    // blocs répétés : écrits une fois
    assert!(s1.chunks_new < s1.chunks_total - s1.chunks_zero, "déduplication : {s1:?}");
    // un point sans manifeste n'existe pas
    assert!(r.manifest("vm-1", "p1").is_err());
    r.commit("vm-1", "p1", &manifest(cap)).unwrap();
    assert_eq!(restore_raw(&r, "vm-1", "p1", &d.join("r1.img")), data);

    // modification de 2 zones puis incrémental sur ces zones seulement
    for b in &mut data[5 * CS as usize + 10..5 * CS as usize + 20] {
        *b = 0xAB;
    }
    for b in &mut data[size - 100..] {
        *b = 0xCD;
    }
    fs::write(&img, &data).unwrap();
    let areas = vec![(5 * CS as u64 + 10, 10), ((size - 100) as u64, 100)];
    let s2 = backup_disk(&r, &args("vm-1", "p2", cap, format!("file:{}", img.display()), Some(areas), Some("p1"))).unwrap();
    assert_eq!(s2.chunks_read, 2);
    assert_eq!(s2.bytes_read, CS as u64 + 4096);
    assert_eq!(s2.chunks_new, 2);
    r.commit("vm-1", "p2", &manifest(cap)).unwrap();
    // chaque point est complet
    assert_eq!(restore_raw(&r, "vm-1", "p2", &d.join("r2.img")), data);
    let old = fs::read(d.join("r1.img")).unwrap();
    assert_ne!(old, data);

    // capacité différente du parent : refus
    assert!(backup_disk(&r, &args("vm-1", "p3", cap + 512, format!("file:{}", img.display()), None, Some("p1"))).is_err());
    // point déjà validé : refus
    assert!(backup_disk(&r, &args("vm-1", "p2", cap, format!("file:{}", img.display()), None, None)).is_err());

    // zones allouées sans parent : le reste est nul
    let s4 = backup_disk(&r, &args("vm-2", "a", cap, format!("file:{}", img.display()), Some(vec![(0, CS as u64)]), None)).unwrap();
    assert_eq!(s4.chunks_read, 1);
    r.commit("vm-2", "a", &manifest(cap)).unwrap();
    let r4 = restore_raw(&r, "vm-2", "a", &d.join("r4.img"));
    assert_eq!(&r4[..CS as usize], &data[..CS as usize]);
    assert!(r4[CS as usize..].iter().all(|b| *b == 0));

    // check complet
    let c = crate::gc::check(&r, true, true).unwrap();
    assert!(c.ok, "{c:?}");
    assert_eq!(c.points, 3);

    // gc après oubli de p1 : les 2 blocs remplacés dans p2 et absents ailleurs disparaissent
    let before = crate::gc::gc(&r, true).unwrap();
    assert_eq!(before.chunks_removed, 0);
    r.forget("vm-1", "p1").unwrap();
    let g = crate::gc::gc(&r, false).unwrap();
    assert_eq!(g.chunks_removed, 2, "{g:?}");
    assert_eq!(restore_raw(&r, "vm-1", "p2", &d.join("r2b.img")), data);
    assert!(crate::gc::check(&r, true, true).unwrap().ok);

    // altération d'un bloc : détectée par check --read-data
    let idx = r.get_index("vm-1", "p2", 2000).unwrap();
    let victim = idx.ids.iter().find(|i| **i != crate::crypto::ZERO_ID).unwrap();
    let vp = r.chunk_path(victim);
    let mut b = fs::read(&vp).unwrap();
    let n = b.len() - 1;
    b[n] ^= 0xff;
    fs::write(&vp, &b).unwrap();
    let c = crate::gc::check(&r, true, true).unwrap();
    assert!(!c.ok && c.corrupt.len() == 1);
    fs::remove_file(&vp).unwrap();
    let c = crate::gc::check(&r, false, true).unwrap();
    assert_eq!(c.missing.len(), 1);

    // réouverture par la clé exportée
    let kf = d.join("cle.json");
    fs::write(&kf, serde_json::to_vec(&r.export_key()).unwrap()).unwrap();
    let r2 = Repo::open(&d.join("repo"), &KeySource::KeyFile(kf)).unwrap();
    assert_eq!(r2.committed_points("vm-1").unwrap(), vec!["p2".to_string()]);
    fs::remove_dir_all(&d).unwrap();
}

fn qemu_img() -> Option<PathBuf> {
    let p = PathBuf::from("/usr/bin/qemu-img");
    p.exists().then_some(p)
}

#[test]
fn vmdk_stream_and_ovf_match_qemu() {
    let Some(q) = qemu_img() else {
        eprintln!("qemu-img absent : test VMDK non exécuté");
        return;
    };
    let d = tempdir("vmdk");
    let r = Repo::init(&d.join("repo"), b"pp", CS, kdf()).unwrap();
    let img = d.join("disk.img");
    // 40 Mio + 1 secteur : plus d'un groupe de 512 grains, dernier grain partiel
    let size = 40 * (1 << 20) + 512;
    let data = make_image(&img, size);
    backup_disk(&r, &args("vm-9", "p", size as u64, format!("file:{}", img.display()), None, None)).unwrap();
    r.commit("vm-9", "p", &manifest(size as u64)).unwrap();
    let vm = d.join("out.vmdk");
    let mut f = fs::File::create(&vm).unwrap();
    let n = restore::vmdk_to_writer(&Ctx { repo: &r, vm: "vm-9", point: "p", disk_key: 2000, threads: 3, quiet: true }, &mut f, "out.vmdk", "lsilogic").unwrap();
    drop(f);
    assert_eq!(n, fs::metadata(&vm).unwrap().len());
    let info = Command::new(&q).args(["info", "--output=json"]).arg(&vm).output().unwrap();
    let s = String::from_utf8_lossy(&info.stdout);
    assert!(s.contains("streamOptimized"), "{s}");
    let chk = Command::new(&q).arg("check").arg(&vm).output().unwrap();
    assert!(chk.status.success(), "qemu-img check : {}", String::from_utf8_lossy(&chk.stdout));
    let raw = d.join("back.raw");
    let conv = Command::new(&q).args(["convert", "-O", "raw"]).arg(&vm).arg(&raw).output().unwrap();
    assert!(conv.status.success(), "{}", String::from_utf8_lossy(&conv.stderr));
    let back = fs::read(&raw).unwrap();
    // qemu arrondit à la taille de la capacité en secteurs
    assert_eq!(&back[..size], &data[..]);
    assert!(back[size..].iter().all(|b| *b == 0));

    // export OVF autonome
    let o = d.join("export");
    let files = crate::ovf::export(&r, "vm-9", "p", &o, "ovf", 2, true).unwrap();
    assert_eq!(files.len(), 3);
    let mf = fs::read_to_string(o.join("essai.mf")).unwrap();
    assert!(mf.contains("SHA256(essai-disk2000.vmdk)= ") && mf.contains("SHA256(essai.ovf)= "));
    let ovf = fs::read_to_string(o.join("essai.ovf")).unwrap();
    assert!(ovf.contains(&format!("ovf:size=\"{}\"", fs::metadata(o.join("essai-disk2000.vmdk")).unwrap().len())));
    let conv = Command::new(&q).args(["compare", "-f", "vmdk", "-F", "raw"]).arg(o.join("essai-disk2000.vmdk")).arg(&img).output().unwrap();
    assert!(conv.status.success(), "{}", String::from_utf8_lossy(&conv.stdout));
    fs::remove_dir_all(&d).unwrap();
}

/// Petit serveur HTTP de test : sert un fichier avec Range, compte les requêtes, accepte un envoi.
fn http_server(file: PathBuf, uploads: PathBuf) -> (u16, std::thread::JoinHandle<()>) {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    let h = std::thread::spawn(move || {
        let data = fs::read(&file).unwrap();
        let mut served = 0;
        for s in l.incoming() {
            let mut s = s.unwrap();
            let mut rd = std::io::BufReader::new(s.try_clone().unwrap());
            loop {
                let mut line = String::new();
                if std::io::BufRead::read_line(&mut rd, &mut line).unwrap_or(0) == 0 {
                    break;
                }
                let mut hdr = Vec::new();
                loop {
                    let mut l = String::new();
                    std::io::BufRead::read_line(&mut rd, &mut l).unwrap();
                    if l.trim().is_empty() {
                        break;
                    }
                    hdr.push(l.trim().to_lowercase());
                }
                if line.starts_with("GET") {
                    served += 1;
                    if !hdr.iter().any(|h| h == "cookie: vmware_cgi_ticket=essai") {
                        s.write_all(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 3\r\n\r\nnon").unwrap();
                        continue;
                    }
                    // une erreur 503 transitoire sur la 3e requête : le client doit réessayer
                    if served == 3 {
                        s.write_all(b"HTTP/1.1 503 Busy\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").unwrap();
                        break;
                    }
                    let r = hdr.iter().find_map(|h| h.strip_prefix("range: bytes=")).unwrap().to_string();
                    let (a, b) = r.split_once('-').unwrap();
                    let (a, b): (usize, usize) = (a.parse().unwrap(), b.parse().unwrap());
                    let b = b.min(data.len() - 1);
                    let body = &data[a..=b];
                    write!(s, "HTTP/1.1 206 Partial Content\r\nContent-Range: bytes {a}-{b}/{}\r\nContent-Length: {}\r\n\r\n", data.len(), body.len()).unwrap();
                    s.write_all(body).unwrap();
                } else if line.starts_with("POST") || line.starts_with("PUT") {
                    let mut out = Vec::new();
                    if hdr.iter().any(|h| h == "transfer-encoding: chunked") {
                        loop {
                            let mut l = String::new();
                            std::io::BufRead::read_line(&mut rd, &mut l).unwrap();
                            let n = usize::from_str_radix(l.trim(), 16).unwrap();
                            if n == 0 {
                                let mut e = String::new();
                                std::io::BufRead::read_line(&mut rd, &mut e).unwrap();
                                break;
                            }
                            let mut b = vec![0u8; n + 2];
                            rd.read_exact(&mut b).unwrap();
                            out.extend_from_slice(&b[..n]);
                        }
                    } else {
                        let n: usize = hdr.iter().find_map(|h| h.strip_prefix("content-length: ")).unwrap().parse().unwrap();
                        let mut b = vec![0u8; n];
                        rd.read_exact(&mut b).unwrap();
                        out = b;
                    }
                    fs::write(&uploads, &out).unwrap();
                    s.write_all(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").unwrap();
                    return;
                }
            }
        }
    });
    (port, h)
}

#[test]
fn http_source_and_upload() {
    let d = tempdir("http");
    let r = Repo::init(&d.join("repo"), b"pp", CS, kdf()).unwrap();
    let img = d.join("disk.img");
    let size = 12 * CS as usize;
    let data = make_image(&img, size);
    let up = d.join("upload.bin");
    let (port, h) = http_server(img.clone(), up.clone());
    let mut a = args("vm-h", "p", size as u64, format!("http://127.0.0.1:{port}/folder/disk-flat.vmdk?dsName=x"), None, None);
    a.threads = 1;
    a.http.headers.push(("Cookie".into(), "vmware_cgi_ticket=essai".into()));
    let st = backup_disk(&r, &a).unwrap();
    assert_eq!(st.bytes_read, size as u64);
    r.commit("vm-h", "p", &manifest(size as u64)).unwrap();
    assert_eq!(restore_raw(&r, "vm-h", "p", &d.join("back.img")), data);
    // envoi chunked de l'image brute
    let c = Ctx { repo: &r, vm: "vm-h", point: "p", disk_key: 2000, threads: 2, quiet: true };
    let (stt, n) = restore::upload(&c, &restore::UploadArgs {
        url: &format!("http://127.0.0.1:{port}/nfc/x/disk-0.vmdk"), method: "POST", http: HttpOpts::default(),
        format: "raw", spool: None, file_name: "x.vmdk", adapter: "lsilogic" }).unwrap();
    h.join().unwrap();
    assert_eq!((stt, n), (200, size as u64));
    assert_eq!(fs::read(&up).unwrap(), data);

    // envoi avec longueur annoncée (spool)
    let (port, h) = http_server(img.clone(), up.clone());
    let (stt, n) = restore::upload(&c, &restore::UploadArgs {
        url: &format!("http://127.0.0.1:{port}/nfc/x/disk-0.vmdk"), method: "PUT", http: HttpOpts::default(),
        format: "vmdk-stream", spool: Some(&d.join("spool")), file_name: "x.vmdk", adapter: "lsilogic" }).unwrap();
    h.join().unwrap();
    assert_eq!(stt, 200);
    assert_eq!(fs::metadata(&up).unwrap().len(), n);
    assert!(fs::read_dir(d.join("spool")).unwrap().next().is_none(), "fichier temporaire retiré");

    // cookie absent : 403 immédiat, sans réessai interminable
    let (port, _h) = http_server(img.clone(), up.clone());
    let mut a = args("vm-h", "q", size as u64, format!("http://127.0.0.1:{port}/x"), None, None);
    a.threads = 1;
    let e = backup_disk(&r, &a).unwrap_err();
    assert!(format!("{e:#}").contains("403"), "{e:#}");
    fs::remove_dir_all(&d).unwrap();
}

#[test]
fn fuse_mount_reads_point() {
    if !Path::new("/dev/fuse").exists() || !Path::new("/usr/bin/fusermount3").exists() {
        eprintln!("FUSE indisponible : test non exécuté");
        return;
    }
    let d = tempdir("fuse");
    let r = std::sync::Arc::new(Repo::init(&d.join("repo"), b"pp", CS, kdf()).unwrap());
    let img = d.join("disk.img");
    let size = 9 * CS as usize + 1000;
    let data = make_image(&img, size);
    backup_disk(&r, &args("vm-f", "p", size as u64, format!("file:{}", img.display()), None, None)).unwrap();
    r.commit("vm-f", "p", &manifest(size as u64)).unwrap();
    // lecture directe par le système de fichiers (sans noyau) : plages à cheval sur les blocs
    let mut fsys = crate::mount::PointFs::new(r.clone(), "vm-f", "p", 4).unwrap();
    assert_eq!(fsys.read_range(0, CS as u64 - 7, 100).unwrap(), &data[CS as usize - 7..CS as usize + 93]);
    assert_eq!(fsys.read_range(0, size as u64 - 10, 100).unwrap(), &data[size - 10..]);
    // montage réel
    let mp = d.join("mnt");
    fs::create_dir_all(&mp).unwrap();
    let fsys = crate::mount::PointFs::new(r.clone(), "vm-f", "p", 8).unwrap();
    let sess = match fuser::spawn_mount2(fsys, &mp, &[fuser::MountOption::RO]) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("montage FUSE impossible ici ({e}) : test du montage noyau non exécuté");
            fs::remove_dir_all(&d).unwrap();
            return;
        }
    };
    let got = fs::read(mp.join("disk-2000.img")).unwrap();
    assert_eq!(got, data);
    assert!(fs::write(mp.join("disk-2000.img"), b"x").is_err(), "lecture seule");
    drop(sess);
    fs::remove_dir_all(&d).unwrap();
}
