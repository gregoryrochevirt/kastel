import { Component, OnInit } from '@angular/core';
import { ApiService } from '../services/api.service';
import { I18nService } from '../services/i18n.service';
import { SdkService } from '../services/sdk.service';
import { Dialogue } from './base';

/** « Sauvegarder maintenant » : la VM, ou toutes les VM protégées d'un dossier, cluster ou centre de données. */
@Component({
  selector: 'kt-backup',
  template: `
<div class="kt-modale">
  <div class="modal-body">
    <kt-erreur [message]="erreur"></kt-erreur>
    <span class="spinner spinner-inline" *ngIf="!o && !erreur"></span>
    <ng-container *ngIf="o && !r">
      <ng-container *ngIf="o.type === 'VirtualMachine'">
        <p *ngIf="o.vm?.sla_name">{{ 'Une sauvegarde de {0} est lancée tout de suite avec le SLA « {1} » (incrémentale si un point existe).' | t: o.name : o.vm.sla_name }}</p>
        <p *ngIf="o.known && !o.vm?.sla_name">{{ 'Cette VM n\\'a pas de SLA : affectez-lui un SLA d\\'abord.' | t }}</p>
        <p *ngIf="!o.known">{{ 'VM hors du périmètre de kastel.' | t }}</p>
      </ng-container>
      <p *ngIf="o.type !== 'VirtualMachine'">{{ 'Les {0} VM protégées de {1} sont sauvegardées tout de suite ({2} VM sans SLA ignorées).' | t: o.protected : o.name : (o.vm_count - o.protected) }}</p>
    </ng-container>
    <ng-container *ngIf="r">
      <kt-session *ngIf="r.sessions.length === 1" [id]="r.sessions[0].session" (fin)="finSession()"></kt-session>
      <ng-container *ngIf="r.sessions.length > 1">
        <p>{{ '{0} sauvegardes lancées ; suivi dans kastel > Sessions.' | t: r.sessions.length }}</p>
        <ul class="list"><li *ngFor="let s of r.sessions">{{ s.vm }}</li></ul>
      </ng-container>
      <p *ngIf="!r.sessions.length">{{ 'Aucune VM protégée : rien à sauvegarder.' | t }}</p>
    </ng-container>
  </div>
  <div class="modal-footer">
    <button class="btn btn-outline" (click)="fermer()">{{ (r ? 'FERMER' : 'ANNULER') | t }}</button>
    <button class="btn btn-primary" *ngIf="!r" [disabled]="!possible() || occupe" (click)="go()">{{ 'SAUVEGARDER' | t }}</button>
  </div>
</div>`,
})
export class BackupComponent extends Dialogue implements OnInit {
  r: any = null;
  constructor(api: ApiService, sdk: SdkService, i18n: I18nService) { super(api, sdk, i18n); }
  ngOnInit() { this.chargerObjet(); }

  possible(): boolean {
    if (!this.o) { return false; }
    return this.o.type === 'VirtualMachine' ? !!this.o.vm?.sla_name : this.o.protected > 0;
  }

  async go() {
    this.r = await this.lancer('/backup', { urn: this.urn });
    this.session = this.r?.sessions?.[0]?.session || null;
  }
}
