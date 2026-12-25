import { Component, OnInit } from '@angular/core';
import { ApiService } from '../services/api.service';
import { DateVcPipe, I18nService } from '../services/i18n.service';
import { SdkService } from '../services/sdk.service';
import { Dialogue, libellePoint } from './base';

/** « Tester la restauration » : le point choisi est restauré sur le groupe de ports isolé, démarré, VMware Tools et
 *  ping contrôlés, puis la VM de test est détruite ; un succès fait passer le point à « vérifié » (RPO prouvé). */
@Component({
  selector: 'kt-test',
  template: `
<div class="kt-modale">
  <div class="modal-body">
    <kt-erreur [message]="erreur"></kt-erreur>
    <span class="spinner spinner-inline" *ngIf="!o && !erreur"></span>
    <ng-container *ngIf="o?.vm && !session">
      <p>{{ 'Le point est restauré dans une VM de test reliée au seul réseau isolé de kastel, démarrée, contrôlée (VMware Tools, ping), puis supprimée. La VM d\\'origine n\\'est pas touchée.' | t }}</p>
      <form clrForm clrLayout="horizontal" clrLabelSize="3" class="kt-form">
        <clr-select-container>
          <label>{{ 'Point' | t }}</label>
          <select clrSelect [(ngModel)]="point" name="point">
            <option *ngFor="let p of o.vm.points_list" [value]="p.id">{{ lib(p) }}</option>
          </select>
        </clr-select-container>
      </form>
    </ng-container>
    <kt-session *ngIf="session" [id]="session" [ouvert]="true" (fin)="finSession()"></kt-session>
  </div>
  <div class="modal-footer">
    <button class="btn btn-outline" (click)="fermer()">{{ (session ? 'FERMER' : 'ANNULER') | t }}</button>
    <button class="btn btn-primary" *ngIf="!session" [disabled]="!point || occupe" (click)="lancer('/test', { point_id: point })">{{ 'TESTER' | t }}</button>
  </div>
</div>`,
})
export class TestComponent extends Dialogue implements OnInit {
  point = '';
  private dv: DateVcPipe;
  constructor(api: ApiService, sdk: SdkService, i18n: I18nService) { super(api, sdk, i18n); this.dv = new DateVcPipe(sdk); }

  async ngOnInit() {
    await this.chargerObjet();
    if (this.o && !this.o.vm) { this.erreur = this.i18n.t('VM hors du périmètre de kastel.'); }
    this.point = this.o?.vm?.points_list?.[0]?.id || '';
    if (this.o?.vm && !this.point) { this.erreur = this.i18n.t('Aucun point de restauration pour cette VM.'); }
  }

  lib(p: any): string { return libellePoint(this.i18n, p, v => this.dv.transform(v)); }
}
