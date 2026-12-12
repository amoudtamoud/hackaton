import { Component, OnInit, computed, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { errorMessage } from '../api.service';
import { DecidedRequest } from '../api.models';
import { TrainingRequestService, statusClass } from '../training-request.service';

/** Finance: every training request with a final decision. Read-only. */
@Component({
  standalone: true,
  imports: [CommonModule, FormsModule],
  template: `
    <div class="section-header">
      <div>
        <h1>Finance Dashboard</h1>
        <p>Training requests with a final decision.</p>
      </div>
      <select style="width:160px" aria-label="Filter by status" [ngModel]="filter()" (ngModelChange)="filter.set($event)">
        <option>All</option><option>Accepted</option><option>Rejected</option>
      </select>
    </div>

    <div *ngIf="loading()" class="card text-sm muted">Loading the decisions…</div>
    <div *ngIf="error()" class="card" style="color:var(--danger)">⚠ {{ error() }}</div>

    <ng-container *ngIf="!loading() && !error()">
      <div class="grid grid-3">
        <div class="stat"><span class="label">Final decisions</span><span class="value">{{ items().length }}</span></div>
        <div class="stat"><span class="label">Accepted</span><span class="value" style="color:var(--success)">{{ count('Accepted') }}</span></div>
        <div class="stat"><span class="label">Rejected</span><span class="value" style="color:var(--danger)">{{ count('Rejected') }}</span></div>
      </div>
      <div class="card" style="margin-top:16px">
        <div *ngIf="!shown().length" class="text-sm muted">No request to show.</div>
        <table class="tbl" *ngIf="shown().length">
          <thead><tr><th>Employee</th><th>Training</th><th>Final status</th><th>Decided by</th><th>Date</th></tr></thead>
          <tbody>
            <tr *ngFor="let r of shown()">
              <td style="font-weight:500">{{ r.employeeName }}</td>
              <td><div>{{ r.trainingName }}</div><div class="text-xs muted mono">{{ r.requestId }}</div></td>
              <td><span class="badge" [ngClass]="statusClass(r.outcome)">{{ r.outcome }}</span></td>
              <td><div>{{ r.decidedBy || r.decidedByRole }}</div>
                <div class="text-xs muted">{{ r.decidedBy ? r.decidedByRole : 'Imported decision, no name recorded' }}</div></td>
              <td class="mono" style="white-space:nowrap">{{ r.decidedAt | date:'yyyy-MM-dd' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </ng-container>
  `
})
export class FinanceDashboardComponent implements OnInit {
  readonly statusClass = statusClass;
  loading = signal(true);
  error = signal('');
  items = signal<DecidedRequest[]>([]);
  filter = signal<'All' | 'Accepted' | 'Rejected'>('All');
  shown = computed(() => this.filter() === 'All' ? this.items() : this.items().filter(r => r.outcome === this.filter()));

  constructor(private requests: TrainingRequestService) {}

  ngOnInit() {
    this.requests.decided().subscribe({
      next: r => { this.items.set(r); this.loading.set(false); },
      error: e => { this.error.set(errorMessage(e)); this.loading.set(false); },
    });
  }

  count(outcome: string) { return this.items().filter(r => r.outcome === outcome).length; }
}
