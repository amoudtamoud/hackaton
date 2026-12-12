import { Component, HostListener, OnInit, computed, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { errorMessage } from '../api.service';
import { TrainingRequest } from '../api.models';
import { TrainingRequestService, statusClass } from '../training-request.service';

/** Approvals of the Manager (own direct reports) and of the Training Manager (approved by a manager). */
@Component({
  standalone: true,
  imports: [CommonModule, FormsModule],
  template: `
    <div class="section-header">
      <div>
        <h1>Approvals</h1>
        <p>{{ isManager ? 'Training requests of your direct reports. The ones you approve go to the Training Manager.'
                        : 'Training requests already approved by a manager. Your decision is final.' }}</p>
      </div>
    </div>

    <div *ngIf="notice()" class="notice ok">{{ notice() }}</div>
    <div *ngIf="loading()" class="card text-sm muted">Loading the requests…</div>
    <div *ngIf="error()" class="card" style="color:var(--danger)">⚠ {{ error() }}</div>

    <ng-container *ngIf="!loading() && !error()">
      <div class="card">
        <h2 style="margin:0 0 12px">Waiting for your decision ({{ waiting().length }})</h2>
        <div *ngIf="!waiting().length" class="text-sm muted">No request is waiting for you.</div>
        <ng-container *ngIf="waiting().length" [ngTemplateOutlet]="table" [ngTemplateOutletContext]="{ rows: waiting(), actions: true }"></ng-container>
      </div>
      <div class="card" *ngIf="others().length">
        <h2 style="margin:0 0 12px">Other requests ({{ others().length }})</h2>
        <ng-container [ngTemplateOutlet]="table" [ngTemplateOutletContext]="{ rows: others(), actions: false }"></ng-container>
      </div>
    </ng-container>

    <ng-template #table let-rows="rows" let-actions="actions">
      <table class="tbl">
        <thead><tr><th>Employee</th><th>Training</th><th>Requested</th><th>Status</th><th *ngIf="actions"></th></tr></thead>
        <tbody>
          <tr *ngFor="let r of rows">
            <td style="font-weight:500">{{ r.employeeName }}</td>
            <td><div>{{ r.trainingName }}</div><div class="text-xs muted">{{ r.requestId }}<span *ngIf="r.justification"> · {{ r.justification }}</span></div></td>
            <td class="mono" style="white-space:nowrap">{{ r.requestedAt | date:'yyyy-MM-dd' }}</td>
            <td><span class="badge" [ngClass]="statusClass(r.status)">{{ r.status }}</span>
              <ng-container *ngFor="let d of r.decisions">
                <div class="text-xs muted" style="margin-top:4px" *ngIf="d.comment">{{ d.role }}: “{{ d.comment }}”</div>
              </ng-container></td>
            <td *ngIf="actions" style="text-align:right;white-space:nowrap">
              <button class="btn sm" (click)="open(r, true)">Approve</button>
              <button class="btn secondary sm" style="margin-left:6px" (click)="open(r, false)">Reject</button>
            </td>
          </tr>
        </tbody>
      </table>
    </ng-template>

    <div class="dialog-backdrop" *ngIf="deciding() as d" (click)="close()">
      <div class="dialog" role="dialog" aria-modal="true" aria-labelledby="decision-title" (click)="$event.stopPropagation()">
        <h3 id="decision-title">{{ d.approve ? 'Approve' : 'Reject' }} this request?</h3>
        <div class="text-sm"><b>{{ d.request.employeeName }}</b> · {{ d.request.trainingName }}</div>
        <div class="text-sm muted" style="margin-top:6px">{{ consequence(d.approve) }}</div>
        <div class="field">
          <label for="decision-comment">Comment (optional), visible to the employee</label>
          <textarea id="decision-comment" [(ngModel)]="comment" maxlength="1000"></textarea>
        </div>
        <div class="notice err" style="margin:10px 0 0" *ngIf="dialogError()">{{ dialogError() }}</div>
        <div class="actions">
          <button class="btn ghost" (click)="close()" [disabled]="busy()">Cancel</button>
          <button class="btn" [class.danger]="!d.approve" (click)="confirm()" [disabled]="busy()">{{ busy() ? 'Saving…' : d.approve ? 'Approve' : 'Reject' }}</button>
        </div>
      </div>
    </div>
  `
})
export class ApprovalsComponent implements OnInit {
  readonly isManager = localStorage.getItem('learnova.role') === 'Manager';
  readonly statusClass = statusClass;
  loading = signal(true);
  error = signal('');
  notice = signal('');
  deciding = signal<{ request: TrainingRequest; approve: boolean } | null>(null);
  busy = signal(false);
  dialogError = signal('');
  comment = '';

  waiting = computed(() => this.requests.approvals().filter(r => r.canDecide));
  others = computed(() => this.requests.approvals().filter(r => !r.canDecide));

  constructor(private requests: TrainingRequestService) {}

  ngOnInit() { this.load(); }

  private load() {
    this.requests.loadApprovals().subscribe({
      next: () => this.loading.set(false),
      error: e => { this.error.set(errorMessage(e)); this.loading.set(false); },
    });
  }

  consequence(approve: boolean): string {
    if (!approve) return 'The request ends here and the employee is notified.';
    return this.isManager ? 'It then goes to the Training Manager for the final decision.'
                          : 'This is the final approval. The employee is notified.';
  }

  open(request: TrainingRequest, approve: boolean) {
    this.comment = '';
    this.dialogError.set('');
    this.deciding.set({ request, approve });
  }

  @HostListener('document:keydown.escape')
  close() { if (!this.busy()) this.deciding.set(null); }

  confirm() {
    const d = this.deciding();
    if (!d || this.busy()) return;
    this.busy.set(true);
    this.dialogError.set('');
    this.requests.decide(d.request.requestId, d.approve, this.comment).subscribe({
      next: r => {
        this.busy.set(false);
        this.deciding.set(null);
        this.notice.set(`${d.request.employeeName} · ${d.request.trainingName}: ${r.status}.`);
        this.load();
      },
      error: e => {
        this.busy.set(false);
        this.dialogError.set(e?.status === 409 ? 'This request was already decided.' : errorMessage(e));
        if (e?.status === 409) this.load();
      },
    });
  }
}
