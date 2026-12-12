import { Component, OnInit, computed, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { forkJoin } from 'rxjs';
import { ApiService, errorMessage } from '../api.service';
import { AgentStatus, LearningContext, ObligationItem, TrainingRequest } from '../api.models';
import { AiInsightComponent } from '../ai-insight.component';
import { RequestTrainingDialogComponent } from '../request-training-dialog.component';
import { TrainingRequestService, statusClass } from '../training-request.service';

/** Employee dashboard: own obligations, certifications, paths, history and access. */
@Component({
  standalone: true,
  imports: [CommonModule, AiInsightComponent, RequestTrainingDialogComponent],
  template: `
    <div class="section-header">
      <div>
        <h1>My Learning</h1>
        <p>Your training obligations and progress<span *ngIf="referenceDate()"> as of {{ referenceDate() }}</span>.</p>
      </div>
      <span class="badge" *ngIf="loaded()" [class.success]="status()==='COMPLIANT'" [class.warning]="status()==='AT_RISK'" [class.danger]="status()==='NON_COMPLIANT'">
        <span class="status-dot" [class.compliant]="status()==='COMPLIANT'" [class.at-risk]="status()==='AT_RISK'" [class.non-compliant]="status()==='NON_COMPLIANT'"></span>
        {{ statusLabel(status()) }}
      </span>
    </div>

    <div *ngIf="notice()" class="notice ok" role="status">{{ notice() }}</div>
    <div *ngIf="loading()" class="card text-sm muted">Loading your records…</div>
    <div *ngIf="error()" class="card" style="color:var(--danger)">⚠ {{ error() }}</div>

    <ng-container *ngIf="loaded()">
      <div class="grid grid-4">
        <div class="stat">
          <span class="label">Obligations compliant</span>
          <span class="value">{{ compliantPct() }}</span>
          <span class="sub">{{ compliantCount() }} of {{ obligations().length }} (at risk counts as compliant)</span>
        </div>
        <div class="stat">
          <span class="label">Observed hours</span>
          <span class="value">{{ hours().value | number:'1.0-2' }}</span>
          <span class="sub">{{ hours().missing }} record(s) without hours</span>
        </div>
        <div class="stat">
          <span class="label">Next deadline</span>
          <span class="value" style="font-size:22px">{{ next()?.dueDate || 'None' }}</span>
          <span class="sub" *ngIf="next() as n" [style.color]="n.status==='NON_COMPLIANT' ? 'var(--danger)' : ''">{{ n.title }}</span>
        </div>
        <div class="stat">
          <span class="label">Completed activities</span>
          <span class="value">{{ completedRecords() }}</span>
          <span class="sub">of {{ learning()?.records?.length ?? 0 }} recorded</span>
        </div>
      </div>

      <div class="grid" style="grid-template-columns: 2fr 1fr; margin-top:16px">
        <div class="card">
          <div class="row" style="margin-bottom:12px">
            <h2 style="margin:0">My obligations</h2>
            <div class="spacer"></div>
            <button class="btn secondary sm" *ngIf="canRequest" (click)="notice.set(''); requesting.set(true)">Request Training</button>
          </div>
          <div *ngIf="!obligations().length" class="text-sm muted">No mandatory obligation applies to you.</div>
          <table class="tbl" *ngIf="obligations().length">
            <thead><tr><th>Training</th><th>Due</th><th>Completed</th><th>Status</th></tr></thead>
            <tbody>
              <tr *ngFor="let o of obligations()">
                <td>
                  <div style="font-weight:500">{{ o.title }}</div>
                  <div class="text-xs muted">{{ o.kind === 'CERTIFICATION' ? 'Certification' : 'Training' }}
                    <span *ngIf="o.durationHours !== null"> · {{ o.durationHours | number:'1.0-2' }}h</span>
                    · {{ o.source.file }}<span *ngIf="o.source.row"> #{{ o.source.row }}</span></div>
                </td>
                <td class="mono">{{ o.dueDate || 'N/A' }}</td>
                <td class="mono">{{ o.completedOn || '—' }}</td>
                <td>
                  <span class="badge" [class.success]="o.status==='COMPLIANT'" [class.warning]="o.status==='AT_RISK'" [class.danger]="o.status==='NON_COMPLIANT'">
                    <span class="status-dot" [class.compliant]="o.status==='COMPLIANT'" [class.at-risk]="o.status==='AT_RISK'" [class.non-compliant]="o.status==='NON_COMPLIANT'"></span>
                    {{ statusLabel(o.status) }}
                  </span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="card">
          <h3>Learning paths</h3>
          <div *ngIf="!learning()?.paths?.length" class="text-sm muted">No learning path is assigned.</div>
          <div *ngFor="let p of learning()?.paths" style="margin-bottom:10px">
            <div class="row text-sm"><b>{{ p.title }}</b><div class="spacer"></div>
              <span class="mono">{{ p.progressPercent === null ? 'N/A' : (p.progressPercent | number:'1.0-2') + '%' }}</span></div>
            <div class="progress"><span [style.width.%]="p.progressPercent ?? 0"></span></div>
            <div class="text-xs muted">{{ p.completedMandatory }} of {{ p.totalMandatory }} mandatory modules</div>
          </div>
          <h3 style="margin-top:12px">Certifications</h3>
          <div *ngIf="!learning()?.certifications?.length" class="text-sm muted">No certification recorded.</div>
          <div *ngFor="let c of learning()?.certifications" class="row text-sm" style="margin-bottom:4px">
            <span>{{ c.name }}</span><div class="spacer"></div>
            <span class="badge" [class.success]="c.state==='VALID'" [class.warning]="c.state==='EXPIRING'" [class.danger]="c.state==='EXPIRED'">{{ c.state }}</span>
            <span class="text-xs muted mono" style="margin-left:6px">{{ c.expiresOn || '' }}</span>
          </div>
          <h3 style="margin-top:12px">Platform access</h3>
          <div *ngFor="let a of learning()?.access" class="row text-sm">
            <span>{{ a.provider }}</span><div class="spacer"></div><span class="badge">{{ a.status }}</span>
          </div>
        </div>
      </div>

      <div class="card" *ngIf="canRequest">
        <h3>My training requests</h3>
        <div *ngIf="requestsError()" class="text-sm" style="color:var(--danger)">⚠ {{ requestsError() }}</div>
        <div *ngIf="!requests().length && !requestsError()" class="text-sm muted">You have not requested any training.</div>
        <table class="tbl" *ngIf="requests().length">
          <thead><tr><th>Training</th><th>Requested</th><th>Status</th></tr></thead>
          <tbody>
            <tr *ngFor="let r of requests()">
              <td><div style="font-weight:500">{{ r.trainingName }}</div><div class="text-xs muted mono">{{ r.requestId }}</div></td>
              <td class="mono">{{ r.requestedAt | date:'yyyy-MM-dd' }}</td>
              <td><span class="badge" [ngClass]="statusClass(r.status)">{{ r.status }}</span>
                <ng-container *ngFor="let d of r.decisions">
                  <div class="text-xs muted" style="margin-top:4px" *ngIf="d.comment">{{ d.role }}: “{{ d.comment }}”</div>
                </ng-container></td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="card">
        <h3>Recommended for you</h3>
        <div class="text-sm muted" style="margin-bottom:8px">Recommendations are ranked by the Learning agent from the catalogue, your history and your access.</div>
        <learnova-ai-insight [ask]="recommend"></learnova-ai-insight>
      </div>
    </ng-container>

    <app-request-training-dialog *ngIf="requesting()" (closed)="requesting.set(false)" (sent)="onSent($event)"></app-request-training-dialog>
  `
})
export class MyLearningComponent implements OnInit {
  loading = signal(true);
  error = signal('');
  obligations = signal<ObligationItem[]>([]);
  learning = signal<LearningContext | null>(null);
  referenceDate = signal('');
  loaded = computed(() => !this.loading() && !this.error());

  // Training requests (Employee role, as Spring Boot enforces).
  readonly canRequest = localStorage.getItem('learnova.role') === 'Employee';
  readonly statusClass = statusClass;
  requests = signal<TrainingRequest[]>([]);
  requestsError = signal('');
  notice = signal('');
  requesting = signal(false);

  constructor(private api: ApiService, private trainingRequests: TrainingRequestService) {}

  onSent(message: string) {
    this.requesting.set(false);
    this.notice.set(message);
    this.loadRequests();
  }

  loadRequests() {
    if (!this.canRequest) return;
    this.trainingRequests.mine().subscribe({
      next: r => { this.requests.set(r); this.requestsError.set(''); },
      error: e => this.requestsError.set(errorMessage(e)),
    });
  }

  recommend = () => this.api.chat('Recommend courses relevant to my profile and available platform access.');

  ngOnInit() {
    forkJoin({ items: this.api.myObligations(), status: this.api.myStatus(), learning: this.api.myLearning() })
      .subscribe({
        next: r => {
          this.obligations.set(r.items);
          this.learning.set(r.learning);
          this.referenceDate.set(r.status.referenceDate);
          this.loading.set(false);
          this.loadRequests();
        },
        error: e => { this.error.set(errorMessage(e)); this.loading.set(false); },
      });
  }

  /** §5.7 precedence on the person's own obligations. */
  status = computed<AgentStatus>(() => {
    const s = this.obligations().map(o => o.status);
    if (s.includes('NON_COMPLIANT')) return 'NON_COMPLIANT';
    if (s.includes('AT_RISK')) return 'AT_RISK';
    return s.length ? 'COMPLIANT' : 'NOT_APPLICABLE';
  });
  compliantCount = computed(() => this.obligations().filter(o => o.status !== 'NON_COMPLIANT').length);
  compliantPct = computed(() => this.obligations().length
    ? (100 * this.compliantCount() / this.obligations().length).toFixed(2) + '%' : 'N/A');
  next = computed<ObligationItem | undefined>(() => this.obligations()
    .filter(o => !o.completedOn && o.dueDate)
    .sort((a, b) => (a.dueDate! < b.dueDate! ? -1 : 1))[0]);
  hours = computed(() => {
    const records = this.learning()?.records ?? [];
    return {
      value: records.reduce((t, r) => t + (r.observedHours ?? 0), 0),
      missing: records.filter(r => r.observedHours === null).length,
    };
  });
  completedRecords = computed(() => (this.learning()?.records ?? []).filter(r => r.status === 'COMPLETED').length);

  statusLabel(s: string): string {
    return ({ COMPLIANT: 'Compliant', AT_RISK: 'At Risk', NON_COMPLIANT: 'Non-Compliant',
      NOT_APPLICABLE: 'N/A', UNRESOLVED: 'Unresolved' } as Record<string, string>)[s] ?? s;
  }
}
