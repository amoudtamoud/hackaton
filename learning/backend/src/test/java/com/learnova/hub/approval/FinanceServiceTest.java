package com.learnova.hub.approval;

import static org.assertj.core.api.Assertions.assertThat;

import com.learnova.hub.approval.FinanceService.Bucket;
import java.math.BigDecimal;
import java.util.List;
import org.junit.jupiter.api.Test;

class FinanceServiceTest {
  private static ApprovalService.Step step(String stage, boolean approved) {
    return new ApprovalService.Step(stage, approved);
  }

  @Test
  void eachRequestFallsInTheBucketOfItsDecisionHistory() {
    assertThat(FinanceService.bucket(ApprovalService.stage(List.of()))).isEqualTo(Bucket.PENDING_MANAGER);
    assertThat(FinanceService.bucket(ApprovalService.stage(List.of(step("Manager", true)))))
        .isEqualTo(Bucket.PENDING_TRAINING);
    assertThat(FinanceService.bucket(ApprovalService.stage(List.of(step("Manager", true), step("Training", true)))))
        .isEqualTo(Bucket.COMMITTED);
    assertThat(FinanceService.bucket(ApprovalService.stage(List.of(step("Manager", false)))))
        .isEqualTo(Bucket.REJECTED);
    assertThat(FinanceService.bucket(ApprovalService.stage(List.of(step("Manager", true), step("Training", false)))))
        .isEqualTo(Bucket.REJECTED);
  }

  @Test
  void percentOfBudgetHasTwoDecimalsAndNeedsABudget() {
    assertThat(FinanceService.percent(new BigDecimal("3000.00"), new BigDecimal("10000.00")))
        .isEqualByComparingTo("30.00");
    assertThat(FinanceService.percent(new BigDecimal("1000"), new BigDecimal("3000"))).isEqualByComparingTo("33.33");
    assertThat(FinanceService.percent(new BigDecimal("12000"), new BigDecimal("10000"))).isEqualByComparingTo("120.00");
    assertThat(FinanceService.percent(BigDecimal.TEN, null)).isNull();
  }

  @Test
  void budgetIsKeptPerYear() {
    assertThat(FinanceService.budgetKey(2026)).isEqualTo("finance.training_budget_eur.2026");
  }
}
