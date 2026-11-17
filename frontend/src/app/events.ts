import { Injectable, signal } from '@angular/core';
import { Subject } from 'rxjs';
import { ServerEvent } from './models';

const EVENT_TYPES = ['stream.started', 'stream.ended', 'monitor.tick', 'event.detected'];

/** One Server-Sent Events connection shared by every page. */
@Injectable({ providedIn: 'root' })
export class Events {
  readonly connected = signal(false);
  readonly stream = new Subject<ServerEvent>();
  private source?: EventSource;

  connect(): void {
    if (this.source) return;
    const source = new EventSource('/api/events');
    source.onopen = () => this.connected.set(true);
    // EventSource retries by itself; a closed source (e.g. expired session) does not.
    source.onerror = () => {
      this.connected.set(false);
      if (source.readyState === EventSource.CLOSED) this.source = undefined;
    };
    for (const type of EVENT_TYPES) {
      source.addEventListener(type, (e) =>
        this.stream.next({ type, data: JSON.parse((e as MessageEvent).data) }),
      );
    }
    this.source = source;
  }

  disconnect(): void {
    this.source?.close();
    this.source = undefined;
    this.connected.set(false);
  }
}
