import { Component, OnInit, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ApiService, errorMessage, pct } from '../api.service';
import { DataQualityOverview, KpiResponse } from '../api.models';
import { AiInsightComponent } from '../ai-insight.component';

/** Training dashboard: company compliance, BU comparison, directory and data quality. */
@Component({
  standalone: true,
  imports: [CommonModule, AiInsightComponent],
  template: `
    <div class="section-header">
      <div>
        <h1>Company</h1>
        <p *ngIf="k() as k">Active population on {{ k.referenceDate }}: {{ k.activeEmployees }} people.</p>
      </div>
    </div>
    <div style="margin-bottom:16px"><learnova-ai-insight [ask]="explain"></learnova-ai-insight></div>

    <div *ngIf="loading()" class="card text-sm muted">Loading company data…</div>
    <div *ngIf="error()" class="card" style="color:var(--danger)">⚠ {{ error() }}</div>

    <ng-container *ngIf="k() as k">
      <div class="grid grid-4">
        <div class="stat"><span class="label">Employee compliance</span><span class="value">{{ pct(k.complianceRate.employeeRate) }}</span>
          <span class="sub mono">{{ k.complianceRate.employeeRate.numerator }}/{{ k.complianceRate.employeeRate.denominator }} evaluated</span></div>
        <div class="stat"><span class="label">Obligation compliance</span><span class="value">{{ pct(k.complianceRate.obligationRate) }}</span>
          <span class="sub mono">{{ k.complianceRate.obligationRate.numerator }}/{{ k.complianceRate.obligationRate.denominator }} obligations</span></div>
        <div class="stat"><span class="label">Implementation rate</span><span class="value">{{ pct(k.implementationRate) }}</span>
          <span class="sub mono">{{ k.implementationRate.numerator }}/{{ k.implementationRate.denominator }} approved</span></div>
        <div class="stat"><span class="label">Observed hours</span><span class="value">{{ k.totalTrainingHours.value | number:'1.0-2' }}</span>
          <span class="sub">{{ k.individualParticipations }} participations</span></div>
      </div>

      <div class="grid" style="grid-template-columns: 2fr 1fr; margin-top:16px">
        <div class="card">
          <h2 style="margin-top:0">Compliance by business unit</h2>
          <table class="tbl">
            <thead><tr><th>BU</th><th>Active</th><th>Employee rate</th><th>Obligation rate</th></tr></thead>
            <tbody>
              <tr *ngFor="let b of units(k)">
                <td>{{ b.bu }}</td><td class="mono">{{ b.count }}</td>
                <td class="mono">{{ pct(b.employee) }} <span class="text-xs muted">({{ b.employee.numerator }}/{{ b.employee.denominator }})</span></td>
                <td class="mono">{{ pct(b.obligation) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="card">
          <h3>Obligation status</h3>
          <div class="bar-row" *ngFor="let s of obligationStatus(k)">
            <span style="width:110px">{{ s.key }}</span>
            <div class="progress" style="flex:1"><span [style.width.%]="s.pct"></span></div>
            <span class="mono" style="width:60px;text-align:right">{{ s.value }}</span>
          </div>
        </div>
      </div>

      <div class="card" *ngIf="dq() as d">
        <h2 style="margin-top:0">Directory and data quality</h2>
        <div class="grid grid-4">
          <div class="stat"><span class="label">Directory changes</span><span class="value">{{ d.synchronization.added + d.synchronization.removed + d.synchronization.modified }}</span>
            <span class="sub">{{ d.synchronization.added }} added · {{ d.synchronization.removed }} removed · {{ d.synchronization.modified }} modified</span></div>
          <div class="stat"><span class="label">Unresolved identities</span><span class="value">{{ d.identities.length }}</span>
            <span class="sub">kept out of indicators</span></div>
          <div class="stat"><span class="label">Manager references</span><span class="value">{{ d.managerIssues.length }}</span>
            <span class="sub">invalid or inactive</span></div>
          <div class="stat"><span class="label">Records without hours</span><span class="value">{{ missingHours(d) }}</span>
            <span class="sub">{{ d.movements.length }} movements recorded</span></div>
        </div>
      </div>
      <div class="card text-sm" *ngIf="dqError()" style="color:var(--danger)">⚠ Data quality: {{ dqError() }}</div>
    </ng-container>
  `
})
export class CompanyComponent implements OnInit {
  loading = signal(true);
  error = signal('');
  dqError = signal('');
  k = signal<KpiResponse | null>(null);
  dq = signal<DataQualityOverview | null>(null);
  pct = pct;

  constructor(private api: ApiService) {}

  explain = () => this.api.chat('Analyze compliance by business unit and identify data quality issues requiring attention.');

  ngOnInit() {
    this.api.kpis().subscribe({
      next: k => { this.k.set(k); this.loading.set(false); },
      error: e => { this.error.set(errorMessage(e)); this.loading.set(false); },
    });
    this.api.dataQuality().subscribe({
      next: d => this.dq.set(d),
      error: e => this.dqError.set(errorMessage(e)),
    });
  }

  units(k: KpiResponse) {
    return Object.entries(k.complianceByBu).map(([bu, v]) =>
      ({ bu, count: v.count, employee: v.employeeRate, obligation: v.obligationRate }));
  }

  obligationStatus(k: KpiResponse) {
    const total = Object.values(k.obligationStatus).reduce((a, b) => a + b, 0);
    return Object.entries(k.obligationStatus).map(([key, value]) => ({ key, value, pct: total ? 100 * value / total : 0 }));
  }

  missingHours(d: DataQualityOverview) {
    return d.missingHours.reduce((t, m) => t + m.affectedRecords, 0);
  }
}
