/** Types of the Spring Boot responses the UI reads. Field names follow the JSON exactly. */

export type Role = 'Employee' | 'Manager' | 'Training' | 'Finance';
export type JavaStatus = 'Compliant' | 'AtRisk' | 'NonCompliant' | 'NotApplicable' | 'Unresolved';
export type AgentStatus = 'COMPLIANT' | 'AT_RISK' | 'NON_COMPLIANT' | 'NOT_APPLICABLE' | 'UNRESOLVED';

export interface SessionInfo { token: string; role: Role; email: string; code: string; }

export interface Rate { numerator: number; denominator: number; value: number | null; }

export interface Source { file: string; row: number | null; recordId: string; type: string; }

/** /api/agent/compliance/obligations items. */
export interface ObligationItem {
  obligationId: string; employeeId: string; employeeName: string;
  kind: 'TRAINING' | 'CERTIFICATION'; title: string; mandatory: boolean; status: AgentStatus;
  dueDate: string | null; daysRemaining: number | null; completedOn: string | null;
  durationHours: number | null; renewalPending: boolean; missingInformation: string[];
  source: Source;
}

export interface AgentSummary {
  scope: string; referenceDate: string; activeHeadcount: number; compliant: number; atRisk: number;
  nonCompliant: number; unresolved: number; notApplicable: number;
  complianceRate: number | null; numerator: number; denominator: number;
}

/** /api/compliance/team */
export interface TeamMember {
  personId: number; email: string; code: string; name: string; bu: string; status: JavaStatus; internal: boolean;
  obligations: { courseId: string; due: string | null; training: string | null; compliance: JavaStatus; kind: string }[];
}
export interface TeamResponse {
  items: TeamMember[];
  summary: { activeHeadcount: number; counts: Record<JavaStatus, number>; employeeRate: Rate; obligationRate: Rate };
}

/** /api/kpis */
export interface KpiResponse {
  referenceDate: string;
  coverage: { provider: string; from: string | null; to: string | null; records: number; missingHours: number; withoutDate: number }[];
  filter: { from: string; to: string; bu: string; internal: string | boolean };
  activeEmployees: number; trainingRequests: number; approvedRequests: number;
  implementedTrainings: number; implementationRate: Rate;
  trainingStatus: Record<string, number>;
  totalTrainingHours: { value: number; missing_hours_records: number };
  averageTrainingHours: { value: number | null; observedHours: number; activeEmployees: number };
  distinctCourses: number; individualParticipations: number; repeatedAttempts: number;
  employeesWithoutActivity: number;
  complianceRate: { obligationRate: Rate; employeeRate: Rate };
  obligationStatus: Record<string, number>;
  complianceByBu: Record<string, { obligationRate: Rate; employeeRate: Rate; count: number }>;
}

export interface Course {
  course_id: string; title: string; category: string | null; provider: string | null;
  duration_hours: number | null; cost_eur: number | null; active: boolean; url: string | null;
  description?: string | null;
  /** Not recorded by the catalogue yet. */
  start_date?: string | null;
}

export interface AuditEvent {
  id: number; occurred_at: string; actor: string | null; actor_role: string | null;
  event_type: string; entity: string | null; entity_id: string | null;
}

/** /api/agent/learning/recommendation-context (the parts the dashboard shows). */
export interface LearningContext {
  records: { provider: string; contentId: string; title: string; status: string; completedOn: string | null; observedHours: number | null }[];
  paths: { pathId: string; title: string; completedMandatory: number; totalMandatory: number; progressPercent: number | null }[];
  certifications: { certificationId: string; name: string; mandatory: boolean; state: string; expiresOn: string | null }[];
  access: { provider: string; status: string }[];
}

/** /api/agent/data-quality/overview (the parts the dashboard shows). */
export interface DataQualityOverview {
  synchronization: { synchronizationId: string; added: number; removed: number; modified: number; unchanged: number };
  identities: unknown[]; managerIssues: unknown[];
  missingHours: { provider: string; affectedRecords: number }[];
  diagnostics: { code: string; affectedRecords: number; provider: string | null }[];
  movements: { movementId: string; movementType: string; applied: boolean }[];
}

// --- AI -------------------------------------------------------------------------------------

export interface AiEvidence {
  evidence_id: string; source_file: string; source_row: number | null; record_id: string;
  evidence_type: string; mock_mode: boolean;
}
export interface AiAction {
  title: string; explanation: string; priority: number; supporting_evidence: string[];
  action_type: string; target: string | null; requires_confirmation: boolean;
}
export interface AiAgentRun {
  task_id: string; agent: string; status: string; depends_on: string[]; duration_ms: number;
  tools: { name: string; succeeded: boolean }[]; evidence_count: number;
}
export interface AiResponse {
  request_id: string; answer: string; executive_summary: string | null;
  key_findings: { statement: string; severity: string | null; evidence_references: string[] }[];
  recommended_actions: AiAction[]; evidence_references: string[]; data_limitations: string[];
  suggested_questions: string[]; agents_executed: string[]; execution_mode: string | null;
  overall_status: string; reference_date: string; mock_mode: boolean;
  token_usage: { total: { llm_calls: number; total_tokens: number | null } };
  execution_duration_ms: number;
  metadata: {
    generation_mode: string; fallback_reason: string | null; evidence_mode: string;
    llm_calls: number; tool_calls: number;
    latency: { planning_ms: number; orchestration_ms: number; synthesis_ms: number; total_ms: number };
    validation: { outcome: string; issues: string[] };
  };
  evidence: AiEvidence[]; agent_runs: AiAgentRun[]; routing_corrections: string[];
}
/** /api/ai/chat and /api/ai/explain-kpis */
export interface ChatAnswer {
  text: string; sources: string[]; refused: boolean; engine: string; fallback: boolean;
  fallbackReason: string | null; correlationId: string | null; ai: AiResponse | null;
}

export type RequestStatus = 'Pending Manager Approval' | 'Pending Training Manager Approval' | 'Approved'
  | 'Rejected by Manager' | 'Rejected by Training Manager';

/** One decision; `by` and `comment` are null when the decision was imported. */
export interface RequestDecision {
  role: string; by: string | null; approved: boolean; comment: string | null; decidedAt: string;
}

/** /api/training-requests/mine and /api/approvals. `canDecide`: it waits for the signed-in approver. */
export interface TrainingRequest {
  requestId: string; employeeName: string; trainingName: string; requestedAt: string;
  justification: string | null; status: RequestStatus; canDecide: boolean; decisions: RequestDecision[];
}

/** /api/training-requests/decided: what Finance sees of a final decision. */
export interface DecidedRequest {
  requestId: string; employeeName: string; trainingName: string; outcome: 'Accepted' | 'Rejected';
  status: RequestStatus; decidedBy: string | null; decidedByRole: string; decidedAt: string;
  costEur: number | null;
}

/** /api/notifications: in-app only. */
export interface AppNotification {
  id: number; kind: string; title: string; body: string | null; created_at: string; read_at: string | null;
}

/** /api/integrity: suspicious activity review (Training only). */
export type IntegrityRule = 'BURST' | 'TOO_FAST' | 'NO_ACTIVITY' | 'DAY_OVERLOAD';
export type FlagStatus = 'OPEN' | 'IN_REVIEW' | 'CONFIRMED' | 'DISMISSED';
export type RiskLevel = 'LOW' | 'MEDIUM' | 'HIGH';

export interface IntegrityThresholds { burstMinCompletions: number; tooFastRatio: number; dayOverloadHours: number; }
export interface IntegrityPerson {
  id: number; employeeId: string; name: string; businessUnit: string | null; jobTitle: string | null; active: boolean;
}
export interface IntegrityActivity {
  activityKey: string; source: string; courseId: string; title: string; startedOn: string | null;
  completedOn: string; observedHours: number | null; durationHours: number | null;
}
export interface IntegrityFlag {
  id: number; rule: IntegrityRule; date: string | null; summary: string;
  evidence: Record<string, any> & { activities?: IntegrityActivity[] };
  status: FlagStatus; stillDetected: boolean; decidedBy: string | null; decidedAt: string | null;
  decisionComment: string | null;
}
export interface IntegrityTriage {
  engine: 'AI' | 'FALLBACK'; fallbackReason: string | null; riskLevel: RiskLevel | null; summary: string;
  benignExplanations: string[]; reviewerQuestions: string[]; model: string | null;
  createdBy: string; createdAt: string; outdated: boolean;
}
export interface IntegrityCaseSummary {
  person: IntegrityPerson; status: FlagStatus; flags: number; undecided: number; rules: IntegrityRule[];
  latestDate: string | null; riskLevel: RiskLevel | null; triageEngine: 'AI' | 'FALLBACK' | null; triageOutdated: boolean;
}
export interface IntegrityCase {
  person: IntegrityPerson; status: FlagStatus; flags: IntegrityFlag[]; triage: IntegrityTriage | null;
  /** The reviewer's own activity: readable, but another Training user must decide. */
  ownCase: boolean;
}
export interface IntegrityCoverage {
  completions: number; checkedForHours: number; missingHours: number; checkedForDuration: number; missingDuration: number;
}
export interface IntegrityScanResult {
  scannedAt: string; detected: number; added: number; stillDetected: number; noLongerDetected: number;
  byRule: Record<IntegrityRule, number>; coverage: IntegrityCoverage; thresholds: IntegrityThresholds;
}
export interface IntegrityOverview {
  thresholds: IntegrityThresholds;
  lastScan: { scannedAt: string; scannedBy: string; result: IntegrityScanResult } | null;
  cases: IntegrityCaseSummary[];
}

/** /api/finance/summary: training spend of the reference year, computed by Java. */
export interface FinanceAmount { amount: number; requests: number; }
export interface FinanceSplit { name: string; committed: FinanceAmount; pending: FinanceAmount; rejected: FinanceAmount; }
export interface FinanceSummary {
  year: number; currency: string; referenceDate: string;
  budget: { amount: number; updatedBy: string; updatedAt: string } | null;
  committed: FinanceAmount; pendingManager: FinanceAmount; pendingTraining: FinanceAmount; pending: FinanceAmount;
  rejected: FinanceAmount; total: FinanceAmount; freeRequests: number; excludedRequests: number;
  remaining: number | null; projected: number; projectedRemaining: number | null;
  usedPercent: number | null; projectedPercent: number | null;
  byBusinessUnit: FinanceSplit[]; byCategory: FinanceSplit[];
}
