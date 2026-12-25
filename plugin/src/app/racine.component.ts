import { Component } from '@angular/core';
import { SdkService } from './services/sdk.service';

@Component({
  selector: 'kt-racine',
  template: '<router-outlet></router-outlet>',
})
export class RacineComponent {
  constructor(public sdk: SdkService) {}
}
