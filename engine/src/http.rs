//! Client HTTP/1.1 minimal (lecture par plages, envoi en flux) au-dessus de TCP ou de rustls.
//!
//! Vérification TLS : empreinte SHA-256 épinglée du certificat du serveur (`--tls-sha256`), magasin de
//! certificats du système par défaut, ou aucune vérification (`--insecure`, essais seulement).

use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::sync::Arc;
use std::time::Duration;

use anyhow::{anyhow, bail, Context, Result};
use rustls::client::danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier};
use rustls::crypto::CryptoProvider;
use rustls::pki_types::{CertificateDer, ServerName, UnixTime};
use rustls::{ClientConfig, ClientConnection, DigitallySignedStruct, SignatureScheme, StreamOwned};
use sha2::{Digest, Sha256};

#[derive(Clone, Debug)]
pub enum TlsMode {
    System,
    Pinned(Vec<u8>),
    Insecure,
}

#[derive(Clone, Debug)]
pub struct HttpOpts {
    pub headers: Vec<(String, String)>,
    pub tls: TlsMode,
    pub timeout: Duration,
}

impl Default for HttpOpts {
    fn default() -> Self {
        HttpOpts { headers: Vec::new(), tls: TlsMode::System, timeout: Duration::from_secs(120) }
    }
}

pub fn parse_header(h: &str) -> Result<(String, String)> {
    let (n, v) = h.split_once(':').ok_or_else(|| anyhow!("en-tête invalide (attendu « Nom: valeur ») : {h}"))?;
    let n = n.trim();
    if n.is_empty() || n.contains(['\r', '\n']) || v.contains(['\r', '\n']) {
        bail!("en-tête invalide : {h}");
    }
    Ok((n.to_string(), v.trim().to_string()))
}

pub fn parse_pin(s: &str) -> Result<Vec<u8>> {
    let h: String = s.chars().filter(|c| *c != ':').collect::<String>().to_lowercase();
    let v = hex::decode(&h).map_err(|_| anyhow!("empreinte SHA-256 invalide : {s}"))?;
    if v.len() != 32 {
        bail!("empreinte SHA-256 invalide (32 octets attendus) : {s}");
    }
    Ok(v)
}

#[derive(Clone, Debug)]
pub struct Url {
    pub tls: bool,
    pub host: String,
    pub port: u16,
    pub path: String,
}

impl Url {
    pub fn parse(u: &str) -> Result<Url> {
        let (tls, rest) = if let Some(r) = u.strip_prefix("https://") {
            (true, r)
        } else if let Some(r) = u.strip_prefix("http://") {
            (false, r)
        } else {
            bail!("URL non prise en charge : {u}");
        };
        let (hp, path) = match rest.find('/') {
            Some(i) => (&rest[..i], &rest[i..]),
            None => (rest, "/"),
        };
        let (host, port) = if let Some(h) = hp.strip_prefix('[') {
            let (h, p) = h.split_once(']').ok_or_else(|| anyhow!("URL invalide : {u}"))?;
            (h.to_string(), p.strip_prefix(':').map(|p| p.parse()).transpose()?)
        } else if let Some((h, p)) = hp.rsplit_once(':') {
            (h.to_string(), Some(p.parse().map_err(|_| anyhow!("port invalide : {u}"))?))
        } else {
            (hp.to_string(), None)
        };
        if host.is_empty() {
            bail!("URL sans hôte : {u}");
        }
        Ok(Url { tls, port: port.unwrap_or(if tls { 443 } else { 80 }), host, path: path.to_string() })
    }

    fn host_header(&self) -> String {
        let h = if self.host.contains(':') { format!("[{}]", self.host) } else { self.host.clone() };
        if (self.tls && self.port == 443) || (!self.tls && self.port == 80) {
            h
        } else {
            format!("{h}:{}", self.port)
        }
    }
}

#[derive(Debug)]
struct Verifier {
    pin: Option<Vec<u8>>,
    provider: Arc<CryptoProvider>,
}

impl ServerCertVerifier for Verifier {
    fn verify_server_cert(
        &self,
        end_entity: &CertificateDer<'_>,
        _intermediates: &[CertificateDer<'_>],
        _server_name: &ServerName<'_>,
        _ocsp: &[u8],
        _now: UnixTime,
    ) -> Result<ServerCertVerified, rustls::Error> {
        if let Some(p) = &self.pin {
            let got = Sha256::digest(end_entity.as_ref());
            if got.as_slice() != p.as_slice() {
                return Err(rustls::Error::General(format!(
                    "empreinte du certificat inattendue : {}",
                    hex::encode(got)
                )));
            }
        }
        Ok(ServerCertVerified::assertion())
    }

    fn verify_tls12_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        rustls::crypto::verify_tls12_signature(message, cert, dss, &self.provider.signature_verification_algorithms)
    }

    fn verify_tls13_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        rustls::crypto::verify_tls13_signature(message, cert, dss, &self.provider.signature_verification_algorithms)
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.provider.signature_verification_algorithms.supported_schemes()
    }
}

fn tls_config(mode: &TlsMode) -> Result<Arc<ClientConfig>> {
    // fournisseur ring (sans compilation de aws-lc) ; l'échange de clés post-quantique n'est pas nécessaire ici
    #[allow(deprecated)]
    let provider = Arc::new(rustls::crypto::ring::default_provider());
    let b = ClientConfig::builder_with_provider(provider.clone()).with_safe_default_protocol_versions()?;
    let cfg = match mode {
        TlsMode::System => {
            let mut roots = rustls::RootCertStore::empty();
            let bundle = "/etc/ssl/certs/ca-certificates.crt";
            let pem = std::fs::read(bundle).with_context(|| format!("magasin de certificats {bundle} absent"))?;
            let mut rd = io::Cursor::new(pem);
            for c in read_pem_certs(&mut rd)? {
                let _ = roots.add(c);
            }
            b.with_root_certificates(roots).with_no_client_auth()
        }
        TlsMode::Pinned(p) => b
            .dangerous()
            .with_custom_certificate_verifier(Arc::new(Verifier { pin: Some(p.clone()), provider }))
            .with_no_client_auth(),
        TlsMode::Insecure => b
            .dangerous()
            .with_custom_certificate_verifier(Arc::new(Verifier { pin: None, provider }))
            .with_no_client_auth(),
    };
    Ok(Arc::new(cfg))
}

fn read_pem_certs(r: &mut impl BufRead) -> Result<Vec<CertificateDer<'static>>> {
    use base64::Engine;
    let mut out = Vec::new();
    let mut cur: Option<String> = None;
    for l in r.lines() {
        let l = l?;
        let l = l.trim();
        if l == "-----BEGIN CERTIFICATE-----" {
            cur = Some(String::new());
        } else if l == "-----END CERTIFICATE-----" {
            if let Some(b) = cur.take() {
                if let Ok(d) = base64::engine::general_purpose::STANDARD.decode(b) {
                    out.push(CertificateDer::from(d));
                }
            }
        } else if let Some(b) = cur.as_mut() {
            b.push_str(l);
        }
    }
    Ok(out)
}

enum Stream {
    Plain(TcpStream),
    Tls(Box<StreamOwned<ClientConnection, TcpStream>>),
}

impl Read for Stream {
    fn read(&mut self, b: &mut [u8]) -> io::Result<usize> {
        match self {
            Stream::Plain(s) => s.read(b),
            Stream::Tls(s) => s.read(b),
        }
    }
}

impl Write for Stream {
    fn write(&mut self, b: &[u8]) -> io::Result<usize> {
        match self {
            Stream::Plain(s) => s.write(b),
            Stream::Tls(s) => s.write(b),
        }
    }
    fn flush(&mut self) -> io::Result<()> {
        match self {
            Stream::Plain(s) => s.flush(),
            Stream::Tls(s) => s.flush(),
        }
    }
}

pub struct Response {
    pub status: u16,
    pub headers: Vec<(String, String)>,
    close: bool,
    body: BodyKind,
}

#[derive(Clone, Copy)]
enum BodyKind {
    Length(u64),
    Chunked,
    UntilClose,
}

impl Response {
    pub fn header(&self, n: &str) -> Option<&str> {
        self.headers.iter().find(|(k, _)| k.eq_ignore_ascii_case(n)).map(|(_, v)| v.as_str())
    }
}

pub struct Client {
    url: Url,
    opts: HttpOpts,
    tls: Option<Arc<ClientConfig>>,
    conn: Option<BufReader<Stream>>,
}

impl Client {
    pub fn new(url: &str, opts: HttpOpts) -> Result<Client> {
        let url = Url::parse(url)?;
        let tls = if url.tls { Some(tls_config(&opts.tls)?) } else { None };
        Ok(Client { url, opts, tls, conn: None })
    }

    fn connect(&mut self) -> Result<&mut BufReader<Stream>> {
        if self.conn.is_none() {
            let addr = (self.url.host.as_str(), self.url.port)
                .to_socket_addrs()
                .with_context(|| format!("résolution de {}", self.url.host))?
                .next()
                .ok_or_else(|| anyhow!("adresse introuvable : {}", self.url.host))?;
            let tcp = TcpStream::connect_timeout(&addr, Duration::from_secs(20))
                .with_context(|| format!("connexion à {}:{}", self.url.host, self.url.port))?;
            tcp.set_read_timeout(Some(self.opts.timeout))?;
            tcp.set_write_timeout(Some(self.opts.timeout))?;
            tcp.set_nodelay(true)?;
            let s = match &self.tls {
                Some(cfg) => {
                    let name = ServerName::try_from(self.url.host.clone()).map_err(|e| anyhow!("nom TLS : {e}"))?;
                    let c = ClientConnection::new(cfg.clone(), name)?;
                    Stream::Tls(Box::new(StreamOwned::new(c, tcp)))
                }
                None => Stream::Plain(tcp),
            };
            self.conn = Some(BufReader::with_capacity(256 * 1024, s));
        }
        Ok(self.conn.as_mut().unwrap())
    }

    pub fn drop_conn(&mut self) {
        self.conn = None;
    }

    fn head_text(&self, method: &str, extra: &[(String, String)], body: Option<Option<u64>>) -> String {
        let mut h = format!("{method} {} HTTP/1.1\r\nHost: {}\r\nUser-Agent: kastel/{}\r\n", self.url.path,
                            self.url.host_header(), env!("CARGO_PKG_VERSION"));
        for (k, v) in self.opts.headers.iter().chain(extra.iter()) {
            h.push_str(&format!("{k}: {v}\r\n"));
        }
        match body {
            Some(Some(n)) => h.push_str(&format!("Content-Length: {n}\r\n")),
            Some(None) => h.push_str("Transfer-Encoding: chunked\r\n"),
            None => {}
        }
        h.push_str("\r\n");
        h
    }

    fn read_head(conn: &mut BufReader<Stream>, method: &str) -> Result<Response> {
        let mut line = String::new();
        loop {
            line.clear();
            if conn.read_line(&mut line)? == 0 {
                bail!("connexion fermée par le serveur");
            }
            let st: u16 = line
                .split_whitespace()
                .nth(1)
                .and_then(|s| s.parse().ok())
                .ok_or_else(|| anyhow!("réponse HTTP invalide : {}", line.trim()))?;
            let mut headers = Vec::new();
            loop {
                let mut l = String::new();
                if conn.read_line(&mut l)? == 0 {
                    bail!("en-têtes HTTP tronqués");
                }
                let l = l.trim_end();
                if l.is_empty() {
                    break;
                }
                if let Some((k, v)) = l.split_once(':') {
                    headers.push((k.trim().to_string(), v.trim().to_string()));
                }
            }
            if st == 100 {
                continue;
            }
            let get = |n: &str| headers.iter().find(|(k, _)| k.eq_ignore_ascii_case(n)).map(|(_, v)| v.clone());
            let close = get("connection").map(|v| v.eq_ignore_ascii_case("close")).unwrap_or(false)
                || line.starts_with("HTTP/1.0");
            let body = if method == "HEAD" || st == 204 || st == 304 {
                BodyKind::Length(0)
            } else if get("transfer-encoding").map(|v| v.to_lowercase().contains("chunked")).unwrap_or(false) {
                BodyKind::Chunked
            } else if let Some(n) = get("content-length") {
                BodyKind::Length(n.parse().map_err(|_| anyhow!("Content-Length invalide"))?)
            } else {
                BodyKind::UntilClose
            };
            return Ok(Response { status: st, headers, close, body });
        }
    }

    /// Lit le corps entier (limité à `max` octets) ; garde la connexion si possible.
    fn read_body(&mut self, r: &Response, sink: &mut dyn FnMut(&[u8]) -> Result<()>, max: u64) -> Result<u64> {
        let conn = self.conn.as_mut().ok_or_else(|| anyhow!("connexion perdue"))?;
        let mut total = 0u64;
        let mut buf = vec![0u8; 256 * 1024];
        match r.body {
            BodyKind::Length(n) => copy_n(conn, n, &mut buf, sink, &mut total, max)?,
            BodyKind::Chunked => loop {
                let mut l = String::new();
                conn.read_line(&mut l)?;
                let sz = u64::from_str_radix(l.trim().split(';').next().unwrap_or(""), 16)
                    .map_err(|_| anyhow!("bloc chunked invalide"))?;
                if sz == 0 {
                    loop {
                        let mut t = String::new();
                        if conn.read_line(&mut t)? == 0 || t.trim().is_empty() {
                            break;
                        }
                    }
                    break;
                }
                copy_n(conn, sz, &mut buf, sink, &mut total, max)?;
                let mut crlf = [0u8; 2];
                conn.read_exact(&mut crlf)?;
            },
            BodyKind::UntilClose => {
                loop {
                    let k = conn.read(&mut buf)?;
                    if k == 0 {
                        break;
                    }
                    total += k as u64;
                    if total > max {
                        bail!("corps HTTP plus long que prévu");
                    }
                    sink(&buf[..k])?;
                }
                self.conn = None;
            }
        }
        if r.close {
            self.conn = None;
        }
        Ok(total)
    }

    fn small_body(&mut self, r: &Response) -> String {
        let mut v = Vec::new();
        let _ = self.read_body(r, &mut |b| {
            if v.len() < 4096 {
                v.extend_from_slice(&b[..b.len().min(4096 - v.len())]);
            }
            Ok(())
        }, 64 << 20);
        String::from_utf8_lossy(&v).trim().to_string()
    }

    /// Lit `buf.len()` octets à partir de `off` (Range), avec réessais et reconnexion.
    pub fn get_range(&mut self, off: u64, buf: &mut [u8]) -> Result<()> {
        let mut delay = Duration::from_millis(500);
        let mut last = anyhow!("aucune tentative");
        for attempt in 0..7 {
            match self.try_range(off, buf) {
                Ok(()) => return Ok(()),
                Err(e) => {
                    let fatal = e.downcast_ref::<Fatal>().is_some() || is_tls_error(&e);
                    self.drop_conn();
                    if fatal {
                        return Err(e);
                    }
                    last = e;
                    if attempt < 6 {
                        std::thread::sleep(delay);
                        delay = (delay * 2).min(Duration::from_secs(20));
                    }
                }
            }
        }
        Err(last.context(format!("lecture de la plage {off}+{} après 7 tentatives", buf.len())))
    }

    fn try_range(&mut self, off: u64, buf: &mut [u8]) -> Result<()> {
        let end = off + buf.len() as u64 - 1;
        let head = self.head_text("GET", &[("Range".into(), format!("bytes={off}-{end}"))], None);
        let conn = self.connect()?;
        conn.get_mut().write_all(head.as_bytes())?;
        conn.get_mut().flush()?;
        let r = Self::read_head(conn, "GET")?;
        match r.status {
            206 => {
                let cr = r.header("content-range").unwrap_or("").to_string();
                let want = format!("bytes {off}-{end}/");
                if !cr.starts_with(&want) {
                    let _ = self.small_body(&r);
                    return Err(Fatal(format!("plage renvoyée inattendue : « {cr} » au lieu de « {want}… »")).into());
                }
            }
            200 if off == 0 && matches!(r.body, BodyKind::Length(n) if n == buf.len() as u64) => {}
            401 | 403 | 404 | 416 => {
                let b = self.small_body(&r);
                return Err(Fatal(format!("HTTP {} : {}", r.status, b.chars().take(300).collect::<String>())).into());
            }
            s => {
                let b = self.small_body(&r);
                bail!("HTTP {s} : {}", b.chars().take(300).collect::<String>());
            }
        }
        let mut pos = 0usize;
        let want = buf.len();
        let n = self.read_body(&r, &mut |b| {
            if pos + b.len() > want {
                bail!("plage plus longue que demandée");
            }
            buf[pos..pos + b.len()].copy_from_slice(b);
            pos += b.len();
            Ok(())
        }, want as u64)?;
        if n != want as u64 {
            bail!("plage incomplète : {n} octets au lieu de {want}");
        }
        Ok(())
    }

    /// Envoie un corps en flux : `body_len` connu (Content-Length) ou chunked. `write` produit le corps.
    pub fn send(
        &mut self,
        method: &str,
        extra: &[(String, String)],
        body_len: Option<u64>,
        write: &mut dyn FnMut(&mut dyn Write) -> Result<()>,
    ) -> Result<(u16, String)> {
        let head = self.head_text(method, extra, Some(body_len));
        self.drop_conn();
        let conn = self.connect()?;
        let s = conn.get_mut();
        s.write_all(head.as_bytes())?;
        {
            let mut bw = io::BufWriter::with_capacity(1 << 20, &mut *s);
            match body_len {
                Some(n) => {
                    let mut cw = CountingWriter { inner: &mut bw, n: 0 };
                    write(&mut cw)?;
                    if cw.n != n {
                        bail!("corps de {} octets au lieu des {n} annoncés", cw.n);
                    }
                }
                None => {
                    let mut cw = ChunkedWriter { inner: &mut bw, buf: Vec::with_capacity(1 << 20) };
                    write(&mut cw)?;
                    cw.finish()?;
                }
            }
            bw.flush()?;
        }
        s.flush()?;
        let r = Self::read_head(conn, method)?;
        let b = self.small_body(&r);
        self.drop_conn();
        Ok((r.status, b))
    }
}

fn copy_n(
    conn: &mut BufReader<Stream>,
    mut n: u64,
    buf: &mut [u8],
    sink: &mut dyn FnMut(&[u8]) -> Result<()>,
    total: &mut u64,
    max: u64,
) -> Result<()> {
    while n > 0 {
        let lim = n.min(buf.len() as u64) as usize;
        let k = conn.read(&mut buf[..lim])?;
        if k == 0 {
            bail!("corps HTTP tronqué");
        }
        *total += k as u64;
        if *total > max {
            bail!("corps HTTP plus long que prévu");
        }
        sink(&buf[..k])?;
        n -= k as u64;
    }
    Ok(())
}

/// Erreur TLS (certificat refusé, empreinte fausse) : inutile de réessayer.
fn is_tls_error(e: &anyhow::Error) -> bool {
    e.chain().any(|c| {
        c.downcast_ref::<rustls::Error>().is_some()
            || c.downcast_ref::<io::Error>().and_then(|io| io.get_ref()).map(|i| i.is::<rustls::Error>()).unwrap_or(false)
    })
}

#[derive(Debug)]
struct Fatal(String);
impl std::fmt::Display for Fatal {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}
impl std::error::Error for Fatal {}

struct CountingWriter<'a, W: Write> {
    inner: &'a mut W,
    n: u64,
}

impl<W: Write> Write for CountingWriter<'_, W> {
    fn write(&mut self, b: &[u8]) -> io::Result<usize> {
        let k = self.inner.write(b)?;
        self.n += k as u64;
        Ok(k)
    }
    fn flush(&mut self) -> io::Result<()> {
        self.inner.flush()
    }
}

struct ChunkedWriter<'a, W: Write> {
    inner: &'a mut W,
    buf: Vec<u8>,
}

impl<W: Write> ChunkedWriter<'_, W> {
    fn emit(&mut self) -> io::Result<()> {
        if !self.buf.is_empty() {
            write!(self.inner, "{:x}\r\n", self.buf.len())?;
            self.inner.write_all(&self.buf)?;
            self.inner.write_all(b"\r\n")?;
            self.buf.clear();
        }
        Ok(())
    }
    fn finish(&mut self) -> io::Result<()> {
        self.emit()?;
        self.inner.write_all(b"0\r\n\r\n")
    }
}

impl<W: Write> Write for ChunkedWriter<'_, W> {
    fn write(&mut self, b: &[u8]) -> io::Result<usize> {
        self.buf.extend_from_slice(b);
        if self.buf.len() >= 1 << 20 {
            self.emit()?;
        }
        Ok(b.len())
    }
    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn urls() {
        let u = Url::parse("https://esxi01.example.org/folder/a%20b/x-flat.vmdk?dcPath=ha-datacenter&dsName=ds").unwrap();
        assert!(u.tls);
        assert_eq!(u.port, 443);
        assert_eq!(u.path, "/folder/a%20b/x-flat.vmdk?dcPath=ha-datacenter&dsName=ds");
        let u = Url::parse("http://[::1]:8080").unwrap();
        assert_eq!((u.host.as_str(), u.port, u.path.as_str()), ("::1", 8080, "/"));
        assert!(Url::parse("ftp://x").is_err());
    }

    #[test]
    fn pins_and_headers() {
        let p = parse_pin(&"AB:".repeat(31).to_string().add_last("AB")).unwrap();
        assert_eq!(p.len(), 32);
        assert!(parse_pin("abc").is_err());
        assert_eq!(parse_header("Cookie: a=b").unwrap(), ("Cookie".into(), "a=b".into()));
        assert!(parse_header("X\r\nY: z").is_err());
    }

    trait AddLast {
        fn add_last(self, s: &str) -> String;
    }
    impl AddLast for String {
        fn add_last(mut self, s: &str) -> String {
            self.push_str(s);
            self
        }
    }
}
