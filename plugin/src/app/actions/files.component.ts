import { Component, OnDestroy, OnInit } from '@angular/core';
import { ApiService } from '../services/api.service';
import { DateVcPipe, I18nService } from '../services/i18n.service';
import { SdkService } from '../services/sdk.service';
import { Dialogue, libellePoint } from './base';

/** « Restaurer des fichiers » : recherche dans l'index de la VM, navigation dans un point monté en lecture seule
 *  (NTFS, ext4, XFS, LVM), téléchargement zip / tar.gz ou restauration dans la VM par VMware Tools. */
@Component({
  selector: 'kt-files',
  template: `
<div class="kt-modale">
  <div class="modal-body">
    <kt-erreur [message]="erreur"></kt-erreur>
    <span class="spinner spinner-inline" *ngIf="!o && !erreur"></span>

    <!-- 1. point et recherche -->
    <ng-container *ngIf="o?.vm && !m && !session">
      <form clrForm clrLayout="horizontal" clrLabelSize="2" class="kt-form" (ngSubmit)="chercher()">
        <clr-select-container>
          <label>{{ 'Point' | t }}</label>
          <select clrSelect [(ngModel)]="point" name="point">
            <option *ngFor="let p of o.vm.points_list" [value]="p.id">{{ lib(p) }}{{ p.indexed ? ' — ' + ('{0} fichiers indexés' | t: p.files) : '' }}</option>
          </select>
        </clr-select-container>
        <clr-input-container>
          <label>{{ 'Rechercher' | t }}</label>
          <input clrInput [(ngModel)]="q" name="q" [placeholder]="'nom de fichier, *.conf, rapport 2026…' | t" />
          <clr-control-helper>{{ 'Recherche dans l\\'index de tous les points de la VM ; jokers * et ? acceptés.' | t }}</clr-control-helper>
        </clr-input-container>
      </form>
      <div class="kt-actions">
        <button class="btn btn-sm btn-secondary" [disabled]="!q || occupe" (click)="chercher()"><cds-icon shape="search"></cds-icon> {{ 'RECHERCHER' | t }}</button>
        <button class="btn btn-sm btn-primary" [disabled]="!point || occupe" (click)="monter()"><cds-icon shape="folder-open"></cds-icon> {{ 'PARCOURIR LE POINT' | t }}</button>
        <span class="spinner spinner-inline" *ngIf="occupe"></span>
      </div>
      <clr-datagrid *ngIf="resultats">
        <clr-dg-column>{{ 'Nom' | t }}</clr-dg-column>
        <clr-dg-column>{{ 'Volume' | t }}</clr-dg-column>
        <clr-dg-column>{{ 'Chemin' | t }}</clr-dg-column>
        <clr-dg-column>{{ 'Versions' | t }}</clr-dg-column>
        <clr-dg-placeholder>{{ 'Aucun fichier trouvé.' | t }}</clr-dg-placeholder>
        <clr-dg-row *ngFor="let r of resultats.results">
          <clr-dg-cell><cds-icon [attr.shape]="r.is_dir ? 'folder' : 'file'"></cds-icon> {{ r.name }}</clr-dg-cell>
          <clr-dg-cell>{{ r.volume }}</clr-dg-cell>
          <clr-dg-cell class="kt-mono">{{ r.path }}</clr-dg-cell>
          <clr-dg-cell>
            <div class="clr-select-wrapper">
              <select class="clr-select" #v>
                <option *ngFor="let x of r.versions" [value]="x.point_id">{{ x.point_created | date_vc }} — {{ x.size | octets }}</option>
              </select>
            </div>
            <button class="btn btn-sm btn-link" (click)="ouvrirResultat(r, v.value)">{{ 'Ouvrir' | t }}</button>
          </clr-dg-cell>
        </clr-dg-row>
        <clr-dg-footer>{{ resultats.count }} {{ 'élément(s)' | t }} — {{ resultats.ms }} ms</clr-dg-footer>
      </clr-datagrid>
    </ng-container>

    <!-- 2. navigation -->
    <ng-container *ngIf="m && !session && !versVm">
      <div class="kt-nv">
        <span class="k">{{ 'Point' | t }}</span><span>{{ m.vm_name }} — {{ pointChoisi?.created | date_vc }}</span>
      </div>
      <form clrForm clrLayout="horizontal" clrLabelSize="2" class="kt-form">
        <clr-select-container>
          <label>{{ 'Volume' | t }}</label>
          <select clrSelect [(ngModel)]="vol" name="vol" (ngModelChange)="aller('/')">
            <option *ngFor="let v of m.volumes" [value]="v.id" [disabled]="!v.browsable">{{ v.name }}{{ v.label ? ' (' + v.label + ')' : '' }} — {{ v.fstype }} — {{ v.size | octets }}{{ m.guest_roots?.[v.id] ? ' — ' + m.guest_roots[v.id] : '' }}{{ v.browsable ? '' : ' — ' + ('illisible' | t) }}</option>
          </select>
        </clr-select-container>
      </form>
      <div class="kt-chemin">
        <button class="btn btn-sm btn-link" (click)="aller('/')"><cds-icon shape="home"></cds-icon></button>
        <ng-container *ngFor="let c of miettes()">
          <span>/</span><button class="btn btn-sm btn-link" (click)="aller(c.chemin)">{{ c.nom }}</button>
        </ng-container>
      </div>
      <clr-datagrid [(clrDgSelected)]="choix" [clrDgLoading]="occupe">
        <clr-dg-column>{{ 'Nom' | t }}</clr-dg-column>
        <clr-dg-column>{{ 'Taille' | t }}</clr-dg-column>
        <clr-dg-column>{{ 'Modifié le' | t }}</clr-dg-column>
        <clr-dg-column>{{ 'Mode' | t }}</clr-dg-column>
        <clr-dg-column>{{ 'Propriétaire' | t }}</clr-dg-column>
        <clr-dg-placeholder>{{ 'Dossier vide.' | t }}</clr-dg-placeholder>
        <clr-dg-row *clrDgItems="let e of entrees" [clrDgItem]="e">
          <clr-dg-cell>
            <a *ngIf="e.dir" href="javascript:void(0)" (click)="aller(joindre(e.name))"><cds-icon shape="folder"></cds-icon> {{ e.name }}</a>
            <span *ngIf="!e.dir"><cds-icon [attr.shape]="e.link ? 'link' : 'file'"></cds-icon> {{ e.name }}</span>
          </clr-dg-cell>
          <clr-dg-cell>{{ e.dir ? '—' : (e.size | octets) }}</clr-dg-cell>
          <clr-dg-cell>{{ e.mtime | date_vc }}</clr-dg-cell>
          <clr-dg-cell class="kt-mono">{{ e.mode }}</clr-dg-cell>
          <clr-dg-cell>{{ e.uid }}:{{ e.gid }}</clr-dg-cell>
        </clr-dg-row>
        <clr-dg-footer>{{ choix.length }} {{ 'sélectionné(s)' | t }} / {{ entrees.length }}</clr-dg-footer>
      </clr-datagrid>
      <div class="kt-actions" *ngIf="lien">
        <a class="btn btn-sm btn-success" [href]="lien" download (click)="lien = ''"><cds-icon shape="download"></cds-icon> {{ 'ENREGISTRER L\\'ARCHIVE' | t }}</a>
        <span class="kt-aide">{{ 'Lien valable 15 minutes.' | t }}</span>
      </div>
    </ng-container>

    <!-- 3. vers la VM -->
    <ng-container *ngIf="m && versVm && !session">
      <p>{{ '{0} élément(s) restauré(s) dans {1} par VMware Tools (aucun flux réseau vers la VM). Propriétaires, droits et ACL sont conservés.' | t: choix.length : o.name }}</p>
      <form clrForm clrLayout="horizontal" clrLabelSize="3" class="kt-form">
        <clr-input-container>
          <label>{{ 'Destination' | t }}</label>
          <input clrInput [(ngModel)]="dest" name="dest" required />
          <clr-control-helper>{{ 'Emplacement d\\'origine du volume dans l\\'invité ; les chemins relatifs sont conservés.' | t }}</clr-control-helper>
        </clr-input-container>
        <clr-select-container>
          <label>{{ 'Fichier existant' | t }}</label>
          <select clrSelect [(ngModel)]="mode" name="mode">
            <option value="garder">{{ 'Garder l\\'actuel, restaurer à côté (suffixe daté)' | t }}</option>
            <option value="ecraser">{{ 'Écraser' | t }}</option>
            <option value="ignorer">{{ 'Ignorer si identique' | t }}</option>
          </select>
        </clr-select-container>
        <clr-input-container>
          <label>{{ 'Compte de l\\'invité' | t }}</label>
          <input clrInput [(ngModel)]="user" name="user" autocomplete="off" required />
        </clr-input-container>
        <clr-password-container>
          <label>{{ 'Mot de passe' | t }}</label>
          <input clrPassword [(ngModel)]="pwd" name="pwd" autocomplete="new-password" required />
          <clr-control-helper>{{ 'Gardé en mémoire le temps de la session, jamais enregistré.' | t }}</clr-control-helper>
        </clr-password-container>
      </form>
    </ng-container>
    <kt-session *ngIf="session" [id]="session" [ouvert]="true" (fin)="finSession()"></kt-session>
  </div>
  <div class="modal-footer">
    <button class="btn btn-outline" (click)="fermer()">{{ (session ? 'FERMER' : 'ANNULER') | t }}</button>
    <ng-container *ngIf="m && !session && !versVm">
      <button class="btn btn-outline" (click)="demonter()">{{ 'RETOUR' | t }}</button>
      <button class="btn btn-secondary" [disabled]="!choix.length || occupe" (click)="telecharger('tar')">{{ 'TAR.GZ' | t }}</button>
      <button class="btn btn-secondary" [disabled]="!choix.length || occupe" (click)="telecharger('zip')">{{ 'ZIP' | t }}</button>
      <button class="btn btn-primary" [disabled]="!choix.length" (click)="preparerVm()">{{ 'RESTAURER DANS LA VM' | t }}</button>
    </ng-container>
    <ng-container *ngIf="m && versVm && !session">
      <button class="btn btn-outline" (click)="versVm = false">{{ 'RETOUR' | t }}</button>
      <button class="btn btn-primary" [disabled]="!dest || !user || !pwd || occupe" (click)="restaurerVm()">{{ 'RESTAURER' | t }}</button>
    </ng-container>
  </div>
</div>`,
})
export class FilesComponent extends Dialogue implements OnInit, OnDestroy {
  point = '';
  q = '';
  resultats: any = null;
  m: any = null;
  vol = '';
  chemin = '/';
  entrees: any[] = [];
  choix: any[] = [];
  lien = '';
  versVm = false;
  dest = '';
  mode = 'garder';
  user = '';
  pwd = '';
  private dv: DateVcPipe;

  constructor(api: ApiService, sdk: SdkService, i18n: I18nService) { super(api, sdk, i18n); this.dv = new DateVcPipe(sdk); }

  async ngOnInit() {
    await this.chargerObjet();
    if (this.o && !this.o.vm) { this.erreur = this.i18n.t('VM hors du périmètre de kastel.'); return; }
    const pts = this.o?.vm?.points_list || [];
    this.point = (pts.find((p: any) => p.indexed) || pts[0])?.id || '';
    if (this.o?.vm && !this.point) { this.erreur = this.i18n.t('Aucun point de restauration pour cette VM.'); }
  }

  ngOnDestroy() { if (this.m && !this.session) { this.api.delete('/mounts/' + this.m.id).catch(() => null); } }

  get pointChoisi(): any { return this.o?.vm?.points_list?.find((p: any) => p.id === (this.m?.point_id || this.point)); }

  lib(p: any): string { return libellePoint(this.i18n, p, v => this.dv.transform(v)); }

  async chercher() {
    this.occupe = true;
    this.erreur = '';
    try { this.resultats = await this.api.get('/search', { q: this.q, urn: this.urn }); } catch (e: any) { this.erreur = e.message; }
    this.occupe = false;
  }

  async monter(volLabel?: string, dossier?: string) {
    this.occupe = true;
    this.erreur = '';
    try {
      this.m = await this.api.post('/mount', { point_id: this.point });
      const v = this.m.volumes.find((x: any) => volLabel && (x.name + (x.label ? ` (${x.label})` : '')) === volLabel) ||
        this.m.volumes.find((x: any) => x.browsable);
      this.vol = v?.id || '';
      this.occupe = false;
      if (this.vol) { await this.aller(dossier || '/'); }
    } catch (e: any) { this.erreur = e.message; this.occupe = false; }
  }

  async ouvrirResultat(r: any, pointId: string) {
    this.point = pointId;
    const parent = r.is_dir ? r.path : (r.path.substring(0, r.path.lastIndexOf('/')) || '/');
    await this.monter(r.volume, parent);
  }

  async aller(chemin: string) {
    this.occupe = true;
    this.lien = '';
    try {
      const r = await this.api.get(`/mounts/${this.m.id}/ls`, { vol: this.vol, path: chemin });
      this.entrees = r.entries;
      this.chemin = r.path;
      this.choix = [];
      this.erreur = '';
    } catch (e: any) { this.erreur = e.message; }
    this.occupe = false;
  }

  joindre(nom: string): string { return (this.chemin === '/' ? '' : this.chemin) + '/' + nom; }

  miettes(): { nom: string; chemin: string }[] {
    const parts = this.chemin.split('/').filter(x => x);
    return parts.map((nom, i) => ({ nom, chemin: '/' + parts.slice(0, i + 1).join('/') }));
  }

  async telecharger(format: string) {
    this.occupe = true;
    try {
      const r = await this.api.post(`/mounts/${this.m.id}/download`, { volume: this.vol, paths: this.choix.map(e => this.joindre(e.name)), format });
      this.lien = this.api.url('/' + r.url);
      this.erreur = '';
    } catch (e: any) { this.erreur = e.message; }
    this.occupe = false;
  }

  preparerVm() {
    this.dest = this.m.guest_roots?.[this.vol] || '';
    this.versVm = true;
  }

  async restaurerVm() {
    await this.lancer(`/mounts/${this.m.id}/restore`, { volume: this.vol, paths: this.choix.map(e => this.joindre(e.name)),
      destination: this.dest, mode: this.mode, guest_user: this.user, guest_password: this.pwd });
    this.pwd = '';
  }

  async demonter() {
    const id = this.m.id;
    this.m = null;
    this.entrees = [];
    this.choix = [];
    await this.api.delete('/mounts/' + id).catch(() => null);
  }
}
