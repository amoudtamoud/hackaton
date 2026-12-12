package com.learnova.hub.compliance;

import java.util.EnumMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.stereotype.Service;

/**
 * Compliance of an authorized set of people. Dashboards and the AI agent API both use it, so the
 * same scope gives the same figures in both.
 */
@Service
public class ComplianceQueryService {
  private final ComplianceService compliance;

  public ComplianceQueryService(ComplianceService compliance) {
    this.compliance = compliance;
  }

  /** Status counts and §5.7 rates of the evaluated people. */
  public record Summary(int activeHeadcount, Map<ComplianceStatus, Long> counts,
                        Rate employeeRate, Rate obligationRate, Rate trainingObligationRate) {}

  /** People of {@code people} who are active on the reference date, evaluated. */
  public List<ComplianceService.EmployeeCompliance> evaluate(Set<Long> people) {
    return compliance.evaluateAll().stream().filter(e -> people.contains(e.personId())).toList();
  }

  public Summary summarize(List<ComplianceService.EmployeeCompliance> evaluations) {
    Map<ComplianceStatus, Long> counts = new EnumMap<>(ComplianceStatus.class);
    for (ComplianceStatus s : ComplianceStatus.values()) counts.put(s, 0L);
    evaluations.forEach(e -> counts.merge(e.status(), 1L, Long::sum));
    return new Summary(evaluations.size(), counts, compliance.employeeRate(evaluations),
        compliance.obligationRate(evaluations), trainingObligationRate(evaluations));
  }

  /** Obligation rate of training obligations only: certifications are left out. */
  private static Rate trainingObligationRate(List<ComplianceService.EmployeeCompliance> evaluations) {
    long numerator = 0;
    long denominator = 0;
    for (var e : evaluations) {
      for (var o : e.obligations()) {
        if (o.isCertification()) continue;
        denominator++;
        if (o.compliance() != ComplianceStatus.NonCompliant) numerator++;
      }
    }
    return Rate.of(numerator, denominator, List.of());
  }
}
