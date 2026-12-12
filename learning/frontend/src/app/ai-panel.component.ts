import { Component, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { ApiService, errorMessage } from './api.service';
import { AiAction, AiEvidence, ChatAnswer } from './api.models';

interface Message {
  who: 'me' | 'ai';
  text: string;
  answer?: ChatAnswer;
  error?: string;
  question?: string;
}

/** User-facing names of the agents; only agents that actually ran are shown. */
const AGENT_LABELS: Record<string, string> = {
  COMPLIANCE_AGENT: 'Checking mandatory training',
  ANALYTICS_AGENT: 'Analyzing learning indicators',
  LEARNING_AGENT: 'Finding suitable courses',
  DATA_QUALITY_AGENT: 'Verifying data quality',
};

const PROMPTS: Record<string, string[]> = {
  Employee: ['What mandatory training is pending?', 'What is my next training deadline?',
    'Recommend courses for my profile.', 'What is my learning path progress?'],
  Manager: ["What is my team's compliance rate?", 'Who is at risk?',
    'Which mandatory training is overdue?', "Analyze my team's learning performance."],
  Training: ['Analyze compliance by business unit.', 'Explain the implementation rate.',
    'Identify data quality issues.', 'Explain the latest directory changes.',
    'Recommend corrective actions.'],
};

/** Where a suggested action can be looked at in the application. Nothing is executed. */
const ACTION_ROUTES: Record<string, Record<string, string>> = {
  VIEW_COURSE: { Employee: '/catalogue', Manager: '/catalogue', Training: '/catalogue' },
  VIEW_LEARNING_PATH: { Employee: '/mine', Manager: '/team', Training: '/company' },
  VIEW_EMPLOYEE: { Manager: '/team', Training: '/company' },
  VIEW_KPI_DETAILS: { Employee: '/mine', Manager: '/team', Training: '/kpis' },
  REVIEW_DIRECTORY_EXCEPTION: { Training: '/company' },
  PREPARE_REMINDER: { Manager: '/team', Training: '/company' },
  REVIEW_TRAINING_REQUEST: { Manager: '/approvals', Training: '/approvals' },
};

@Component({
  selector: 'learnova-ai-panel',
  standalone: true,
  imports: [CommonModule, FormsModule],
  template: `
    <button class="ai-fab" *ngIf="!open()" (click)="open.set(true)" title="Ask the AI assistant">
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><path d="M12 2a10 10 0 1 0 10 10"/><path d="M12 6v6l4 2"/></svg>
    </button>

    <div class="ai-panel wide" *ngIf="open()">
      <header>
        <div class="title">
          <span class="dot"></span>
          <div>
            <b>AI Assistant</b>
            <div class="text-xs muted">Scope: {{ role }} · answers come from authorized records</div>
          </div>
        </div>
        <button class="close" title="Clear conversation" *ngIf="messages().length" (click)="clear()" [disabled]="thinking()">⟲</button>
        <button class="close" (click)="open.set(false)">×</button>
      </header>

      <div class="log">
        <div *ngIf="messages().length === 0" class="text-sm muted" style="text-align:center;padding:24px">
          Ask about your scope. Figures come from the deterministic business engine; every answer cites its records.
          <div style="display:flex;flex-direction:column;gap:6px;margin-top:16px">
            <button *ngFor="let p of prompts" class="btn ghost sm" style="font-size:12px;text-align:left"
                    [disabled]="thinking()" (click)="ask(p)">💡 {{ p }}</button>
          </div>
        </div>

        <ng-container *ngFor="let m of messages()">
          <div *ngIf="m.who === 'me'" class="msg me">{{ m.text }}</div>

          <div *ngIf="m.who === 'ai'" class="msg ai">
            <!-- Failure -->
            <ng-container *ngIf="m.error">
              <div style="color:var(--danger)">⚠ {{ m.error }}</div>
              <button class="btn ghost sm" style="margin-top:6px" [disabled]="thinking()" (click)="ask(m.question!)">Retry</button>
            </ng-container>

            <ng-container *ngIf="m.answer as a">
              <div class="chips">
                <span class="badge" *ngIf="a.refused" style="background:#fee2e2;color:var(--danger)">Not authorized</span>
                <span class="badge warning" *ngIf="a.ai?.overall_status === 'PARTIAL'">Partial answer</span>
                <span class="badge warning" *ngIf="a.fallback">Fallback answer · {{ a.fallbackReason }}</span>
                <span class="badge" *ngIf="a.ai && a.ai.metadata.generation_mode === 'DETERMINISTIC_FALLBACK'">Written from the records</span>
                <span class="badge danger" *ngIf="a.ai?.overall_status === 'UNAVAILABLE' || a.ai?.overall_status === 'FAILED'">Information unavailable</span>
              </div>

              <div *ngIf="a.ai?.executive_summary" class="summary">{{ a.ai?.executive_summary }}</div>
              <div style="white-space:pre-wrap">{{ a.text }}</div>

              <ul class="findings" *ngIf="a.ai?.key_findings?.length">
                <li *ngFor="let f of a.ai!.key_findings">
                  <span class="sev" [ngClass]="(f.severity || 'info').toLowerCase()">{{ f.severity || 'INFO' }}</span>
                  {{ f.statement }}
                </li>
              </ul>

              <!-- Suggested actions: never executed automatically -->
              <div *ngIf="a.ai?.recommended_actions?.length" class="actions">
                <div class="text-xs muted" style="margin:8px 0 4px">Suggested actions</div>
                <div class="action" *ngFor="let act of a.ai!.recommended_actions">
                  <div style="flex:1">
                    <b>{{ act.priority }}. {{ act.title }}</b>
                    <div class="text-xs muted">{{ act.explanation }}</div>
                    <div class="text-xs" *ngIf="act.requires_confirmation" style="color:var(--warning)">Requires your confirmation; nothing is sent automatically.</div>
                  </div>
                  <button class="btn ghost sm" *ngIf="routeOf(act)" (click)="open_(act)">Open</button>
                </div>
              </div>

              <div *ngIf="a.ai?.data_limitations?.length" class="limits">
                <div class="text-xs muted" style="margin:8px 0 4px">Limitations</div>
                <div class="text-xs" *ngFor="let l of a.ai!.data_limitations">• {{ l }}</div>
              </div>

              <!-- How this answer was generated -->
              <details *ngIf="a.ai as ai" class="more">
                <summary>How this answer was generated</summary>
                <div class="flow">
                  <div class="step done">
                    <span class="ico">◆</span>
                    <div><b>Understanding your request</b>
                      <div class="text-xs muted">Master Agent · plan {{ ai.metadata.latency.planning_ms | number:'1.0-0' }} ms
                        · {{ ai.execution_mode || 'no specialist needed' }}</div>
                      <div class="text-xs muted" *ngIf="ai.routing_corrections.length">Routing corrected: {{ ai.routing_corrections.join(', ') }}</div>
                    </div>
                  </div>
                  <div class="step" *ngFor="let r of ai.agent_runs" [class.done]="r.status === 'SUCCESS'" [class.warn]="r.status !== 'SUCCESS'">
                    <span class="ico">{{ r.status === 'SUCCESS' ? '✓' : '!' }}</span>
                    <div><b>{{ label(r.agent) }}</b>
                      <span class="badge" style="margin-left:6px">{{ r.status }}</span>
                      <div class="text-xs muted">{{ r.agent }} · {{ r.duration_ms | number:'1.0-0' }} ms
                        <span *ngIf="r.depends_on.length"> · after {{ r.depends_on.join(', ') }}</span>
                        · {{ r.evidence_count }} record(s)</div>
                      <div class="text-xs muted" *ngIf="r.tools.length">Tools: <span *ngFor="let t of r.tools; let last = last">{{ t.name }}{{ t.succeeded ? '' : ' (failed)' }}{{ last ? '' : ', ' }}</span></div>
                    </div>
                  </div>
                  <div class="step done">
                    <span class="ico">✓</span>
                    <div><b>Checking the answer</b>
                      <div class="text-xs muted">Validation {{ ai.metadata.validation.outcome }} · {{ ai.metadata.generation_mode }}
                        · {{ ai.metadata.llm_calls }} model call(s) · {{ ai.metadata.tool_calls }} tool call(s)
                        · {{ ai.metadata.latency.total_ms | number:'1.0-0' }} ms total</div>
                    </div>
                  </div>
                </div>
              </details>

              <!-- Sources and evidence -->
              <details *ngIf="a.ai?.evidence?.length" class="more">
                <summary>Sources and evidence ({{ a.ai!.evidence.length }})</summary>
                <div class="text-xs muted" style="margin:4px 0">Reference date {{ a.ai!.reference_date }} · {{ a.ai!.metadata.evidence_mode }} data</div>
                <div *ngFor="let g of grouped(a.ai!.evidence)" class="src">
                  <b class="mono">{{ g.file }}</b> <span class="text-xs muted">{{ g.type }}</span>
                  <div class="text-xs mono">{{ g.records.join(' · ') }}</div>
                </div>
              </details>

              <div *ngIf="!a.ai && a.sources.length" class="sources">
                <b style="font-weight:600">Sources used:</b> {{ a.sources.join(' · ') }}
              </div>

              <div *ngIf="a.ai?.suggested_questions?.length" style="margin-top:8px;display:flex;flex-wrap:wrap;gap:4px">
                <button *ngFor="let q of a.ai!.suggested_questions" class="btn ghost sm" style="font-size:11px"
                        [disabled]="thinking()" (click)="ask(q)">{{ q }}</button>
              </div>
            </ng-container>
          </div>
        </ng-container>

        <div *ngIf="thinking()" class="msg ai">
          <span class="muted">Understanding your request and asking the specialists</span>
          <span class="dot-pulse"></span>
        </div>
      </div>

      <footer>
        <input [(ngModel)]="q" placeholder="Ask about your scope…" maxlength="2000"
               [disabled]="thinking()" (keyup.enter)="send()" />
        <button class="btn" [disabled]="thinking() || !q.trim()" (click)="send()">Send</button>
      </footer>
    </div>
  `,
  styles: [`
    .ai-panel.wide { width: 480px; max-height: 82vh; }
    .dot-pulse { display:inline-block; width:4px; height:4px; border-radius:50%; background:var(--text-muted); margin-left:4px; animation: pulse 1.2s infinite; }
    @keyframes pulse { 0%,100% { opacity:.3; transform:scale(1); } 50% { opacity:1; transform:scale(1.3); } }
    .chips { display:flex; flex-wrap:wrap; gap:4px; margin-bottom:6px; }
    .chips:empty { display:none; }
    .summary { font-weight:600; margin-bottom:6px; }
    .findings { margin:8px 0 0; padding-left:0; list-style:none; display:flex; flex-direction:column; gap:4px; }
    .findings li { font-size:12px; }
    .sev { font-size:10px; font-weight:600; padding:1px 5px; border-radius:4px; background:var(--surface); margin-right:4px; }
    .sev.critical, .sev.high { background:#fee2e2; color:var(--danger); }
    .sev.medium { background:#fef3c7; color:var(--warning); }
    .action { display:flex; gap:8px; align-items:center; padding:8px; border:1px solid var(--border); border-radius:8px; margin-bottom:4px; background:var(--surface); }
    .more { margin-top:8px; font-size:12px; }
    .more summary { cursor:pointer; color:var(--brand); font-weight:500; }
    .flow { display:flex; flex-direction:column; gap:6px; margin-top:6px; }
    .step { display:flex; gap:8px; padding:6px 8px; border-radius:8px; background:var(--surface); border:1px solid var(--border); }
    .step .ico { width:18px; text-align:center; color:var(--text-muted); }
    .step.done .ico { color:var(--success); }
    .step.warn .ico { color:var(--warning); }
    .src { padding:4px 0; border-bottom:1px solid var(--border); }
  `]
})
export class AiPanelComponent {
  role = localStorage.getItem('learnova.role') ?? 'Employee';
  prompts = PROMPTS[this.role] ?? [];
  open = signal(false);
  q = '';
  messages = signal<Message[]>([]);
  thinking = signal(false);

  constructor(private api: ApiService, private router: Router) {}

  send() {
    const question = this.q.trim();
    if (!question || this.thinking()) return;
    this.q = '';
    this.ask(question);
  }

  ask(question: string) {
    if (this.thinking()) return;
    this.messages.update(m => [...m, { who: 'me', text: question }]);
    this.thinking.set(true);
    this.api.chat(question).subscribe({
      next: answer => {
        this.messages.update(m => [...m, { who: 'ai', text: answer.text, answer }]);
        this.thinking.set(false);
      },
      error: err => {
        this.messages.update(m => [...m, { who: 'ai', text: '', error: errorMessage(err), question }]);
        this.thinking.set(false);
      },
    });
  }

  clear() {
    if (!this.thinking()) this.messages.set([]);
  }

  label(agent: string): string {
    return AGENT_LABELS[agent] ?? agent;
  }

  routeOf(action: AiAction): string | null {
    return ACTION_ROUTES[action.action_type]?.[this.role] ?? null;
  }

  /** Opens the screen where a person can act. A change still needs their explicit action there. */
  open_(action: AiAction) {
    const route = this.routeOf(action);
    if (!route) return;
    if (action.requires_confirmation &&
        !confirm(`"${action.title}" changes business records. Open the screen where you can review it? Nothing is sent automatically.`)) {
      return;
    }
    this.router.navigateByUrl(route);
  }

  /** Evidence grouped by source file, each record once. */
  grouped(evidence: AiEvidence[]) {
    const groups = new Map<string, { file: string; type: string; records: string[] }>();
    for (const e of evidence) {
      const g = groups.get(e.source_file) ?? { file: e.source_file, type: e.evidence_type, records: [] };
      const ref = e.source_row ? `row ${e.source_row}` : e.record_id;
      if (!g.records.includes(ref)) g.records.push(ref);
      groups.set(e.source_file, g);
    }
    return [...groups.values()];
  }
}
