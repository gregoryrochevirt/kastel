import { Injectable, NgZone } from '@angular/core';
import { BehaviorSubject } from 'rxjs';

/** Accès au vSphere Client SDK (htmlClientSdk, guide « vSphere Client JavaScript API ») : contexte, session, thème,
 *  langue, fenêtres modales, navigation. Hors vSphere Client, les méthodes renvoient des valeurs neutres. */
@Injectable({ providedIn: 'root' })
export class SdkService {
  readonly sdk: any = (window as any).htmlClientSdk;
  readonly theme$ = new BehaviorSubject<string>('light');
  private jeton: { valeur: string; t: number } | null = null;

  constructor(private zone: NgZone) {
    if (this.dansVsphere) {
      this.appliquerTheme(this.sdk.app.getTheme()?.name || 'light');
      // changement de thème du vSphere Client : bascule en direct, sans rechargement
      this.sdk.event.onThemeChanged((t: any) => this.zone.run(() => this.appliquerTheme(t?.name || 'light')));
    } else {
      const sombre = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
      this.appliquerTheme(sombre ? 'dark' : 'light');
    }
  }

  get dansVsphere(): boolean {
    return !!(this.sdk && this.sdk.isInitialized && this.sdk.isInitialized());
  }

  appliquerTheme(nom: string) {
    const t = nom === 'dark' ? 'dark' : 'light';
    document.body.setAttribute('cds-theme', t);
    this.theme$.next(t);
  }

  langue(): string {
    const l = this.dansVsphere ? (this.sdk.app.getClientLocale() || '') : (navigator.language || '');
    return l.toLowerCase().startsWith('fr') ? 'fr' : 'en';
  }

  /** Identifiants des objets de contexte (vue d'objet, action du menu ou modale ouverte par le plugin). */
  contexte(): string[] {
    if (!this.dansVsphere) { return []; }
    return (this.sdk.app.getContextObjects() || []).map((o: any) => o.id);
  }

  objet(): string | null {
    return this.contexte()[0] || null;
  }

  /** GUID du vCenter : suffixe de l'identifiant d'objet, sinon premier vCenter où le plugin est enregistré. */
  async guidVcenter(): Promise<string> {
    const o = this.objet();
    if (o) { return o.substring(o.lastIndexOf(':') + 1); }
    const info: any = await new Promise(res => this.sdk.app.getPluginBackendInfo((i: any) => res(i)));
    const guids = Object.keys(info?.backendServersPerVc || {});
    return guids[0] || '';
  }

  /** Jeton de session du vSphere Client pour le serveur du plugin (clone ticket côté serveur). */
  async jetonSession(): Promise<string> {
    if (this.jeton && Date.now() - this.jeton.t < 60000) { return this.jeton.valeur; }
    const info: any = await new Promise(res => this.sdk.app.getSessionInfo((i: any) => res(i)));
    this.jeton = { valeur: info?.sessionToken || '', t: Date.now() };
    return this.jeton.valeur;
  }

  fermer(resultat?: any) {
    if (this.dansVsphere) { this.sdk.modal.close(resultat); }
  }

  titre(titre: string) {
    if (this.dansVsphere) { this.sdk.modal.setOptions({ title: titre }); }
  }

  ouvrir(vue: string, titre: string, largeur: number, hauteur: number, objet?: string | null, donnees?: any,
         surFermeture?: (r: any) => void) {
    this.sdk.modal.open({
      // URL relative au document de la vue qui ouvre la fenêtre (toujours ui/index.html)
      url: 'index.html#/' + vue, title: titre, accessibilityTitle: titre, size: { width: largeur, height: hauteur },
      contextObjects: objet ? [{ id: objet }] : [], customData: donnees || null,
      onClosed: (r: any) => this.zone.run(() => surFermeture && surFermeture(r)),
    });
  }

  donneesModale(): any {
    return this.dansVsphere && this.sdk.modal.getCustomData ? this.sdk.modal.getCustomData() : null;
  }

  naviguer(vue: string, objet?: string | null) {
    this.sdk.app.navigateTo({ targetViewId: vue, objectId: objet || undefined });
  }

  surRafraichissement(fn: () => void) {
    if (this.dansVsphere) { this.sdk.event.onGlobalRefresh(() => this.zone.run(fn)); }
  }

  formaterDate(ms: number): string {
    if (this.dansVsphere && this.sdk.app.formatDateTime) {
      return this.sdk.app.formatDateTime(ms, { format: 'DATE_AND_TIME' });
    }
    return new Date(ms).toLocaleString();
  }
}
