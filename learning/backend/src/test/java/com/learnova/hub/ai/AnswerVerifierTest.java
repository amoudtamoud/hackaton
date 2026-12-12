package com.learnova.hub.ai;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

/** §Phase 11 — every number in an LLM answer must appear in tool outputs. */
class AnswerVerifierTest {

  @Test
  @DisplayName("All numbers present in tool outputs → verified")
  void verifiedWhenAllNumbersPresent() {
    AnswerVerifier v = new AnswerVerifier();
    assertThat(v.verify("You have 3 pending trainings; 1 is overdue",
        List.of("pending=3", "overdue=1"))).isTrue();
  }

  @Test
  @DisplayName("Fabricated number → rejected")
  void rejectsFabricatedNumbers() {
    AnswerVerifier v = new AnswerVerifier();
    assertThat(v.verify("You have 999 pending trainings",
        List.of("pending=3"))).isFalse();
  }

  @Test
  @DisplayName("No numbers at all → verified")
  void verifiesNonNumericAnswer() {
    AnswerVerifier v = new AnswerVerifier();
    assertThat(v.verify("You are fully compliant.", List.of("x"))).isTrue();
  }
}
