package com.learnova.hub.compliance;

import com.learnova.hub.config.ReferenceDateProvider;
import com.learnova.hub.parameter.ParameterService;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.mockito.Mockito;

import java.time.LocalDate;
import java.util.List;
import java.util.Optional;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.when;

/**
 * AT04 / AT08 — ComplianceEvaluator pure rules.
 * All tests fix the reference date so we don't depend on wall-clock.
 */
class ComplianceEvaluatorTest {

  private ComplianceEvaluator eval() {
    ReferenceDateProvider refs = Mockito.mock(ReferenceDateProvider.class);
    ParameterService params = Mockito.mock(ParameterService.class);
    when(refs.referenceDate()).thenReturn(LocalDate.of(2026, 12, 10));
    when(params.getInt("short_course_max_hours", 20)).thenReturn(20);
    when(params.getInt("warning_window_short_days", 15)).thenReturn(15);
    when(params.getInt("warning_window_long_days", 30)).thenReturn(30);
    when(params.getInt("cert_warning_window_days", 60)).thenReturn(60);
    when(params.get("reference_date")).thenReturn(Optional.of("2026-12-10"));
    return new ComplianceEvaluator(refs, params, null);
  }

  @Test
  @DisplayName("AT08 — due today → At Risk (not NC); status stays In Progress/Not Started")
  void dueToday_atRisk() {
    var ev = eval();
    LocalDate due = LocalDate.of(2026, 12, 10);
    // In progress obligation, due today
    assertThat(ev.obligationCompliance(TrainingStatus.InProgress, due, 10.0))
        .isEqualTo(ComplianceStatus.AtRisk);
    // Not started, due today
    assertThat(ev.obligationCompliance(TrainingStatus.NotStarted, due, 10.0))
        .isEqualTo(ComplianceStatus.AtRisk);
  }

  @Test
  @DisplayName("AT08 — due yesterday → NonCompliant")
  void dueYesterday_nc() {
    var ev = eval();
    assertThat(ev.obligationCompliance(TrainingStatus.NotStarted, LocalDate.of(2026, 12, 9), null))
        .isEqualTo(ComplianceStatus.NonCompliant);
  }

  @Test
  @DisplayName("AT08 — completed overrides overdue")
  void completedOverridesOverdue() {
    var ev = eval();
    assertThat(ev.obligationCompliance(TrainingStatus.Completed, LocalDate.of(2024, 1, 1), 50.0))
        .isEqualTo(ComplianceStatus.Compliant);
  }

  @Test
  @DisplayName("AT08 — 20h is short window (15d), 20.01h is long (30d)")
  void shortVsLongWindow_edge() {
    var ev = eval();
    // Course with 20h, due = ref + 16 days → outside short window, Compliant
    assertThat(ev.obligationCompliance(TrainingStatus.NotStarted,
        LocalDate.of(2026, 12, 26), 20.0)).isEqualTo(ComplianceStatus.Compliant);
    // Course with 20.01h, due = ref + 16 days → inside long window (30d), AtRisk
    assertThat(ev.obligationCompliance(TrainingStatus.NotStarted,
        LocalDate.of(2026, 12, 26), 20.01)).isEqualTo(ComplianceStatus.AtRisk);
  }

  @Test
  @DisplayName("AT08 — missing duration treated as short")
  void missingDurationShort() {
    var ev = eval();
    // 16 days from ref — should NOT be at risk in short window
    assertThat(ev.obligationCompliance(TrainingStatus.NotStarted,
        LocalDate.of(2026, 12, 26), null)).isEqualTo(ComplianceStatus.Compliant);
    // 15 days from ref — AT risk
    assertThat(ev.obligationCompliance(TrainingStatus.NotStarted,
        LocalDate.of(2026, 12, 25), null)).isEqualTo(ComplianceStatus.AtRisk);
  }

  @Test
  @DisplayName("AT04 — employee status precedence: any NC wins")
  void employeeStatus_anyNC_wins() {
    var ev = eval();
    assertThat(ev.employeeStatus(1, "CACIB", List.of(ComplianceStatus.AtRisk, ComplianceStatus.NonCompliant)))
        .isEqualTo(ComplianceStatus.NonCompliant);
  }

  @Test
  @DisplayName("AT04 — blank BU → Unresolved")
  void blankBu_unresolved() {
    var ev = eval();
    assertThat(ev.employeeStatus(1, null, List.of())).isEqualTo(ComplianceStatus.Unresolved);
    assertThat(ev.employeeStatus(1, "  ", List.of())).isEqualTo(ComplianceStatus.Unresolved);
  }

  @Test
  @DisplayName("AT04 — no obligations with BU → Not Applicable")
  void noObligations_notApplicable() {
    var ev = eval();
    assertThat(ev.employeeStatus(1, "CACIB", List.of())).isEqualTo(ComplianceStatus.NotApplicable);
  }

  @Test
  @DisplayName("AT08 — training status priority: completed > overdue > in-progress > not-started")
  void trainingStatusPriority() {
    var ev = eval();
    // Completed overrides everything
    assertThat(ev.trainingStatus(
        List.of(new ComplianceEvaluator.ActivityRecord(LocalDate.of(2024, 5, 5), 100.0, 10.0)),
        LocalDate.of(2024, 1, 1))).isEqualTo(TrainingStatus.Completed);
    // Overdue, not completed, no progress → NotCompleted
    assertThat(ev.trainingStatus(List.of(), LocalDate.of(2026, 11, 1)))
        .isEqualTo(TrainingStatus.NotCompleted);
    // Not overdue, with progress → InProgress
    assertThat(ev.trainingStatus(
        List.of(new ComplianceEvaluator.ActivityRecord(null, 50.0, 2.0)),
        LocalDate.of(2027, 1, 1))).isEqualTo(TrainingStatus.InProgress);
    // Nothing → NotStarted
    assertThat(ev.trainingStatus(List.of(), LocalDate.of(2027, 1, 1)))
        .isEqualTo(TrainingStatus.NotStarted);
  }

  @Test
  @DisplayName("§5.7 — Certification compliance windows")
  void certificationCompliance() {
    var ev = eval();
    // Validated + relevant + 100 days to expiry → Compliant
    assertThat(ev.certificationCompliance(true, true, LocalDate.of(2027, 3, 20)))
        .isEqualTo(ComplianceStatus.Compliant);
    // Inside 60-day window → AtRisk
    assertThat(ev.certificationCompliance(true, true, LocalDate.of(2027, 1, 5)))
        .isEqualTo(ComplianceStatus.AtRisk);
    // Expired → NonCompliant
    assertThat(ev.certificationCompliance(true, true, LocalDate.of(2026, 12, 9)))
        .isEqualTo(ComplianceStatus.NonCompliant);
    // Not validated → NotApplicable
    assertThat(ev.certificationCompliance(false, true, LocalDate.of(2027, 3, 20)))
        .isEqualTo(ComplianceStatus.NotApplicable);
  }
}
