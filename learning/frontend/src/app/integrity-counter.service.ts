import { Injectable, signal } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { timeout } from 'rxjs';
import { API } from './api.service';

/** Cases waiting for the signed-in Training user, shared by the menu counter and the review page. */
@Injectable({ providedIn: 'root' })
export class IntegrityCounterService {
  readonly pending = signal(0);

  constructor(private http: HttpClient) {}

  refresh(): void {
    this.http.get<{ count: number }>(`${API}/integrity/pending`).pipe(timeout(30_000))
      .subscribe({ next: r => this.pending.set(r.count), error: () => {} });
  }
}
