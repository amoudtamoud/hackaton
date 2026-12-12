package com.learnova.hub.ifcam;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class PiforResolverTest {

  @Test
  @DisplayName("§Phase 3 / §4 — normaliseList trims, dedupes, sorts, pipes")
  void normaliseList_stripsLeadingSpaceAndSorts() {
    // Mirrors the real-world data: " GRM36A" leading space, and an unsorted list.
    String raw = "GRM36B| GRM36A|GRM36A|GRM10A";
    assertThat(PiforResolver.normaliseList(raw)).isEqualTo("GRM10A|GRM36A|GRM36B");
  }

  @Test
  @DisplayName("empty input → empty string")
  void empty() {
    assertThat(PiforResolver.normaliseList(null)).isEqualTo("");
    assertThat(PiforResolver.normaliseList("")).isEqualTo("");
    assertThat(PiforResolver.normaliseList("  ")).isEqualTo("");
  }
}
