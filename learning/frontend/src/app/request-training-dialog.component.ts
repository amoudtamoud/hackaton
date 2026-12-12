import { Component, EventEmitter, HostListener, OnInit, Output, computed, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { errorMessage } from './api.service';
import { Course } from './api.models';
import { TrainingRequestService } from './training-request.service';

/** Popup to choose one training and request it. Nothing is sent before "Send Request". */
@Component({
  selector: 'app-request-training-dialog',
  standalone: true,
  imports: [CommonModule, FormsModule],
  template: `
    <div class="dialog-backdrop" (click)="close()">
      <div class="dialog wide" role="dialog" aria-modal="true" aria-labelledby="request-title" (click)="$event.stopPropagation()">
        <h3 id="request-title">Request Training</h3>
        <div class="text-sm muted">Choose one training. Your manager reviews the request first, then the Training Manager.</div>
        <div class="row" style="margin-top:12px">
          <input placeholder="Search by name, category or provider…" aria-label="Search trainings" [(ngModel)]="query" />
          <span class="text-xs muted" style="white-space:nowrap">{{ filtered().length }} of {{ trainings().length }} trainings</span>
        </div>

        <div class="choices">
          <div *ngIf="loading()" class="text-sm muted" style="padding:14px">Loading the trainings…</div>
          <div *ngIf="!loading() && !filtered().length" class="text-sm muted" style="padding:14px">No training matches.</div>
          <table class="tbl" *ngIf="filtered().length">
            <thead><tr><th></th><th>Training</th><th>Description</th><th>Date</th><th>Duration</th></tr></thead>
            <tbody>
              <tr *ngFor="let t of filtered(); trackBy: byId" (click)="selected.set(t)" [class.chosen]="selected() === t">
                <td><input type="radio" name="training" [checked]="selected() === t" (change)="selected.set(t)" [attr.aria-label]="t.title" /></td>
                <td><div style="font-weight:500">{{ t.title }}</div>
                  <div class="text-xs muted">{{ t.category || 'No category' }} · {{ t.provider || 'Unknown provider' }}</div></td>
                <td>{{ t.description || '—' }}</td>
                <td class="mono">{{ t.start_date || '—' }}</td>
                <td class="mono" style="white-space:nowrap">{{ t.duration_hours ? (t.duration_hours | number:'1.0-2') + ' h' : '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="text-xs muted" style="margin-top:6px">— : not provided in the training catalogue.</div>

        <div class="field">
          <label for="request-reason">Why do you need it? (optional)</label>
          <textarea id="request-reason" [(ngModel)]="reason" maxlength="1000"></textarea>
        </div>
        <div class="notice err" style="margin:10px 0 0" *ngIf="error()">{{ error() }}</div>
        <div class="actions">
          <span class="text-sm" style="margin-right:auto" *ngIf="selected() as t">Selected: <b>{{ t.title }}</b></span>
          <button class="btn ghost" (click)="close()" [disabled]="busy()">Cancel</button>
          <button class="btn" (click)="send()" [disabled]="busy() || !selected()">{{ busy() ? 'Sending…' : 'Send Request' }}</button>
        </div>
      </div>
    </div>
  `
})
export class RequestTrainingDialogComponent implements OnInit {
  @Output() closed = new EventEmitter<void>();
  /** Emits the confirmation to show once the request was created. */
  @Output() sent = new EventEmitter<string>();

  trainings = signal<Course[]>([]);
  selected = signal<Course | null>(null);
  loading = signal(true);
  busy = signal(false);
  error = signal('');
  reason = '';
  private search = signal('');

  get query() { return this.search(); }
  set query(v: string) { this.search.set(v); }

  filtered = computed(() => {
    const q = this.search().toLowerCase().trim();
    return q ? this.trainings().filter(t =>
      `${t.title} ${t.category ?? ''} ${t.provider ?? ''}`.toLowerCase().includes(q)) : this.trainings();
  });

  constructor(private requests: TrainingRequestService) {}

  ngOnInit() {
    this.requests.trainings().subscribe({
      next: t => { this.trainings.set(t); this.loading.set(false); },
      error: e => { this.error.set(errorMessage(e)); this.loading.set(false); },
    });
  }

  byId(_: number, t: Course) { return t.course_id; }

  @HostListener('document:keydown.escape')
  close() { if (!this.busy()) this.closed.emit(); }

  send() {
    const training = this.selected();
    if (!training || this.busy()) return;
    this.busy.set(true);
    this.error.set('');
    this.requests.send(training.course_id, this.reason).subscribe({
      next: r => this.sent.emit(`Your request for "${training.title}" was sent. Status: ${r.status}.`),
      error: e => {
        this.busy.set(false);
        this.error.set(e?.status === 409 ? 'You already have an open request for this training.' : errorMessage(e));
      },
    });
  }
}
