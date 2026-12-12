import { Component, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ApiService, errorMessage } from '../api.service';

@Component({
  standalone: true,
  imports: [CommonModule],
  template: `
    <div class="section-header">
      <div>
        <h1>Admin Console</h1>
        <p>Training only. Initialize data, run the IFCAM sync, restore the baseline.</p>
      </div>
    </div>

    <div class="grid grid-3">
      <div class="card">
        <div class="row" style="margin-bottom:6px">
          <div style="width:36px;height:36px;border-radius:8px;background:var(--brand-50);color:var(--brand);display:flex;align-items:center;justify-content:center">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>
          </div>
          <h3 style="margin:0">Initialize</h3>
        </div>
        <p class="text-sm muted" style="margin:0 0 12px">Imports 20 datasets, applies movements, computes baseline, writes CSVs.</p>
        <button class="btn" style="width:100%" (click)="run('init')" [disabled]="running()">
          {{ running() === 'init' ? 'Running…' : 'Run initialize' }}
        </button>
      </div>

      <div class="card">
        <div class="row" style="margin-bottom:6px">
          <div style="width:36px;height:36px;border-radius:8px;background:#fff7ed;color:#c2410c;display:flex;align-items:center;justify-content:center">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg>
          </div>
          <h3 style="margin:0">IFCAM sync</h3>
        </div>
        <p class="text-sm muted" style="margin:0 0 12px">Produces IFCAM_Directory.csv (28 cols) + Change Report. Idempotent.</p>
        <button class="btn" style="width:100%" (click)="run('sync')" [disabled]="running()">
          {{ running() === 'sync' ? 'Running…' : 'Run sync' }}
        </button>
      </div>

      <div class="card">
        <div class="row" style="margin-bottom:6px">
          <div style="width:36px;height:36px;border-radius:8px;background:var(--danger-bg);color:var(--danger);display:flex;align-items:center;justify-content:center">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="1 4 1 10 7 10"/><path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10"/></svg>
          </div>
          <h3 style="margin:0">Restore</h3>
        </div>
        <p class="text-sm muted" style="margin:0 0 12px">AT05 / AT16 — re-runs init and reproduces the baseline byte-for-byte.</p>
        <button class="btn danger" style="width:100%" (click)="run('restore')" [disabled]="running()">
          {{ running() === 'restore' ? 'Running…' : 'Run restore' }}
        </button>
      </div>
    </div>

    <div class="card" *ngIf="error()" style="color:var(--danger)">⚠ {{ error() }}</div>

    <div class="card" *ngIf="result() as r">
      <div class="row" style="margin-bottom:12px">
        <h2 style="margin:0">Last run — {{ r.action }}</h2>
        <div class="spacer"></div>
        <span class="badge success">Success</span>
        <span class="text-xs muted" style="margin-left:8px" *ngIf="r.referenceDate">reference date {{ r.referenceDate }}</span>
      </div>
      <div *ngIf="r.counts as c">
        <h3>IFCAM directory counts</h3>
        <div class="grid grid-4">
          <div class="stat" style="padding:14px"><span class="label">Previous</span><span class="value" style="font-size:20px">{{ c['previous'] }}</span></div>
          <div class="stat" style="padding:14px"><span class="label" style="color:var(--success)">Added</span><span class="value" style="font-size:20px;color:var(--success)">+{{ c['additions'] }}</span></div>
          <div class="stat" style="padding:14px"><span class="label" style="color:var(--danger)">Removed</span><span class="value" style="font-size:20px;color:var(--danger)">−{{ c['removed'] }}</span></div>
          <div class="stat" style="padding:14px"><span class="label" style="color:var(--warning)">Field changes</span><span class="value" style="font-size:20px;color:var(--warning)">{{ c['modified'] }}</span>
            <span class="sub">{{ r.exceptions }} exception(s) to review</span></div>
        </div>
      </div>
      <div *ngIf="r.imports?.length" style="margin-top:16px">
        <h3>Imported files</h3>
        <table class="tbl">
          <thead><tr><th>File</th><th>Rows</th><th>Imported</th><th>Unresolved</th><th>Excluded</th><th>Rejected</th><th>Diagnostics</th></tr></thead>
          <tbody>
            <tr *ngFor="let i of r.imports">
              <td class="mono text-xs">{{ i.file }}</td><td class="mono">{{ i.sourceRows }}</td><td class="mono">{{ i.imported }}</td>
              <td class="mono">{{ i.unresolved }}</td><td class="mono">{{ i.excluded }}</td><td class="mono">{{ i.rejected }}</td><td class="mono">{{ i.diagnostics }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  `
})
export class AdminComponent {
  running = signal<string | null>(null);
  result = signal<any>(null);
  error = signal('');

  constructor(private api: ApiService) {}

  /** Real Training-only operations; Spring Boot checks the role. */
  run(action: string) {
    this.running.set(action);
    this.error.set('');
    const call = action === 'sync' ? this.api.ifcamSync() : action === 'restore' ? this.api.restore() : this.api.initialize();
    call.subscribe({
      next: (r: any) => {
        this.running.set(null);
        this.result.set({
          action, referenceDate: r.referenceDate, imports: r.imports ?? [],
          counts: r['ifcam.counts'] ?? r.counts, exceptions: r['ifcam.exceptions'] ?? r.exceptions,
        });
      },
      error: e => { this.running.set(null); this.error.set(errorMessage(e)); },
    });
  }
}
