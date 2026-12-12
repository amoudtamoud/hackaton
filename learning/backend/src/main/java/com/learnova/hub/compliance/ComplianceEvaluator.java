package com.learnova.hub.compliance;

import com.learnova.hub.config.ReferenceDateProvider;
import com.learnova.hub.parameter.ParameterService;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.sql.Date;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import java.util.Objects;

/**
 * Pure compliance evaluator (§5.7). Returns:
 * <ul>
 *   <li>TrainingStatus — Completed / NotCompleted / InProgress / NotStarted</li>
 *   <li>ComplianceStatus — Compliant / AtRisk / NonCompliant</li>
 * </ul>
 * Inputs: obligation + all learning activity for that (person, course) up to the ref date.
 */
@Service
public class ComplianceEvaluator {

  private final ReferenceDateProvider refs;
  private final ParameterService params;
  private final JdbcTemplate jdbc;

  public ComplianceEvaluator(ReferenceDateProvider refs, ParameterService params, JdbcTemplate jdbc) {
    this.refs = refs; this.params = params; this.jdbc = jdbc;
  }

  public record ActivityRecord(LocalDate completedOn, Double progress, Double hours) {}

  /** §5.7 Status priority. completed evidence wins; then overdue; then in-progress; else not started. */
  public TrainingStatus trainingStatus(List<ActivityRecord> activities, LocalDate due) {
    LocalDate ref = refs.referenceDate();
    boolean completed = activities.stream()
        .anyMatch(a -> a.completedOn() != null && !a.completedOn().isAfter(ref));
    if (completed) return TrainingStatus.Completed;
    boolean overdue = due != null && due.isBefore(ref);
    if (overdue) return TrainingStatus.NotCompleted;
    boolean anyProgress = activities.stream()
        .anyMatch(a -> a.progress() != null && a.progress() > 0);
    return anyProgress ? TrainingStatus.InProgress : TrainingStatus.NotStarted;
  }

  /** §5.7: completed → Compliant; ref > due → NC; ref ≥ due−window → AtRisk; else Compliant. */
  public ComplianceStatus obligationCompliance(TrainingStatus ts, LocalDate due, Double durationHours) {
    LocalDate ref = refs.referenceDate();
    if (ts == TrainingStatus.Completed) return ComplianceStatus.Compliant;
    if (due == null) return ComplianceStatus.AtRisk; // unknown target; treat as risk for safety
    if (ref.isAfter(due)) return ComplianceStatus.NonCompliant;
    int windowDays = windowFor(durationHours);
    LocalDate warningFrom = due.minusDays(windowDays);
    // inclusive: ref ≥ warningFrom and ref ≤ due
    if (!ref.isBefore(warningFrom) && !ref.isAfter(due)) return ComplianceStatus.AtRisk;
    return ComplianceStatus.Compliant;
  }

  private int windowFor(Double durationHours) {
    int shortMax = params.getInt("short_course_max_hours", 20);
    int shortW   = params.getInt("warning_window_short_days", 15);
    int longW    = params.getInt("warning_window_long_days", 30);
    if (durationHours == null) return shortW;         // §A6: unknown duration → short
    return durationHours > shortMax ? longW : shortW;
  }

  /** Aggregate to EmployeeStatus (§5.7 precedence). */
  public ComplianceStatus employeeStatus(long personId, String primaryBu, List<ComplianceStatus> obligations) {
    boolean anyNC = obligations.stream().anyMatch(s -> s == ComplianceStatus.NonCompliant);
    if (anyNC) return ComplianceStatus.NonCompliant;
    if (primaryBu == null || primaryBu.isBlank()) return ComplianceStatus.Unresolved;
    if (obligations.isEmpty()) return ComplianceStatus.NotApplicable;
    boolean anyRisk = obligations.stream().anyMatch(s -> s == ComplianceStatus.AtRisk);
    if (anyRisk) return ComplianceStatus.AtRisk;
    return ComplianceStatus.Compliant;
  }

  /**
   * Certification compliance (§5.7): Compliant before (expiry−60d),
   * AtRisk inside window incl. expiry day, NonCompliant after expiry.
   * Returns NotApplicable for non-role-relevant or non-validated certifications.
   */
  public ComplianceStatus certificationCompliance(boolean validated, boolean roleRelevant,
                                                  LocalDate expiration) {
    if (!validated || !roleRelevant) return ComplianceStatus.NotApplicable;
    if (expiration == null) return ComplianceStatus.Compliant;
    LocalDate ref = refs.referenceDate();
    int w = params.getInt("cert_warning_window_days", 60);
    LocalDate warnFrom = expiration.minusDays(w);
    if (ref.isAfter(expiration)) return ComplianceStatus.NonCompliant;
    if (!ref.isBefore(warnFrom)) return ComplianceStatus.AtRisk;
    return ComplianceStatus.Compliant;
  }

  /** Persist last status transitions so we can emit notifications on change. */
  public boolean persistObligationState(long personId, String courseId,
                                        ComplianceStatus newStatus, LocalDate due) {
    String prev = jdbc.query(
        "SELECT last_status FROM obligation_state WHERE person_id=? AND course_id=?",
        rs -> rs.next() ? rs.getString(1) : null, personId, courseId);
    String now = newStatus.name();
    if (Objects.equals(prev, now)) return false;
    if (prev == null) {
      jdbc.update("INSERT INTO obligation_state(person_id,course_id,last_status,target_date) VALUES(?,?,?,?)",
          personId, courseId, now, due == null ? null : Date.valueOf(due));
    } else {
      jdbc.update("UPDATE obligation_state SET last_status=?, target_date=?, updated_at=CURRENT_TIMESTAMP WHERE person_id=? AND course_id=?",
          now, due == null ? null : Date.valueOf(due), personId, courseId);
    }
    return true;
  }
}
