//! kastel : ligne de commande du moteur (appelée par le contrôleur) et outil de restauration autonome.
//! Résultats en JSON sur la sortie standard, progression et erreurs en JSON sur la sortie d'erreur.

use std::io::Write;
use std::path::PathBuf;
use std::sync::Arc;

use anyhow::{anyhow, bail, Context, Result};
use clap::{Args, Parser, Subcommand};
use serde_json::json;

use kastel::backup::{self, BackupArgs};
use kastel::crypto::KdfParams;
use kastel::http::{parse_header, parse_pin, HttpOpts, TlsMode};
use kastel::repo::{self, check_name, KeySource, Repo, DEFAULT_CHUNK_SIZE};
use kastel::restore::{self, Ctx, UploadArgs};
use kastel::{files, gc, mount, ovf};

#[derive(Parser)]
#[command(name = "kastel", version, about = "kastel : moteur de sauvegarde et outil de restauration autonome (AGPL-3.0-or-later)")]
struct Cli {
    /// Dossier du dépôt
    #[arg(long, global = true, env = "KASTEL_REPO")]
    repo: Option<PathBuf>,
    /// Fichier contenant la phrase secrète du dépôt (sinon variable KASTEL_PASSPHRASE)
    #[arg(long, global = true)]
    passphrase_file: Option<PathBuf>,
    /// Fichier de clé brute exporté par « repo export-key »
    #[arg(long, global = true)]
    key_file: Option<PathBuf>,
    /// Pas de lignes de progression
    #[arg(long, global = true)]
    quiet: bool,
    #[command(subcommand)]
    cmd: Cmd,
}

#[derive(Args, Clone)]
struct HttpArgs {
    /// En-tête HTTP supplémentaire « Nom: valeur » (répétable)
    #[arg(long = "header")]
    headers: Vec<String>,
    /// Fichier d'en-têtes « Nom: valeur », un par ligne (évite d'exposer un ticket dans la ligne de commande)
    #[arg(long)]
    header_file: Option<PathBuf>,
    /// Empreinte SHA-256 attendue du certificat du serveur
    #[arg(long)]
    tls_sha256: Option<String>,
    /// Ne pas vérifier le certificat du serveur
    #[arg(long, conflicts_with = "tls_sha256")]
    insecure: bool,
}

impl HttpArgs {
    fn opts(&self) -> Result<HttpOpts> {
        let mut headers = self.headers.iter().map(|h| parse_header(h)).collect::<Result<Vec<_>>>()?;
        if let Some(f) = &self.header_file {
            let t = std::fs::read_to_string(f).with_context(|| format!("lecture de {}", f.display()))?;
            for l in t.lines().map(str::trim).filter(|l| !l.is_empty() && !l.starts_with('#')) {
                headers.push(parse_header(l)?);
            }
        }
        let tls = match (&self.tls_sha256, self.insecure) {
            (Some(p), _) => TlsMode::Pinned(parse_pin(p)?),
            (None, true) => TlsMode::Insecure,
            _ => TlsMode::System,
        };
        Ok(HttpOpts { headers, tls, ..Default::default() })
    }
}

#[derive(Subcommand)]
enum Cmd {
    /// Dépôt : création, export de la clé, informations
    Repo {
        #[command(subcommand)]
        cmd: RepoCmd,
    },
    /// Sauvegarde d'un disque dans un point
    BackupDisk {
        #[arg(long)]
        vm: String,
        #[arg(long)]
        point: String,
        #[arg(long)]
        disk_key: u32,
        /// Taille du disque en octets
        #[arg(long)]
        capacity: u64,
        /// Source : file:/chemin, http(s)://…
        #[arg(long)]
        source: String,
        /// Zones JSON [[offset, longueur], …] : changées (avec --parent) ou allouées
        #[arg(long)]
        areas_file: Option<PathBuf>,
        /// Point parent (incrémental permanent)
        #[arg(long)]
        parent: Option<String>,
        #[arg(long, default_value_t = 4)]
        threads: usize,
        #[command(flatten)]
        http: HttpArgs,
    },
    /// Restauration d'un disque (fichier, sortie standard ou envoi HTTP)
    RestoreDisk {
        #[arg(long)]
        vm: String,
        #[arg(long)]
        point: String,
        #[arg(long)]
        disk_key: u32,
        /// raw ou vmdk-stream
        #[arg(long, default_value = "raw")]
        format: String,
        /// Fichier de sortie (« - » = sortie standard)
        #[arg(long)]
        out: Option<String>,
        /// URL d'envoi (bail NFC ESXi, par exemple)
        #[arg(long)]
        upload_url: Option<String>,
        #[arg(long, default_value = "PUT")]
        method: String,
        /// Générer d'abord dans ce dossier pour annoncer la longueur (Content-Length)
        #[arg(long)]
        spool: Option<PathBuf>,
        /// Type d'adaptateur écrit dans le descripteur VMDK
        #[arg(long, default_value = "lsilogic")]
        adapter: String,
        /// Nom de fichier écrit dans le descripteur VMDK
        #[arg(long)]
        vmdk_name: Option<String>,
        #[arg(long, default_value_t = 4)]
        threads: usize,
        #[command(flatten)]
        http: HttpArgs,
    },
    /// Liste des points
    Points {
        #[command(subcommand)]
        cmd: PointsCmd,
    },
    /// Un point : validation, détail
    Point {
        #[command(subcommand)]
        cmd: PointCmd,
    },
    /// Dépose un blob chiffré dans un point
    PutBlob {
        #[arg(long)]
        vm: String,
        #[arg(long)]
        point: String,
        #[arg(long)]
        name: String,
        #[arg(long = "in")]
        input: PathBuf,
    },
    /// Lit un blob d'un point
    GetBlob {
        #[arg(long)]
        vm: String,
        #[arg(long)]
        point: String,
        #[arg(long)]
        name: String,
        /// Fichier de sortie (« - » = sortie standard)
        #[arg(long)]
        out: String,
    },
    /// Export autonome : OVF + VMDK + .mf (ou images brutes)
    ExportOvf {
        #[arg(long)]
        vm: String,
        #[arg(long)]
        point: String,
        #[arg(long)]
        out: PathBuf,
        /// ovf ou raw
        #[arg(long, default_value = "ovf")]
        format: String,
        #[arg(long, default_value_t = 4)]
        threads: usize,
    },
    /// Descripteur OVF d'un point (sans tailles de fichiers), sur la sortie standard
    OvfDescriptor {
        #[arg(long)]
        vm: String,
        #[arg(long)]
        point: String,
    },
    /// Montage FUSE en lecture seule des disques d'un point
    Mount {
        #[arg(long)]
        vm: String,
        #[arg(long)]
        point: String,
        #[arg(long)]
        mountpoint: PathBuf,
        #[arg(long)]
        allow_other: bool,
        /// Nombre de blocs déchiffrés gardés en mémoire
        #[arg(long, default_value_t = 64)]
        cache_chunks: usize,
    },
    /// Retire un point
    Forget {
        #[arg(long)]
        vm: String,
        #[arg(long)]
        point: String,
    },
    /// Supprime les blocs qui ne sont plus référencés
    Gc {
        #[arg(long)]
        dry_run: bool,
    },
    /// Contrôle de cohérence (avec --read-data : déchiffrement et identifiant de chaque bloc)
    Check {
        #[arg(long)]
        read_data: bool,
    },
    /// Partage de fichiers : sauvegarde d'une arborescence, liste, lecture, restauration, vérification
    Files {
        #[command(subcommand)]
        cmd: FilesCmd,
    },
    /// Version
    Version,
}

#[derive(Subcommand)]
enum FilesCmd {
    /// Sauvegarde d'un dossier (partage monté en lecture seule) dans un point
    Backup {
        #[arg(long)]
        vm: String,
        #[arg(long)]
        point: String,
        #[arg(long)]
        source: PathBuf,
        /// Point parent (fichiers inchangés repris sans relecture)
        #[arg(long)]
        parent: Option<String>,
        /// Chemin ou motif inclus (répétable ; aucun = tout)
        #[arg(long)]
        include: Vec<String>,
        /// Motif exclu (répétable) : *.tmp, ~$*, dossier/**
        #[arg(long)]
        exclude: Vec<String>,
        /// Ne pas lire les attributs étendus (ACL)
        #[arg(long)]
        no_xattrs: bool,
        #[arg(long, default_value_t = 4)]
        threads: usize,
    },
    /// Arborescence d'un point, JSON par ligne
    List {
        #[arg(long)]
        vm: String,
        #[arg(long)]
        point: String,
        /// Préfixe de chemin (répétable)
        #[arg(long)]
        path: Vec<String>,
    },
    /// Un fichier d'un point sur la sortie standard
    Cat {
        #[arg(long)]
        vm: String,
        #[arg(long)]
        point: String,
        #[arg(long)]
        path: String,
    },
    /// Restauration de fichiers et dossiers (tout le point sans --path)
    Restore {
        #[arg(long)]
        vm: String,
        #[arg(long)]
        point: String,
        #[arg(long)]
        dest: PathBuf,
        #[arg(long)]
        path: Vec<String>,
        /// Écraser les fichiers existants (sinon ils sont gardés)
        #[arg(long)]
        overwrite: bool,
        /// Ne pas restaurer propriétaires
        #[arg(long)]
        no_owner: bool,
        /// Ne pas restaurer les attributs étendus (ACL)
        #[arg(long)]
        no_xattrs: bool,
        /// Préfixe retiré des chemins restaurés (dossier choisi restauré à la racine de --dest)
        #[arg(long)]
        strip: Option<String>,
    },
    /// Relit et contrôle chaque fichier et chaque bloc d'un point
    Verify {
        #[arg(long)]
        vm: String,
        #[arg(long)]
        point: String,
    },
}

#[derive(Subcommand)]
enum RepoCmd {
    Init {
        #[arg(long, default_value_t = DEFAULT_CHUNK_SIZE)]
        chunk_size: u32,
        /// Mémoire d'Argon2id en Kio
        #[arg(long, default_value_t = 65536)]
        kdf_memory_kib: u32,
        #[arg(long, default_value_t = 3)]
        kdf_iterations: u32,
    },
    ExportKey {
        #[arg(long)]
        out: PathBuf,
    },
    Info {
        /// Compter les blocs et leur taille
        #[arg(long)]
        stats: bool,
    },
}

#[derive(Subcommand)]
enum PointsCmd {
    List {
        #[arg(long)]
        vm: Option<String>,
    },
}

#[derive(Subcommand)]
enum PointCmd {
    Commit {
        #[arg(long)]
        vm: String,
        #[arg(long)]
        point: String,
        #[arg(long)]
        manifest_file: PathBuf,
    },
    Show {
        #[arg(long)]
        vm: String,
        #[arg(long)]
        point: String,
    },
}

fn repo_dir(cli: &Cli) -> Result<PathBuf> {
    cli.repo.clone().ok_or_else(|| anyhow!("--repo (ou KASTEL_REPO) requis"))
}

fn passphrase(cli: &Cli) -> Result<Option<Vec<u8>>> {
    if let Some(f) = &cli.passphrase_file {
        return Ok(Some(repo::read_passphrase_file(f)?));
    }
    Ok(std::env::var("KASTEL_PASSPHRASE").ok().filter(|s| !s.is_empty()).map(|s| s.into_bytes()))
}

fn open(cli: &Cli) -> Result<Repo> {
    let dir = repo_dir(cli)?;
    let key = if let Some(p) = passphrase(cli)? {
        KeySource::Passphrase(p)
    } else if let Some(k) = &cli.key_file {
        KeySource::KeyFile(k.clone())
    } else {
        bail!("clé du dépôt requise : --passphrase-file, KASTEL_PASSPHRASE ou --key-file");
    };
    Repo::open(&dir, &key)
}

fn out(v: serde_json::Value) {
    let mut o = std::io::stdout().lock();
    let _ = writeln!(o, "{v}");
}

fn names(vm: &str, point: &str) -> Result<()> {
    check_name("vm", vm)?;
    check_name("point", point)
}

fn run(cli: Cli) -> Result<()> {
    match &cli.cmd {
        Cmd::Version => out(json!({"version": env!("CARGO_PKG_VERSION"), "format_version": repo::VERSION})),
        Cmd::Repo { cmd: RepoCmd::Init { chunk_size, kdf_memory_kib, kdf_iterations } } => {
            let p = passphrase(&cli)?.ok_or_else(|| anyhow!("phrase secrète requise : --passphrase-file ou KASTEL_PASSPHRASE"))?;
            let r = Repo::init(&repo_dir(&cli)?, &p, *chunk_size,
                               KdfParams { m_cost_kib: *kdf_memory_kib, t_cost: *kdf_iterations, p_cost: 1 })?;
            out(json!({"id": r.desc.id, "chunk_size": r.desc.chunk_size, "created": r.desc.created}));
        }
        Cmd::Repo { cmd: RepoCmd::ExportKey { out: o } } => {
            let r = open(&cli)?;
            let b = serde_json::to_vec_pretty(&r.export_key())?;
            {
                use std::os::unix::fs::OpenOptionsExt;
                let mut f = std::fs::OpenOptions::new().create_new(true).write(true).mode(0o600).open(o)
                    .with_context(|| format!("création de {} (le fichier ne doit pas exister)", o.display()))?;
                f.write_all(&b)?;
            }
            out(json!({"key_file": o, "repo_id": r.desc.id}));
        }
        Cmd::Repo { cmd: RepoCmd::Info { stats } } => {
            let r = open(&cli)?;
            let mut points = 0u64;
            let vms = r.vms()?;
            for v in &vms {
                points += r.committed_points(v)?.len() as u64;
            }
            let mut v = json!({"id": r.desc.id, "format": r.desc.format, "version": r.desc.version,
                               "created": r.desc.created, "chunk_size": r.desc.chunk_size, "vms": vms.len(), "points": points});
            if *stats {
                let (mut n, mut b) = (0u64, 0u64);
                r.walk_chunks(|_, _, l| {
                    n += 1;
                    b += l;
                    Ok(())
                })?;
                v["chunks"] = json!(n);
                v["chunk_bytes"] = json!(b);
            }
            out(v);
        }
        Cmd::BackupDisk { vm, point, disk_key, capacity, source, areas_file, parent, threads, http } => {
            let r = open(&cli)?;
            let areas = match areas_file {
                Some(f) => Some(backup::parse_areas(&std::fs::read(f).with_context(|| format!("lecture de {}", f.display()))?)?),
                None => None,
            };
            let st = backup::backup_disk(&r, &BackupArgs {
                vm: vm.clone(), point: point.clone(), disk_key: *disk_key, capacity: *capacity, source: source.clone(),
                http: http.opts()?, areas, parent: parent.clone(), threads: (*threads).clamp(1, 64), quiet: cli.quiet,
            })?;
            out(serde_json::to_value(st)?);
        }
        Cmd::RestoreDisk { vm, point, disk_key, format, out: o, upload_url, method, spool, adapter, vmdk_name, threads, http } => {
            names(vm, point)?;
            if format != "raw" && format != "vmdk-stream" {
                bail!("format inconnu : {format} (raw ou vmdk-stream)");
            }
            let r = open(&cli)?;
            let _lock = r.lock(false, "restore")?;
            let c = Ctx { repo: &r, vm, point, disk_key: *disk_key, threads: (*threads).clamp(1, 64), quiet: cli.quiet };
            let t0 = std::time::Instant::now();
            let name = vmdk_name.clone().unwrap_or_else(|| format!("{vm}-disk{disk_key}.vmdk"));
            let (bytes, status) = match (o.as_deref(), upload_url) {
                (Some(_), Some(_)) => bail!("--out et --upload-url sont exclusifs"),
                (None, None) => bail!("--out ou --upload-url requis"),
                (Some("-"), None) => {
                    let mut so = std::io::BufWriter::with_capacity(1 << 20, std::io::stdout().lock());
                    let n = if format == "raw" { restore::raw_to_writer(&c, &mut so)? } else { restore::vmdk_to_writer(&c, &mut so, &name, adapter)? };
                    so.flush()?;
                    // le résultat JSON part sur la sortie d'erreur quand les données occupent la sortie standard
                    eprintln!("{}", json!({"result": {"bytes_out": n, "format": format}}));
                    return Ok(());
                }
                (Some(f), None) => {
                    let p = PathBuf::from(f);
                    let n = if format == "raw" {
                        restore::raw_to_file(&c, &p)?
                    } else {
                        let mut w = std::io::BufWriter::with_capacity(1 << 20, std::fs::File::create(&p)?);
                        let n = restore::vmdk_to_writer(&c, &mut w, &name, adapter)?;
                        w.flush()?;
                        n
                    };
                    (n, None)
                }
                (None, Some(u)) => {
                    let m = method.to_uppercase();
                    if m != "PUT" && m != "POST" {
                        bail!("méthode HTTP non prise en charge : {method}");
                    }
                    let (st, n) = restore::upload(&c, &UploadArgs { url: u, method: &m, http: http.opts()?, format, spool: spool.as_deref(), file_name: &name, adapter })?;
                    (n, Some(st))
                }
            };
            let idx = c.index()?;
            out(serde_json::to_value(restore::RestoreStats {
                vm: vm.clone(), point: point.clone(), disk_key: *disk_key, capacity: idx.capacity, format: format.clone(),
                bytes_out: bytes, chunks_read: (idx.ids.len() - idx.zero_chunks()) as u64,
                seconds: (t0.elapsed().as_secs_f64() * 1000.0).round() / 1000.0, http_status: status, sha256: None,
            })?);
        }
        Cmd::Points { cmd: PointsCmd::List { vm } } => {
            let r = open(&cli)?;
            let vms = match vm {
                Some(v) => {
                    check_name("vm", v)?;
                    vec![v.clone()]
                }
                None => r.vms()?,
            };
            let mut list = Vec::new();
            for v in vms {
                for p in r.committed_points(&v)? {
                    list.push(json!({"vm": v, "point": p, "manifest": r.manifest(&v, &p)?}));
                }
            }
            out(json!(list));
        }
        Cmd::Point { cmd: PointCmd::Commit { vm, point, manifest_file } } => {
            names(vm, point)?;
            let r = open(&cli)?;
            let _lock = r.lock(false, "commit")?;
            let m: serde_json::Value = serde_json::from_slice(&std::fs::read(manifest_file)?).context("manifeste : JSON invalide")?;
            if !m.is_object() {
                bail!("manifeste : objet JSON attendu");
            }
            r.commit(vm, point, &m)?;
            out(json!({"committed": true, "vm": vm, "point": point, "disks": r.disk_keys(vm, point)?}));
        }
        Cmd::Point { cmd: PointCmd::Show { vm, point } } => {
            names(vm, point)?;
            let r = open(&cli)?;
            let m = r.manifest(vm, point)?;
            let mut disks = Vec::new();
            for k in r.disk_keys(vm, point)? {
                let i = r.get_index(vm, point, k)?;
                disks.push(json!({"key": k, "capacity": i.capacity, "chunks": i.ids.len(), "zero_chunks": i.zero_chunks()}));
            }
            out(json!({"vm": vm, "point": point, "manifest": m, "disks": disks, "blobs": r.blob_names(vm, point)?}));
        }
        Cmd::PutBlob { vm, point, name, input } => {
            names(vm, point)?;
            check_name("blob", name)?;
            let r = open(&cli)?;
            let _lock = r.lock(false, "put-blob")?;
            let d = std::fs::read(input).with_context(|| format!("lecture de {}", input.display()))?;
            r.put_object(&Repo::blob_rel(vm, point, name), &d)?;
            out(json!({"vm": vm, "point": point, "name": name, "bytes": d.len()}));
        }
        Cmd::GetBlob { vm, point, name, out: o } => {
            names(vm, point)?;
            check_name("blob", name)?;
            let r = open(&cli)?;
            let d = r.get_object(&Repo::blob_rel(vm, point, name))?;
            if o == "-" {
                std::io::stdout().lock().write_all(&d)?;
            } else {
                std::fs::write(o, &d)?;
                out(json!({"name": name, "bytes": d.len(), "out": o}));
            }
        }
        Cmd::ExportOvf { vm, point, out: o, format, threads } => {
            names(vm, point)?;
            if format != "ovf" && format != "raw" {
                bail!("format inconnu : {format} (ovf ou raw)");
            }
            let r = open(&cli)?;
            let _lock = r.lock(false, "export")?;
            let files = ovf::export(&r, vm, point, o, format, (*threads).clamp(1, 64), cli.quiet)?;
            out(json!({"out": o, "format": format, "files": files}));
        }
        Cmd::OvfDescriptor { vm, point } => {
            names(vm, point)?;
            let r = open(&cli)?;
            let d = ovf::vm_from_manifest(&r.manifest(vm, point)?)?;
            let sizes: Vec<(u32, Option<u64>)> = d.disks.iter().map(|x| (x.key, None)).collect();
            print!("{}", ovf::descriptor(&d, &sizes));
        }
        Cmd::Mount { vm, point, mountpoint, allow_other, cache_chunks } => {
            names(vm, point)?;
            let r = Arc::new(open(&cli)?);
            mount::run(r, vm, point, mountpoint, *allow_other, *cache_chunks)?;
        }
        Cmd::Forget { vm, point } => {
            names(vm, point)?;
            let r = open(&cli)?;
            let _lock = r.lock(false, "forget")?;
            r.forget(vm, point)?;
            out(json!({"forgotten": true, "vm": vm, "point": point}));
        }
        Cmd::Gc { dry_run } => {
            let r = open(&cli)?;
            out(serde_json::to_value(gc::gc(&r, *dry_run)?)?);
        }
        Cmd::Files { cmd } => match cmd {
            FilesCmd::Backup { vm, point, source, parent, include, exclude, no_xattrs, threads } => {
                let r = open(&cli)?;
                let st = files::backup_files(&r, &files::FilesBackupArgs {
                    vm: vm.clone(), point: point.clone(), source: source.clone(), parent: parent.clone(),
                    include: include.clone(), exclude: exclude.clone(), xattrs: !*no_xattrs,
                    threads: (*threads).clamp(1, 64), quiet: cli.quiet,
                })?;
                out(serde_json::to_value(st)?);
            }
            FilesCmd::List { vm, point, path } => {
                names(vm, point)?;
                let r = open(&cli)?;
                let mut so = std::io::BufWriter::new(std::io::stdout().lock());
                files::list(&r, vm, point, path, &mut so)?;
                so.flush()?;
            }
            FilesCmd::Cat { vm, point, path } => {
                names(vm, point)?;
                let r = open(&cli)?;
                let mut so = std::io::BufWriter::with_capacity(1 << 20, std::io::stdout().lock());
                let n = files::cat(&r, vm, point, path, &mut so)?;
                so.flush()?;
                eprintln!("{}", json!({"result": {"bytes_out": n}}));
            }
            FilesCmd::Restore { vm, point, dest, path, overwrite, no_owner, no_xattrs, strip } => {
                names(vm, point)?;
                let r = open(&cli)?;
                let _lock = r.lock(false, "restauration de fichiers")?;
                let st = files::restore_files(&r, &files::RestoreFilesArgs {
                    vm, point, dest, paths: path.clone(), overwrite: *overwrite, owner: !*no_owner, xattrs: !*no_xattrs,
                    strip: strip.clone(),
                })?;
                out(serde_json::to_value(st)?);
            }
            FilesCmd::Verify { vm, point } => {
                names(vm, point)?;
                let r = open(&cli)?;
                let v = files::verify(&r, vm, point, cli.quiet)?;
                let ok = v["ok"] == true;
                out(v);
                if !ok {
                    std::process::exit(2);
                }
            }
        },
        Cmd::Check { read_data } => {
            let r = open(&cli)?;
            let st = gc::check(&r, *read_data, cli.quiet)?;
            let ok = st.ok;
            out(serde_json::to_value(st)?);
            if !ok {
                std::process::exit(2);
            }
        }
    }
    Ok(())
}

fn main() {
    let cli = Cli::parse();
    if let Err(e) = run(cli) {
        eprintln!("{}", json!({"error": format!("{e:#}")}));
        std::process::exit(1);
    }
}
