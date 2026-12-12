import { Component, HostListener, OnInit, computed, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ApiService, errorMessage } from '../api.service';
import { IntegrityCounterService } from '../integrity-counter.service';
import {
  FlagStatus, IntegrityCase, IntegrityCaseSummary, IntegrityFlag, IntegrityOverview, IntegrityRule,
  IntegrityThresholds, RiskLevel,
} from '../api.models';

export const RULE_LABEL: Record<IntegrityRule, string> = {
  BURST: 'Many completions in one day',
  TOO_FAST: 'Completed faster than expected',
  NO_ACTIVITY: 'Completed with no activity',
  DAY_OVERLOAD: 'More hours than a working day',
};
const STATUS_LABEL: Record<FlagStatus, string> = {
  OPEN: 'To review', IN_REVIEW: 'In review', CONFIRMED: 'Confirmed', DISMISSED: 'Dismissed',
};
const STATUS_CLASS: Record<FlagStatus, string> = {
  OPEN: 'warning', IN_REVIEW: 'brand', CONFIRMED: 'danger', DISMISSED: '',
};
const RISK_LABEL: Record<RiskLevel, string> = { HIGH: 'High priority', MEDIUM: 'Medium priority', LOW: 'Low priority' };
const RISK_CLASS: Record<RiskLevel, string> = { HIGH: 'danger', MEDIUM: 'warning', LOW: '' };
const FALLBACK_REASON: Record<string, string> = {
  UNAVAILABLE: 'the AI service cannot be reached',
  TIMEOUT: 'the AI service took too long',
  MODEL_UNAVAILABLE: 'no AI model is available',
  INVALID_RESPONSE: 'the AI answer was not usable',
  UNVERIFIED_NUMBERS: 'the AI answer used figures that are not in the evidence',
  ENGINE_FALLBACK: 'AI is turned off on this server',
  NO_SESSION_TOKEN: 'your session could not be passed to the AI service',
};

type Decision = { status: FlagStatus; flags: IntegrityFlag[] };

/**
 * Suspicious activity review (Training only). Java flags activity with fixed rules; the AI
 * suggests how urgently to review each person; a person decides. Decisions change nothing else.
 */
@Component({
  standalone: true,
  imports: [CommonModule, FormsModule],
  template: `
    <div class="section-header">
      <div>
        <h1>Activity review</h1>
        <p>Learning activity that fixed rules flagged as unusual. The AI suggests what to look at first; you decide.</p>
      </div>
      <div class="row">
        <button class="btn secondary" (click)="openThresholds()" [disabled]="!overview()">Rules &amp; thresholds</button>
        <button class="btn" (click)="scan()" [disabled]="scanning()">{{ scanning() ? 'Scanning…' : 'Run scan' }}</button>
      </div>
    </div>

    <div class="notice info" role="note">
      A flag is a reason to look, not proof. Review decisions are recorded in the audit log and never change compliance, KPIs or IFCAM files.
    </div>
    <div class="sr-only" aria-live="polite">{{ live() }}</div>
    <div *ngIf="notice()" class="notice ok" role="status">{{ notice() }}</div>
    <div *ngIf="error()" class="notice err" role="alert">{{ error() }}</div>

    <div *ngIf="loading()" class="card text-sm muted">Loading the review queue…</div>

    <ng-container *ngIf="!loading() && overview() as o">
      <!-- Empty state: never scanned -->
      <div *ngIf="!o.lastScan" class="card empty">
        <h2>No scan yet</h2>
        <p class="muted text-sm">Run a scan to check all completed learning activity against the rules.</p>
        <button class="btn" (click)="scan()" [disabled]="scanning()">{{ scanning() ? 'Scanning…' : 'Run first scan' }}</button>
      </div>

      <ng-container *ngIf="o.lastScan as last">
        <div class="grid grid-4" style="margin-bottom:16px" role="group" aria-label="Filter by status">
          <button *ngFor="let s of statusTiles" type="button" class="stat filter-tile"
                  [class.selected]="statusFilter() === s.key" [attr.aria-pressed]="statusFilter() === s.key"
                  (click)="statusFilter.set(statusFilter() === s.key ? 'ALL' : s.key)">
            <span class="label">{{ s.label }}</span>
            <span class="value">{{ countByStatus()[s.key] }}</span>
            <span class="sub">{{ s.hint }}</span>
          </button>
        </div>

        <div class="text-xs muted" style="margin:-4px 0 14px">
          Last scan {{ last.scannedAt | date:'yyyy-MM-dd HH:mm' }} by {{ last.scannedBy }} ·
          {{ last.result.coverage.completions | number }} completions checked ·
          {{ last.result.coverage.missingHours | number }} have no hours recorded (LinkedIn reports none), so time-based rules skip them.
        </div>

        <div class="split">
          <!-- Queue -->
          <section class="card queue" aria-labelledby="queue-title">
            <div class="row" style="margin-bottom:12px">
              <h2 id="queue-title" style="margin:0">Cases ({{ filtered().length }})</h2>
            </div>
            <div class="filters">
              <div>
                <label for="f-search">Search</label>
                <input id="f-search" type="search" placeholder="Name or employee ID" [ngModel]="search()" (ngModelChange)="search.set($event)">
              </div>
              <div>
                <label for="f-rule">Rule</label>
                <select id="f-rule" [ngModel]="ruleFilter()" (ngModelChange)="ruleFilter.set($event)">
                  <option value="ALL">All rules</option>
                  <option *ngFor="let r of rules" [value]="r">{{ ruleLabel(r) }}</option>
                </select>
              </div>
              <div>
                <label for="f-risk">AI priority</label>
                <select id="f-risk" [ngModel]="riskFilter()" (ngModelChange)="riskFilter.set($event)">
                  <option value="ALL">Any</option>
                  <option value="HIGH">High</option>
                  <option value="MEDIUM">Medium</option>
                  <option value="LOW">Low</option>
                  <option value="NONE">Not assessed</option>
                </select>
              </div>
            </div>

            <div *ngIf="!filtered().length" class="text-sm muted" style="padding:16px 0">
              {{ o.cases.length ? 'No case matches these filters.' : 'The last scan found nothing unusual.' }}
            </div>

            <ul *ngIf="filtered().length" class="case-list" role="listbox" aria-label="Cases">
              <li *ngFor="let c of filtered()" role="option" tabindex="0"
                  [attr.aria-selected]="selectedId() === c.person.employeeId"
                  [class.selected]="selectedId() === c.person.employeeId"
                  (click)="select(c)" (keydown.enter)="select(c)" (keydown.space)="select(c); $event.preventDefault()">
                <div class="row">
                  <b>{{ c.person.name }}</b>
                  <div class="spacer"></div>
                  <span class="badge" [ngClass]="statusClass(c.status)">{{ statusLabel(c.status) }}</span>
                </div>
                <div class="text-xs muted">{{ c.person.employeeId }}<span *ngIf="c.person.businessUnit"> · {{ c.person.businessUnit }}</span> · latest {{ c.latestDate }}</div>
                <div class="row" style="flex-wrap:wrap;gap:6px;margin-top:6px">
                  <span *ngFor="let r of c.rules" class="chip">{{ ruleLabel(r) }}</span>
                  <div class="spacer"></div>
                  <span *ngIf="c.riskLevel" class="badge" [ngClass]="riskClass(c.riskLevel)">{{ riskLabel(c.riskLevel) }}</span>
                  <span *ngIf="!c.riskLevel" class="text-xs subtle">{{ c.triageEngine ? 'Not assessed' : 'No AI review yet' }}</span>
                  <span *ngIf="c.triageOutdated" class="text-xs subtle">· outdated</span>
                </div>
              </li>
            </ul>
          </section>

          <!-- Detail -->
          <section class="detail" aria-live="polite">
            <div *ngIf="!selectedId()" class="card empty">
              <h2>Select a case</h2>
              <p class="muted text-sm">Pick a person on the left to see the evidence, the AI suggestion and to record a decision.</p>
            </div>
            <div *ngIf="selectedId() && caseLoading()" class="card text-sm muted">Loading the case…</div>
            <div *ngIf="caseError()" class="notice err" role="alert">{{ caseError() }}</div>

            <ng-container *ngIf="!caseLoading() && current() as cur">
              <div class="card">
                <div class="row">
                  <div>
                    <h2>{{ cur.person.name }}</h2>
                    <div class="text-sm muted">{{ cur.person.employeeId }}<span *ngIf="cur.person.jobTitle"> · {{ cur.person.jobTitle }}</span><span *ngIf="cur.person.businessUnit"> · {{ cur.person.businessUnit }}</span><span *ngIf="!cur.person.active"> · inactive</span></div>
                  </div>
                  <div class="spacer"></div>
                  <span class="badge" [ngClass]="statusClass(cur.status)">{{ statusLabel(cur.status) }}</span>
                </div>
              </div>

              <!-- AI triage -->
              <div class="card ai-card">
                <div class="row" style="margin-bottom:8px">
                  <h3 style="margin:0">AI review suggestion</h3>
                  <span class="badge brand" title="Generated text: check it against the evidence">AI</span>
                  <div class="spacer"></div>
                  <button class="btn sm" [class.secondary]="!!cur.triage" (click)="triage()" [disabled]="triaging() || !detectedFlags().length">
                    {{ triaging() ? 'Analysing…' : cur.triage ? 'Run again' : 'Ask AI to triage' }}
                  </button>
                </div>

                <div *ngIf="triaging()" class="text-sm muted" role="status">The AI is reading the evidence. This can take up to a minute.</div>

                <div *ngIf="!triaging() && !cur.triage" class="text-sm muted">
                  The AI reads this person's flags and suggests how urgently to review them, what innocent causes to rule out and what to ask.
                  It does not see the person's name and cannot change any status.
                </div>

                <ng-container *ngIf="!triaging() && cur.triage as t">
                  <div *ngIf="t.engine === 'FALLBACK'" class="notice warn">
                    AI not available: {{ fallbackReason(t.fallbackReason) }}. Showing the rule-based summary, without a priority.
                  </div>
                  <div *ngIf="t.outdated" class="notice warn">The flags changed since this suggestion. Run it again before relying on it.</div>
                  <div class="row" *ngIf="t.riskLevel" style="margin-bottom:8px">
                    <span class="badge" [ngClass]="riskClass(t.riskLevel)">{{ riskLabel(t.riskLevel) }}</span>
                  </div>
                  <p style="margin:0 0 12px">{{ t.summary }}</p>
                  <div class="grid grid-2">
                    <div *ngIf="t.benignExplanations.length">
                      <div class="label-sm">Rule out first</div>
                      <ul class="plain"><li *ngFor="let b of t.benignExplanations">{{ b }}</li></ul>
                    </div>
                    <div *ngIf="t.reviewerQuestions.length">
                      <div class="label-sm">Questions to check</div>
                      <ul class="plain"><li *ngFor="let q of t.reviewerQuestions">{{ q }}</li></ul>
                    </div>
                  </div>
                  <div class="text-xs subtle" style="margin-top:10px">
                    {{ t.engine === 'AI' ? 'Suggested by AI' : 'Rule-based text' }}<span *ngIf="t.model"> ({{ t.model }})</span>
                    · {{ t.createdAt | date:'yyyy-MM-dd HH:mm' }} · requested by {{ t.createdBy }}. Verify against the evidence before deciding.
                  </div>
                </ng-container>
              </div>

              <!-- Flags -->
              <div class="card">
                <div class="row" style="margin-bottom:10px">
                  <h3 style="margin:0">Flags ({{ cur.flags.length }})</h3>
                  <div class="spacer"></div>
                  <label class="check" *ngIf="selectable().length > 1">
                    <input type="checkbox" [checked]="allSelected()" (change)="toggleAll()"> Select all
                  </label>
                </div>

                <div *ngFor="let f of cur.flags" class="flag" [class.gone]="!f.stillDetected">
                  <div class="row" style="align-items:flex-start">
                    <input type="checkbox" class="flag-check" [id]="'flag-' + f.id"
                           [checked]="isSelected(f)" (change)="toggle(f)" [disabled]="!f.stillDetected"
                           [attr.aria-label]="'Select flag: ' + ruleLabel(f.rule) + ' on ' + f.date">
                    <div style="flex:1;min-width:0">
                      <div class="row">
                        <label [for]="'flag-' + f.id" class="flag-title">{{ ruleLabel(f.rule) }}</label>
                        <span class="text-xs muted mono">{{ f.date }}</span>
                        <div class="spacer"></div>
                        <span class="badge" [ngClass]="statusClass(f.status)">{{ statusLabel(f.status) }}</span>
                      </div>
                      <div class="text-sm">{{ f.summary }}</div>
                      <div *ngIf="!f.stillDetected" class="text-xs muted">No longer detected by the latest scan (data or thresholds changed).</div>
                      <div *ngIf="f.decisionComment" class="text-xs muted" style="margin-top:4px">
                        {{ statusLabel(f.status) }} by {{ f.decidedBy }} on {{ f.decidedAt | date:'yyyy-MM-dd' }}: “{{ f.decisionComment }}”
                      </div>
                      <details *ngIf="f.evidence.activities?.length" style="margin-top:6px">
                        <summary class="text-xs">Evidence ({{ f.evidence.activities!.length }} {{ f.evidence.activities!.length === 1 ? 'activity' : 'activities' }})</summary>
                        <table class="tbl compact">
                          <thead><tr><th>Course</th><th>Source</th><th>Started</th><th>Completed</th><th class="num">Hours spent</th><th class="num">Expected</th></tr></thead>
                          <tbody>
                            <tr *ngFor="let a of f.evidence.activities">
                              <td>{{ a.title }} <span class="text-xs subtle">{{ a.courseId }}</span></td>
                              <td>{{ a.source }}</td>
                              <td class="mono">{{ a.startedOn ?? '—' }}</td>
                              <td class="mono">{{ a.completedOn }}</td>
                              <td class="mono num">{{ a.observedHours ?? 'not reported' }}</td>
                              <td class="mono num">{{ a.durationHours ?? 'unknown' }}</td>
                            </tr>
                          </tbody>
                        </table>
                      </details>
                      <div *ngIf="!f.evidence.activities" class="text-xs muted mono" style="margin-top:4px">
                        {{ f.evidence['source'] }} · {{ f.evidence['courseId'] }} · started {{ f.evidence['startedOn'] ?? '—' }}
                      </div>
                    </div>
                  </div>
                </div>

                <div *ngIf="cur.ownCase" class="notice info" style="margin:12px 0 0">
                  This is your own activity. Another Training user must review it.
                </div>

                <!-- Action bar -->
                <div class="actions-bar" *ngIf="selectable().length && !cur.ownCase">
                  <span class="text-sm muted">{{ selected().length }} selected</span>
                  <div class="spacer"></div>
                  <button class="btn ghost sm" (click)="ask('IN_REVIEW')" [disabled]="!can('IN_REVIEW')">Mark in review</button>
                  <button class="btn secondary sm" (click)="ask('DISMISSED')" [disabled]="!can('DISMISSED')">Dismiss…</button>
                  <button class="btn sm danger" (click)="ask('CONFIRMED')" [disabled]="!can('CONFIRMED')">Confirm…</button>
                  <button class="btn ghost sm" (click)="ask('OPEN')" [disabled]="!can('OPEN')">Reopen…</button>
                </div>
              </div>
            </ng-container>
          </section>
        </div>
      </ng-container>
    </ng-container>

    <!-- Decision dialog -->
    <div class="dialog-backdrop" *ngIf="deciding() as d" (click)="closeDialog()">
      <div class="dialog" role="dialog" aria-modal="true" aria-labelledby="decide-title" (click)="$event.stopPropagation()">
        <h3 id="decide-title">{{ decisionTitle(d) }}</h3>
        <div class="text-sm"><b>{{ current()?.person?.name }}</b> · {{ d.flags.length }} {{ d.flags.length === 1 ? 'flag' : 'flags' }}</div>
        <ul class="recipients"><li *ngFor="let f of d.flags">{{ ruleLabel(f.rule) }} · {{ f.date }}</li></ul>
        <div class="text-sm muted" style="margin-top:8px">{{ consequence(d.status) }}</div>
        <div class="field" *ngIf="d.status !== 'IN_REVIEW'">
          <label for="decide-comment">Reason (required, kept in the audit log)</label>
          <textarea id="decide-comment" [(ngModel)]="comment" maxlength="1000" autofocus
                    [attr.aria-invalid]="commentTooShort()" aria-describedby="decide-help"></textarea>
          <div id="decide-help" class="text-xs muted">At least 3 characters. Describe what you checked.</div>
        </div>
        <div class="notice err" style="margin:10px 0 0" *ngIf="dialogError()" role="alert">{{ dialogError() }}</div>
        <div class="actions">
          <button class="btn ghost" (click)="closeDialog()" [disabled]="busy()">Cancel</button>
          <button class="btn" [class.danger]="d.status === 'CONFIRMED'" (click)="decide()"
                  [disabled]="busy() || (d.status !== 'IN_REVIEW' && commentTooShort())">
            {{ busy() ? 'Saving…' : actionLabel(d.status) }}
          </button>
        </div>
      </div>
    </div>

    <!-- Thresholds dialog -->
    <div class="dialog-backdrop" *ngIf="editing() as t" (click)="closeDialog()">
      <div class="dialog" role="dialog" aria-modal="true" aria-labelledby="thr-title" (click)="$event.stopPropagation()">
        <h3 id="thr-title">Rules &amp; thresholds</h3>
        <div class="text-sm muted">Changes are audited and apply at the next scan. Existing decisions are kept.</div>
        <div class="field">
          <label for="thr-burst">{{ ruleLabel('BURST') }}: completions per day (2–50)</label>
          <input id="thr-burst" type="number" min="2" max="50" step="1" [(ngModel)]="t.burstMinCompletions">
        </div>
        <div class="field">
          <label for="thr-fast">{{ ruleLabel('TOO_FAST') }}: hours spent below this % of the expected duration (1–90)</label>
          <input id="thr-fast" type="number" min="1" max="90" step="1" [(ngModel)]="t.tooFastPercent">
        </div>
        <div class="field">
          <label for="thr-day">{{ ruleLabel('DAY_OVERLOAD') }}: course hours completed in one day above (1–24)</label>
          <input id="thr-day" type="number" min="1" max="24" step="0.5" [(ngModel)]="t.dayOverloadHours">
        </div>
        <div class="text-xs muted" style="margin-top:8px">{{ ruleLabel('NO_ACTIVITY') }} has no threshold: a completion with 0 hours recorded is always flagged.</div>
        <div class="notice err" style="margin:10px 0 0" *ngIf="dialogError()" role="alert">{{ dialogError() }}</div>
        <div class="actions">
          <button class="btn ghost" (click)="closeDialog()" [disabled]="busy()">Cancel</button>
          <button class="btn" (click)="saveThresholds()" [disabled]="busy()">{{ busy() ? 'Saving…' : 'Save' }}</button>
        </div>
      </div>
    </div>
  `
})
export class IntegrityComponent implements OnInit {
  readonly rules: IntegrityRule[] = ['BURST', 'TOO_FAST', 'NO_ACTIVITY', 'DAY_OVERLOAD'];
  readonly statusTiles: { key: FlagStatus; label: string; hint: string }[] = [
    { key: 'OPEN', label: 'To review', hint: 'Cases with new flags' },
    { key: 'IN_REVIEW', label: 'In review', hint: 'Being checked' },
    { key: 'CONFIRMED', label: 'Confirmed', hint: 'Anomaly confirmed' },
    { key: 'DISMISSED', label: 'Dismissed', hint: 'Explained, no issue' },
  ];

  overview = signal<IntegrityOverview | null>(null);
  loading = signal(true);
  scanning = signal(false);
  error = signal('');
  notice = signal('');
  live = signal('');

  search = signal('');
  ruleFilter = signal<IntegrityRule | 'ALL'>('ALL');
  riskFilter = signal<RiskLevel | 'NONE' | 'ALL'>('ALL');
  statusFilter = signal<FlagStatus | 'ALL'>('OPEN');

  selectedId = signal<string | null>(null);
  current = signal<IntegrityCase | null>(null);
  caseLoading = signal(false);
  caseError = signal('');
  triaging = signal(false);
  selection = signal<Set<number>>(new Set());

  deciding = signal<Decision | null>(null);
  editing = signal<{ burstMinCompletions: number; tooFastPercent: number; dayOverloadHours: number } | null>(null);
  busy = signal(false);
  dialogError = signal('');
  comment = '';

  countByStatus = computed(() => {
    const counts: Record<FlagStatus, number> = { OPEN: 0, IN_REVIEW: 0, CONFIRMED: 0, DISMISSED: 0 };
    for (const c of this.overview()?.cases ?? []) counts[c.status]++;
    return counts;
  });

  filtered = computed(() => {
    const q = this.search().trim().toLowerCase();
    return (this.overview()?.cases ?? []).filter(c =>
      (this.statusFilter() === 'ALL' || c.status === this.statusFilter()) &&
      (this.ruleFilter() === 'ALL' || c.rules.includes(this.ruleFilter() as IntegrityRule)) &&
      (this.riskFilter() === 'ALL' || (this.riskFilter() === 'NONE' ? !c.riskLevel : c.riskLevel === this.riskFilter())) &&
      (!q || c.person.name.toLowerCase().includes(q) || c.person.employeeId.toLowerCase().includes(q)));
  });

  detectedFlags = computed(() => (this.current()?.flags ?? []).filter(f => f.stillDetected));
  selectable = computed(() => this.detectedFlags());
  selected = computed(() => this.detectedFlags().filter(f => this.selection().has(f.id)));
  allSelected = computed(() => this.selectable().length > 0 && this.selected().length === this.selectable().length);

  constructor(private api: ApiService, private counter: IntegrityCounterService) {}

  ngOnInit() { this.load(); }

  load(keepSelection = false) {
    this.api.integrityOverview().subscribe({
      next: o => {
        this.overview.set(o);
        this.loading.set(false);
        this.counter.refresh();
        if (!keepSelection) this.selectedId.set(null);
      },
      error: e => { this.error.set(errorMessage(e)); this.loading.set(false); },
    });
  }

  scan() {
    if (this.scanning()) return;
    this.scanning.set(true);
    this.error.set(''); this.notice.set('');
    this.api.integrityScan().subscribe({
      next: r => {
        this.scanning.set(false);
        const msg = `Scan complete: ${r.detected} flags, ${r.added} new, ${r.noLongerDetected} no longer detected.`;
        this.notice.set(msg); this.live.set(msg);
        this.load(true);
        if (this.selectedId()) this.loadCase(this.selectedId()!);
      },
      error: e => { this.scanning.set(false); this.error.set(errorMessage(e)); },
    });
  }

  select(c: IntegrityCaseSummary) {
    if (this.selectedId() === c.person.employeeId) return;
    this.selectedId.set(c.person.employeeId);
    this.loadCase(c.person.employeeId);
  }

  private loadCase(id: string) {
    this.caseLoading.set(true);
    this.caseError.set('');
    this.api.integrityCase(id).subscribe({
      next: c => { this.setCase(c); this.caseLoading.set(false); },
      error: e => { this.caseError.set(errorMessage(e)); this.current.set(null); this.caseLoading.set(false); },
    });
  }

  /** New case data: by default, select the flags that still need a decision. */
  private setCase(c: IntegrityCase) {
    this.current.set(c);
    this.selection.set(new Set(c.flags.filter(f => f.stillDetected && (f.status === 'OPEN' || f.status === 'IN_REVIEW')).map(f => f.id)));
  }

  triage() {
    const id = this.selectedId();
    if (!id || this.triaging()) return;
    this.triaging.set(true);
    this.caseError.set('');
    this.live.set('AI analysis started.');
    this.api.integrityTriage(id).subscribe({
      next: c => {
        this.triaging.set(false);
        this.setCase(c);
        this.live.set(c.triage?.engine === 'AI' ? 'AI suggestion ready.' : 'AI not available; rule-based summary shown.');
        this.load(true);
      },
      error: e => { this.triaging.set(false); this.caseError.set(errorMessage(e)); },
    });
  }

  isSelected(f: IntegrityFlag) { return this.selection().has(f.id); }

  toggle(f: IntegrityFlag) {
    const s = new Set(this.selection());
    s.has(f.id) ? s.delete(f.id) : s.add(f.id);
    this.selection.set(s);
  }

  toggleAll() {
    this.selection.set(this.allSelected() ? new Set() : new Set(this.selectable().map(f => f.id)));
  }

  /** Mirrors the backend's allowed transitions, so a button is only enabled when it can succeed. */
  can(to: FlagStatus): boolean {
    const sel = this.selected();
    if (!sel.length || this.current()?.ownCase) return false;
    const undecided = (s: FlagStatus) => s === 'OPEN' || s === 'IN_REVIEW';
    switch (to) {
      case 'IN_REVIEW': return sel.every(f => f.status === 'OPEN');
      case 'CONFIRMED': case 'DISMISSED': return sel.every(f => undecided(f.status));
      case 'OPEN': return sel.every(f => !undecided(f.status));
    }
  }

  ask(status: FlagStatus) {
    if (!this.can(status)) return;
    this.comment = '';
    this.dialogError.set('');
    this.deciding.set({ status, flags: this.selected() });
  }

  commentTooShort() { return this.comment.trim().length < 3; }

  decide() {
    const d = this.deciding(), id = this.selectedId();
    if (!d || !id || this.busy()) return;
    this.busy.set(true);
    this.dialogError.set('');
    this.api.integrityDecide(id, { flagIds: d.flags.map(f => f.id), status: d.status, comment: this.comment }).subscribe({
      next: c => {
        this.busy.set(false);
        this.deciding.set(null);
        this.setCase(c);
        const msg = `${c.person.name}: ${d.flags.length} ${d.flags.length === 1 ? 'flag' : 'flags'} marked ${STATUS_LABEL[d.status].toLowerCase()}.`;
        this.notice.set(msg); this.live.set(msg);
        this.load(true);
      },
      error: e => {
        this.busy.set(false);
        this.dialogError.set(e?.status === 409 ? 'Someone else changed one of these flags. The case was reloaded.' : errorMessage(e));
        if (e?.status === 409) this.loadCase(id);
      },
    });
  }

  openThresholds() {
    const t = this.overview()?.thresholds;
    if (!t) return;
    this.dialogError.set('');
    this.editing.set({ burstMinCompletions: t.burstMinCompletions, tooFastPercent: Math.round(t.tooFastRatio * 100), dayOverloadHours: t.dayOverloadHours });
  }

  saveThresholds() {
    const t = this.editing();
    if (!t || this.busy()) return;
    const body: IntegrityThresholds = {
      burstMinCompletions: Number(t.burstMinCompletions),
      tooFastRatio: Number(t.tooFastPercent) / 100,
      dayOverloadHours: Number(t.dayOverloadHours),
    };
    if (!Number.isInteger(body.burstMinCompletions) || body.burstMinCompletions < 2 || body.burstMinCompletions > 50
        || !(body.tooFastRatio >= 0.01 && body.tooFastRatio <= 0.9) || !(body.dayOverloadHours >= 1 && body.dayOverloadHours <= 24)) {
      this.dialogError.set('One of the values is outside its allowed range.');
      return;
    }
    this.busy.set(true);
    this.api.integrityThresholds(body).subscribe({
      next: () => {
        this.busy.set(false);
        this.editing.set(null);
        this.notice.set('Thresholds saved. Run a scan to apply them.');
        this.load(true);
      },
      error: e => { this.busy.set(false); this.dialogError.set(errorMessage(e)); },
    });
  }

  @HostListener('document:keydown.escape')
  closeDialog() {
    if (this.busy()) return;
    this.deciding.set(null);
    this.editing.set(null);
  }

  ruleLabel(r: IntegrityRule) { return RULE_LABEL[r]; }
  statusLabel(s: FlagStatus) { return STATUS_LABEL[s]; }
  statusClass(s: FlagStatus) { return STATUS_CLASS[s]; }
  riskLabel(r: RiskLevel) { return RISK_LABEL[r]; }
  riskClass(r: RiskLevel) { return RISK_CLASS[r]; }
  fallbackReason(r: string | null) { return (r && FALLBACK_REASON[r]) || 'the AI service did not answer'; }

  decisionTitle(d: Decision) {
    return { IN_REVIEW: 'Mark as in review?', CONFIRMED: 'Confirm the anomaly?', DISMISSED: 'Dismiss these flags?', OPEN: 'Reopen these flags?' }[d.status];
  }
  actionLabel(s: FlagStatus) {
    return { IN_REVIEW: 'Mark in review', CONFIRMED: 'Confirm', DISMISSED: 'Dismiss', OPEN: 'Reopen' }[s];
  }
  consequence(s: FlagStatus) {
    return {
      IN_REVIEW: 'Shows other reviewers that you are checking these flags.',
      CONFIRMED: 'Records that the activity is anomalous. It does not change the completions, compliance or KPIs; follow up through your usual process.',
      DISMISSED: 'Records that the activity has an acceptable explanation. The flags stay in the history.',
      OPEN: 'Puts the flags back in the review queue. The previous decision stays in the audit log.',
    }[s];
  }
}
