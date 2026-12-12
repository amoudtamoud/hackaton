package com.learnova.hub.ifcam;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * AT03 preconditions — the 28 columns must be in the exact order from §5.6.
 */
class DirectoryRowTest {

  @Test
  @DisplayName("AT03 — 28 headers in exact order, with literal # and !")
  void headersAreExact() {
    assertThat(DirectoryRow.HEADERS).containsExactly(
        "ExternalId","Login","LastName","FirstName","Mail",
        "Import_DomainExternalId","Structures.Structure.ExternalId","Import_CodeProfils",
        "Prefix","PositionTitle","JobStartedOn#","Category","ManagerExternalId#",
        "Code","PasswordClear!","Gender","BornOn",
        "DomainStartedOn#","StartedOn#","FinishedOn#","Language!",
        "OptionalField1","OptionalField2","OptionalField3",
        "OptionalField4#","OptionalEnumField4#","OptionalField5","ImportName");
    assertThat(DirectoryRow.HEADERS).hasSize(28);
  }

  @Test
  @DisplayName("blank() creates a row with all 28 columns empty")
  void blankIsEmpty() {
    DirectoryRow r = DirectoryRow.blank();
    for (String h : DirectoryRow.HEADERS) assertThat(r.get(h)).isEqualTo("");
  }

  @Test
  @DisplayName("unknown header is rejected (prevents typos)")
  void rejectsUnknownHeader() {
    try {
      DirectoryRow.blank().set("ExternalID", "foo");  // wrong case
      org.junit.jupiter.api.Assertions.fail("expected IAE");
    } catch (IllegalArgumentException ok) { }
  }
}
