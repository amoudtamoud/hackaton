import { Component, OnInit, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ApiService, errorMessage, pct } from '../api.service';
import { KpiResponse } from '../api.models';
import { AiInsightComponent } from '../ai-insight.component';

/** The ten mandatory KPIs (§5.8), with the filters passed to Spring Boot. */
@Component({
  standalone: true,
  imports: [CommonModule, FormsModule, AiInsightComponent],
  template: `
    <div class="section-header">
      <div>
        <h1>Executive KPIs</h1>
        <p *ngIf="k() as k">Deterministic, scoped, no invented trends. Interval {{ k.filter.from }} – {{ k.filter.to }}, reference date {{ k.referenceDate }}.</p>
      </div>
      <div class="row">
        <select style="width:160px" [(ngModel)]="bu" (ngModelChange)="load()">
          <option value="">All BUs</option>
          <option *ngFor="let b of units()" [value]="b">{{ b }}</option>
        </select>
        <select style="width:130px" [(ngModel)]="population" (ngModelChange)="load()">
          <option value="">All people</option><option value="true">Internal</option><option value="false">External</option>
        </select>
        <input type="date" [(ngModel)]="from" (change)="load()" style="width:140px"/>
        <input type="date" [(ngModel)]="to" (change)="load()" style="width:140px"/>
      </div>
    </div>
    <div style="margin-bottom:16px" *ngIf="role !== 'Finance'"><learnova-ai-insight [ask]="explain"></learnova-ai-insight></div>

    <div *ngIf="loading()" class="card text-sm muted">Loading indicators…</div>
    <div *ngIf="error()" class="card" style="color:var(--danger)">⚠ {{ error() }}</div>

    <ng-container *ngIf="k() as k">
      <div class="grid grid-4">
        <div class="stat"><span class="label">1 · Training requests</span><span class="value">{{ k.trainingRequests }}</span>
          <span class="sub">{{ k.approvedRequests }} approved</span></div>
        <div class="stat"><span class="label">2 · Implemented</span><span class="value">{{ k.implementedTrainings }}</span>
          <span class="sub">approved with linked qualifying activity</span></div>
        <div class="stat"><span class="label">3 · Implementation rate</span><span class="value">{{ pct(k.implementationRate) }}</span>
          <span class="sub mono">{{ k.implementationRate.numerator }}/{{ k.implementationRate.denominator }} approved</span></div>
        <div class="stat"><span class="label">5 · Total hours</span><span class="value">{{ k.totalTrainingHours.value | number:'1.0-4' }}</span>
          <span class="sub">{{ k.totalTrainingHours.missing_hours_records }} rows missing hours (not zero)</span></div>
        <div class="stat"><span class="label">6 · Avg hours / person</span>
          <span class="value">{{ k.averageTrainingHours.value === null ? 'N/A' : (k.averageTrainingHours.value | number:'1.0-4') }}</span>
          <span class="sub">{{ k.employeesWithoutActivity }} of {{ k.activeEmployees }} without activity, included</span></div>
        <div class="stat"><span class="label">7 · Distinct courses</span><span class="value">{{ k.distinctCourses }}</span>
          <span class="sub">provider + content</span></div>
        <div class="stat"><span class="label">8 · Participations</span><span class="value">{{ k.individualParticipations }}</span>
          <span class="sub">distinct person × course · {{ k.repeatedAttempts }} repeated attempts</span></div>
        <div class="stat"><span class="label">9 · Employee compliance</span><span class="value">{{ pct(k.complianceRate.employeeRate) }}</span>
          <span class="sub mono">{{ k.complianceRate.employeeRate.numerator }}/{{ k.complianceRate.employeeRate.denominator }} · obligations {{ pct(k.complianceRate.obligationRate) }}</span></div>
      </div>

      <div class="grid" style="grid-template-columns: 1fr 1fr; margin-top:16px">
        <div class="card">
          <h3>4 · Training status (per participation)</h3>
          <div class="bar-row" *ngFor="let s of statuses(k)">
            <span style="width:120px">{{ s.label }}</span>
            <div class="progress" style="flex:1"><span [style.width.%]="s.pct"></span></div>
            <span class="mono" style="width:60px;text-align:right">{{ s.count }}</span>
          </div>
          <h3 style="margin-top:14px">Provider coverage</h3>
          <div class="text-sm" *ngFor="let c of k.coverage">
            <b>{{ c.provider }}</b>: {{ c.from || 'no data' }} – {{ c.to || '' }} · {{ c.records }} records · {{ c.missingHours }} without hours
          </div>
        </div>
        <div class="card">
          <h3>10 · Compliance by business unit</h3>
          <table class="tbl">
            <thead><tr><th>BU</th><th>Active</th><th>Employee rate</th></tr></thead>
            <tbody>
              <tr *ngFor="let b of byBu(k)">
                <td>{{ b.bu }}</td><td class="mono">{{ b.count }}</td>
                <td class="mono">{{ pct(b.rate) }} <span class="text-xs muted">({{ b.rate.numerator }}/{{ b.rate.denominator }})</span></td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </ng-container>
  `
})
export class ExecutiveKpisComponent implements OnInit {
  role = localStorage.getItem('learnova.role');
  loading = signal(true);
  error = signal('');
  k = signal<KpiResponse | null>(null);
  units = signal<string[]>([]);
  bu = '';
  population = '';
  from = '';
  to = '';
  pct = pct;

  constructor(private api: ApiService) {}

  private filter() {
    return { bu: this.bu || undefined, internal: this.population === '' ? null : this.population === 'true',
      from: this.from || undefined, to: this.to || undefined };
  }

  explain = () => this.api.explainKpis(this.filter());

  ngOnInit() {
    this.load();
  }

  load() {
    this.loading.set(true);
    this.error.set('');
    this.api.kpis(this.filter()).subscribe({
      next: k => {
        this.k.set(k);
        if (!this.units().length) this.units.set(Object.keys(k.complianceByBu));
        if (!this.from) this.from = k.filter.from;
        if (!this.to) this.to = k.filter.to;
        this.loading.set(false);
      },
      error: e => { this.error.set(errorMessage(e)); this.loading.set(false); },
    });
  }

  statuses(k: KpiResponse) {
    const total = Object.values(k.trainingStatus).reduce((a, b) => a + b, 0);
    const labels: Record<string, string> = { Completed: 'Completed', InProgress: 'In progress', NotCompleted: 'Not completed', NotStarted: 'Not started' };
    return Object.entries(k.trainingStatus).map(([key, count]) =>
      ({ label: labels[key] ?? key, count, pct: total ? 100 * count / total : 0 }));
  }

  byBu(k: KpiResponse) {
    return Object.entries(k.complianceByBu).map(([bu, v]) => ({ bu, count: v.count, rate: v.employeeRate }));
  }
}
