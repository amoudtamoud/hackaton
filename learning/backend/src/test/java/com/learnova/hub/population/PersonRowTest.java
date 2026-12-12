package com.learnova.hub.population;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import java.time.LocalDate;

import static org.assertj.core.api.Assertions.assertThat;

class PersonRowTest {

  private PersonRow p(String code, boolean active, LocalDate entry, LocalDate leave) {
    return new PersonRow(0, code, "X Y", "x@y", null, null, "Internal", "CACIB",
        null, "role", "title", null, null, entry, null, leave, "m@", active, null);
  }

  @Test @DisplayName("§5.2 — active = true + entry <= ref + (leave null OR leave > ref)")
  void activeOn_rules() {
    LocalDate ref = LocalDate.of(2026, 12, 10);
    assertThat(p("K001", true, LocalDate.of(2020,1,1), null).isActiveOn(ref)).isTrue();
    // Future entry → not active yet
    assertThat(p("K001", true, LocalDate.of(2027,1,1), null).isActiveOn(ref)).isFalse();
    // Leave in future → still active (as per CLAUDE.md §4: 3 active people have leave after ref)
    assertThat(p("K001", true, LocalDate.of(2020,1,1), LocalDate.of(2026,12,14)).isActiveOn(ref)).isTrue();
    // Leave in past → not active
    assertThat(p("K001", true, LocalDate.of(2020,1,1), LocalDate.of(2026,12,9)).isActiveOn(ref)).isFalse();
    // Leave == ref → not active (leave > ref required)
    assertThat(p("K001", true, LocalDate.of(2020,1,1), LocalDate.of(2026,12,10)).isActiveOn(ref)).isFalse();
    // Not active HR flag
    assertThat(p("K001", false, LocalDate.of(2020,1,1), null).isActiveOn(ref)).isFalse();
  }

  @Test @DisplayName("§5.6 — Category K→Int, X→Ext")
  void category() {
    assertThat(p("K001875", true, null, null).category()).isEqualTo("KLx_Int");
    assertThat(p("X000279", true, null, null).category()).isEqualTo("KLx_Ext");
    assertThat(p("", true, null, null).category()).isEqualTo("");
  }
}
