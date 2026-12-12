package com.learnova.hub.agent;

import com.learnova.hub.compliance.ComplianceStatus;
import com.learnova.hub.compliance.Rate;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;

/**
 * Responses of the AI agent API, as the AI service expects them (ai-service docs/backend-api.md):
 * camelCase, upper-case enum names, rates in percent at full precision, and a source record for
 * every figure. Nothing here is computed; values come from the business services.
 */
public final class AgentContract {
  private AgentContract() {}

  /** The record behind a figure. {@code row} counts the header as row 1; null for calculations. */
  public record Source(String file, Integer row, String recordId, String type, String movementId) {
    public static Source calculation(String recordId) {
      return new Source("compliance-calculation", null, recordId, "CALCULATION", null);
    }

    /**
     * The record behind one person's obligation. A PIFOR mapping row is the rule shared by
     * everyone it applies to, so it identifies the obligation only together with the person:
     * the reference is the employee code and the PIFOR code, without the shared row.
     */
    public static Source obligation(String employeeCode,
                                    com.learnova.hub.compliance.ComplianceService.EvaluatedObligation o) {
      if (o.isCertification()) {
        return new Source(o.sourceFile(), o.sourceRow(), o.recordId(), "CERTIFICATION", null);
      }
      if ("PIFOR_Course_Mapping.csv".equals(o.sourceFile())) {
        return new Source(o.sourceFile(), null, employeeCode + ":" + o.recordId(), "PIFOR_MAPPING", null);
      }
      return new Source(o.sourceFile(), o.sourceRow(), o.recordId(), "TRAINING_ASSIGNMENT", null);
    }
  }

  public record Context(String userId, String role, LocalDate referenceDate,
                        Map<String, String> businessFilters) {}

  public record Item(String obligationId, String employeeId, String employeeName, String kind,
                     String title, boolean mandatory, String status, LocalDate dueDate,
                     Long daysRemaining, LocalDate completedOn, Double durationHours,
                     boolean renewalPending, List<String> missingInformation, Source source) {}

  public record Employee(String employeeId, String employeeName, String status, List<Item> items) {}

  public record Summary(String scope, LocalDate referenceDate, String employeeId,
                        int activeHeadcount, long compliant, long atRisk, long nonCompliant,
                        long unresolved, long notApplicable, Double complianceRate,
                        long numerator, long denominator, Source source) {}

  public record Items(String scope, LocalDate referenceDate, String employeeId, List<Item> items) {}

  public record Employees(String scope, LocalDate referenceDate, String employeeId,
                          List<Employee> employees) {}

  public record Match(String employeeId, String employeeName, Source source) {}

  public record Matches(String scope, LocalDate referenceDate, String employeeId,
                        List<Match> matches) {}

  public record Query(String scope, LocalDate referenceDate, LocalDate startDate,
                      LocalDate endDate, String businessUnit, String population,
                      String employeeId) {}

  public record Metric(String metric, Double value, Double numerator, Double denominator,
                       Source source) {
    /** A rate in percent; null when its denominator is empty. */
    public static Metric percent(String metric, Rate rate, Source source) {
      Double value = rate.denominator() == 0 ? null : 100.0 * rate.numerator() / rate.denominator();
      return new Metric(metric, value, (double) rate.numerator(), (double) rate.denominator(), source);
    }
  }

  public record Metrics(Query query, List<Metric> metrics) {}

  public static String status(ComplianceStatus status) {
    return switch (status) {
      case Compliant -> "COMPLIANT";
      case AtRisk -> "AT_RISK";
      case NonCompliant -> "NON_COMPLIANT";
      case NotApplicable -> "NOT_APPLICABLE";
      case Unresolved -> "UNRESOLVED";
    };
  }
}
