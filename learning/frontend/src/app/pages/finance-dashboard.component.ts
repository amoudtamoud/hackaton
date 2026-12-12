import { Component, HostListener, OnInit, computed, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ApiService, errorMessage } from '../api.service';
import { DecidedRequest, FinanceSplit, FinanceSummary } from '../api.models';
import { TrainingRequestService, statusClass } from '../training-request.service';

/**
 * Finance: training spend and budget, then every request with a final decision. Read-only except
 * for the yearly budget. Every amount is computed by Java from the training requests.
 */
@Component({
  standalone: true,
  imports: [CommonModule, FormsModule],
  template: `
    <div class="section-header">
      <div>
        <h1>Finance Dashboard</h1>
        <p>Training spend{{ summary() ? ' for ' + summary()!.year : '' }}, from the cost of training requests ({{ summary()?.currency ?? 'EUR' }}).</p>
      </div>
      <button class="btn" *ngIf="summary()" (click)="openBudget()">{{ summary()!.budget ? 'Edit budget' : 'Set budget' }}</button>
    </div>

    <div *ngIf="notice()" class="notice ok" role="status">{{ notice() }}</div>
    <div *ngIf="loading()" class="card text-sm muted">Loading the spend…</div>
    <div *ngIf="error()" class="notice err" role="alert">{{ error() }}</div>

    <ng-container *ngIf="!loading() && summary() as s">
      <!-- Spend tiles -->
      <div class="grid grid-4">
        <div class="stat">
          <span class="label">Committed</span>
          <span class="value">{{ s.committed.amount | currency:s.currency:'symbol':'1.0-0' }}</span>
          <span class="sub">{{ s.committed.requests }} accepted {{ plural(s.committed.requests, 'request') }}</span>
        </div>
        <div class="stat">
          <span class="label">Awaiting decision</span>
          <span class="value" style="color:var(--warning)">{{ s.pending.amount | currency:s.currency:'symbol':'1.0-0' }}</span>
          <span class="sub">{{ s.pendingManager.requests }} with managers · {{ s.pendingTraining.requests }} with the Training Manager</span>
        </div>
        <div class="stat">
          <span class="label">Rejected</span>
          <span class="value muted">{{ s.rejected.amount | currency:s.currency:'symbol':'1.0-0' }}</span>
          <span class="sub">{{ s.rejected.requests }} {{ plural(s.rejected.requests, 'request') }}, not spent</span>
        </div>
        <div class="stat">
          <span class="label">Budget remaining</span>
          <ng-container *ngIf="s.budget; else noBudgetTile">
            <span class="value" [style.color]="s.remaining! < 0 ? 'var(--danger)' : 'var(--success)'">{{ s.remaining | currency:s.currency:'symbol':'1.0-0' }}</span>
            <span class="sub">of {{ s.budget.amount | currency:s.currency:'symbol':'1.0-0' }} · {{ s.usedPercent | number:'1.0-2' }}% used</span>
          </ng-container>
          <ng-template #noBudgetTile>
            <span class="value subtle">—</span>
            <button class="btn ghost sm" style="align-self:flex-start;padding:2px 0" (click)="openBudget()">Set a {{ s.year }} budget</button>
          </ng-template>
        </div>
      </div>

      <!-- Budget -->
      <div class="card" style="margin-top:16px">
        <div class="row" style="margin-bottom:12px">
          <h2 style="margin:0">{{ s.year }} training budget</h2>
          <div class="spacer"></div>
          <span *ngIf="s.budget" class="text-xs muted">Set by {{ s.budget.updatedBy }} · {{ s.budget.updatedAt | date:'yyyy-MM-dd' }}</span>
        </div>

        <ng-container *ngIf="s.budget; else noBudget">
          <div class="budget-bar" role="img"
               [attr.aria-label]="'Committed ' + s.usedPercent + '% and awaiting decision ' + pendingPercent(s) + '% of the budget'">
            <span class="committed" [style.width.%]="capped(s.usedPercent)"></span>
            <span class="pending" [style.width.%]="capped(pendingPercent(s), capped(s.usedPercent))"></span>
          </div>
          <div class="legend">
            <span><i class="sw committed"></i>Committed {{ s.committed.amount | currency:s.currency:'symbol':'1.0-0' }} ({{ s.usedPercent | number:'1.0-2' }}%)</span>
            <span><i class="sw pending"></i>Awaiting decision {{ s.pending.amount | currency:s.currency:'symbol':'1.0-0' }}</span>
            <span><i class="sw free"></i>Unallocated {{ max0(s.projectedRemaining!) | currency:s.currency:'symbol':'1.0-0' }}</span>
          </div>
          <div class="notice" style="margin:12px 0 0"
               [ngClass]="s.remaining! < 0 ? 'err' : s.projectedRemaining! < 0 ? 'warn' : 'info'">
            <ng-container *ngIf="s.remaining! < 0">Committed spend is over budget by {{ -s.remaining! | currency:s.currency:'symbol':'1.0-0' }}.</ng-container>
            <ng-container *ngIf="s.remaining! >= 0 && s.projectedRemaining! < 0">
              If every request awaiting a decision is accepted, spend reaches {{ s.projected | currency:s.currency:'symbol':'1.0-0' }}
              ({{ s.projectedPercent | number:'1.0-2' }}% of the budget), {{ -s.projectedRemaining! | currency:s.currency:'symbol':'1.0-0' }} over.
            </ng-container>
            <ng-container *ngIf="s.projectedRemaining! >= 0">
              If every request awaiting a decision is accepted, spend reaches {{ s.projected | currency:s.currency:'symbol':'1.0-0' }}
              ({{ s.projectedPercent | number:'1.0-2' }}% of the budget), leaving {{ s.projectedRemaining | currency:s.currency:'symbol':'1.0-0' }}.
            </ng-container>
          </div>
        </ng-container>
        <ng-template #noBudget>
          <div class="empty" style="padding:20px">
            <p class="muted text-sm" style="margin:0 0 12px">No budget is set for {{ s.year }}. Set one to follow committed and expected spend against it.</p>
            <button class="btn" (click)="openBudget()">Set budget</button>
          </div>
        </ng-template>
      </div>

      <!-- Breakdowns -->
      <div class="grid grid-2">
        <div class="card" *ngFor="let b of breakdowns(s)">
          <h2>{{ b.title }}</h2>
          <div class="hint" style="margin-bottom:12px">Committed and awaiting decision, largest first.</div>
          <div *ngIf="!b.rows.length" class="text-sm muted">No priced request.</div>
          <div *ngFor="let r of b.rows" class="bar-row" [attr.aria-label]="r.name + ': committed ' + r.committed.amount + ', awaiting ' + r.pending.amount + ' ' + s.currency">
            <div class="label-col" style="width:160px" [title]="r.name">{{ r.name }}</div>
            <div class="bar stack">
              <span class="committed" [style.width.%]="share(r.committed.amount, b.max)"></span>
              <span class="pending" [style.width.%]="share(r.pending.amount, b.max)"></span>
            </div>
            <div class="val-col" style="width:80px">{{ r.committed.amount + r.pending.amount | currency:s.currency:'symbol':'1.0-0' }}</div>
          </div>
          <div class="legend" *ngIf="b.rows.length">
            <span><i class="sw committed"></i>Committed</span><span><i class="sw pending"></i>Awaiting decision</span>
          </div>
        </div>
      </div>

      <div class="text-xs muted" style="margin:-4px 0 16px">
        {{ s.total.requests }} requests in {{ s.year }} for {{ s.total.amount | currency:s.currency:'symbol':'1.0-0' }} in total ·
        {{ s.freeRequests }} cost nothing<span *ngIf="s.excludedRequests"> · {{ s.excludedRequests }} without a usable {{ s.currency }} amount, not counted</span>.
        Catalogue and certification prices are 0 in the source data, so spend comes from training requests only.
      </div>
    </ng-container>

    <!-- Final decisions -->
    <div class="card" *ngIf="!loading()">
      <div class="row" style="margin-bottom:12px">
        <h2 style="margin:0">Final decisions ({{ shown().length }})</h2>
        <div class="spacer"></div>
        <select style="width:160px" aria-label="Filter by status" [ngModel]="filter()" (ngModelChange)="filter.set($event)">
          <option>All</option><option>Accepted</option><option>Rejected</option>
        </select>
      </div>
      <div *ngIf="decisionsError()" class="text-sm" style="color:var(--danger)">{{ decisionsError() }}</div>
      <div *ngIf="!decisionsError() && !shown().length" class="text-sm muted">No request to show.</div>
      <table class="tbl" *ngIf="shown().length">
        <thead><tr><th>Employee</th><th>Training</th><th class="num">Cost</th><th>Final status</th><th>Decided by</th><th>Date</th></tr></thead>
        <tbody>
          <tr *ngFor="let r of shown()">
            <td style="font-weight:500">{{ r.employeeName }}</td>
            <td><div>{{ r.trainingName }}</div><div class="text-xs muted mono">{{ r.requestId }}</div></td>
            <td class="mono num">{{ r.costEur === null ? '—' : (r.costEur | currency:'EUR':'symbol':'1.0-0') }}</td>
            <td><span class="badge" [ngClass]="statusClass(r.outcome)">{{ r.outcome }}</span></td>
            <td><div>{{ r.decidedBy || r.decidedByRole }}</div>
              <div class="text-xs muted">{{ r.decidedBy ? r.decidedByRole : 'Imported decision, no name recorded' }}</div></td>
            <td class="mono" style="white-space:nowrap">{{ r.decidedAt | date:'yyyy-MM-dd' }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- Budget dialog -->
    <div class="dialog-backdrop" *ngIf="editing()" (click)="close()">
      <div class="dialog" role="dialog" aria-modal="true" aria-labelledby="budget-title" (click)="$event.stopPropagation()">
        <h3 id="budget-title">{{ summary()?.year }} training budget</h3>
        <div class="text-sm muted">Used to follow committed and expected spend. The change is recorded in the audit log.</div>
        <div class="field">
          <label for="budget-amount">Amount ({{ summary()?.currency }})</label>
          <input id="budget-amount" type="number" min="1" step="100" [(ngModel)]="amount" autofocus
                 aria-describedby="budget-help" (keydown.enter)="save()">
          <div id="budget-help" class="text-xs muted">A positive amount, at most 2 decimals. Committed so far: {{ summary()?.committed?.amount | currency:'EUR':'symbol':'1.0-0' }}.</div>
        </div>
        <div class="notice err" style="margin:10px 0 0" *ngIf="dialogError()" role="alert">{{ dialogError() }}</div>
        <div class="actions">
          <button class="btn ghost" (click)="close()" [disabled]="busy()">Cancel</button>
          <button class="btn" (click)="save()" [disabled]="busy()">{{ busy() ? 'Saving…' : 'Save budget' }}</button>
        </div>
      </div>
    </div>
  `
})
export class FinanceDashboardComponent implements OnInit {
  readonly statusClass = statusClass;
  loading = signal(true);
  error = signal('');
  notice = signal('');
  decisionsError = signal('');
  summary = signal<FinanceSummary | null>(null);
  items = signal<DecidedRequest[]>([]);
  filter = signal<'All' | 'Accepted' | 'Rejected'>('All');
  shown = computed(() => this.filter() === 'All' ? this.items() : this.items().filter(r => r.outcome === this.filter()));

  editing = signal(false);
  busy = signal(false);
  dialogError = signal('');
  amount: number | null = null;

  constructor(private api: ApiService, private requests: TrainingRequestService) {}

  ngOnInit() {
    this.api.financeSummary().subscribe({
      next: s => { this.summary.set(s); this.loading.set(false); },
      error: e => { this.error.set(errorMessage(e)); this.loading.set(false); },
    });
    this.requests.decided().subscribe({
      next: r => this.items.set(r),
      error: e => this.decisionsError.set(errorMessage(e)),
    });
  }

  breakdowns(s: FinanceSummary) {
    const make = (title: string, rows: FinanceSplit[]) =>
      ({ title, rows, max: Math.max(0, ...rows.map(r => r.committed.amount + r.pending.amount)) });
    return [make('Spend by business unit', s.byBusinessUnit), make('Spend by training category', s.byCategory)];
  }

  share(value: number, max: number) { return max > 0 ? (100 * value) / max : 0; }
  pendingPercent(s: FinanceSummary) {
    return s.projectedPercent !== null && s.usedPercent !== null ? s.projectedPercent - s.usedPercent : 0;
  }
  /** Bar width, kept inside the track: {@code used} is the width already taken by earlier parts. */
  capped(p: number | null, used = 0) { return Math.max(0, Math.min(100 - used, p ?? 0)); }
  max0(v: number) { return Math.max(0, v); }
  plural(n: number, word: string) { return n === 1 ? word : word + 's'; }

  openBudget() {
    this.amount = this.summary()?.budget?.amount ?? null;
    this.dialogError.set('');
    this.editing.set(true);
  }

  @HostListener('document:keydown.escape')
  close() { if (!this.busy()) this.editing.set(false); }

  save() {
    const a = Number(this.amount);
    if (!Number.isFinite(a) || a <= 0 || a > 100_000_000 || Math.round(a * 100) !== a * 100) {
      this.dialogError.set('Enter a positive amount with at most 2 decimals.');
      return;
    }
    this.busy.set(true);
    this.api.setFinanceBudget(a).subscribe({
      next: s => {
        this.busy.set(false);
        this.editing.set(false);
        this.summary.set(s);
        this.notice.set(`The ${s.year} budget is now ${a.toLocaleString('en', { style: 'currency', currency: s.currency, maximumFractionDigits: 0 })}.`);
      },
      error: e => { this.busy.set(false); this.dialogError.set(errorMessage(e)); },
    });
  }
}
