import { Injectable, signal } from '@angular/core';
import { Subject } from 'rxjs';
import { ServerEvent } from './models';

const EVENT_TYPES = ['stream.started', 'stream.ended', 'monitor.tick', 'event.detected', 'clip.updated'];

/** One Server-Sent Events connection shared by every page. */
@Injectable({ providedIn: 'root' })
export class Events {
  readonly connected = signal(false);
  readonly stream = new Subject<ServerEvent>();
  private source?: EventSource;
  private openedBefore = false;

  connect(): void {
    if (this.source) return;
    const source = new EventSource('/api/events');
    source.onopen = () => {
      // After a drop, events sent meanwhile are lost: tell the pages to reload what they show.
      if (this.openedBefore) this.stream.next({ type: 'events.reconnected', data: {} });
      this.openedBefore = true;
      this.connected.set(true);
    };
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
    // Close the stream as soon as the page goes away (refresh, navigation, tab closed). Otherwise the
    // old stream lingers for a while and, with HTTP/1.1's limit of 6 connections per server, a few
    // refreshes were enough to leave every new request of the dashboard waiting.
    window.addEventListener('pagehide', this.closeOnLeave);
  }

  private closeOnLeave = (): void => {
    this.source?.close();
  };

  disconnect(): void {
    window.removeEventListener('pagehide', this.closeOnLeave);
    this.source?.close();
    this.source = undefined;
    this.connected.set(false);
  }
}
