import { platformBrowserDynamic } from '@angular/platform-browser-dynamic';
import { AppModule } from './app/app.module';

function demarrer() {
  platformBrowserDynamic().bootstrapModule(AppModule).catch(err => console.error(err));
}
// Le SDK du vSphere Client doit être initialisé avant toute autre méthode (guide du SDK, « Bootstrapping the
// JavaScript API »).
const sdk = (window as any).htmlClientSdk;
if (sdk) {
  sdk.initialize(demarrer);
} else {
  demarrer();
}
