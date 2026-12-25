import { Injectable, Pipe, PipeTransform } from '@angular/core';
import { SdkService } from './sdk.service';
import { EN } from './i18n-en';

/** Textes de l'interface : rédigés en français, traduits en anglais (i18n-en.ts) selon la langue du vSphere
 *  Client. Paramètres {0}, {1}… Les valeurs d'état renvoyées par le serveur (« réussie », « vérifié »…) passent par
 *  la même table. */
@Injectable({ providedIn: 'root' })
export class I18nService {
  readonly langue: string;
  constructor(sdk: SdkService) {
    this.langue = sdk.langue();
    document.documentElement.lang = this.langue;
  }

  t(fr: string, ...p: any[]): string {
    let s = this.langue === 'fr' ? fr : (EN[fr] ?? fr);
    p.forEach((v, i) => s = s.split('{' + i + '}').join(String(v)));
    return s;
  }

  /** Durée lisible (RPO) : « 2 h 05 min », « 3 j 4 h ». */
  duree(sec: number | null | undefined): string {
    if (sec === null || sec === undefined || isNaN(sec)) { return '—'; }
    const s = Math.max(0, Math.round(sec));
    const j = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
    const u = this.langue === 'fr' ? { j: 'j', h: 'h', m: 'min', s: 's' } : { j: 'd', h: 'h', m: 'min', s: 's' };
    if (j) { return `${j} ${u.j} ${h} ${u.h}`; }
    if (h) { return `${h} ${u.h} ${String(m).padStart(2, '0')} ${u.m}`; }
    if (m) { return `${m} ${u.m}`; }
    return `${s} ${u.s}`;
  }
}

@Pipe({ name: 't' })
export class TPipe implements PipeTransform {
  constructor(private i: I18nService) {}
  transform(fr: string | null | undefined, ...p: any[]): string { return fr === null || fr === undefined ? '—' : this.i.t(fr, ...p); }
}

@Pipe({ name: 'octets' })
export class OctetsPipe implements PipeTransform {
  constructor(private i: I18nService) {}
  transform(v: number | null | undefined, dec = 2): string {
    if (v === null || v === undefined || isNaN(v)) { return '—'; }
    const u = this.i.langue === 'fr' ? ['o', 'Ko', 'Mo', 'Go', 'To', 'Po'] : ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
    let i = 0; let x = v;
    while (x >= 1024 && i < u.length - 1) { x /= 1024; i++; }
    return x.toLocaleString(this.i.langue === 'fr' ? 'fr-FR' : 'en-US', { maximumFractionDigits: i ? dec : 0 }) +
      ' ' + u[i];
  }
}

@Pipe({ name: 'duree' })
export class DureePipe implements PipeTransform {
  constructor(private i: I18nService) {}
  transform(v: number | null | undefined): string { return this.i.duree(v); }
}

@Pipe({ name: 'date_vc' })
export class DateVcPipe implements PipeTransform {
  constructor(private sdk: SdkService) {}
  transform(v: number | string | null | undefined): string {
    if (v === null || v === undefined || v === '') { return '—'; }
    const ms = typeof v === 'number' ? (v < 1e11 ? v * 1000 : v) : Date.parse(v);
    return isNaN(ms) ? String(v) : this.sdk.formaterDate(ms);
  }
}
