import { Component, Input, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { Observable } from 'rxjs';
import { errorMessage } from './api.service';
import { ChatAnswer } from './api.models';

/**
 * "Explain with AI" for a dashboard: the assistant reads the same authorized data, for the same
 * filters and reference date, through Spring Boot. Shown only after a real answer arrives.
 */
@Component({
  selector: 'learnova-ai-insight',
  standalone: true,
  imports: [CommonModule],
  template: `
    <button class="btn" [disabled]="busy()" (click)="run()">
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/></svg>
      {{ busy() ? 'Explaining…' : 'Explain with AI' }}
    </button>
    <div class="card insight" *ngIf="error() || answer()">
      <div *ngIf="error()" style="color:var(--danger)">⚠ {{ error() }}</div>
      <ng-container *ngIf="answer() as a">
        <div class="row" style="margin-bottom:6px">
          <h3 style="margin:0">AI insight</h3>
          <div class="spacer"></div>
          <span class="badge warning" *ngIf="a.fallback">Fallback answer</span>
          <span class="badge warning" *ngIf="a.ai?.overall_status === 'PARTIAL'">Partial</span>
          <span class="badge" *ngIf="a.refused">Not authorized</span>
        </div>
        <div *ngIf="a.ai?.executive_summary" style="font-weight:600;margin-bottom:6px">{{ a.ai?.executive_summary }}</div>
        <div style="white-space:pre-wrap" class="text-sm">{{ a.text }}</div>
        <div *ngIf="a.ai?.key_findings?.length" style="margin-top:8px">
          <div class="text-xs muted">Important findings</div>
          <div class="text-sm" *ngFor="let f of a.ai!.key_findings">• {{ f.statement }}</div>
        </div>
        <div *ngIf="a.ai?.recommended_actions?.length" style="margin-top:8px">
          <div class="text-xs muted">Recommended actions (suggestions only)</div>
          <div class="text-sm" *ngFor="let r of a.ai!.recommended_actions">{{ r.priority }}. <b>{{ r.title }}</b> — {{ r.explanation }}</div>
        </div>
        <div *ngIf="a.ai?.data_limitations?.length" style="margin-top:8px">
          <div class="text-xs muted">Data limitations</div>
          <div class="text-xs" *ngFor="let l of a.ai!.data_limitations">• {{ l }}</div>
        </div>
        <div class="text-xs muted" style="margin-top:8px" *ngIf="a.ai as ai">
          {{ ai.evidence.length }} source record(s) · agents: {{ ai.agents_executed.join(', ') || 'none' }}
          · reference date {{ ai.reference_date }}
        </div>
      </ng-container>
    </div>
  `,
  styles: [`.insight { margin-top: 12px; }`]
})
export class AiInsightComponent {
  /** The request to make; called only when the user asks. */
  @Input({ required: true }) ask!: () => Observable<ChatAnswer>;
  busy = signal(false);
  answer = signal<ChatAnswer | null>(null);
  error = signal('');

  run() {
    this.busy.set(true);
    this.error.set('');
    this.ask().subscribe({
      next: a => { this.answer.set(a); this.busy.set(false); },
      error: e => { this.error.set(errorMessage(e)); this.busy.set(false); },
    });
  }
}
