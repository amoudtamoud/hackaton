import { Component, OnInit, computed, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ApiService, errorMessage, pct } from '../api.service';
import { Course, JavaStatus, TeamMember, TeamResponse } from '../api.models';
import { AiInsightComponent } from '../ai-insight.component';

/** Manager dashboard: active direct reports only, as Spring Boot authorizes them. */
@Component({
  standalone: true,
  imports: [CommonModule, FormsModule, AiInsightComponent],
  template: `
    <div class="section-header">
      <div>
        <h1>Team</h1>
        <p *ngIf="data()">Your {{ data()!.summary.activeHeadcount }} active direct reports and their compliance status.</p>
      </div>
      <div class="row">
        <input placeholder="Search by name, code or BU…" [(ngModel)]="q" style="width:280px"/>
      </div>
    </div>
    <div style="margin-bottom:16px"><learnova-ai-insight [ask]="explain"></learnova-ai-insight></div>

    <div *ngIf="notice()" class="notice" [class.ok]="notice()!.ok" [class.err]="!notice()!.ok">{{ notice()!.text }}</div>
    <div *ngIf="loading()" class="card text-sm muted">Loading your team…</div>
    <div *ngIf="error()" class="card" style="color:var(--danger)">⚠ {{ error() }}</div>

    <ng-container *ngIf="data() as d">
      <div class="grid grid-4">
        <div class="stat">
          <span class="label">Employee compliance</span>
          <span class="value">{{ pct(d.summary.employeeRate) }}</span>
          <span class="sub mono">{{ d.summary.employeeRate.numerator }}/{{ d.summary.employeeRate.denominator }} evaluated</span>
        </div>
        <div class="stat">
          <span class="label">Compliant</span>
          <span class="value" style="color:var(--success)">{{ d.summary.counts.Compliant }}</span>
          <span class="sub">{{ d.summary.counts.NotApplicable }} without obligation</span>
        </div>
        <div class="stat">
          <span class="label">At risk</span>
          <span class="value" style="color:var(--warning)">{{ d.summary.counts.AtRisk }}</span>
          <span class="sub">count as compliant</span>
        </div>
        <div class="stat">
          <span class="label">Non-compliant</span>
          <span class="value" style="color:var(--danger)">{{ d.summary.counts.NonCompliant }}</span>
          <span class="sub">{{ d.summary.counts.Unresolved }} unresolved</span>
        </div>
      </div>

      <div class="card">
        <div class="row" style="margin-bottom:12px">
          <h2 style="margin:0">Direct reports</h2>
          <span class="text-xs muted" style="margin-left:8px">Obligation rate {{ pct(d.summary.obligationRate) }}</span>
          <div class="spacer"></div>
          <button class="btn secondary sm" (click)="openAssign()">Assign training</button>
          <button class="btn sm" [disabled]="!atRisk().length" (click)="openRemind(atRisk())"
                  [title]="atRisk().length ? 'Remind the ' + atRisk().length + ' at-risk direct report(s)' : 'Nobody is at risk'">
            Remind at-risk
          </button>
        </div>
        <div *ngIf="!filtered().length" class="text-sm muted">No direct report matches.</div>
        <table class="tbl" *ngIf="filtered().length">
          <thead><tr><th>Person</th><th>BU</th><th>Obligations</th><th>Status</th><th></th></tr></thead>
          <tbody>
            <tr *ngFor="let m of filtered()">
              <td>
                <div style="font-weight:500">{{ m.name }}</div>
                <div class="text-xs muted mono">{{ m.code }} · {{ m.internal ? 'Internal' : 'External' }}</div>
              </td>
              <td>{{ m.bu }}</td>
              <td>
                <div class="row text-xs">
                  <span>{{ m.obligations.length }} total</span>
                  <span style="color:var(--danger)" *ngIf="count(m,'NonCompliant')">· {{ count(m,'NonCompliant') }} overdue</span>
                  <span style="color:var(--warning)" *ngIf="count(m,'AtRisk')">· {{ count(m,'AtRisk') }} at risk</span>
                </div>
              </td>
              <td>
                <span class="badge" [class.success]="m.status==='Compliant'" [class.warning]="m.status==='AtRisk'" [class.danger]="m.status==='NonCompliant'">
                  <span class="status-dot" [class.compliant]="m.status==='Compliant'" [class.at-risk]="m.status==='AtRisk'" [class.non-compliant]="m.status==='NonCompliant'"></span>
                  {{ label(m.status) }}
                </span>
              </td>
              <td style="text-align:right"><button class="btn ghost sm" (click)="openRemind([m])">Remind</button></td>
            </tr>
          </tbody>
        </table>
      </div>
    </ng-container>

    <!-- Assign training: nothing is sent before "Assign" -->
    <div class="dialog-backdrop" *ngIf="assigning()" (click)="closeDialogs()">
      <div class="dialog" (click)="$event.stopPropagation()">
        <h3>Assign training</h3>
        <div class="text-sm muted">The person is notified in the application. Mandatory training becomes an obligation with its due date.</div>
        <div class="field">
          <label>Direct report</label>
          <select [(ngModel)]="form.email">
            <option value="" disabled>Choose a person…</option>
            <option *ngFor="let m of data()?.items ?? []" [value]="m.email">{{ m.name }} · {{ m.code }}</option>
          </select>
        </div>
        <div class="field">
          <label>Course</label>
          <input placeholder="Search the catalogue…" [(ngModel)]="courseQuery" />
          <select [(ngModel)]="form.courseId" size="6">
            <option *ngFor="let c of courseOptions()" [value]="c.course_id">{{ c.title }} · {{ c.provider || 'Unknown provider' }}<ng-container *ngIf="c.duration_hours"> · {{ c.duration_hours | number:'1.0-2' }} h</ng-container></option>
          </select>
          <span class="text-xs muted" *ngIf="loadingCourses()">Loading the catalogue…</span>
        </div>
        <div class="field">
          <label>Type</label>
          <select [(ngModel)]="form.mandatory">
            <option [ngValue]="true">Mandatory: an obligation with a due date</option>
            <option [ngValue]="false">Recommended</option>
          </select>
        </div>
        <div class="field" *ngIf="form.mandatory">
          <label>Due date</label>
          <input type="date" [(ngModel)]="form.targetDate" />
        </div>
        <div class="text-sm" style="margin-top:12px" *ngIf="assignSummary() as summary"><b>To confirm:</b> {{ summary }}</div>
        <div class="notice err" style="margin-top:10px" *ngIf="dialogError()">{{ dialogError() }}</div>
        <div class="actions">
          <button class="btn ghost" (click)="closeDialogs()" [disabled]="busy()">Cancel</button>
          <button class="btn" (click)="assign()" [disabled]="busy() || !assignSummary()">{{ busy() ? 'Assigning…' : 'Assign' }}</button>
        </div>
      </div>
    </div>

    <!-- Reminders: the recipients are listed before anything is sent -->
    <div class="dialog-backdrop" *ngIf="reminding().length" (click)="closeDialogs()">
      <div class="dialog" (click)="$event.stopPropagation()">
        <h3>Send {{ reminding().length === 1 ? 'a reminder' : reminding().length + ' reminders' }}</h3>
        <div class="text-sm muted">Each person receives an in-app reminder from you about their training. It is recorded in the audit log.</div>
        <ul class="recipients">
          <li *ngFor="let m of reminding()">{{ m.name }} · {{ label(m.status) }}</li>
        </ul>
        <div class="notice err" style="margin-top:10px" *ngIf="dialogError()">{{ dialogError() }}</div>
        <div class="actions">
          <button class="btn ghost" (click)="closeDialogs()" [disabled]="busy()">Cancel</button>
          <button class="btn" (click)="remind()" [disabled]="busy()">{{ busy() ? 'Sending…' : 'Send' }}</button>
        </div>
      </div>
    </div>
  `
})
export class TeamComponent implements OnInit {
  loading = signal(true);
  error = signal('');
  data = signal<TeamResponse | null>(null);
  query = signal('');
  pct = pct;

  constructor(private api: ApiService) {}

  explain = () => this.api.chat("Analyze my team's compliance risks and recommend priority actions.");

  get q() { return this.query(); }
  set q(v: string) { this.query.set(v); }

  // Actions
  notice = signal<{ ok: boolean; text: string } | null>(null);
  assigning = signal(false);
  reminding = signal<TeamMember[]>([]);
  busy = signal(false);
  dialogError = signal('');
  courses = signal<Course[]>([]);
  loadingCourses = signal(false);
  courseFilter = signal('');
  form: { email: string; courseId: string; mandatory: boolean; targetDate: string } =
    { email: '', courseId: '', mandatory: true, targetDate: '' };

  get courseQuery() { return this.courseFilter(); }
  set courseQuery(v: string) { this.courseFilter.set(v); }

  atRisk = computed(() => (this.data()?.items ?? []).filter(m => m.status === 'AtRisk'));

  courseOptions = computed(() => {
    const q = this.courseFilter().toLowerCase().trim();
    const active = this.courses().filter(c => c.active);
    return (q ? active.filter(c => (c.title + ' ' + (c.provider ?? '') + ' ' + c.course_id).toLowerCase().includes(q)) : active)
      .slice(0, 200);
  });

  assignSummary(): string | null {
    const person = this.data()?.items.find(m => m.email === this.form.email);
    const course = this.courses().find(c => c.course_id === this.form.courseId);
    if (!person || !course) return null;
    if (this.form.mandatory && !this.form.targetDate) return null;
    return this.form.mandatory
      ? `assign "${course.title}" to ${person.name} as mandatory training, due ${this.form.targetDate}.`
      : `recommend "${course.title}" to ${person.name}.`;
  }

  openAssign() {
    this.form = { email: '', courseId: '', mandatory: true, targetDate: '' };
    this.courseFilter.set('');
    this.dialogError.set('');
    this.assigning.set(true);
    if (!this.courses().length) {
      this.loadingCourses.set(true);
      this.api.catalogue().subscribe({
        next: c => { this.courses.set(c); this.loadingCourses.set(false); },
        error: e => { this.dialogError.set(errorMessage(e)); this.loadingCourses.set(false); },
      });
    }
  }

  openRemind(people: TeamMember[]) {
    this.dialogError.set('');
    this.reminding.set(people);
  }

  closeDialogs() {
    if (this.busy()) return;
    this.assigning.set(false);
    this.reminding.set([]);
  }

  assign() {
    const summary = this.assignSummary();
    if (!summary) return;
    this.busy.set(true);
    this.dialogError.set('');
    this.api.assign({
      email: this.form.email, courseId: this.form.courseId, mandatory: this.form.mandatory,
      targetDate: this.form.mandatory ? this.form.targetDate : null,
    }).subscribe({
      next: () => {
        this.busy.set(false);
        this.assigning.set(false);
        this.notice.set({ ok: true, text: 'Done: ' + summary.charAt(0).toUpperCase() + summary.slice(1) });
        this.load();
      },
      error: e => { this.busy.set(false); this.dialogError.set(errorMessage(e)); },
    });
  }

  remind() {
    const people = this.reminding();
    this.busy.set(true);
    this.dialogError.set('');
    this.api.remind(people.map(m => m.email)).subscribe({
      next: r => {
        this.busy.set(false);
        this.reminding.set([]);
        this.notice.set({ ok: true, text: r.sent === 1 ? `Reminder sent to ${people[0].name}.` : `${r.sent} reminders sent.` });
      },
      error: e => { this.busy.set(false); this.dialogError.set(errorMessage(e)); },
    });
  }

  ngOnInit() { this.load(); }

  load() {
    this.api.team().subscribe({
      next: d => { this.data.set(d); this.loading.set(false); },
      error: e => { this.error.set(errorMessage(e)); this.loading.set(false); },
    });
  }

  filtered = computed(() => {
    const s = this.query().toLowerCase().trim();
    const items = this.data()?.items ?? [];
    return s ? items.filter(m => (m.name + ' ' + m.code + ' ' + m.bu).toLowerCase().includes(s)) : items;
  });

  count(m: TeamMember, status: JavaStatus) {
    return m.obligations.filter(o => o.compliance === status).length;
  }

  label(s: JavaStatus): string {
    return { Compliant: 'Compliant', AtRisk: 'At Risk', NonCompliant: 'Non-Compliant', NotApplicable: 'N/A', Unresolved: 'Unresolved' }[s];
  }
}
