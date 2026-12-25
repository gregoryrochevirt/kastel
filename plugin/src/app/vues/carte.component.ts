import { Component, OnInit } from '@angular/core';
import { ApiService } from '../services/api.service';
import { SdkService } from '../services/sdk.service';

/** Carte « kastel » du résumé d'une VM : état de protection, SLA, dernier point, RPO prouvé. */
@Component({
  selector: 'kt-carte',
  template: `
<div class="kt-carte-corps">
  <kt-erreur [message]="erreur"></kt-erreur>
  <span class="spinner spinner-inline" *ngIf="!o && !erreur"></span>
  <div *ngIf="o && !o.known" class="kt-aide">{{ 'VM hors du périmètre de kastel.' | t }}</div>
  <div class="kt-nv" *ngIf="o?.known">
    <span class="k">{{ 'État de protection' | t }}</span><span><kt-etat [valeur]="o.vm.state"></kt-etat></span>
    <span class="k">{{ 'SLA' | t }}</span><span>{{ o.vm.sla_name || ('Aucun' | t) }}</span>
    <span class="k">{{ 'Dernier point' | t }}</span><span>{{ o.vm.last_created | date_vc }}</span>
    <span class="k">{{ 'RPO prouvé' | t }}</span><span>{{ o.vm.proven_rpo_s | duree }}</span>
    <span class="k">{{ 'Points' | t }}</span><span>{{ o.vm.points }}</span>
  </div>
</div>`,
})
export class CarteComponent implements OnInit {
  o: any = null;
  erreur = '';
  constructor(private api: ApiService, private sdk: SdkService) {}

  ngOnInit() {
    this.sdk.surRafraichissement(() => this.charger());
    this.charger();
  }

  async charger() {
    try {
      this.o = await this.api.get('/object', { urn: this.sdk.objet() });
      this.erreur = '';
    } catch (e: any) { this.erreur = e.message; }
  }
}
