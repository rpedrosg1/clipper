import { Injectable, inject, signal } from '@angular/core';
import { Api } from './api';

/** Moments waiting for the user's rating, shown in the menu; refreshed by whoever changes them. */
@Injectable({ providedIn: 'root' })
export class MomentsState {
  private api = inject(Api);
  readonly unrated = signal(0);

  async refresh(): Promise<void> {
    try {
      this.unrated.set((await this.api.momentsSummary()).unrated);
    } catch {
      // keep the last value; the page itself shows errors
    }
  }
}
