import { Component, OnInit } from '@angular/core';
import { ApiService } from '../services/api.service';
import { I18nService } from '../services/i18n.service';
import { SdkService } from '../services/sdk.service';
import { Dialogue } from './base';

/** « Affecter un SLA kastel » à une VM, un dossier de VM ou un centre de données (ou retirer l'affectation). */
@Component({
  selector: 'kt-sla',
  template: `
<div class="kt-modale">
  <div class="modal-body">
    <kt-erreur [message]="erreur"></kt-erreur>
    <span class="spinner spinner-inline" *ngIf="!o && !erreur"></span>
    <ng-container *ngIf="o && !fait">
      <div class="kt-nv">
        <span class="k">{{ 'Objet' | t }}</span><span>{{ o.name }}</span>
        <span class="k">{{ 'SLA effectif' | t }}</span><span>{{ effectif() }}</span>
        <span class="k">{{ 'Affecté directement' | t }}</span><span>{{ (o.vm?.assignment || o.assignment)?.sla_name || ('Aucun' | t) }}</span>
      </div>
      <form clrForm clrLayout="horizontal" clrLabelSize="4" class="kt-form">
        <clr-select-container>
          <label>{{ 'SLA' | t }}</label>
          <select clrSelect [(ngModel)]="choix" name="choix">
            <option value="">{{ 'Aucun (hériter du dossier ou de l\\'étiquette)' | t }}</option>
            <option *ngFor="let s of slas" [value]="s.id">{{ s.name }} — {{ 'toutes les {0} h' | t: s.frequency_hours }}, {{ '{0} points' | t: s.retention_points }}, {{ s.repository }}</option>
          </select>
          <clr-control-helper>{{ o.type === 'VirtualMachine' ? ('Priorité : VM, puis étiquette, puis dossier le plus proche.' | t) : ('Les VM du conteneur, présentes et futures, reçoivent ce SLA sauf affectation plus proche.' | t) }}</clr-control-helper>
        </clr-select-container>
      </form>
    </ng-container>
    <ng-container *ngIf="fait">
      <div class="alert alert-success" role="alert">
        <div class="alert-items"><div class="alert-item static">
          <div class="alert-icon-wrapper"><cds-icon class="alert-icon" shape="check-circle"></cds-icon></div>
          <span class="alert-text">{{ 'Affectation enregistrée : {0} VM protégée(s) dans le périmètre, étiquettes kastel-sla mises à jour ({1}).' | t: fait.sync.protected : fait.sync.tags_changed }}</span>
        </div></div>
      </div>
    </ng-container>
  </div>
  <div class="modal-footer">
    <button class="btn btn-outline" (click)="fermer()">{{ (fait ? 'FERMER' : 'ANNULER') | t }}</button>
    <button class="btn btn-primary" *ngIf="!fait" [disabled]="!o || occupe" (click)="appliquer()">{{ 'APPLIQUER' | t }}</button>
  </div>
</div>`,
})
export class SlaComponent extends Dialogue implements OnInit {
  slas: any[] = [];
  choix = '';
  fait: any = null;

  constructor(api: ApiService, sdk: SdkService, i18n: I18nService) { super(api, sdk, i18n); }

  async ngOnInit() {
    try {
      [this.slas] = await Promise.all([this.api.get('/slas'), this.chargerObjet()]);
      const a = this.o?.vm?.assignment || this.o?.assignment;
      this.choix = a?.sla_id || '';
      if (this.o && this.o.type !== 'VirtualMachine' && !this.o.assignable) {
        this.erreur = this.i18n.t('Un SLA s\'affecte à une VM, un dossier de VM ou un centre de données.');
      }
    } catch (e: any) { this.erreur = e.message; }
  }

  effectif(): string {
    if (this.o?.type !== 'VirtualMachine') { return '—'; }
    const v = this.o.vm;
    return v?.sla_name ? `${v.sla_name} (${v.sla_source})` : this.i18n.t('Aucun');
  }

  async appliquer() {
    this.occupe = true;
    this.erreur = '';
    try {
      this.fait = await this.api.post('/assign', { urn: this.urn, sla_id: this.choix || null });
    } catch (e: any) { this.erreur = e.message; }
    this.occupe = false;
  }

  override fermer() { this.sdk.fermer(this.fait ? { ok: true } : null); }
}
