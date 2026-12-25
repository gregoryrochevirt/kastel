//! Outils des tests : dossiers temporaires sous target/ (le /tmp de la machine de développement peut être plein).

use std::path::PathBuf;

pub fn tempdir(tag: &str) -> PathBuf {
    let d = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("target")
        .join("test-tmp")
        .join(format!("{tag}-{}", hex::encode(crate::crypto::random_bytes::<6>())));
    std::fs::create_dir_all(&d).unwrap();
    d
}
