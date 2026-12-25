import { Component, OnInit } from '@angular/core';
import { ApiService } from '../services/api.service';
import { I18nService } from '../services/i18n.service';
import { SdkService } from '../services/sdk.service';

/** Surveiller > kastel d'une VM, d'un dossier de VM, d'un cluster ou d'un centre de données : SLA effectif et sa
 *  source, dernier point, RPO et RPO prouvé, points de restauration, historique des sauvegardes et des tests. */
@Component({
  selector: 'kt-objet',
  template: `
<div class="kt-vue">
  <h2>kastel</h2>
  <kt-erreur [message]="erreur"></kt-erreur>
  <div class="kt-actions">
    <button class="btn btn-sm btn-link" (click)="charger()" [disabled]="charge"><cds-icon shape="refresh"></cds-icon> {{ 'Actualiser' | t }}</button>
    <ng-container *ngIf="o && o.known !== false">
      <button class="btn btn-sm btn-link" *ngIf="o?.type === 'VirtualMachine' || o?.assignable" (click)="action('sla', 'Affecter un SLA kastel', 640, 460)">{{ 'Affecter un SLA…' | t }}</button>
      <button class="btn btn-sm btn-link" (click)="action('backup', 'Sauvegarder maintenant', 560, 340)">{{ 'Sauvegarder maintenant' | t }}</button>
      <ng-container *ngIf="o?.type === 'VirtualMachine'">
        <button class="btn btn-sm btn-link" [disabled]="!vm?.points_list?.length" (click)="action('restore', 'Restaurer la VM', 900, 640)">{{ 'Restaurer la VM…' | t }}</button>
        <button class="btn btn-sm btn-link" [disabled]="!vm?.points_list?.length" (click)="action('files', 'Restaurer des fichiers', 1000, 680)">{{ 'Restaurer des fichiers…' | t }}</button>
        <button class="btn btn-sm btn-link" [disabled]="!vm?.points_list?.length" (click)="action('test', 'Tester la restauration', 640, 420)">{{ 'Tester la restauration' | t }}</button>
      </ng-container>
    </ng-container>
  </div>

  <div class="alert alert-info" role="alert" *ngIf="o?.known === false">
    <div class="alert-items"><div class="alert-item static">
      <div class="alert-icon-wrapper"><cds-icon class="alert-icon" shape="info-circle"></cds-icon></div>
      <span class="alert-text">{{ 'Cette VM n\\'est pas dans le périmètre de kastel (centres de données gérés) ou l\\'inventaire n\\'a pas encore été actualisé.' | t }}</span>
    </div></div>
  </div>

  <!-- VM -->
  <ng-container *ngIf="vm">
    <div class="kt-nv">
      <span class="k">{{ 'État de protection' | t }}</span><span><kt-etat [valeur]="vm.state"></kt-etat></span>
      <span class="k">{{ 'SLA' | t }}</span><span>{{ vm.sla_name || ('Aucun' | t) }}</span>
      <span class="k">{{ 'Source du SLA' | t }}</span><span>{{ source(vm.sla_source) }}</span>
      <span class="k">{{ 'Fréquence' | t }}</span><span>{{ vm.frequency_hours ? (('toutes les {0} h' | t: vm.frequency_hours)) : '—' }}</span>
      <span class="k">{{ 'Dernier point' | t }}</span><span>{{ vm.last_created | date_vc }}</span>
      <span class="k">{{ 'RPO' | t }}</span><span>{{ vm.rpo_s | duree }}</span>
      <span class="k">{{ 'RPO prouvé' | t }}</span><span>{{ vm.proven_rpo_s | duree }}<span class="kt-aide" *ngIf="vm.proven_point"> — {{ 'point vérifié du {0}' | t: (vm.proven_created | date_vc) }}</span></span>
      <span class="k">{{ 'Points de restauration' | t }}</span><span>{{ vm.points }} — {{ vm.stored | octets }} {{ 'stockés' | t }}</span>
      <span class="k" *ngIf="vm.last_error">{{ 'Dernière erreur' | t }}</span><span *ngIf="vm.last_error" class="kt-danger">{{ vm.last_error }}</span>
    </div>
    <clr-tabs>
      <clr-tab>
        <button clrTabLink>{{ 'Points de restauration' | t }}</button>
        <clr-tab-content *clrIfActive="true">
          <clr-datagrid [clrDgLoading]="charge">
            <clr-dg-column [clrDgField]="'created'">{{ 'Date' | t }}</clr-dg-column>
            <clr-dg-column>{{ 'Type' | t }}</clr-dg-column>
            <clr-dg-column>{{ 'Cohérence' | t }}</clr-dg-column>
            <clr-dg-column>{{ 'Test de restauration' | t }}</clr-dg-column>
            <clr-dg-column>{{ 'Lu' | t }}</clr-dg-column>
            <clr-dg-column>{{ 'Stocké' | t }}</clr-dg-column>
            <clr-dg-column>{{ 'Fichiers indexés' | t }}</clr-dg-column>
            <clr-dg-placeholder>{{ 'Aucun point de restauration.' | t }}</clr-dg-placeholder>
            <clr-dg-row *clrDgItems="let p of vm.points_list" [clrDgItem]="p">
              <clr-dg-cell>{{ p.created | date_vc }}</clr-dg-cell>
              <clr-dg-cell>{{ p.kind | t }}</clr-dg-cell>
              <clr-dg-cell>{{ p.consistency | t }}</clr-dg-cell>
              <clr-dg-cell><kt-etat [valeur]="p.verified"></kt-etat></clr-dg-cell>
              <clr-dg-cell>{{ p.bytes_read | octets }}</clr-dg-cell>
              <clr-dg-cell>{{ p.bytes_stored | octets }}</clr-dg-cell>
              <clr-dg-cell>{{ p.indexed ? p.files : '—' }}</clr-dg-cell>
              <clr-dg-row-detail *clrIfExpanded>
                <div class="kt-nv">
                  <span class="k">{{ 'Identifiant' | t }}</span><span class="kt-mono">{{ p.id }}</span>
                  <span class="k">{{ 'Disques' | t }}</span>
                  <span><span *ngFor="let d of p.disks; let last = last">{{ d.label }} ({{ d.capacity | octets }}, {{ 'modifié' | t }} {{ d.changed_bytes | octets }}){{ last ? '' : ', ' }}</span></span>
                  <ng-container *ngIf="p.verify_detail">
                    <span class="k">{{ 'Test' | t }}</span>
                    <span>{{ 'démarrage en {0} s, VMware Tools en {1} s, ping {2}, réseau {3}' | t: (p.verify_detail.restore_s ?? '—') : (p.verify_detail.tools_s ?? '—') : (p.verify_detail.ping?.ok ? p.verify_detail.ping.address : ('échoué' | t)) : p.verify_detail.network }} — {{ p.verified_at | date_vc }}</span>
                  </ng-container>
                </div>
              </clr-dg-row-detail>
            </clr-dg-row>
            <clr-dg-footer>{{ vm.points_list.length }} {{ 'élément(s)' | t }}</clr-dg-footer>
          </clr-datagrid>
        </clr-tab-content>
      </clr-tab>
      <clr-tab>
        <button clrTabLink>{{ 'Historique' | t }}</button>
        <clr-tab-content>
          <ng-container *ngTemplateOutlet="historique; context: { $implicit: vm.sessions }"></ng-container>
        </clr-tab-content>
      </clr-tab>
    </clr-tabs>
  </ng-container>

  <!-- dossier, cluster, centre de données -->
  <ng-container *ngIf="o && o.type !== 'VirtualMachine'">
    <div class="kt-nv">
      <span class="k">{{ 'VM' | t }}</span><span>{{ o.vm_count }}</span>
      <span class="k">{{ 'Protégées' | t }}</span><span>{{ o.protected }}</span>
      <span class="k">{{ 'Avec un point vérifié' | t }}</span><span>{{ o.verified }}</span>
      <span class="k">{{ 'Points de restauration' | t }}</span><span>{{ o.points }} — {{ o.stored | octets }} {{ 'stockés' | t }}</span>
      <span class="k" *ngIf="o.assignable">{{ 'SLA affecté ici' | t }}</span><span *ngIf="o.assignable">{{ o.assignment?.sla_name || ('Aucun' | t) }}</span>
    </div>
    <clr-tabs>
      <clr-tab>
        <button clrTabLink>{{ 'Machines virtuelles' | t }}</button>
        <clr-tab-content *clrIfActive="true">
          <clr-datagrid [clrDgLoading]="charge">
            <clr-dg-column [clrDgField]="'name'">{{ 'Nom' | t }}</clr-dg-column>
            <clr-dg-column [clrDgField]="'state'">{{ 'État de protection' | t }}</clr-dg-column>
            <clr-dg-column [clrDgField]="'sla_name'">{{ 'SLA' | t }}</clr-dg-column>
            <clr-dg-column>{{ 'Source du SLA' | t }}</clr-dg-column>
            <clr-dg-column [clrDgField]="'last_created'">{{ 'Dernier point' | t }}</clr-dg-column>
            <clr-dg-column [clrDgField]="'rpo_s'">{{ 'RPO' | t }}</clr-dg-column>
            <clr-dg-column [clrDgField]="'proven_rpo_s'">{{ 'RPO prouvé' | t }}</clr-dg-column>
            <clr-dg-column>{{ 'Points' | t }}</clr-dg-column>
            <clr-dg-placeholder>{{ 'Aucune VM connue de kastel ici.' | t }}</clr-dg-placeholder>
            <clr-dg-row *clrDgItems="let v of o.vms" [clrDgItem]="v">
              <clr-dg-cell><cds-icon shape="vm"></cds-icon> {{ v.name }}</clr-dg-cell>
              <clr-dg-cell><kt-etat [valeur]="v.state"></kt-etat></clr-dg-cell>
              <clr-dg-cell>{{ v.sla_name || '—' }}</clr-dg-cell>
              <clr-dg-cell>{{ source(v.sla_source) }}</clr-dg-cell>
              <clr-dg-cell>{{ v.last_created | date_vc }}</clr-dg-cell>
              <clr-dg-cell>{{ v.rpo_s | duree }}</clr-dg-cell>
              <clr-dg-cell>{{ v.proven_rpo_s | duree }}</clr-dg-cell>
              <clr-dg-cell>{{ v.points }}</clr-dg-cell>
            </clr-dg-row>
            <clr-dg-footer>{{ o.vms.length }} {{ 'élément(s)' | t }}</clr-dg-footer>
          </clr-datagrid>
        </clr-tab-content>
      </clr-tab>
      <clr-tab>
        <button clrTabLink>{{ 'Historique' | t }}</button>
        <clr-tab-content>
          <ng-container *ngTemplateOutlet="historique; context: { $implicit: o.sessions }"></ng-container>
        </clr-tab-content>
      </clr-tab>
    </clr-tabs>
  </ng-container>
</div>

<ng-template #historique let-sessions>
  <clr-datagrid>
    <clr-dg-column [clrDgField]="'created'">{{ 'Début' | t }}</clr-dg-column>
    <clr-dg-column [clrDgField]="'kind'">{{ 'Type' | t }}</clr-dg-column>
    <clr-dg-column>{{ 'Objet' | t }}</clr-dg-column>
    <clr-dg-column [clrDgField]="'state'">{{ 'État' | t }}</clr-dg-column>
    <clr-dg-column>{{ 'Durée' | t }}</clr-dg-column>
    <clr-dg-column>{{ 'Demandée par' | t }}</clr-dg-column>
    <clr-dg-placeholder>{{ 'Aucune session.' | t }}</clr-dg-placeholder>
    <clr-dg-row *clrDgItems="let s of sessions" [clrDgItem]="s">
      <clr-dg-cell>{{ (s.started || s.created) | date_vc }}</clr-dg-cell>
      <clr-dg-cell>{{ s.kind | t }}</clr-dg-cell>
      <clr-dg-cell>{{ s.target_name || o?.name }}</clr-dg-cell>
      <clr-dg-cell><kt-etat [valeur]="s.state"></kt-etat></clr-dg-cell>
      <clr-dg-cell>{{ s.ended && s.started ? (s.ended - s.started | duree) : '—' }}</clr-dg-cell>
      <clr-dg-cell>{{ s.actor }}</clr-dg-cell>
      <clr-dg-row-detail *clrIfExpanded>
        <kt-session [id]="s.id" [ouvert]="true"></kt-session>
      </clr-dg-row-detail>
    </clr-dg-row>
    <clr-dg-footer>{{ sessions?.length || 0 }} {{ 'élément(s)' | t }}</clr-dg-footer>
  </clr-datagrid>
</ng-template>`,
})
export class ObjetComponent implements OnInit {
  o: any = null;
  charge = false;
  erreur = '';

  constructor(private api: ApiService, private sdk: SdkService, private i18n: I18nService) {}

  get vm(): any { return this.o?.type === 'VirtualMachine' ? this.o.vm : null; }

  ngOnInit() {
    this.sdk.surRafraichissement(() => this.charger());
    this.charger();
  }

  async charger() {
    this.charge = true;
    try {
      this.o = await this.api.get('/object', { urn: this.sdk.objet() });
      this.erreur = '';
    } catch (e: any) { this.erreur = e.message; }
    this.charge = false;
  }

  source(s: string | null): string {
    if (!s) { return '—'; }
    if (s === 'VM') { return this.i18n.t('affecté à la VM'); }
    const m = /^(étiquette|dossier) (.*)$/.exec(s);
    return m ? this.i18n.t(m[1]) + ' ' + m[2] : s;
  }

  action(vue: string, titre: string, l: number, h: number) {
    this.sdk.ouvrir('action/' + vue, this.i18n.t(titre), l, h, this.sdk.objet(), null, () => this.charger());
  }
}
