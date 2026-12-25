import { Component, EventEmitter, Input, OnChanges, OnDestroy, Output } from '@angular/core';
import { ApiService } from '../services/api.service';

/** Pastille d'état (VM, point, session) : icône et couleur de statut Clarity, libellé traduit. */
@Component({
  selector: 'kt-etat',
  template: `<span class="kt-etat" [ngClass]="classe"><cds-icon [attr.shape]="icone" size="16" [attr.solid]="true"></cds-icon>{{ valeur | t }}</span>`,
})
export class EtatComponent {
  @Input() valeur: string | null = null;
  private static readonly OK = ['protégée', 'réussie', 'vérifié'];
  private static readonly ALERTE = ['RPO dépassé', 'en attente', 'non vérifié', 'annulée'];
  private static readonly DANGER = ['échec', 'échec du test'];
  private static readonly COURS = ['en cours', 'test en cours'];
  get classe(): string {
    const v = this.valeur || '';
    if (EtatComponent.OK.includes(v)) { return 'kt-ok'; }
    if (EtatComponent.DANGER.includes(v)) { return 'kt-danger'; }
    if (EtatComponent.ALERTE.includes(v)) { return 'kt-alerte'; }
    return 'kt-neutre';
  }
  get icone(): string {
    const c = this.classe;
    if (EtatComponent.COURS.includes(this.valeur || '')) { return 'sync'; }
    return c === 'kt-ok' ? 'check-circle' : c === 'kt-danger' ? 'exclamation-circle' :
      c === 'kt-alerte' ? 'exclamation-triangle' : 'circle';
  }
}

/** Bandeau d'erreur Clarity. */
@Component({
  selector: 'kt-erreur',
  template: `
<div class="alert alert-danger" role="alert" *ngIf="message">
  <div class="alert-items"><div class="alert-item static">
    <div class="alert-icon-wrapper"><cds-icon class="alert-icon" shape="exclamation-circle"></cds-icon></div>
    <span class="alert-text">{{ message }}</span>
  </div></div>
</div>`,
})
export class ErreurComponent {
  @Input() message = '';
}

/** Suivi d'une session kastel (sauvegarde, restauration, test, fichiers) : état, progression, journal, relu
 *  toutes les 2 s jusqu'à la fin. */
@Component({
  selector: 'kt-session',
  template: `
<ng-container *ngIf="s">
  <div class="alert" role="alert" [class.alert-success]="s.state === 'réussie'" [class.alert-danger]="s.state === 'échec'"
       [class.alert-warning]="s.state === 'annulée'" [class.alert-info]="!fini" >
    <div class="alert-items"><div class="alert-item static">
      <div class="alert-icon-wrapper">
        <cds-icon class="alert-icon" [attr.shape]="s.state === 'réussie' ? 'check-circle' : s.state === 'échec' ? 'exclamation-circle' : 'info-circle'"></cds-icon>
      </div>
      <span class="alert-text">{{ s.kind | t }} — {{ s.target_name }} : {{ s.state | t }}{{ s.error ? ' — ' + s.error : '' }}</span>
    </div></div>
  </div>
  <div class="kt-progress">
    <div class="progress-block">
      <div class="progress" [class.success]="s.state === 'réussie'" [class.danger]="s.state === 'échec'"
           [class.loop]="s.state === 'en cours' && !s.progress">
        <progress max="100" [value]="pct"></progress>
      </div>
      <span>{{ pct }} %</span>
    </div>
  </div>
  <div class="kt-nv">
    <span class="k">{{ 'Session' | t }}</span><span class="kt-mono">{{ s.id }}</span>
    <span class="k">{{ 'Demandée par' | t }}</span><span>{{ s.actor }}</span>
    <span class="k">{{ 'Début' | t }}</span><span>{{ (s.started || s.created) | date_vc }}</span>
    <span class="k" *ngIf="s.ended">{{ 'Fin' | t }}</span><span *ngIf="s.ended">{{ s.ended | date_vc }}</span>
  </div>
  <clr-accordion>
    <clr-accordion-panel [(clrAccordionPanelOpen)]="ouvert">
      <clr-accordion-title>{{ 'Journal' | t }}</clr-accordion-title>
      <clr-accordion-content><div class="kt-journal">{{ s.log }}</div></clr-accordion-content>
    </clr-accordion-panel>
  </clr-accordion>
</ng-container>
<kt-erreur [message]="erreur"></kt-erreur>
<span class="spinner spinner-inline" *ngIf="!s && !erreur"></span>`,
})
export class SessionComponent implements OnChanges, OnDestroy {
  @Input() id: string | null = null;
  @Input() ouvert = false;
  @Output() fin = new EventEmitter<any>();
  s: any = null;
  erreur = '';
  private minuterie: any = null;

  constructor(private api: ApiService) {}

  get fini(): boolean { return !!this.s && ['réussie', 'échec', 'annulée'].includes(this.s.state); }
  get pct(): number { return Math.round((this.s?.progress || 0) * 100); }

  ngOnChanges() {
    this.arreter();
    this.s = null;
    if (this.id) { this.lire(); }
  }

  ngOnDestroy() { this.arreter(); }

  private arreter() { if (this.minuterie) { clearTimeout(this.minuterie); this.minuterie = null; } }

  private async lire() {
    try {
      this.s = await this.api.get('/sessions/' + this.id);
      this.erreur = '';
      if (this.fini) { this.fin.emit(this.s); return; }
    } catch (e: any) { this.erreur = e.message; }
    this.minuterie = setTimeout(() => this.lire(), 2000);
  }
}
