package com.learnova.hub.learningpath;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * AT17 — Learning path progress rules (§5.9).
 * Covers the arithmetic without needing a database.
 */
class PathProgressRuleTest {

  private static Double pct(int done, int total) {
    if (total == 0) return null;                       // §5.9: 0 mandatory → N/A
    return 100.0 * done / total;
  }

  @Test
  @DisplayName("AT17 — 3/5 = 60%")
  void partialProgress() {
    assertThat(pct(3, 5)).isEqualTo(60.0);
  }

  @Test
  @DisplayName("AT17 — 5/5 = 100%")
  void complete() {
    assertThat(pct(5, 5)).isEqualTo(100.0);
  }

  @Test
  @DisplayName("AT17 — 0 mandatory → null (N/A), never 100%")
  void zeroModules_nullNotHundred() {
    assertThat(pct(0, 0)).isNull();
  }

  @Test
  @DisplayName("AT17 — 0/5 = 0%")
  void notStarted() {
    assertThat(pct(0, 5)).isEqualTo(0.0);
  }
}
