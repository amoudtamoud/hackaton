import { Component, OnInit, computed, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ApiService, errorMessage } from '../api.service';
import { Course } from '../api.models';

@Component({
  standalone: true,
  imports: [CommonModule, FormsModule],
  template: `
    <div class="section-header">
      <div>
        <h1>Catalogue</h1>
        <p *ngIf="error()" style="color:var(--danger)">⚠ {{ error() }}</p>
        <p>{{ all().length }} courses across {{ providers().length }} providers. Deactivated courses stay for history; mandatory obligations keep their target dates.</p>
      </div>
    </div>

    <div class="card">
      <div class="row" style="margin-bottom:12px">
        <input [(ngModel)]="q" (ngModelChange)="filter()" placeholder="Search courses…" style="max-width:280px"/>
        <select [(ngModel)]="provider" (ngModelChange)="filter()" style="max-width:180px">
          <option value="">All providers</option>
          <option *ngFor="let p of providers()" [value]="p">{{ p }}</option>
        </select>
        <select [(ngModel)]="category" (ngModelChange)="filter()" style="max-width:180px">
          <option value="">All categories</option>
          <option *ngFor="let c of categories()" [value]="c">{{ c }}</option>
        </select>
        <label class="row" style="margin:0;font-size:12px">
          <input type="checkbox" style="width:auto;margin:0 6px 0 0" [(ngModel)]="showInactive" (ngModelChange)="filter()"/>
          Show inactive
        </label>
        <div class="spacer"></div>

      </div>

      <div class="grid grid-3">
        <div *ngFor="let c of shown()" style="padding:16px;border:1px solid var(--border);border-radius:10px;background:var(--surface);transition:box-shadow .12s;cursor:pointer"
             onmouseover="this.style.boxShadow='var(--shadow)'" onmouseout="this.style.boxShadow='none'">
          <div class="row" style="margin-bottom:10px">
            <span class="badge brand">{{ c.category || 'Uncategorized' }}</span>
            <div class="spacer"></div>
            <span class="badge" *ngIf="!c.active" style="background:var(--surface-2);color:var(--text-muted)">Inactive</span>
          </div>
          <div style="font-weight:600;margin-bottom:6px">{{ c.title }}</div>
          <div class="text-xs muted" style="margin-bottom:10px">{{ c.provider }} · {{ c.course_id }}</div>
          <div class="row text-sm">
            <span><b>{{ c.duration_hours === null ? 'N/A' : (c.duration_hours | number:'1.0-2') + 'h' }}</b> <span class="muted">duration</span></span>
            <div class="spacer"></div>
            <span *ngIf="c.cost_eur !== null && c.cost_eur > 0" style="font-weight:600">€{{ c.cost_eur }}</span>
            <span *ngIf="c.cost_eur === 0" class="badge success">Free</span>
            <span *ngIf="c.cost_eur === null" class="text-xs muted">Cost unknown</span>
          </div>
        </div>
      </div>
    </div>
  `
})
export class CatalogueComponent implements OnInit {
  q = ''; provider = ''; category = ''; showInactive = false;
  all = signal<Course[]>([]);
  shown = signal<Course[]>([]);
  error = signal('');
  providers = computed(() => [...new Set(this.all().map(c => c.provider).filter(Boolean) as string[])].sort());
  categories = computed(() => [...new Set(this.all().map(c => c.category).filter(Boolean) as string[])].sort());

  constructor(private api: ApiService) {}

  ngOnInit() {
    this.api.catalogue().subscribe({
      next: courses => { this.all.set(courses); this.filter(); },
      error: e => this.error.set(errorMessage(e)),
    });
  }

  filter() {
    const s = this.q.toLowerCase().trim();
    this.shown.set(this.all().filter(c =>
      (this.showInactive || c.active) &&
      (!this.provider || c.provider === this.provider) &&
      (!this.category || c.category === this.category) &&
      (!s || c.title.toLowerCase().includes(s) || c.course_id.toLowerCase().includes(s))
    ));
  }
}
