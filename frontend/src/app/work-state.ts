import { Injectable, inject, signal } from '@angular/core';
import { Api } from './api';
import { Pipeline } from './models';

/** Counts of what waits for the user after the moments (clips to review, to send, failed uploads), for the menu. */
@Injectable({ providedIn: 'root' })
export class WorkState {
  private api = inject(Api);
  readonly pipeline = signal<Pipeline | null>(null);

  async refresh(): Promise<void> {
    try {
      this.pipeline.set((await this.api.overview()).pipeline);
    } catch {
      // keep the last value; the pages show their own errors
    }
  }
}
