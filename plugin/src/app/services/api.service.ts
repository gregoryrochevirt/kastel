import { HttpClient, HttpErrorResponse, HttpHeaders } from '@angular/common/http';
import { Injectable } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { SdkService } from './sdk.service';

/** API du plugin servie par l'appliance kastel (à travers le proxy de vCenter) ; chaque appel porte la session du
 *  vSphere Client, que le serveur clone pour agir et vérifier les privilèges au nom de l'utilisateur. */
@Injectable({ providedIn: 'root' })
export class ApiService {
  constructor(private http: HttpClient, private sdk: SdkService) {}

  private async entetes(): Promise<HttpHeaders> {
    return new HttpHeaders({
      'X-Kastel-Session': await this.sdk.jetonSession(),
      'X-Kastel-Vc': await this.sdk.guidVcenter(),
    });
  }

  /** La page est servie sous …/plugin/ui/ : l'API est sous …/plugin/api/. */
  url(chemin: string): string {
    return new URL('../api' + chemin, document.baseURI).toString();
  }

  async get<T = any>(chemin: string, params: any = {}): Promise<T> {
    const p: any = {};
    Object.keys(params).forEach(k => { if (params[k] !== null && params[k] !== undefined) { p[k] = params[k]; } });
    try {
      return await firstValueFrom(this.http.get<T>(this.url(chemin), { headers: await this.entetes(), params: p }));
    } catch (e) { throw erreur(e); }
  }

  async post<T = any>(chemin: string, corps: any = {}): Promise<T> {
    try {
      return await firstValueFrom(this.http.post<T>(this.url(chemin), corps, { headers: await this.entetes() }));
    } catch (e) { throw erreur(e); }
  }

  async delete<T = any>(chemin: string): Promise<T> {
    try {
      return await firstValueFrom(this.http.delete<T>(this.url(chemin), { headers: await this.entetes() }));
    } catch (e) { throw erreur(e); }
  }
}

export class ErreurApi extends Error {
  constructor(message: string, public statut: number, public donnees: any) { super(message); }
}

export function erreur(e: any): ErreurApi {
  if (e instanceof HttpErrorResponse) {
    const d = e.error && typeof e.error === 'object' ? e.error : {};
    let m = d.detail;
    if (Array.isArray(m)) { m = m.map((x: any) => (x.loc || []).slice(1).join('.') + ' : ' + x.msg).join(' ; '); }
    return new ErreurApi(m || e.message, e.status, d);
  }
  return new ErreurApi(String(e?.message || e), 0, {});
}
