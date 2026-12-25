import { ApiService } from '../services/api.service';
import { I18nService } from '../services/i18n.service';
import { SdkService } from '../services/sdk.service';

/** Socle des fenêtres modales : objet de contexte, erreurs, session lancée, fermeture par le SDK. */
export abstract class Dialogue {
  erreur = '';
  occupe = false;
  session: string | null = null;
  fini = false;
  o: any = null;

  constructor(protected api: ApiService, public sdk: SdkService, public i18n: I18nService) {}

  get urn(): string | null { return this.sdk.objet(); }

  async chargerObjet() {
    try {
      this.o = await this.api.get('/object', { urn: this.urn });
    } catch (e: any) { this.erreur = e.message; }
  }

  async lancer(chemin: string, corps: any): Promise<any> {
    this.occupe = true;
    this.erreur = '';
    let r: any = null;
    try {
      r = await this.api.post(chemin, corps);
      this.session = r.session || null;
    } catch (e: any) { this.erreur = e.message; }
    this.occupe = false;
    return r;
  }

  finSession() { this.fini = true; }

  fermer() { this.sdk.fermer(this.session ? { session: this.session } : null); }
}

/** Liste des points d'une VM, plus récent d'abord, pour les sélecteurs. */
export function libellePoint(i18n: I18nService, p: any, dateVc: (v: number) => string): string {
  return `${dateVc(p.created)} — ${i18n.t(p.kind)} — ${i18n.t(p.verified)}`;
}
