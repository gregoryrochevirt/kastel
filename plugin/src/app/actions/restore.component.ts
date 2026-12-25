import { Component, OnInit } from '@angular/core';
import { ApiService } from '../services/api.service';
import { DateVcPipe, I18nService } from '../services/i18n.service';
import { SdkService } from '../services/sdk.service';
import { Dialogue, libellePoint } from './base';

/** « Restaurer la VM » : point, nom de la nouvelle VM, hôte, datastore, réseau, démarrage ; la VM d'origine n'est
 *  jamais écrasée (nom différent exigé). */
@Component({
  selector: 'kt-restore',
  template: `
<div class="kt-modale">
  <div class="modal-body">
    <kt-erreur [message]="erreur"></kt-erreur>
    <span class="spinner spinner-inline" *ngIf="(!o || !cibles) && !erreur"></span>
    <ng-container *ngIf="o?.vm && cibles && !session">
      <form clrForm clrLayout="horizontal" clrLabelSize="3" class="kt-form">
        <clr-select-container>
          <label>{{ 'Point' | t }}</label>
          <select clrSelect [(ngModel)]="point" name="point" (ngModelChange)="choisirPoint()">
            <option *ngFor="let p of o.vm.points_list" [value]="p.id">{{ lib(p) }}</option>
          </select>
        </clr-select-container>
        <clr-input-container>
          <label>{{ 'Nom de la VM' | t }}</label>
          <input clrInput class="kt-large" [(ngModel)]="nom" name="nom" maxlength="80" required pattern="[A-Za-z0-9 ._()-]{1,80}" />
          <clr-control-helper>{{ 'Nouvelle VM ; la VM d\\'origine n\\'est pas modifiée.' | t }}</clr-control-helper>
          <clr-control-error>{{ 'Lettres, chiffres, espace et . _ - ( ) ; 80 caractères au plus.' | t }}</clr-control-error>
        </clr-input-container>
        <clr-select-container>
          <label>{{ 'Hôte' | t }}</label>
          <select clrSelect [(ngModel)]="hote" name="hote" (ngModelChange)="choisirHote()">
            <option *ngFor="let h of cibles" [value]="h.name">{{ h.name }} ({{ h.datacenter }})</option>
          </select>
        </clr-select-container>
        <clr-select-container>
          <label>{{ 'Datastore' | t }}</label>
          <select clrSelect [(ngModel)]="ds" name="ds">
            <option *ngFor="let d of hoteChoisi?.datastores" [value]="d.name">{{ d.name }} — {{ d.free | octets }} {{ 'libres' | t }}</option>
          </select>
          <clr-control-helper>{{ 'Disques de la VM : {0} provisionnés.' | t: (taille | octets) }}</clr-control-helper>
        </clr-select-container>
        <clr-select-container>
          <label>{{ 'Réseau' | t }}</label>
          <select clrSelect [(ngModel)]="reseau" name="reseau">
            <option value="">{{ 'Réseaux d\\'origine ({0})' | t: reseauxOrigine() }}</option>
            <option *ngFor="let n of hoteChoisi?.networks" [value]="n">{{ n }}</option>
          </select>
        </clr-select-container>
        <clr-checkbox-container>
          <label>{{ 'Options' | t }}</label>
          <clr-checkbox-wrapper>
            <input type="checkbox" clrCheckbox [(ngModel)]="demarrer" name="demarrer" />
            <label>{{ 'Démarrer la VM après la restauration' | t }}</label>
          </clr-checkbox-wrapper>
          <clr-checkbox-wrapper>
            <input type="checkbox" clrCheckbox [(ngModel)]="mac" name="mac" />
            <label>{{ 'Garder les adresses MAC d\\'origine' | t }}</label>
          </clr-checkbox-wrapper>
          <clr-control-helper *ngIf="mac">{{ 'Conflit d\\'adresses si la VM d\\'origine est allumée sur le même réseau.' | t }}</clr-control-helper>
        </clr-checkbox-container>
      </form>
    </ng-container>
    <kt-session *ngIf="session" [id]="session" [ouvert]="true" (fin)="finSession()"></kt-session>
  </div>
  <div class="modal-footer">
    <button class="btn btn-outline" (click)="fermer()">{{ (session ? 'FERMER' : 'ANNULER') | t }}</button>
    <button class="btn btn-primary" *ngIf="!session" [disabled]="!valide() || occupe" (click)="go()">{{ 'RESTAURER' | t }}</button>
  </div>
</div>`,
})
export class RestoreComponent extends Dialogue implements OnInit {
  cibles: any[] | null = null;
  point = '';
  nom = '';
  hote = '';
  ds = '';
  reseau = '';
  demarrer = false;
  mac = false;
  private dv: DateVcPipe;

  constructor(api: ApiService, sdk: SdkService, i18n: I18nService) { super(api, sdk, i18n); this.dv = new DateVcPipe(sdk); }

  async ngOnInit() {
    try {
      const [, c] = await Promise.all([this.chargerObjet(), this.api.get('/restore-targets')]);
      this.cibles = c;
    } catch (e: any) { this.erreur = e.message; return; }
    if (this.o && !this.o.vm) { this.erreur = this.i18n.t('VM hors du périmètre de kastel.'); return; }
    if (!this.o?.vm?.points_list?.length) { this.erreur = this.i18n.t('Aucun point de restauration pour cette VM.'); return; }
    this.nom = (this.o.name + '-restauree').substring(0, 80);
    this.point = this.o.vm.points_list[0].id;
    this.choisirPoint();
  }

  get pointChoisi(): any { return this.o?.vm?.points_list?.find((p: any) => p.id === this.point); }
  get hoteChoisi(): any { return this.cibles?.find(h => h.name === this.hote); }
  get taille(): number { return (this.pointChoisi?.disks || []).reduce((a: number, d: any) => a + (d.capacity || 0), 0); }

  choisirPoint() {
    const vm = this.pointChoisi?.vm || {};
    this.hote = this.cibles?.find(h => h.name === vm.host)?.name || this.cibles?.[0]?.name || '';
    this.choisirHote(vm.datastore);
  }

  choisirHote(prefere?: string) {
    const h = this.hoteChoisi;
    this.ds = h?.datastores?.find((d: any) => d.name === prefere)?.name || h?.datastores?.[0]?.name || '';
  }

  reseauxOrigine(): string {
    return [...new Set((this.pointChoisi?.vm?.nics || []).map((n: any) => n.network))].join(', ') || '—';
  }

  valide(): boolean {
    return !!this.point && /^[A-Za-z0-9 ._()-]{1,80}$/.test(this.nom) && this.nom !== this.o?.name && !!this.hote && !!this.ds;
  }

  go() {
    this.lancer('/restore', { point_id: this.point, name: this.nom, host: this.hote, datastore: this.ds,
      network: this.reseau || null, power_on: this.demarrer, keep_mac: this.mac });
  }

  lib(p: any): string { return libellePoint(this.i18n, p, v => this.dv.transform(v)); }
}
