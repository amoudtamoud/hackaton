package com.learnova.hub.compliance;

import java.time.LocalDate;

/**
 * One obligation = one (person, course) pair with a target date.
 * Produced by {@link ObligationBuilder} from PIFOR obligations + mandatory assignments.
 */
public record Obligation(
    long personId,
    String personEmail,
    String courseId,
    LocalDate targetDate,
    Double durationHours,
    String source,
    // Evidence: the record that creates the obligation.
    String sourceFile,
    Integer sourceRow,
    String recordId
) {}
