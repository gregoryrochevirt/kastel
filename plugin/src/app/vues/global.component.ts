import { Component, OnInit } from '@angular/core';
import { ApiService } from '../services/api.service';
import { I18nService } from '../services/i18n.service';
import { SdkService } from '../services/sdk.service';

/** Vue globale (menu du vSphere Client > kastel) : tableau de bord, sessions, alertes, SLA et étiquettes, à propos. */
@Component({
  selector: 'kt-global',
  template: `
<div class="kt-vue">
  <h2>kastel</h2>
  <kt-erreur [message]="erreur"></kt-erreur>
  <div class="kt-actions">
    <button class="btn btn-sm btn-link" (click)="charger()" [disabled]="charge"><cds-icon shape="refresh"></cds-icon> {{ 'Actualiser' | t }}</button>
    <span class="kt-aide" *ngIf="ctx">{{ '{0} — rôle kastel : {1} — kastel {2}' | t: ctx.user : (ctx.role_label | t) : ctx.version }}</span>
  </div>
  <clr-tabs>
    <clr-tab>
      <button clrTabLink>{{ 'Tableau de bord' | t }}</button>
      <clr-tab-content *clrIfActive="true">
        <ng-container *ngIf="d">
          <div class="kt-kpi">
            <div class="card"><div class="card-block"><div class="v">{{ d.vms_protected }} / {{ d.vms_total }}</div><div class="l">{{ 'VM protégées' | t }}</div></div></div>
            <div class="card"><div class="card-block"><div class="v kt-ok">{{ d.states['protégée'] }}</div><div class="l">{{ 'Dans le RPO' | t }}</div></div></div>
            <div class="card"><div class="card-block"><div class="v" [class.kt-alerte]="d.states['RPO dépassé']">{{ d.states['RPO dépassé'] }}</div><div class="l">{{ 'RPO dépassé' | t }}</div></div></div>
            <div class="card"><div class="card-block"><div class="v" [class.kt-danger]="d.states['échec']">{{ d.states['échec'] }}</div><div class="l">{{ 'En échec' | t }}</div></div></div>
            <div class="card"><div class="card-block"><div class="v">{{ d.verified }}</div><div class="l">{{ 'Avec un point vérifié' | t }}</div></div></div>
            <div class="card"><div class="card-block"><div class="v">{{ d.worst_proven_rpo_s | duree }}</div><div class="l">{{ 'Pire RPO prouvé' | t }}</div></div></div>
            <div class="card"><div class="card-block"><div class="v">{{ d.points }}</div><div class="l">{{ 'Points de restauration' | t }}</div></div></div>
            <div class="card"><div class="card-block"><div class="v">{{ d.bytes_stored | octets }}</div><div class="l">{{ 'Stockés ({0} lus)' | t: (d.bytes_read | octets) }}</div></div></div>
          </div>
          <div class="kt-sous-titre">{{ 'Dépôts' | t }}</div>
          <clr-datagrid>
            <clr-dg-column>{{ 'Nom' | t }}</clr-dg-column>
            <clr-dg-column>{{ 'Export NFS' | t }}</clr-dg-column>
            <clr-dg-column>{{ 'État' | t }}</clr-dg-column>
            <clr-dg-column>{{ 'Libre' | t }}</clr-dg-column>
            <clr-dg-column>{{ 'Capacité' | t }}</clr-dg-column>
            <clr-dg-column>{{ 'Points' | t }}</clr-dg-column>
            <clr-dg-placeholder>{{ 'Aucun dépôt.' | t }}</clr-dg-placeholder>
            <clr-dg-row *ngFor="let r of d.repositories">
              <clr-dg-cell><cds-icon shape="storage"></cds-icon> {{ r.name }}</clr-dg-cell>
              <clr-dg-cell class="kt-mono">{{ r.server }}:{{ r.export }}</clr-dg-cell>
              <clr-dg-cell><kt-etat [valeur]="r.mounted ? 'monté' : 'non monté'"></kt-etat></clr-dg-cell>
              <clr-dg-cell>{{ r.free | octets }}</clr-dg-cell>
              <clr-dg-cell>{{ r.total | octets }}</clr-dg-cell>
              <clr-dg-cell>{{ r.points }}</clr-dg-cell>
            </clr-dg-row>
          </clr-datagrid>
          <div class="kt-sous-titre">{{ 'VM protégées' | t }}</div>
          <clr-datagrid>
            <clr-dg-column [clrDgField]="'name'">{{ 'Nom' | t }}</clr-dg-column>
            <clr-dg-column [clrDgField]="'state'">{{ 'État de protection' | t }}</clr-dg-column>
            <clr-dg-column [clrDgField]="'sla_name'">{{ 'SLA' | t }}</clr-dg-column>
            <clr-dg-column [clrDgField]="'last_created'">{{ 'Dernier point' | t }}</clr-dg-column>
            <clr-dg-column [clrDgField]="'rpo_s'">{{ 'RPO' | t }}</clr-dg-column>
            <clr-dg-column [clrDgField]="'proven_rpo_s'">{{ 'RPO prouvé' | t }}</clr-dg-column>
            <clr-dg-placeholder>{{ 'Aucune VM protégée.' | t }}</clr-dg-placeholder>
            <clr-dg-row *clrDgItems="let v of d.vms" [clrDgItem]="v">
              <clr-dg-cell><a href="javascript:void(0)" (click)="ouvrirVm(v)"><cds-icon shape="vm"></cds-icon> {{ v.name }}</a></clr-dg-cell>
              <clr-dg-cell><kt-etat [valeur]="v.state"></kt-etat></clr-dg-cell>
              <clr-dg-cell>{{ v.sla_name }}</clr-dg-cell>
              <clr-dg-cell>{{ v.last_created | date_vc }}</clr-dg-cell>
              <clr-dg-cell>{{ v.rpo_s | duree }}</clr-dg-cell>
              <clr-dg-cell>{{ v.proven_rpo_s | duree }}</clr-dg-cell>
            </clr-dg-row>
            <clr-dg-footer>{{ d.vms.length }} {{ 'élément(s)' | t }}</clr-dg-footer>
          </clr-datagrid>
        </ng-container>
      </clr-tab-content>
    </clr-tab>
    <clr-tab>
      <button clrTabLink (click)="chargerSessions()">{{ 'Sessions' | t }}</button>
      <clr-tab-content>
        <clr-datagrid [clrDgLoading]="charge">
          <clr-dg-column [clrDgField]="'created'">{{ 'Début' | t }}</clr-dg-column>
          <clr-dg-column [clrDgField]="'kind'">{{ 'Type' | t }}</clr-dg-column>
          <clr-dg-column [clrDgField]="'target_name'">{{ 'Objet' | t }}</clr-dg-column>
          <clr-dg-column [clrDgField]="'state'">{{ 'État' | t }}</clr-dg-column>
          <clr-dg-column>{{ 'Progression' | t }}</clr-dg-column>
          <clr-dg-column>{{ 'Durée' | t }}</clr-dg-column>
          <clr-dg-column [clrDgField]="'actor'">{{ 'Demandée par' | t }}</clr-dg-column>
          <clr-dg-placeholder>{{ 'Aucune session.' | t }}</clr-dg-placeholder>
          <clr-dg-row *clrDgItems="let s of sessions" [clrDgItem]="s">
            <clr-dg-cell>{{ (s.started || s.created) | date_vc }}</clr-dg-cell>
            <clr-dg-cell>{{ s.kind | t }}</clr-dg-cell>
            <clr-dg-cell>{{ s.target_name }}</clr-dg-cell>
            <clr-dg-cell><kt-etat [valeur]="s.state"></kt-etat></clr-dg-cell>
            <clr-dg-cell>{{ (s.progress * 100) | number: '1.0-0' }} %</clr-dg-cell>
            <clr-dg-cell>{{ s.ended && s.started ? (s.ended - s.started | duree) : '—' }}</clr-dg-cell>
            <clr-dg-cell>{{ s.actor }}</clr-dg-cell>
            <clr-dg-row-detail *clrIfExpanded><kt-session [id]="s.id" [ouvert]="true"></kt-session></clr-dg-row-detail>
          </clr-dg-row>
          <clr-dg-footer>
            <clr-dg-pagination #pg [clrDgPageSize]="25">{{ pg.firstItem + 1 }} - {{ pg.lastItem + 1 }} / {{ pg.totalItems }} {{ 'élément(s)' | t }}</clr-dg-pagination>
          </clr-dg-footer>
        </clr-datagrid>
      </clr-tab-content>
    </clr-tab>
    <clr-tab>
      <button clrTabLink (click)="chargerAlertes()">{{ 'Alertes' | t }} <span class="badge badge-danger" *ngIf="d?.alerts?.length">{{ d.alerts.length }}</span></button>
      <clr-tab-content>
        <clr-datagrid [(clrDgSelected)]="alertesChoisies">
          <clr-dg-action-bar>
            <button class="btn btn-sm btn-secondary" [disabled]="!alertesChoisies.length || !operateur" (click)="acquitter()">{{ 'Acquitter' | t }}</button>
          </clr-dg-action-bar>
          <clr-dg-column [clrDgField]="'ts'">{{ 'Date' | t }}</clr-dg-column>
          <clr-dg-column [clrDgField]="'level'">{{ 'Gravité' | t }}</clr-dg-column>
          <clr-dg-column [clrDgField]="'kind'">{{ 'Catégorie' | t }}</clr-dg-column>
          <clr-dg-column [clrDgField]="'target'">{{ 'Objet' | t }}</clr-dg-column>
          <clr-dg-column>{{ 'Message' | t }}</clr-dg-column>
          <clr-dg-placeholder>{{ 'Aucune alerte.' | t }}</clr-dg-placeholder>
          <clr-dg-row *clrDgItems="let a of alertes" [clrDgItem]="a">
            <clr-dg-cell>{{ a.ts | date_vc }}</clr-dg-cell>
            <clr-dg-cell><span class="kt-etat" [class.kt-danger]="a.level === 'error'" [class.kt-alerte]="a.level === 'warning'"><cds-icon [attr.shape]="a.level === 'error' ? 'exclamation-circle' : 'exclamation-triangle'" [attr.solid]="true"></cds-icon>{{ a.level | t }}</span></clr-dg-cell>
            <clr-dg-cell>{{ a.kind | t }}</clr-dg-cell>
            <clr-dg-cell>{{ a.target }}</clr-dg-cell>
            <clr-dg-cell>{{ a.message }}</clr-dg-cell>
          </clr-dg-row>
          <clr-dg-footer>{{ alertes.length }} {{ 'élément(s)' | t }}</clr-dg-footer>
        </clr-datagrid>
      </clr-tab-content>
    </clr-tab>
    <clr-tab>
      <button clrTabLink (click)="chargerSla()">{{ 'SLA' | t }}</button>
      <clr-tab-content>
        <clr-datagrid>
          <clr-dg-column>{{ 'Nom' | t }}</clr-dg-column>
          <clr-dg-column>{{ 'Fréquence' | t }}</clr-dg-column>
          <clr-dg-column>{{ 'Rétention' | t }}</clr-dg-column>
          <clr-dg-column>{{ 'Dépôt' | t }}</clr-dg-column>
          <clr-dg-column>{{ 'Test de restauration' | t }}</clr-dg-column>
          <clr-dg-column>{{ 'VM' | t }}</clr-dg-column>
          <clr-dg-column>{{ 'Affecté à' | t }}</clr-dg-column>
          <clr-dg-placeholder>{{ 'Aucun SLA (les SLA se créent dans l\\'interface de kastel).' | t }}</clr-dg-placeholder>
          <clr-dg-row *ngFor="let s of slas">
            <clr-dg-cell>{{ s.name }}</clr-dg-cell>
            <clr-dg-cell>{{ 'toutes les {0} h' | t: s.frequency_hours }}{{ s.window_start ? ' (' + s.window_start + ')' : '' }}</clr-dg-cell>
            <clr-dg-cell>{{ retention(s) }}</clr-dg-cell>
            <clr-dg-cell>{{ s.repository }}</clr-dg-cell>
            <clr-dg-cell>{{ s.verify_every_days ? ('tous les {0} j' | t: s.verify_every_days) : ('désactivé' | t) }}</clr-dg-cell>
            <clr-dg-cell>{{ s.vms }}</clr-dg-cell>
            <clr-dg-cell>{{ affectations(s) }}</clr-dg-cell>
          </clr-dg-row>
        </clr-datagrid>
        <div class="kt-sous-titre">{{ 'SLA par dossier de VM' | t }}</div>
        <p class="kt-aide">{{ 'Les VM d\\'un dossier, présentes et futures, reçoivent son SLA ; un dossier plus proche, une étiquette ou une affectation à la VM l\\'emportent.' | t }}</p>
        <clr-datagrid [clrDgLoading]="chargeTags">
          <clr-dg-column>{{ 'Dossier' | t }}</clr-dg-column>
          <clr-dg-column>{{ 'VM directement dedans' | t }}</clr-dg-column>
          <clr-dg-column>{{ 'SLA' | t }}</clr-dg-column>
          <clr-dg-placeholder>{{ 'Aucun dossier dans le périmètre.' | t }}</clr-dg-placeholder>
          <clr-dg-row *ngFor="let f of dossiers">
            <clr-dg-cell><span [style.padding-left.rem]="f.depth * 1.2"><cds-icon [attr.shape]="f.kind === 'datacenter' ? 'building' : 'folder'"></cds-icon> {{ f.name }}</span></clr-dg-cell>
            <clr-dg-cell>{{ f.vms }}</clr-dg-cell>
            <clr-dg-cell>
              <div class="clr-select-wrapper">
                <select class="clr-select" [disabled]="!operateur || f.busy" [ngModel]="f.sla_id || ''" (ngModelChange)="affecterDossier(f, $event)">
                  <option value="">{{ 'Aucun' | t }}</option>
                  <option *ngFor="let s of slas" [value]="s.id">{{ s.name }}</option>
                </select>
              </div>
              <span class="spinner spinner-inline" *ngIf="f.busy"></span>
            </clr-dg-cell>
          </clr-dg-row>
          <clr-dg-footer>{{ dossiers.length }} {{ 'élément(s)' | t }}</clr-dg-footer>
        </clr-datagrid>
        <div class="kt-sous-titre">{{ 'SLA par étiquette vCenter' | t }}</div>
        <p class="kt-aide">{{ 'Les VM qui portent l\\'étiquette reçoivent le SLA (une affectation directe ou par dossier reste prioritaire selon l\\'ordre : VM, étiquette, dossier). La catégorie « kastel-sla » est tenue par kastel et n\\'apparaît pas ici.' | t }}</p>
        <clr-datagrid [clrDgLoading]="chargeTags">
          <clr-dg-column [clrDgField]="'category'">{{ 'Catégorie' | t }}</clr-dg-column>
          <clr-dg-column [clrDgField]="'name'">{{ 'Étiquette' | t }}</clr-dg-column>
          <clr-dg-column>{{ 'VM étiquetées' | t }}</clr-dg-column>
          <clr-dg-column>{{ 'SLA' | t }}</clr-dg-column>
          <clr-dg-placeholder>{{ 'Aucune étiquette dans vCenter.' | t }}</clr-dg-placeholder>
          <clr-dg-row *clrDgItems="let t of tags" [clrDgItem]="t">
            <clr-dg-cell>{{ t.category }}</clr-dg-cell>
            <clr-dg-cell><cds-icon shape="tag"></cds-icon> {{ t.name }}</clr-dg-cell>
            <clr-dg-cell>{{ t.vms }}</clr-dg-cell>
            <clr-dg-cell>
              <div class="clr-select-wrapper">
                <select class="clr-select" [disabled]="!operateur || t.busy" [ngModel]="t.sla_id || ''" (ngModelChange)="affecterTag(t, $event)">
                  <option value="">{{ 'Aucun' | t }}</option>
                  <option *ngFor="let s of slas" [value]="s.id">{{ s.name }}</option>
                </select>
              </div>
              <span class="spinner spinner-inline" *ngIf="t.busy"></span>
            </clr-dg-cell>
          </clr-dg-row>
          <clr-dg-footer>{{ tags.length }} {{ 'élément(s)' | t }}</clr-dg-footer>
        </clr-datagrid>
      </clr-tab-content>
    </clr-tab>
    <clr-tab>
      <button clrTabLink (click)="chargerPorts()">{{ 'Ports' | t }}</button>
      <clr-tab-content>
        <div class="kt-ports" *ngIf="ports">
          <p class="kt-aide">{{ 'Flux réseau de kastel à ouvrir dans les pare-feu. Flèche des schémas : du client vers le serveur.' | t }}</p>
          <table class="table table-compact">
            <thead><tr><th>{{ 'Source' | t }}</th><th>{{ 'Destination' | t }}</th><th>{{ 'Port' | t }}</th><th>{{ 'Protocole' | t }}</th><th>{{ 'Service' | t }}</th><th>{{ 'Obligatoire' | t }}</th></tr></thead>
            <tbody>
              <tr *ngFor="let f of ports.flux">
                <td class="left">{{ f.src[n] }}</td><td class="left">{{ f.dst[n] }}</td><td>{{ f.port }}</td>
                <td>{{ f.proto | t }}</td><td class="left">{{ f.service[n] }}</td><td>{{ (f.obligatoire ? 'oui' : 'non') | t }}</td>
              </tr>
            </tbody>
          </table>
          <div *ngFor="let s of ports.schemas" class="kt-ports-schema">
            <h4>{{ s.titre[n] }}</h4>
            <img [src]="'/static/ports/kastel-ports-' + s.id + '-' + (n ? 'en' : 'fr') + '.svg'" [alt]="s.titre[n]">
          </div>
          <h4>{{ 'Règles de pare-feu (nftables)' | t }}</h4>
          <pre class="kt-regles">{{ ports.regles_nft[n] }}</pre>
        </div>
      </clr-tab-content>
    </clr-tab>
    <clr-tab>
      <button clrTabLink (click)="chargerApropos()">{{ 'À propos' | t }}</button>
      <clr-tab-content>
        <div class="kt-apropos" *ngIf="apropos">
          <h3>kastel {{ apropos.version }}</h3>
          <blockquote class="kt-slogan">
            <p>{{ 'L\\'intelligence artificielle est formidable, ne lui faites pas confiance.' | t }}</p>
            <p class="kt-aide">{{ 'kastel a été écrit avec l\\'aide d\\'une IA : malgré tous ses talents, elle se trompe parfois, exactement comme les humains. Vérifiez vos sauvegardes 😊' | t }}</p>
          </blockquote>
          <table class="table table-vertical table-compact">
            <tbody>
              <tr><th>{{ 'Auteurs' | t }}</th><td>{{ 'Gregory Roche et Claude Code' | t }}</td></tr>
              <tr><th>{{ 'Licence' | t }}</th><td>{{ apropos.license }} · <a [href]="apropos.license_url" target="_blank" rel="noopener">{{ 'texte de la licence' | t }}</a></td></tr>
              <tr><th>{{ 'Code source' | t }}</th><td><a [href]="apropos.source_url" target="_blank" rel="noopener">{{ apropos.source_url }}</a></td></tr>
              <tr><th>{{ 'Plugin du vSphere Client' | t }}</th><td>{{ apropos.plugin.version }}</td></tr>
              <tr><th>{{ 'Appliance (OVA)' | t }}</th><td>{{ apropos.appliance }}</td></tr>
              <tr><th>{{ 'Moteur de données' | t }}</th><td>{{ apropos.engine || '—' }}</td></tr>
            </tbody>
          </table>
          <p class="kt-aide">{{ 'Logiciel libre : vous pouvez le redistribuer et le modifier selon les termes de la licence GNU Affero GPL, version 3 ou ultérieure. Tout utilisateur de l\\'appliance par le réseau peut obtenir le code source correspondant à l\\'adresse ci-dessus.' | t }}</p>
        </div>
      </clr-tab-content>
    </clr-tab>
  </clr-tabs>
</div>`,
})
export class GlobalComponent implements OnInit {
  ctx: any = null;
  d: any = null;
  sessions: any[] = [];
  alertes: any[] = [];
  alertesChoisies: any[] = [];
  slas: any[] = [];
  tags: any[] = [];
  dossiers: any[] = [];
  apropos: any = null;
  ports: any = null;
  charge = false;
  chargeTags = false;
  erreur = '';

  constructor(private api: ApiService, private sdk: SdkService, private i18n: I18nService) {}

  get operateur(): boolean { return this.ctx && (this.ctx.role === 'operator' || this.ctx.role === 'admin'); }

  ngOnInit() {
    this.sdk.surRafraichissement(() => this.charger());
    this.charger();
  }

  async charger() {
    this.charge = true;
    try {
      [this.ctx, this.d] = await Promise.all([this.api.get('/context'), this.api.get('/dashboard')]);
      this.alertes = this.d.alerts;
      this.erreur = '';
    } catch (e: any) { this.erreur = e.message; }
    this.charge = false;
  }

  get n(): number { return this.i18n.langue === 'fr' ? 0 : 1; }

  async chargerPorts() {
    try { this.ports = await this.api.get('/ports'); } catch (e: any) { this.erreur = e.message; }
  }

  async chargerApropos() {
    try { this.apropos = await this.api.get('/about'); } catch (e: any) { this.erreur = e.message; }
  }

  async chargerSessions() {
    this.charge = true;
    try { this.sessions = await this.api.get('/sessions'); } catch (e: any) { this.erreur = e.message; }
    this.charge = false;
  }

  async chargerAlertes() {
    try { this.alertes = await this.api.get('/alerts'); } catch (e: any) { this.erreur = e.message; }
  }

  async acquitter() {
    try {
      for (const a of this.alertesChoisies) { await this.api.post(`/alerts/${a.id}/ack`); }
      this.alertesChoisies = [];
      await this.chargerAlertes();
    } catch (e: any) { this.erreur = e.message; }
  }

  async chargerSla() {
    this.chargeTags = true;
    try {
      this.slas = await this.api.get('/slas');
      [this.dossiers, this.tags] = await Promise.all([this.api.get('/folders'), this.api.get('/tags')]);
    } catch (e: any) { this.erreur = e.message; }
    this.chargeTags = false;
  }

  async affecterTag(t: any, slaId: string) {
    t.busy = true;
    try {
      await this.api.post('/tags/assign', { tag_id: t.id, label: `${t.category}/${t.name}`, sla_id: slaId || null });
      t.sla_id = slaId || null;
      this.slas = await this.api.get('/slas');
      this.erreur = '';
    } catch (e: any) { this.erreur = e.message; }
    t.busy = false;
  }

  async affecterDossier(f: any, slaId: string) {
    f.busy = true;
    try {
      await this.api.post('/assign', { urn: f.urn, sla_id: slaId || null });
      f.sla_id = slaId || null;
      this.slas = await this.api.get('/slas');
      this.erreur = '';
    } catch (e: any) { this.erreur = e.message; }
    f.busy = false;
  }

  retention(s: any): string {
    const p = this.i18n.t('{0} points', s.retention_points);
    return s.retention_days ? p + ' ' + this.i18n.t('ou {0} jours', s.retention_days) : p;
  }

  affectations(s: any): string {
    const k: any = { vm: this.i18n.t('VM'), folder: this.i18n.t('dossier'), tag: this.i18n.t('étiquette') };
    return (s.assignments || []).map((a: any) => `${k[a.kind] || a.kind} ${a.label}`).join(', ') || '—';
  }

  async ouvrirVm(v: any) {
    const guid = await this.sdk.guidVcenter();
    this.sdk.naviguer('kastel.vm.monitor', `urn:vmomi:VirtualMachine:${v.moid}:${guid}`);
  }
}
