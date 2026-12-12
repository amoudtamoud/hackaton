package com.learnova.hub.kpi;

import com.learnova.hub.compliance.Rate;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

/** §5.7 — zero denominator → null (N/A); numerator / denominator traceability. */
class RateTest {

  @Test
  @DisplayName("Zero denominator produces null value (N/A)")
  void zeroDenominator_null() {
    Rate r = Rate.of(0, 0, List.of());
    assertThat(r.value()).isNull();
    assertThat(r.numerator()).isEqualTo(0);
    assertThat(r.denominator()).isEqualTo(0);
  }

  @Test
  @DisplayName("Non-zero denominator computes value")
  void computesValue() {
    Rate r = Rate.of(3, 5, List.of("a","b","c"));
    assertThat(r.value()).isEqualTo(0.6);
    assertThat(r.contributingIds()).containsExactly("a","b","c");
  }
}
