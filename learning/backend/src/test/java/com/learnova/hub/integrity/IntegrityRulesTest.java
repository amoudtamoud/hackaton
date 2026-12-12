package com.learnova.hub.integrity;

import static org.assertj.core.api.Assertions.assertThat;

import com.learnova.hub.integrity.IntegrityRules.Activity;
import com.learnova.hub.integrity.IntegrityRules.Signal;
import com.learnova.hub.integrity.IntegrityRules.Thresholds;
import com.learnova.hub.integrity.IntegrityService.Flag;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class IntegrityRulesTest {
  private static final LocalDate DAY = LocalDate.of(2026, 10, 20);
  private static final Thresholds T = Thresholds.DEFAULTS;

  private static Activity act(String key, String source, long person, LocalDate done,
                              Double observed, Double duration) {
    return new Activity(key, source, person, "C" + key, "Course " + key, done, done, observed, duration);
  }

  private static List<String> rules(List<Signal> signals) {
    return signals.stream().map(Signal::rule).toList();
  }

  @Test
  void burstNeedsTheThresholdOnOneDay() {
    List<Activity> acts = new ArrayList<>();
    for (int i = 0; i < 5; i++) acts.add(act("L" + i, "LinkedIn", 1, DAY, null, null));
    for (int i = 0; i < 4; i++) acts.add(act("M" + i, "LinkedIn", 2, DAY, null, null));
    List<Signal> s = IntegrityRules.detect(acts, T);
    assertThat(rules(s)).containsExactly(IntegrityRules.BURST);
    assertThat(s.get(0).personId()).isEqualTo(1);
    assertThat(s.get(0).evidence()).containsEntry("completions", 5);
    assertThat(s.get(0).summary()).isEqualTo("5 completions on 2026-10-20 (review threshold: 5 per day).");
  }

  @Test
  void completionsOnDifferentDaysAreNotABurst() {
    List<Activity> acts = new ArrayList<>();
    for (int i = 0; i < 6; i++) acts.add(act("L" + i, "LinkedIn", 1, DAY.plusDays(i), null, null));
    assertThat(IntegrityRules.detect(acts, T)).isEmpty();
  }

  @Test
  void tooFastBelowTheRatioOnly() {
    List<Signal> s = IntegrityRules.detect(List.of(
        act("A", "IFCAM", 1, DAY, 0.2, 1.0),     // 20%: flagged
        act("B", "IFCAM", 1, DAY, 0.25, 1.0),    // exactly 25%: not flagged
        act("C", "Pluralsight", 1, DAY, 3.0, 1.0)), T);
    assertThat(s).extracting(Signal::flagKey).containsExactly("TOO_FAST:A");
    assertThat(s.get(0).evidence()).containsEntry("ratio", 0.2);
  }

  @Test
  void zeroHoursIsNoActivityButMissingHoursIsAGap() {
    List<Signal> s = IntegrityRules.detect(List.of(
        act("A", "IFCAM", 1, DAY, 0.0, 1.0),
        act("B", "IFCAM", 1, DAY, null, 1.0),
        act("C", "LinkedIn", 1, DAY, 0.0, null)), T);   // LinkedIn reports no hours
    assertThat(s).extracting(Signal::flagKey).containsExactly("NO_ACTIVITY:A");
  }

  @Test
  void dayOverloadSumsKnownDurations() {
    List<Signal> s = IntegrityRules.detect(List.of(
        act("A", "IFCAM", 1, DAY, 5.0, 5.0),
        act("B", "IFCAM", 1, DAY, 4.0, 4.0),
        act("C", "LinkedIn", 1, DAY, null, null)), T);
    assertThat(rules(s)).containsExactly(IntegrityRules.DAY_OVERLOAD);
    assertThat(s.get(0).evidence()).containsEntry("totalDurationHours", 9.0);
  }

  @Test
  void incompleteActivityIsIgnoredAndOutputIsStable() {
    Activity open = new Activity("X", "IFCAM", 1, "C1", "t", DAY, null, 0.0, 1.0);
    List<Activity> acts = List.of(act("B", "IFCAM", 1, DAY, 0.0, 1.0), open, act("A", "IFCAM", 1, DAY, 0.0, 1.0));
    List<Signal> first = IntegrityRules.detect(acts, T);
    assertThat(first).extracting(Signal::flagKey).containsExactly("NO_ACTIVITY:A", "NO_ACTIVITY:B");
    assertThat(IntegrityRules.detect(List.of(acts.get(2), acts.get(1), acts.get(0)), T)).isEqualTo(first);
  }

  @Test
  void coverageCountsWhatEachRuleCouldCheck() {
    var c = IntegrityRules.coverage(List.of(
        act("A", "IFCAM", 1, DAY, 1.0, 1.0),
        act("B", "LinkedIn", 1, DAY, null, null)));
    assertThat(c.completions()).isEqualTo(2);
    assertThat(c.checkedForHours()).isEqualTo(1);
    assertThat(c.missingDuration()).isEqualTo(1);
  }

  @Test
  void reviewTransitions() {
    assertThat(IntegrityService.allowed("OPEN", "IN_REVIEW")).isTrue();
    assertThat(IntegrityService.allowed("IN_REVIEW", "CONFIRMED")).isTrue();
    assertThat(IntegrityService.allowed("OPEN", "DISMISSED")).isTrue();
    assertThat(IntegrityService.allowed("CONFIRMED", "DISMISSED")).isFalse();
    assertThat(IntegrityService.allowed("DISMISSED", "OPEN")).isTrue();
    assertThat(IntegrityService.allowed("IN_REVIEW", "IN_REVIEW")).isFalse();
  }

  @Test
  void fallbackTriageAssessesNoRiskAndUsesTheFlagsOwnText() {
    Flag f = new Flag(1, "BURST", "2026-10-20", "5 completions on 2026-10-20.", Map.of(), "OPEN",
        true, null, null, null);
    var r = IntegrityTriageService.fallback(List.of(f), "UNAVAILABLE");
    assertThat(r.riskLevel()).isNull();
    assertThat(r.engine()).isEqualTo("FALLBACK");
    assertThat(r.summary()).isEqualTo("5 completions on 2026-10-20.");
    assertThat(r.questions()).hasSize(1);
  }
}
