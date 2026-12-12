import { Injectable, computed, signal } from '@angular/core';
import { HttpClient, HttpParams } from '@angular/common/http';
import { Observable, tap, timeout } from 'rxjs';
import { API } from './api.service';
import { Course, DecidedRequest, RequestStatus, TrainingRequest } from './api.models';

const TIMEOUT_MS = 30_000;

/**
 * Training requests for every role, on Spring Boot: an employee's own requests, the approvals of
 * the Manager and of the Training Manager, and the final decisions for Finance. Java derives each
 * status from the decisions and authorizes each call; nothing is decided in the browser.
 */
@Injectable({ providedIn: 'root' })
export class TrainingRequestService {
  /** The signed-in approver's requests, shared by the Approvals page and the menu counter. */
  readonly approvals = signal<TrainingRequest[]>([]);
  readonly waiting = computed(() => this.approvals().filter(r => r.canDecide).length);

  constructor(private http: HttpClient) {}

  // Employee
  trainings(): Observable<Course[]> {
    return this.http.get<Course[]>(`${API}/catalogue`, { params: new HttpParams().set('active', true) })
      .pipe(timeout(TIMEOUT_MS));
  }

  send(courseId: string, justification: string): Observable<{ requestId: string; status: RequestStatus }> {
    return this.http.post<{ requestId: string; status: RequestStatus }>(`${API}/training-requests`,
      { courseId, justification }).pipe(timeout(TIMEOUT_MS));
  }

  mine(): Observable<TrainingRequest[]> {
    return this.http.get<TrainingRequest[]>(`${API}/training-requests/mine`).pipe(timeout(TIMEOUT_MS));
  }

  // Manager and Training Manager
  loadApprovals(): Observable<TrainingRequest[]> {
    return this.http.get<TrainingRequest[]>(`${API}/approvals`)
      .pipe(timeout(TIMEOUT_MS), tap(r => this.approvals.set(r)));
  }

  decide(requestId: string, approve: boolean, comment: string): Observable<{ status: RequestStatus }> {
    return this.http.post<{ status: RequestStatus }>(`${API}/approvals/decide`,
      { requestId, approve, reason: comment }).pipe(timeout(TIMEOUT_MS));
  }

  // Finance
  decided(): Observable<DecidedRequest[]> {
    return this.http.get<DecidedRequest[]>(`${API}/training-requests/decided`).pipe(timeout(TIMEOUT_MS));
  }
}

/** Badge colour of a status. */
export function statusClass(status: string): 'success' | 'danger' | 'warning' {
  if (status === 'Approved' || status === 'Accepted') return 'success';
  return status.startsWith('Rejected') ? 'danger' : 'warning';
}
