package com.learnova.hub.config;

import com.learnova.hub.parameter.ParameterService;
import org.springframework.stereotype.Component;

import java.time.LocalDate;

/**
 * The ONLY place in business logic that resolves "today". §1 rule 5.
 * Reads <code>reference_date</code> from parameters, falling back to 2026-12-10.
 */
@Component
public class ReferenceDateProvider {

  private final ParameterService parameters;

  public ReferenceDateProvider(ParameterService parameters) {
    this.parameters = parameters;
  }

  /** See {@link com.learnova.hub.parameter.ParameterService#pinned}. */
  public <T> T pinned(java.util.function.Supplier<T> work) {
    return parameters.pinned(work);
  }

  public LocalDate referenceDate() {
    String s = parameters.get("reference_date").orElse("2026-12-10");
    return LocalDate.parse(s);
  }

  public LocalDate reportingIntervalStart() {
    return LocalDate.parse(parameters.get("reporting_interval_start").orElse("2026-01-01"));
  }

  public LocalDate reportingIntervalEnd() {
    return LocalDate.parse(parameters.get("reporting_interval_end").orElse("2026-12-10"));
  }

  public LocalDate movementEffectiveDate() {
    return LocalDate.parse(parameters.get("movement_effective_date").orElse("2026-12-02"));
  }
}
