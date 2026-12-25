//! Export autonome d'un point : descripteur OVF + VMDK streamOptimized + manifeste SHA-256, ou images brutes.

use std::fs::{self, File};
use std::io::{self, BufWriter, Write};
use std::path::Path;

use anyhow::{anyhow, bail, Context, Result};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::repo::Repo;
use crate::restore::{self, Ctx};

#[derive(Deserialize, Serialize, Clone, Debug)]
pub struct VmDisk {
    pub key: u32,
    #[serde(default)]
    pub label: String,
    pub capacity: u64,
    #[serde(default = "default_ctrl")]
    pub controller: String,
    #[serde(default)]
    pub bus: u32,
    #[serde(default)]
    pub unit: u32,
}

fn default_ctrl() -> String {
    "pvscsi".into()
}

#[derive(Deserialize, Serialize, Clone, Debug)]
pub struct VmNic {
    #[serde(default)]
    pub label: String,
    #[serde(default)]
    pub network: String,
    #[serde(default = "default_nic")]
    #[serde(rename = "type")]
    pub kind: String,
    #[serde(default)]
    pub mac: String,
}

fn default_nic() -> String {
    "vmxnet3".into()
}

#[derive(Deserialize, Serialize, Clone, Debug)]
pub struct VmDesc {
    pub name: String,
    #[serde(default = "default_guest")]
    pub guest_id: String,
    #[serde(default = "one")]
    pub num_cpu: u32,
    #[serde(default = "mem")]
    pub memory_mb: u64,
    #[serde(default = "bios")]
    pub firmware: String,
    #[serde(default)]
    pub hw_version: String,
    #[serde(default)]
    pub disks: Vec<VmDisk>,
    #[serde(default)]
    pub nics: Vec<VmNic>,
}

fn default_guest() -> String {
    "otherGuest64".into()
}
fn one() -> u32 {
    1
}
fn mem() -> u64 {
    1024
}
fn bios() -> String {
    "bios".into()
}

pub fn vm_from_manifest(m: &serde_json::Value) -> Result<VmDesc> {
    let v = m.get("vm").ok_or_else(|| anyhow!("manifeste sans objet « vm » : export OVF impossible"))?;
    let d: VmDesc = serde_json::from_value(v.clone()).context("objet « vm » du manifeste invalide")?;
    if d.disks.is_empty() {
        bail!("objet « vm » sans disque");
    }
    Ok(d)
}

fn esc(s: &str) -> String {
    s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;")
}

pub fn safe_file_name(s: &str) -> String {
    let t: String = s.chars().map(|c| if c.is_ascii_alphanumeric() || c == '-' || c == '_' || c == '.' { c } else { '_' }).collect();
    let t = t.trim_start_matches('.').to_string();
    if t.is_empty() { "vm".into() } else { t }
}

pub fn disk_file(vm: &VmDesc, key: u32) -> String {
    format!("{}-disk{}.vmdk", safe_file_name(&vm.name), key)
}

fn adapter_for(ctrl: &str) -> &'static str {
    match ctrl {
        "lsilogic" => "lsilogic",
        "buslogic" => "buslogic",
        "ide" => "ide",
        _ => "lsilogic",
    }
}

/// Descripteur OVF 1.0 ; `sizes` donne la taille des fichiers VMDK quand elle est connue.
pub fn descriptor(vm: &VmDesc, sizes: &[(u32, Option<u64>)]) -> String {
    let mut refs = String::new();
    let mut disks = String::new();
    for (i, d) in vm.disks.iter().enumerate() {
        let sz = sizes.iter().find(|(k, _)| *k == d.key).and_then(|(_, s)| *s);
        let size_attr = sz.map(|s| format!(" ovf:size=\"{s}\"")).unwrap_or_default();
        refs.push_str(&format!("    <File ovf:href=\"{}\" ovf:id=\"file{}\"{size_attr}/>\n", esc(&disk_file(vm, d.key)), i + 1));
        disks.push_str(&format!(
            "    <Disk ovf:capacity=\"{}\" ovf:capacityAllocationUnits=\"byte\" ovf:diskId=\"vmdisk{}\" ovf:fileRef=\"file{}\" ovf:format=\"http://www.vmware.com/interfaces/specifications/vmdk.html#streamOptimized\"/>\n",
            d.capacity, i + 1, i + 1
        ));
    }
    let mut nets: Vec<String> = vm.nics.iter().map(|n| if n.network.is_empty() { "VM Network".to_string() } else { n.network.clone() }).collect();
    nets.dedup();
    let mut netsec = String::new();
    for n in &nets {
        netsec.push_str(&format!("    <Network ovf:name=\"{}\">\n      <Description>{}</Description>\n    </Network>\n", esc(n), esc(n)));
    }
    let mut items = String::new();
    let mut inst = 1u32;
    let mut item = |body: String, items: &mut String| -> u32 {
        let id = inst;
        inst += 1;
        // les éléments rasd suivent l'ordre de la séquence du schéma CIM (ordre alphabétique), exigé par vCenter
        let mut lines: Vec<String> = body.lines().map(|l| l.to_string()).collect();
        lines.push(format!("        <rasd:InstanceID>{id}</rasd:InstanceID>"));
        lines.sort_by_key(|l| l.trim_start().trim_start_matches("<rasd:").split('>').next().unwrap_or("").to_string());
        items.push_str("      <Item>\n");
        for l in lines {
            items.push_str(&l);
            items.push('\n');
        }
        items.push_str("      </Item>\n");
        id
    };
    item(format!("        <rasd:AllocationUnits>hertz * 10^6</rasd:AllocationUnits>\n        <rasd:Description>Number of Virtual CPUs</rasd:Description>\n        <rasd:ElementName>{} virtual CPU(s)</rasd:ElementName>\n        <rasd:ResourceType>3</rasd:ResourceType>\n        <rasd:VirtualQuantity>{}</rasd:VirtualQuantity>\n", vm.num_cpu, vm.num_cpu), &mut items);
    item(format!("        <rasd:AllocationUnits>byte * 2^20</rasd:AllocationUnits>\n        <rasd:Description>Memory Size</rasd:Description>\n        <rasd:ElementName>{}MB of memory</rasd:ElementName>\n        <rasd:ResourceType>4</rasd:ResourceType>\n        <rasd:VirtualQuantity>{}</rasd:VirtualQuantity>\n", vm.memory_mb, vm.memory_mb), &mut items);
    // contrôleurs : un par (type, bus)
    let mut ctrls: Vec<(String, u32, u32)> = Vec::new();
    for d in &vm.disks {
        if !ctrls.iter().any(|(c, b, _)| *c == d.controller && *b == d.bus) {
            let (rt, sub, name) = match d.controller.as_str() {
                "pvscsi" => (6, "VirtualSCSI", "SCSI Controller"),
                "lsilogic" => (6, "lsilogic", "SCSI Controller"),
                "lsilogicsas" => (6, "lsilogicsas", "SCSI Controller"),
                "buslogic" => (6, "buslogic", "SCSI Controller"),
                "sata" => (20, "vmware.sata.ahci", "SATA Controller"),
                "nvme" => (20, "vmware.nvme.controller", "NVMe Controller"),
                "ide" => (5, "", "IDE Controller"),
                _ => (6, "VirtualSCSI", "SCSI Controller"),
            };
            let subl = if sub.is_empty() { String::new() } else { format!("        <rasd:ResourceSubType>{sub}</rasd:ResourceSubType>\n") };
            let id = item(format!("        <rasd:Address>{}</rasd:Address>\n        <rasd:Description>{name}</rasd:Description>\n        <rasd:ElementName>{name} {}</rasd:ElementName>\n{subl}        <rasd:ResourceType>{rt}</rasd:ResourceType>\n", d.bus, d.bus), &mut items);
            ctrls.push((d.controller.clone(), d.bus, id));
        }
    }
    for (i, d) in vm.disks.iter().enumerate() {
        let parent = ctrls.iter().find(|(c, b, _)| *c == d.controller && *b == d.bus).unwrap().2;
        let label = if d.label.is_empty() { format!("Hard disk {}", i + 1) } else { d.label.clone() };
        item(format!("        <rasd:AddressOnParent>{}</rasd:AddressOnParent>\n        <rasd:ElementName>{}</rasd:ElementName>\n        <rasd:HostResource>ovf:/disk/vmdisk{}</rasd:HostResource>\n        <rasd:Parent>{parent}</rasd:Parent>\n        <rasd:ResourceType>17</rasd:ResourceType>\n", d.unit, esc(&label), i + 1), &mut items);
    }
    for (i, n) in vm.nics.iter().enumerate() {
        let sub = match n.kind.as_str() {
            "e1000e" => "E1000e",
            "e1000" => "E1000",
            _ => "VmxNet3",
        };
        let net = if n.network.is_empty() { "VM Network" } else { &n.network };
        let label = if n.label.is_empty() { format!("Network adapter {}", i + 1) } else { n.label.clone() };
        let mac = if n.mac.is_empty() { String::new() } else { format!("        <rasd:Address>{}</rasd:Address>\n", esc(&n.mac)) };
        item(format!("{mac}        <rasd:AddressOnParent>{}</rasd:AddressOnParent>\n        <rasd:AutomaticAllocation>true</rasd:AutomaticAllocation>\n        <rasd:Connection>{}</rasd:Connection>\n        <rasd:ElementName>{}</rasd:ElementName>\n        <rasd:ResourceSubType>{sub}</rasd:ResourceSubType>\n        <rasd:ResourceType>10</rasd:ResourceType>\n", 7 + i, esc(net), esc(&label)), &mut items);
    }
    let hw = if vm.hw_version.is_empty() { "vmx-14".to_string() } else { vm.hw_version.clone() };
    let fw = if vm.firmware == "efi" {
        "      <vmw:Config ovf:required=\"false\" vmw:key=\"firmware\" vmw:value=\"efi\"/>\n"
    } else {
        ""
    };
    format!(
        r#"<?xml version="1.0" encoding="UTF-8"?>
<!-- Généré par kastel {ver} -->
<Envelope xmlns="http://schemas.dmtf.org/ovf/envelope/1" xmlns:cim="http://schemas.dmtf.org/wbem/wscim/1/common" xmlns:ovf="http://schemas.dmtf.org/ovf/envelope/1" xmlns:rasd="http://schemas.dmtf.org/wbem/wscim/1/cim-schema/2/CIM_ResourceAllocationSettingData" xmlns:vmw="http://www.vmware.com/schema/ovf" xmlns:vssd="http://schemas.dmtf.org/wbem/wscim/1/cim-schema/2/CIM_VirtualSystemSettingData" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <References>
{refs}  </References>
  <DiskSection>
    <Info>Virtual disk information</Info>
{disks}  </DiskSection>
  <NetworkSection>
    <Info>The list of logical networks</Info>
{netsec}  </NetworkSection>
  <VirtualSystem ovf:id="{name}">
    <Info>A virtual machine</Info>
    <Name>{name}</Name>
    <OperatingSystemSection ovf:id="1" vmw:osType="{guest}">
      <Info>The kind of installed guest operating system</Info>
    </OperatingSystemSection>
    <VirtualHardwareSection>
      <Info>Virtual hardware requirements</Info>
      <System>
        <vssd:ElementName>Virtual Hardware Family</vssd:ElementName>
        <vssd:InstanceID>0</vssd:InstanceID>
        <vssd:VirtualSystemIdentifier>{name}</vssd:VirtualSystemIdentifier>
        <vssd:VirtualSystemType>{hw}</vssd:VirtualSystemType>
      </System>
{items}{fw}    </VirtualHardwareSection>
  </VirtualSystem>
</Envelope>
"#,
        ver = env!("CARGO_PKG_VERSION"),
        name = esc(&vm.name),
        guest = esc(&vm.guest_id),
    )
}

struct HashW<W: Write> {
    inner: W,
    h: Sha256,
}

impl<W: Write> Write for HashW<W> {
    fn write(&mut self, b: &[u8]) -> io::Result<usize> {
        let k = self.inner.write(b)?;
        self.h.update(&b[..k]);
        Ok(k)
    }
    fn flush(&mut self) -> io::Result<()> {
        self.inner.flush()
    }
}

#[derive(Serialize)]
pub struct ExportFile {
    pub file: String,
    pub bytes: u64,
    pub sha256: String,
}

/// Écrit l'export dans `out` : format "ovf" (OVF + VMDK + .mf) ou "raw" (images brutes + vm.json).
pub fn export(repo: &Repo, vm_id: &str, point: &str, out: &Path, format: &str, threads: usize, quiet: bool) -> Result<Vec<ExportFile>> {
    let manifest = repo.manifest(vm_id, point)?;
    let desc = vm_from_manifest(&manifest)?;
    let keys = repo.disk_keys(vm_id, point)?;
    for d in &desc.disks {
        if !keys.contains(&d.key) {
            bail!("disque {} décrit dans le manifeste mais absent du point", d.key);
        }
    }
    fs::create_dir_all(out).with_context(|| format!("création de {}", out.display()))?;
    let mut files = Vec::new();
    let base = safe_file_name(&desc.name);
    for d in &desc.disks {
        let c = Ctx { repo, vm: vm_id, point, disk_key: d.key, threads, quiet };
        if format == "raw" {
            let name = format!("{base}-disk{}.raw", d.key);
            let p = out.join(&name);
            let n = restore::raw_to_file(&c, &p)?;
            files.push(ExportFile { file: name, bytes: n, sha256: String::new() });
        } else {
            let name = disk_file(&desc, d.key);
            let f = BufWriter::with_capacity(1 << 20, File::create(out.join(&name))?);
            let mut hw = HashW { inner: f, h: Sha256::new() };
            let n = restore::vmdk_to_writer(&c, &mut hw, &name, adapter_for(&d.controller))?;
            hw.flush()?;
            files.push(ExportFile { file: name, bytes: n, sha256: hex::encode(hw.h.finalize()) });
        }
    }
    if format == "raw" {
        let name = "vm.json".to_string();
        let b = serde_json::to_vec_pretty(&serde_json::json!({"vm": desc, "point": point, "manifest": manifest}))?;
        fs::write(out.join(&name), &b)?;
        files.push(ExportFile { file: name, bytes: b.len() as u64, sha256: hex::encode(Sha256::digest(&b)) });
        return Ok(files);
    }
    let sizes: Vec<(u32, Option<u64>)> = desc.disks.iter().zip(files.iter()).map(|(d, f)| (d.key, Some(f.bytes))).collect();
    let ovf = descriptor(&desc, &sizes);
    let ovf_name = format!("{base}.ovf");
    fs::write(out.join(&ovf_name), ovf.as_bytes())?;
    files.push(ExportFile { file: ovf_name.clone(), bytes: ovf.len() as u64, sha256: hex::encode(Sha256::digest(ovf.as_bytes())) });
    let mut mf = String::new();
    for f in &files {
        mf.push_str(&format!("SHA256({})= {}\n", f.file, f.sha256));
    }
    let mf_name = format!("{base}.mf");
    fs::write(out.join(&mf_name), mf.as_bytes())?;
    files.push(ExportFile { file: mf_name, bytes: mf.len() as u64, sha256: hex::encode(Sha256::digest(mf.as_bytes())) });
    Ok(files)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn descriptor_contents() {
        let vm: VmDesc = serde_json::from_value(serde_json::json!({
            "name": "app-lin & <x>", "guest_id": "debian12_64Guest", "num_cpu": 2, "memory_mb": 2048,
            "firmware": "efi", "hw_version": "vmx-19",
            "disks": [{"key": 2000, "capacity": 1073741824u64, "controller": "pvscsi", "unit": 0},
                      {"key": 16000, "capacity": 2147483648u64, "controller": "sata", "unit": 0}],
            "nics": [{"network": "VM Network", "type": "vmxnet3", "mac": "00:50:56:aa:bb:cc"}]
        })).unwrap();
        let x = descriptor(&vm, &[(2000, Some(123)), (16000, None)]);
        assert!(x.contains("vmw:osType=\"debian12_64Guest\""));
        assert!(x.contains("VirtualSCSI") && x.contains("vmware.sata.ahci"));
        assert!(x.contains("ovf:size=\"123\""));
        assert!(x.contains("vmw:value=\"efi\""));
        assert!(x.contains("app-lin &amp; &lt;x&gt;"));
        assert!(x.contains("<vssd:VirtualSystemType>vmx-19</vssd:VirtualSystemType>"));
        assert_eq!(x.matches("<rasd:ResourceType>17</rasd:ResourceType>").count(), 2);
        assert_eq!(safe_file_name("../a b"), "_a_b");
    }
}
