import { Component, OnInit, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ApiService, errorMessage } from '../api.service';
import { AuditEvent } from '../api.models';

@Component({
  standalone: true,
  imports: [CommonModule],
  template: `
    <div class="section-header">
      <div>
        <h1>Audit log</h1>
        <p>Append-only. Every state change — including AI refusals — is recorded here.</p>
      </div>
      <div class="row">

      </div>
    </div>

    <div class="card">
      <table class="tbl">
        <thead>
          <tr><th>Time</th><th>Actor</th><th>Role</th><th>Event</th><th>Entity</th><th>Reference</th></tr>
        </thead>
        <tbody>
          <tr *ngIf="error()"><td colspan="6" style="color:var(--danger)">⚠ {{ error() }}</td></tr>
          <tr *ngIf="!error() && !events().length"><td colspan="6" class="muted">No event recorded yet.</td></tr>
          <tr *ngFor="let e of events()">
            <td class="text-xs mono muted">{{ fmt(e.occurred_at) }}</td>
            <td class="text-xs mono">{{ shortActor(e.actor) }}</td>
            <td><span class="badge brand">{{ e.actor_role }}</span></td>
            <td><span class="mono text-xs">{{ e.event_type }}</span></td>
            <td class="text-xs">{{ e.entity }}</td>
            <td class="text-xs mono">{{ e.entity_id }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  `
})
export class AuditComponent implements OnInit {
  events = signal<AuditEvent[]>([]);
  error = signal('');

  constructor(private api: ApiService) {}

  ngOnInit() {
    this.api.audit().subscribe({ next: e => this.events.set(e), error: e => this.error.set(errorMessage(e)) });
  }

  fmt(iso: string) {
    const d = new Date(iso);
    return d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }) +
      ' · ' + d.toLocaleDateString('en-GB', { day: '2-digit', month: 'short' });
  }
  shortActor(a: string | null) { return a ? a.split('@')[0] : 'system'; }
}
