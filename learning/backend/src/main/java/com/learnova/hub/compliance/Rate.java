package com.learnova.hub.compliance;

import java.util.List;

/** A compliance/KPI rate with full traceability (§5.7, AT14). */
public record Rate(long numerator, long denominator, Double value, List<String> contributingIds) {

  /** Compute, honouring the "zero denominator → null (N/A)" rule. */
  public static Rate of(long num, long den, List<String> ids) {
    Double v = den == 0 ? null : (double) num / den;
    return new Rate(num, den, v, ids == null ? List.of() : ids);
  }
}
