//! kastel : moteur de sauvegarde à dépôt ouvert (blocs adressés par leur contenu, chiffrés, compressés,
//! dédupliqués) et outil de restauration autonome.
//!
//! Licence : AGPL-3.0-or-later.

pub mod backup;
pub mod crypto;
pub mod files;
pub mod gc;
pub mod http;
pub mod index;
pub mod mount;
pub mod ovf;
pub mod repo;
pub mod restore;
pub mod source;
pub mod util;
pub mod vmdk;

#[cfg(test)]
pub mod testutil;
#[cfg(test)]
mod tests;
