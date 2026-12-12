import { Injectable } from '@angular/core';
import { HttpClient, HttpParams } from '@angular/common/http';
import { Observable, map, tap, timeout } from 'rxjs';
import {
  AgentSummary, AppNotification, AuditEvent, ChatAnswer, Course, DataQualityOverview, FinanceSummary, FlagStatus,
  IntegrityCase, IntegrityOverview, IntegrityScanResult, IntegrityThresholds, KpiResponse,
  LearningContext, ObligationItem, Role, SessionInfo, TeamResponse,
} from './api.models';

/**
 * The only way the UI reaches data: Spring Boot, through the development proxy or nginx.
 * Every call carries the session token (auth.interceptor); Java authorizes each one.
 */
export const API = '/api';
/** The assistant may plan, call several specialists and write an answer: allow up to 90 s. */
export const AI_TIMEOUT_MS = 90_000;
const READ_TIMEOUT_MS = 30_000;

@Injectable({ providedIn: 'root' })
export class ApiService {
  constructor(private http: HttpClient) {}

  // --- Session --------------------------------------------------------------------------------

  login(email: string, role: Role): Observable<SessionInfo> {
    return this.http.post<SessionInfo>(`${API}/session`, { email, role }).pipe(
      tap(s => {
        localStorage.setItem('learnova.token', s.token);
        localStorage.setItem('learnova.role', s.role);
        localStorage.setItem('learnova.email', s.email);
      }));
  }

  me(): Observable<{ email: string; role: Role; personCode: string }> {
    return this.http.get<{ email: string; role: Role; personCode: string }>(`${API}/session/me`);
  }

  static logout(): void {
    localStorage.removeItem('learnova.token');
    localStorage.removeItem('learnova.role');
    localStorage.removeItem('learnova.email');
    window.location.assign('/');
  }

  // --- Compliance and KPIs --------------------------------------------------------------------

  team(): Observable<TeamResponse> {
    return this.http.get<TeamResponse>(`${API}/compliance/team`).pipe(timeout(READ_TIMEOUT_MS));
  }

  kpis(filter: { bu?: string; internal?: boolean | null; from?: string; to?: string } = {}): Observable<KpiResponse> {
    let params = new HttpParams();
    if (filter.bu) params = params.set('bu', filter.bu);
    if (filter.internal !== undefined && filter.internal !== null) params = params.set('internal', String(filter.internal));
    if (filter.from) params = params.set('from', filter.from);
    if (filter.to) params = params.set('to', filter.to);
    return this.http.get<KpiResponse>(`${API}/kpis`, { params }).pipe(timeout(READ_TIMEOUT_MS));
  }

  /** Read-only agent API: the same scoped calculation the assistant uses. */
  myObligations(): Observable<ObligationItem[]> {
    return this.http.get<{ items: ObligationItem[] }>(`${API}/agent/compliance/obligations`,
      { params: { scope: 'PERSONAL' } }).pipe(timeout(READ_TIMEOUT_MS), map(r => r.items));
  }

  myStatus(): Observable<AgentSummary> {
    return this.http.get<AgentSummary>(`${API}/agent/compliance/status`, { params: { scope: 'PERSONAL' } })
      .pipe(timeout(READ_TIMEOUT_MS));
  }

  myLearning(): Observable<LearningContext> {
    return this.http.get<LearningContext>(`${API}/agent/learning/recommendation-context`,
      { params: { scope: 'PERSONAL' } }).pipe(timeout(READ_TIMEOUT_MS));
  }

  dataQuality(): Observable<DataQualityOverview> {
    return this.http.get<DataQualityOverview>(`${API}/agent/data-quality/overview`,
      { params: { scope: 'COMPANY' } }).pipe(timeout(READ_TIMEOUT_MS));
  }

  // --- Other screens --------------------------------------------------------------------------

  catalogue(): Observable<Course[]> {
    return this.http.get<Course[]>(`${API}/catalogue`).pipe(timeout(READ_TIMEOUT_MS));
  }

  audit(): Observable<AuditEvent[]> {
    return this.http.get<AuditEvent[]>(`${API}/audit`).pipe(timeout(READ_TIMEOUT_MS));
  }

  // --- Actions: each one changes data, so the screens ask for confirmation first ----------------

  /** A training for one person: Manager for active direct reports, Training for anyone. */
  assign(body: { email: string; courseId: string; mandatory: boolean; targetDate: string | null }): Observable<string> {
    return this.http.post(`${API}/assignments`, body, { responseType: 'text' }).pipe(timeout(READ_TIMEOUT_MS));
  }

  /** In-app reminders to the Manager's own active direct reports. */
  remind(emails: string[]): Observable<{ sent: number }> {
    return this.http.post<{ sent: number }>(`${API}/reminders`, { emails }).pipe(timeout(READ_TIMEOUT_MS));
  }

  notifications(): Observable<AppNotification[]> {
    return this.http.get<AppNotification[]>(`${API}/notifications`).pipe(timeout(READ_TIMEOUT_MS));
  }

  markRead(id: number): Observable<number> {
    return this.http.post<number>(`${API}/notifications/${id}/read`, {}).pipe(timeout(READ_TIMEOUT_MS));
  }

  initialize(): Observable<Record<string, unknown>> {
    return this.http.post<Record<string, unknown>>(`${API}/admin/initialize`, {}).pipe(timeout(900_000));
  }

  restore(): Observable<Record<string, unknown>> {
    return this.http.post<Record<string, unknown>>(`${API}/admin/restore`, {}).pipe(timeout(900_000));
  }

  ifcamSync(): Observable<{ counts: Record<string, number>; exceptions: number }> {
    return this.http.post<{ counts: Record<string, number>; exceptions: number }>(`${API}/ifcam/sync`, {})
      .pipe(timeout(300_000));
  }

  // --- Finance --------------------------------------------------------------------------------

  financeSummary(): Observable<FinanceSummary> {
    return this.http.get<FinanceSummary>(`${API}/finance/summary`).pipe(timeout(READ_TIMEOUT_MS));
  }

  /** Audited; Finance only. */
  setFinanceBudget(amount: number): Observable<FinanceSummary> {
    return this.http.put<FinanceSummary>(`${API}/finance/budget`, { amount }).pipe(timeout(READ_TIMEOUT_MS));
  }

  // --- Activity review (Training only) ----------------------------------------------------------

  integrityOverview(): Observable<IntegrityOverview> {
    return this.http.get<IntegrityOverview>(`${API}/integrity/overview`).pipe(timeout(READ_TIMEOUT_MS));
  }

  integrityCase(employeeId: string): Observable<IntegrityCase> {
    return this.http.get<IntegrityCase>(`${API}/integrity/cases/${encodeURIComponent(employeeId)}`)
      .pipe(timeout(READ_TIMEOUT_MS));
  }

  integrityScan(): Observable<IntegrityScanResult> {
    return this.http.post<IntegrityScanResult>(`${API}/integrity/scan`, {}).pipe(timeout(300_000));
  }

  /** The AI suggests a review priority; it may take up to the assistant's time limit. */
  integrityTriage(employeeId: string): Observable<IntegrityCase> {
    return this.http.post<IntegrityCase>(`${API}/integrity/cases/${encodeURIComponent(employeeId)}/triage`, {})
      .pipe(timeout(AI_TIMEOUT_MS));
  }

  integrityDecide(employeeId: string, body: { flagIds: number[]; status: FlagStatus; comment: string }): Observable<IntegrityCase> {
    return this.http.post<IntegrityCase>(`${API}/integrity/cases/${encodeURIComponent(employeeId)}/decision`, body)
      .pipe(timeout(READ_TIMEOUT_MS));
  }

  integrityThresholds(t: IntegrityThresholds): Observable<IntegrityThresholds> {
    return this.http.put<IntegrityThresholds>(`${API}/integrity/thresholds`, t).pipe(timeout(READ_TIMEOUT_MS));
  }

  // --- AI -------------------------------------------------------------------------------------

  chat(question: string): Observable<ChatAnswer> {
    return this.http.post<ChatAnswer>(`${API}/ai/chat`, { prompt: question }).pipe(timeout(AI_TIMEOUT_MS));
  }

  explainKpis(filter: { bu?: string; internal?: boolean | null; from?: string; to?: string }): Observable<ChatAnswer> {
    return this.http.post<ChatAnswer>(`${API}/ai/explain-kpis`, filter).pipe(timeout(AI_TIMEOUT_MS));
  }
}

/** A readable message for a failed request; never a stack trace or response body. */
export function errorMessage(err: any): string {
  if (err?.name === 'TimeoutError') return 'The request took too long. Please try again.';
  switch (err?.status) {
    case 0: return 'The server cannot be reached. Check that the backend is running.';
    case 401: return 'Your session has expired. Please sign in again.';
    case 403: return 'You are not authorized to see this information.';
    case 400: return 'The request was not accepted. Check the values and try again.';
    case 404: return 'This information is not available yet.';
    case 409: return 'This is already in progress, or it is not your step.';
    default: return err?.status >= 500 ? 'The server could not answer. Please try again.' : 'The request failed.';
  }
}

/** Percentage of a rate, or N/A for an empty denominator. */
export function pct(rate: { value: number | null } | null | undefined, fraction = true): string {
  if (!rate || rate.value === null || rate.value === undefined) return 'N/A';
  return (fraction ? rate.value * 100 : rate.value).toFixed(2) + '%';
}
